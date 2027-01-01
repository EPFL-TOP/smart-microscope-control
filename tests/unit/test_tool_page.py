"""The operator's tool at ``/``, without a browser: what each screen draws and what the one button does (m5 §30, #782).

The state behind the screens is ``test_tool_state.py``'s (pure). Here the page is a real
``PlatePage`` over a fake stand, and the recipe's timeline is written into its run document
stamp by stamp as the worker writes it, so that a screen is reached without running the 14 steps
(``tests/test_tool_demo.py`` runs them on the demo stand). What the browser draws, the size of
the map at 1280 x 800 and the look of a line is ``/ui-check``'s (FM-161).
"""

from __future__ import annotations

import dataclasses
import functools
import gc
import html
import io
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import numpy as np
import pytest
import tifffile
from PIL import Image

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from bokeh.document import Document
from bokeh.events import Tap
from test_objective_shift_texture import _scene
from test_shift_overlay import _edge as _shift_edge
from test_shift_overlay import _record as _shift_record_of
from test_shift_overlay import _u16
from test_shift_overlay import _well as _shift_well
from test_shift_overlay import _write as _write_shift_frame
from test_well_mosaic import SHAPE as MOSAIC_SHAPE
from test_well_mosaic import TOKEN as MOSAIC_TOKEN
from test_well_mosaic import _camera as _mosaic_camera
from test_well_mosaic import _plan as _mosaic_plan
from test_well_mosaic import _shown as _mosaic_shown

from select_fields_seed import SHAPE as SEED_SHAPE
from select_fields_seed import UPRIGHT, Seed, cell_at, seed_run
from smc.data.draw import UNPLACED_GREY, Canvas, canvas_of
from smc.drive import ONE_SHOT_AUTOFOCUS
from smc.hardware import Microscope
from smc.hardware.backends import mm
from smc.hardware.capabilities import XY, Autofocus, Camera, XYStage, ZStage
from smc.hardware.errors import (
    CoreError,
    HardwareError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.hardware.profile import (
    AutofocusSection,
    HolderSection,
    Profile,
    RecipeSection,
)
from smc.hardware.safety import Safety, ZFrame
from smc.plugins.api import PluginParams, PluginResult, Progress, RunContext
from smc.plugins.geometry import Matrix2
from smc.plugins.kept_times import RecipeTimes, keep_times
from smc.plugins.registry import GROUP
from smc.plugins.slots import (
    NisExportResult,
    ObjectiveShiftResult,
    PlateResult,
    RoutePosition,
    RouteResult,
    ScanFrame,
    ScanPlanResult,
    ShiftWell,
    TimelapseResult,
    well_geometry,
)
from smc.plugins.timelapse.companion import COMPANION_NAME
from smc.recipes import (
    LACK_AUTOFOCUS_HOLDS,
    LACK_HOLDER_CENTRE,
    LACK_MAP_OBJECTIVE,
    LACK_SCAN_OBJECTIVE,
    LACKS_HEADLINE,
    PLATE_TO_NIS,
    PLATE_TO_TIMELAPSE,
    RECIPES,
    Ask,
    Recipe,
    Step,
    lacks_line,
)
from smc.recipes.plate_to_nis import (
    ASK_FOCUS_MAP,
    ASK_PLATE_ON,
    FOCUS_NOT_LOCKED,
    FOCUS_PLANE_BY_HAND,
    NO_RECIPE_OBJECTIVES,
    NO_Z,
    OFFSET_NOT_MEASURED,
    WALL_MARGIN_UM,
)
from smc.recipes.plate_to_timelapse import NO_IMAGE_TAKEN, PLACE_LOST, Z_NOT_SET
from smc.recipes.shape import CHOICE_ASK, MARKS_ASK, action_name
from smc.run import Mark, StageRecord, StageStatus, write_marks, write_stage
from smc.run.document import (
    AskText,
    ReadRecord,
    RecipeEvent,
    RunDocument,
    RunDocumentError,
    append_recipe_event,
)
from smc.run.journal import ActionEnded, ActionMade, journal_path, read_journal
from smc.run.labels import Shown, labels_path, read_labels
from smc.testing import FakeCore
from smc.ui import shift_overlay, tool_page
from smc.ui import tool_page as tool_page_mod
from smc.ui.controller import ImagedFrame, MapPose, PlanLayer, PlatePage, RecipeLine
from smc.ui.field_editor import SAVE_LABEL
from smc.ui.frames import Frame
from smc.ui.guide import (
    NEW_PLATE_LEAVES,
    RECIPE_CHOICE_FOLLOWS,
    RUN_THE_RECIPE,
    SCAN_HALTED,
    well_under,
)
from smc.ui.image_view import LIVE_MAX_SIDE_PX, STILL_MAX_SIDE_PX
from smc.ui.labels import LABELS_NOT_SAVED
from smc.ui.look import ACTION_MAX_PX, QUIET, RAIL_LEFT, RAIL_PX, SMALL_EM
from smc.ui.marks import (
    FIRST_STEP,
    MARK_KEYS,
    MARK_KEYS_LINE,
    NO_FRAME_HERE,
    NO_MARK_DURING_LIVE,
    NO_MARK_TO_VISIT,
    THUMB_PX,
    thumbnail,
)
from smc.ui.plate_drawing import MapFlips
from smc.ui.plate_map import WHOLE_PLATE_LABEL
from smc.ui.plate_page import PlatePageView, TextPane, plate_drawing
from smc.ui.session import RunClock, _map_frames
from smc.ui.sheet_scroll import mark_card_class
from smc.ui.shift_overlay import (
    SHIFT_APPLIED,
    SHIFT_NONE,
    SHIFT_STATE_APPLIED,
    SHIFT_STATE_UNMOVED,
    SHIFT_SWITCH,
    SHIFT_ZOOM_HINT,
    draw_edge,
    legend_of,
)
from smc.ui.tool import (
    BEGIN_HEADLINE,
    BEGIN_WHY,
    BENCH_LINK,
    CHOICE_NOT_USABLE,
    CONNECT_FIRST,
    EDIT_CARD,
    EDIT_CARD_CELLS,
    ENDING_LIVE,
    LABEL_BEGIN,
    LABEL_CONNECT,
    LABEL_FOCUSED,
    LABEL_MARKED,
    LABEL_NEW_PLATE,
    LABEL_PLATE_ON,
    LABEL_PLATE_SHOWN,
    LABEL_SAVE_LIST,
    LABEL_TRY_AGAIN,
    LACKS_WHY_CHOOSE,
    LACKS_WHY_STARTED,
    MODE_WORDS,
    NO_TICK_YET,
    RECIPE_LABEL,
    STILL_LINE,
    RequestCard,
    ToolState,
    request_card,
)
from smc.ui.tool_page import (
    ARROW_STEPS_UM,
    BAND_IN_USE_CHANGED,
    BAND_IN_USE_MEASURED,
    BAND_NOT_TYPED,
    BAND_SAME,
    BAND_SAVED,
    BAND_SAVED_CHANGED,
    BENCH_URL,
    BIG_MAP_PX,
    CARD_LINE_MARGIN,
    CHOICE_CHANGED,
    CHOICE_COUNTS,
    CHOICE_LEFT_PX,
    CHOICE_NOT_DRAWN,
    CHOICE_TITLE,
    CHOICE_TITLE_AGAIN,
    CHOICE_TITLE_FIRST,
    CHOICE_TITLE_NONE,
    CHOOSE_AGAIN_LABEL,
    CHOOSE_THE_PLATE,
    CHOOSING,
    CHOOSING_FIRST,
    COMPANION_LABEL,
    CURRENT_CARD_NAME,
    DONE_DRY_RUN,
    DONE_FALLBACK,
    DRIVE_LABEL,
    DRIVE_ON,
    EDIT_BUTTON_PX,
    EDIT_NAME,
    FOCUS_AGAIN_LABEL,
    FOCUS_AGAIN_NAME,
    FOCUS_HINT,
    FRAME_BELOW_PX,
    FRAME_MIN_PX,
    FRAMES_VIEW,
    GOING_NO_FRAME,
    LAYERS_LEGEND,
    LEFT_ABOVE_MAPS_PX,
    MARK_SPOT_COLOUR,
    MARK_UNTICKED_COLOUR,
    MODE_CHIP_NAME,
    MODE_CHIP_PX,
    MOSAIC_MISSING_OUTLINED,
    MOSAIC_NO_FIELD,
    NO_FRAME_YET,
    NO_MOSAIC,
    NO_WELLS_YET,
    PLACE_LOST_TITLE,
    PLATE_MAP_PX,
    PLATE_NOT_NAMED,
    QUESTION_CHANGED,
    RECIPE_LINE,
    RIGHT_VIEWS,
    SHEET_BOX_NAME,
    SHEET_STYLES,
    SHIFT_ADDED,
    SHIFT_NOT_ADDED,
    SHIFT_ROOM_BELOW_PX,
    SHORT_WINDOW_PX,
    WELL_MAP_PX,
    WELL_VIEW,
    ZOOM_HINT,
    ToolView,
    _chip_styles,
    shows_focus_again,
    shows_the_arrows,
    shows_the_hint,
    shows_the_lock,
    warning_room_px,
)
from smc.ui.well_choice import CHOICE_LAYERS
from smc.ui.well_mosaic import (
    MISSING_COLOUR,
    WellMosaics,
    WellPicture,
    drawn_grey,
    missing_boxes,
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


class Still:
    """An activity that never drives the stand, as ``cells`` and ``route`` say of themselves (m5 §30.15 D104)."""

    name = provides = "still"
    summary = "A test plugin that works on what was measured."
    offline = True
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        return NoResult()


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    try:
        yield
    finally:
        Slow.release.set()


def _recipe_profile() -> Profile:
    """The demo's profile with the two objectives of the recipe and a holder: a stand that lacks nothing either recipe needs (m5 §35)."""
    return Profile.demo().model_copy(
        update={
            "recipe": RecipeSection(register_objective=TEN, scan_objective=FORTY),
            "holder": HolderSection(
                plate_centre_xy_um=(0.0, 0.0), measured="by construction, a test"
            ),
        }
    )


def _closed_page(
    tmp_path: Path,
    profile: Profile,
    *,
    dry_run: bool = False,
    fields_edit: bool = True,
) -> Iterator[PlatePage]:
    """A closed page over a fake stand of ``profile``, with the two test plugins and, unless ``fields_edit`` is off, ``fields-edit`` (the walk to the fields checks that it is registered); the fixtures' body."""
    opened: list[Microscope] = []

    def opener() -> Microscope:
        microscope = Microscope.from_core(
            cast("Any", FakeCore.demo_like()), profile, dry_run=dry_run
        )
        opened.append(microscope)
        return microscope

    controller = PlatePage.closed(
        profile,
        tmp_path / "run.json",
        dry_run=dry_run,
        opener=opener,
        entry_points=[
            EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP),
            EntryPoint(name="still", value=f"{__name__}:Still", group=GROUP),
            *(
                [
                    EntryPoint(
                        name="fields-edit",
                        value="smc.plugins.fields_edit.plugin:FieldsEditPlugin",
                        group=GROUP,
                    )
                ]
                if fields_edit
                else []
            ),
        ],
    )
    try:
        yield controller
    finally:
        controller.close()
        controller.release()
        for microscope in opened:
            microscope.close()


@pytest.fixture
def page(tmp_path: Path) -> Iterator[PlatePage]:
    """A closed page over a fake stand whose profile names what both recipes need of it: the tool has its button (m5 §35)."""
    yield from _closed_page(tmp_path, _recipe_profile())


@pytest.fixture
def unreinstalled_page(tmp_path: Path) -> Iterator[PlatePage]:
    """``page`` of an smc pulled without a reinstall: ``fields-edit`` is not registered."""
    yield from _closed_page(tmp_path, _recipe_profile(), fields_edit=False)


@pytest.fixture
def dry_page(tmp_path: Path) -> Iterator[PlatePage]:
    """``page`` in dry run."""
    yield from _closed_page(tmp_path, _recipe_profile(), dry_run=True)


@pytest.fixture
def bare_page(tmp_path: Path) -> Iterator[PlatePage]:
    """A closed page over a fake stand whose profile (the demo's) names no ``[recipe]`` objectives and no holder: the stand lacks what both recipes need."""
    yield from _closed_page(tmp_path, Profile.demo())


def connect(page: PlatePage) -> None:
    page.connect()
    assert page.join(WAIT_S), "the stand did not open"
    assert page.connected


def stamp(
    page: PlatePage, kind: str, step: str, action: str | None = None, **fields: Any
) -> None:
    """One event of the recipe's timeline, written as the worker writes it (``utc=`` sets its stamp: now when it is not given)."""
    fields.setdefault("utc", datetime.now(timezone.utc))
    append_recipe_event(
        page.run_doc,
        recipe=PLATE_TO_NIS.name,
        version=PLATE_TO_NIS.version,
        event=RecipeEvent(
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


def _asks_at(page: PlatePage, step: str, key: str, text: str, **fields: Any) -> None:
    """``step`` started, its actions before the question done, and the question asked (what ``Ask`` writes; ``ask=`` its parts)."""
    stamp(page, "started", step)
    (recipe_step,) = [s for s in PLATE_TO_NIS.steps if s.key == step]
    for action in recipe_step.actions:
        name = action_name(action)
        if name.startswith("ask "):
            break
        stamp(page, "started", step, name)
        stamp(page, "ended", step, name, how="done")
    stamp(page, "asked", step, f"ask {key}", text=text, **fields)


def ask(
    page: PlatePage, step: str, key: str, text: str = "Do it.", **fields: Any
) -> None:
    """``step`` is reached and asks ``key`` (``ask=`` the question's parts, as the session writes them)."""
    reach(page, step)
    _asks_at(page, step, key, text, **fields)


def advance(
    page: PlatePage, answered: str, to_step: str, key: str, text: str = "Do it."
) -> None:
    """The question of ``answered`` was answered; the recipe ended that step, went through the steps between and asks ``key`` at ``to_step``."""
    stamp(page, "answered", answered)
    stamp(page, "ended", answered, how="done")
    for step in KEYS[KEYS.index(answered) + 1 : KEYS.index(to_step)]:
        stamp(page, "started", step)
        stamp(page, "ended", step, how="done")
    _asks_at(page, to_step, key, text)


def events(page: PlatePage) -> list[RecipeEvent]:
    """The run document's stamps; none when nothing was written yet (a fresh document is no file)."""
    if not page.run_doc.exists():
        return []
    timeline = RunDocument.load(page.run_doc).recipe
    return [] if timeline is None else list(timeline.events)


def shown(page: PlatePage) -> ToolView:
    """A view over ``page`` that has read the document and ticked once."""
    view = ToolView(page)
    view.tick()
    return view


def lock(view: ToolView) -> None:
    """*Lock the autofocus* on the focus screen, and its end: the lock *go on* needs (m5 §28.13 D86)."""
    view.lock_button.clicks += 1
    assert view.page.join(WAIT_S), "the lock did not end"
    assert view.page.session._stand().require(Autofocus).is_locked()


def update(view: ToolView) -> None:
    """The next tick, after the document changed under the page: the view reads it again."""
    view.refresh()
    view.tick()


def tap(view: ToolView, well: str) -> Any:
    """What the large map hands its tap handler: the well's centre, in stage micrometres."""
    drawing = plate_drawing(view.page.view(), label=None, frame_wells=())
    x_um, y_um = next(w for w in drawing.wells if w.name == well).center_um
    return SimpleNamespace(x=x_um, y=y_um)


def visible_screens(view: ToolView) -> list[str]:
    """The screens whose own rows are shown: the focus screen's are the image's Z row."""
    rows = {
        "plate": view.plate_screen,
        "focus": view.controls,
        "ended": view.ended_screen,
        "done": view.done_screen,
    }
    return [name for name, row in rows.items() if row.visible]


def halves(view: ToolView) -> bool:
    """Whether the page is two halves: the image on the right, the two maps and their one button on the left (D13, D24)."""
    shown = (view.right.visible, view.maps.visible)
    assert len(set(shown)) == 1, shown
    return shown[0]


def headline(view: ToolView) -> str:
    """The first line of the request card, or of the working panel (m5 §30.15 D99, D103): what the operator reads first on the left."""
    return str(view.state_panel.headline.object)


def card_lines(view: ToolView) -> list[str]:
    """The request card as the operator reads it, top to bottom: the headline, each numbered step, the press, the why."""
    panel = view.state_panel
    assert panel.panel.visible
    return [
        line
        for pane in (panel.headline, panel.steps, panel.press, panel.why)
        if pane.visible
        for line in str(pane.object).split("\n")
    ]


def seen_buttons(view: ToolView, label: str) -> int:
    """How many buttons labelled ``label`` the operator sees: those with no hidden ancestor, as a browser draws them."""

    def count(item: Any, hidden: bool) -> int:
        hidden = hidden or not item.visible
        if isinstance(item, pn.widgets.Button):
            return 0 if hidden or item.label != label else 1
        return sum(count(child, hidden) for child in getattr(item, "objects", ()))

    return count(view.layout, False)


# --- the screens ------------------------------------------------------------------------


def test_the_tool_holds_one_model_named_as_the_image_so_the_browser_can_find_it(
    page: PlatePage,
) -> None:
    # The editor's well picture is an ImageView too (m5 §36): with the default name, BokehJS's
    # `get_model_by_name` throws on two models of one name, and `/ui-check` reads the image
    # by that name on every screen of the tool (#1135's review).
    from bokeh.document import Document

    from smc.ui.image_view import IMAGE_FIGURE_NAME

    view = shown(page)
    root = view.layout.get_root(Document())
    named = [m for m in root.references() if m.name == IMAGE_FIGURE_NAME]
    assert len(named) == 1, [type(m).__name__ for m in named]
    assert named[0] is view.image_view.figure
    assert view.edit_map.figure.name == tool_page.EDIT_MAP_NAME


def test_a_closed_stand_is_the_plate_screen_with_one_button_to_connect(
    page: PlatePage,
) -> None:
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("plate", "stand")
    assert visible_screens(view) == ["plate"]
    assert view.button.label == LABEL_CONNECT
    assert view.button.visible
    assert not view.button.disabled
    # The card: the headline says to connect, the one step is the press (m5 §30.15 D99, D102).
    assert card_lines(view) == [CONNECT_FIRST, f'1. Press "{LABEL_CONNECT}"']
    assert view.lead.object == ""
    assert not halves(view)
    assert not view.resume_button.visible
    assert view.strip.object.endswith("not connected")
    # The way to the expert's page is always there, in a new tab (D3).
    assert BENCH_URL in view.bench_link.object
    assert BENCH_LINK in view.bench_link.object


def _bare_lacks() -> tuple[str, ...]:
    """What the demo's profile lacks of ``PLATE_TO_NIS`` before the stand is opened: the profile's three needs, in the recipe's order."""
    return (LACK_MAP_OBJECTIVE, LACK_SCAN_OBJECTIVE, LACK_HOLDER_CENTRE)


def _capitalised(lack: str) -> str:
    return lack[:1].upper() + lack[1:]


def test_the_card_names_each_lack_and_offers_choosing_another_recipe_before_any_stamp(
    bare_page: PlatePage,
) -> None:
    page = bare_page
    view = shown(page)

    # A stand that lacks something the recipe needs, before any press: the card names each
    # lack (the profile's three, the stand's autofocus not judged while it is closed) and
    # where it is set, there is no button, and the recipe is still the operator's to choose
    # (m5 §35 D6).
    assert view.state is not None
    assert (view.state.screen, view.state.step, view.state.label) == (
        "plate",
        "stand",
        None,
    )
    assert not view.button.visible
    assert seen_buttons(view, LABEL_CONNECT) == 0
    assert card_lines(view) == [
        LACKS_HEADLINE.format(title=PLATE_TO_NIS.title),
        *(f"{n}. {_capitalised(lack)}" for n, lack in enumerate(_bare_lacks(), 1)),
        f"Why: {LACKS_WHY_CHOOSE}",
    ]
    assert view.recipe_select.visible
    assert view.mode_chip.object == MODE_WORDS["waiting"]
    # A press that a stale tab still sends does nothing: no stamp, no connect.
    view.on_button()
    assert events(page) == []
    assert not page.connected
    assert page.status().running is None


def test_the_card_after_a_stamp_says_the_run_follows_this_recipe(
    bare_page: PlatePage,
) -> None:
    page = bare_page
    stamp(page, "started", "stand")
    stamp(page, "ended", "stand", how="done")
    view = shown(page)

    # The first stamp fixed the recipe: choosing another is no longer offered, and the why
    # says what is left to do, which is the expert's.
    assert view.state is not None
    assert (view.state.screen, view.state.label) == ("plate", None)
    assert card_lines(view) == [
        LACKS_HEADLINE.format(title=PLATE_TO_NIS.title),
        *(f"{n}. {_capitalised(lack)}" for n, lack in enumerate(_bare_lacks(), 1)),
        f"Why: {LACKS_WHY_STARTED}",
    ]
    assert not view.recipe_select.visible
    # The same card on the focus screen, where a question waits: no button there either.
    other = view.page
    ask(other, "focus-map", "focus-map")
    update(view)
    assert view.state.screen == "focus"
    assert view.state.ask == "focus-map"
    assert not view.button.visible
    assert card_lines(view)[0] == LACKS_HEADLINE.format(title=PLATE_TO_NIS.title)
    assert card_lines(view)[-1] == f"Why: {LACKS_WHY_STARTED}"


def test_the_ended_lead_is_the_lacks_line(bare_page: PlatePage) -> None:
    page = bare_page
    stamp(page, "started", "stand")
    stamp(
        page,
        "ended",
        "stand",
        how="failed",
        text=f"connect: {NO_RECIPE_OBJECTIVES}",
    )
    view = shown(page)

    # The recipe's own words say which step ended and how; the lead says the stand lacks
    # what the recipe needs, in the words of the card and of ``smc recipes check``; and no
    # press could change it, so there is no *Try again* and no *Connect the stand* (D6).
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "stand")
    assert view.state.label is None
    assert visible_screens(view) == ["ended"]
    assert not view.button.visible
    assert seen_buttons(view, LABEL_TRY_AGAIN) == 0
    assert seen_buttons(view, LABEL_CONNECT) == 0
    assert NO_RECIPE_OBJECTIVES in view.ended_outcome.object
    assert BENCH_URL in view.ended_link.object
    assert view.lead.object == lacks_line(PLATE_TO_NIS.title, _bare_lacks())


def test_choosing_a_recipe_the_stand_has_what_it_needs_for_brings_the_button_back(
    bare_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = bare_page
    easy = dataclasses.replace(PLATE_TO_TIMELAPSE, name="toy-needs-nothing", needs=())
    monkeypatch.setattr("smc.recipes.RECIPES", (*RECIPES, easy))
    view = shown(page)
    assert view.state is not None
    assert view.state.label is None

    assert page.choose_recipe(easy.name) == ""
    update(view)

    # The lacks are read again at each tick for the recipe chosen: nothing is kept (D6).
    assert view.state.label == LABEL_CONNECT
    assert view.button.visible
    assert card_lines(view) == [CONNECT_FIRST, f'1. Press "{LABEL_CONNECT}"']
    # Choosing the first again brings the card back, whose select was never hidden.
    assert page.choose_recipe(PLATE_TO_NIS.name) == ""
    update(view)
    assert view.state.label is None
    assert not view.button.visible
    assert view.recipe_select.visible


def test_a_stand_that_is_held_and_whose_autofocus_cannot_engage_has_the_card_after_the_press(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A closed stand lacks nothing the profile can say, so the tool offers *Connect the
    # stand*; its press opens the stand without a stamp, judges the autofocus on the stand as
    # it is, and the card follows: the same words as ``smc recipes check`` (m5 §35 D5, D6).
    monkeypatch.setattr(mm.MMAutofocus, "can_engage", lambda self: False)
    view = shown(page)
    assert view.state is not None
    assert view.state.label == LABEL_CONNECT

    view.on_button()
    assert page.join(WAIT_S), "the recipe did not end"
    view.tick()

    assert page.connected
    assert events(page) == []
    assert view.state.label is None
    assert not view.button.visible
    assert card_lines(view) == [
        LACKS_HEADLINE.format(title=PLATE_TO_NIS.title),
        f"1. {_capitalised(LACK_AUTOFOCUS_HOLDS)}",
        f'2. Choose "{PLATE_TO_TIMELAPSE.title}" in the Recipe list',
        f"Why: {LACKS_WHY_CHOOSE}",
    ]
    # The refusal of a press that wrote no stamp says what the card says (the card, with a way
    # out, is where the operator reads it): no red line above it (m5 §38 D3.5, FM-326).
    assert view.message.object == ""
    # The recipe is still the operator's to choose: nothing of it was stamped.
    assert view.recipe_select.visible


def _with_a_recipe_the_stand_can_run(monkeypatch: pytest.MonkeyPatch) -> Recipe:
    """A third recipe that needs nothing, offered by the select and judged by the session."""
    easy = dataclasses.replace(
        PLATE_TO_TIMELAPSE,
        name="toy-needs-nothing",
        title="A toy that needs nothing",
        needs=(),
    )
    monkeypatch.setattr("smc.recipes.RECIPES", (*RECIPES, easy))
    monkeypatch.setattr(tool_page, "RECIPES", (*RECIPES, easy))
    return easy


def test_the_lacks_card_names_the_recipe_to_choose_instead(
    bare_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §38 D3.5 (#1072, F5): the stand lacks what both recipes need but a third needs nothing:
    # the card's closing step names it, where the other cards press a button, and choosing it
    # brings the button back.
    easy = _with_a_recipe_the_stand_can_run(monkeypatch)
    view = shown(bare_page)

    assert card_lines(view) == [
        LACKS_HEADLINE.format(title=PLATE_TO_NIS.title),
        *(f"{n}. {_capitalised(lack)}" for n, lack in enumerate(_bare_lacks(), 1)),
        f'{len(_bare_lacks()) + 1}. Choose "{easy.title}" in the Recipe list',
        f"Why: {LACKS_WHY_CHOOSE}",
    ]
    # The list the step names is the select the operator sees, by the same label (FM-155).
    assert view.recipe_select.name == RECIPE_LABEL
    assert not view.button.visible
    assert easy.title in view.recipe_select.options

    assert bare_page.choose_recipe(easy.name) == ""
    update(view)

    assert view.button.visible
    assert card_lines(view) == [CONNECT_FIRST, f'1. Press "{LABEL_CONNECT}"']


def test_the_lacks_card_does_not_send_the_operator_to_a_list_that_is_gone(
    bare_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # After the first stamp the recipe is this plate's and the select is hidden: the closing
    # step would name a control that is not there.
    _with_a_recipe_the_stand_can_run(monkeypatch)
    stamp(bare_page, "started", "stand")
    stamp(bare_page, "ended", "stand", how="done")
    view = shown(bare_page)

    assert not view.recipe_select.visible
    assert not any("Choose" in line for line in card_lines(view)[1:-1])
    assert card_lines(view)[-1] == f"Why: {LACKS_WHY_STARTED}"


def test_the_lacks_card_draws_no_red_outcome_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §38 D3.5 (#1072, F5): the press that found the stand lacking says the same words as
    # the card; drawn twice, the red line above the card hid what the card had to say.
    monkeypatch.setattr(mm.MMAutofocus, "can_engage", lambda self: False)
    view = shown(page)

    view.on_button()
    assert page.join(WAIT_S), "the recipe did not end"
    view.tick()

    status = page.status()
    assert status.recipe is not None
    # The refusal happened, in the card's own words, and only the red line is not drawn.
    assert status.recipe.text == lacks_line(PLATE_TO_NIS.title, (LACK_AUTOFOCUS_HOLDS,))
    assert view.message.object == ""
    assert card_lines(view)[0] == LACKS_HEADLINE.format(title=PLATE_TO_NIS.title)


def test_a_refusal_that_is_not_what_the_card_says_is_still_a_red_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The card is drawn from what the stand lacks *now*; a refusal whose words are another's is
    # not what the card says, so it is said: only a repeat of the card is left out. The page
    # reads another lack once the stand is open, whichever tick says the press's line (the
    # worker may end before the click's own tick or after it).
    monkeypatch.setattr(mm.MMAutofocus, "can_engage", lambda self: False)
    monkeypatch.setattr(
        page.session,
        "recipe_lacks",
        lambda recipe: ("a lack the press did not see",) if page.connected else (),
    )
    view = shown(page)
    assert view.state is not None
    assert view.state.label == LABEL_CONNECT

    view.on_button()
    assert page.join(WAIT_S), "the recipe did not end"
    view.tick()

    assert card_lines(view)[1] == "1. A lack the press did not see"
    assert view.message.object == lacks_line(
        PLATE_TO_NIS.title, (LACK_AUTOFOCUS_HOLDS,)
    )


def test_a_failed_step_keeps_try_again_on_a_stand_that_lacks_nothing(
    page: PlatePage,
) -> None:
    # Another step's failure may pass at the next press: *Try again* stays.
    connect(page)
    reach(page, "register")
    stamp(page, "started", "register")
    stamp(page, "ended", "register", how="failed", text="it did not reach")
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "register")
    assert view.button.visible
    assert view.button.label == LABEL_TRY_AGAIN
    assert view.lead.object == "This step did not finish."


def test_a_stand_step_that_failed_on_a_profile_that_names_the_recipe_keeps_try_again(
    recipe_page: PlatePage,
) -> None:
    page = recipe_page
    connect(page)
    stamp(page, "started", "stand")
    stamp(page, "ended", "stand", how="failed", text="the turret did not answer")
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "stand")
    assert view.button.visible
    assert view.button.label == LABEL_TRY_AGAIN
    assert view.lead.object == "This step did not finish."


def test_the_plate_ask_waits_for_wells_and_a_press_with_none_runs_nothing(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on", "Put the plate on the stage.")
    page.choose_plate("96-well")
    view = shown(page)
    before = events(page)

    # A question with no parts is its sentence as the headline, and the press closes it (D102).
    assert card_lines(view) == [
        "Put the plate on the stage.",
        f'1. Press "{LABEL_PLATE_ON}"',
    ]
    assert view.button.label == LABEL_PLATE_ON
    # A button Panel draws disabled still calls its handler (FM-169): the press is refused
    # on the server, with the line that the disabled button carries, and the line is still
    # there once the guarded handler returned (the guard takes away the line of a press
    # that worked, not the one a refusal just wrote).
    assert view.button.disabled
    assert view.button.description == NO_WELLS_YET
    view.button.clicks += 1

    assert view.message.object == NO_WELLS_YET
    assert view.message.visible
    assert events(page) == before
    assert page.status().running is None


def test_a_plate_nothing_named_is_the_lists_first_entry_and_a_press_is_refused_until_it_is_named(
    page: PlatePage,
) -> None:
    # On a stand whose profile names no plate the page's 96-well is a placeholder, and the
    # recipe refuses a plate nothing named: a list that showed it as chosen, and a press that
    # chose it for the operator, would register a 24-well plate as a 96-well one (unknown
    # beats guessed). The entry that asks for the plate is what the list starts on.
    connect(page)
    ask(page, "plate-on", "plate-on")
    page.select_text("B2,B3")
    view = shown(page)
    assert not page.plate_chosen
    assert view.plate_select.value == ""
    assert CHOOSE_THE_PLATE in view.plate_select.options
    assert view.wells_line.object == "Wells chosen: B2, B3"
    assert view.button.disabled
    assert view.button.description == PLATE_NOT_NAMED
    before = events(page)

    view.button.clicks += 1

    assert view.message.object == PLATE_NOT_NAMED
    assert events(page) == before
    assert not page.plate_chosen
    assert page.status().running is None

    # Naming the plate the page shows is a change of the list, which keeps the wells (the
    # controller's own confirmation), and the same press answers the question.
    view.plate_select.value = "96-well"
    assert page.plate_chosen
    assert page.selection == ("B2", "B3")
    assert not view.button.disabled
    view.button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not end"

    assert ("answered", "plate-on") in [(e.kind, e.step) for e in events(page)]
    assert view.message.object == ""


def test_a_tap_on_the_large_map_chooses_a_well_and_a_second_tap_clears_it(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
    page.choose_plate("96-well")
    view = shown(page)

    view.on_tap(tap(view, "B2"))
    assert page.selection == ("B2",)
    assert view.wells_line.object == "Wells chosen: B2"
    assert not view.button.disabled

    view.on_tap(tap(view, "B2"))
    assert page.selection == ()
    assert view.wells_line.object == "No well chosen yet."
    assert view.button.disabled


def test_a_tap_or_a_clear_on_a_stale_plate_screen_changes_no_well(
    page: PlatePage,
) -> None:
    # Another tab went on while this one's map was still drawn (FM-169): the state is read
    # again at the press, and the wells the worker reads at each step are not changed.
    connect(page)
    ask(page, "plate-on", "plate-on")
    page.select_text("B2")
    view = shown(page)
    advance(page, "plate-on", "focus-map", "focus-map")

    view.on_tap(tap(view, "B3"))
    view.on_clear()

    assert page.selection == ("B2",)


def test_clear_the_wells_empties_the_selection_on_the_plate_screen(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
    page.select_text("B2,B3")
    view = shown(page)
    assert not view.clear_button.disabled

    view.on_clear()

    assert page.selection == ()
    assert view.wells_line.object == "No well chosen yet."


def test_the_plate_select_chooses_the_plate_and_goes_back_on_a_screen_that_has_none(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
    page.select_text("B2")
    view = shown(page)
    # Nothing named the plate: the list asks for it instead of showing the placeholder.
    assert view.plate_select.value == ""

    view.plate_select.value = "384-well"
    assert page.plate == "384-well"
    assert page.selection == ()
    assert page.plate_chosen
    # The entry that asks for a plate names none: the list goes back to the page's.
    view.plate_select.value = ""
    assert view.plate_select.value == "384-well"
    assert page.plate == "384-well"

    # A recipe past the plate question has registered the plate: a Select moved by hand
    # does not change it, and goes back to the page's.
    advance(page, "plate-on", "focus-map", "focus-map")
    update(view)
    assert view.state is not None
    assert view.state.screen == "focus"
    view.plate_select.value = "96-well"
    assert page.plate == "384-well"
    assert view.plate_select.value == "384-well"


def test_the_focus_screen_asks_the_question_and_offers_the_lock_at_its_first_question_only(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map", "Focus on the cells in B2.")
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-map")
    assert visible_screens(view) == ["focus"]
    assert halves(view)
    assert headline(view) == "Focus on the cells in B2."
    assert view.button.label == LABEL_FOCUSED
    assert view.lock_button.visible
    assert view.live_button.label == "Live"
    assert [button.label for button in view.z_buttons.values()] == [
        "Z +10",
        "Z +1",
        "Z -1",
        "Z -10",
    ]
    assert view.image_view.figure.title.text == NO_FRAME_YET

    # The scan's own question is the 40x's focus in one well: the autofocus is not locked there.
    # (Each well's plane offers it, ``test_the_lock_is_offered_at_the_map_focus_and_at_each_
    # wells_plane_only``; the tool's walk on the demo sees it drawn there, test_tool_demo.py.)
    advance(page, "focus-map", "focus-scan", "focus-scan", "Focus at the 40x.")
    update(view)

    assert view.state.ask == "focus-scan"
    assert headline(view) == "Focus at the 40x."
    assert not view.lock_button.visible


def test_the_lock_is_offered_at_the_map_focus_and_at_each_wells_plane_only() -> None:
    assert shows_the_lock("focus-map")
    assert shows_the_lock("well-plane B3")
    assert shows_the_lock("well-plane H12")
    for other in (
        None,
        "",
        "focus-scan",
        "choice",
        "plate-on",
        "well-plane",
        "well-planes",
    ):
        assert not shows_the_lock(other), other


def test_the_eye_focus_question_shows_the_hint_and_no_lock() -> None:
    # timelapse §4.3 D39 (#1067): the focus by eye of a stand whose autofocus does not hold
    # focus is the operator's, with Live and the Z buttons, and the tool draws no *Lock the
    # autofocus* for it: there is none to lock, and the hint says how to judge the focus.
    assert shows_the_lock("focus-eye") is False
    assert shows_the_hint("focus-eye") is True


def _ask_plane(page: PlatePage, well: str) -> None:
    """The map step's ``well-planes`` ended waiting in ``well`` and asked there (m5 §30.13 D63), with B2 then B3 clicked."""
    page.choose_plate("96-well")
    page.toggle("B2")
    page.toggle("B3")
    reach(page, "map")
    stamp(page, "started", "map")
    (step,) = [s for s in PLATE_TO_NIS.steps if s.key == "map"]
    for action in step.actions:
        name = action_name(action)
        stamp(page, "started", "map", name)
        if name == "well-planes":
            stamp(page, "ended", "map", name, how="failed")
            break
        stamp(page, "ended", "map", name, how="done")
    stamp(page, "asked", "map", f"ask well-plane {well}", text=f"In {well}.")


def _spy_focus_again(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the page's ``focus_first_again`` calls, which start nothing."""
    calls: list[int] = []
    monkeypatch.setattr(page, "focus_first_again", lambda: calls.append(1))
    return calls


def test_focus_again_shows_at_another_wells_plane_only(page: PlatePage) -> None:
    # m5 §30.13.8 D89: the way back to the first well's focus, beside *In focus: go on*.
    assert shows_focus_again("well-plane B3", "B2")
    assert shows_focus_again("well-plane H12", "B2")
    for ask_key, first in (
        ("well-plane B2", "B2"),
        ("well-plane B3", None),
        ("focus-map", "B2"),
        ("focus-scan", "B2"),
        (None, "B2"),
        ("well-planes", "B2"),
    ):
        assert not shows_focus_again(ask_key, first), (ask_key, first)

    connect(page)
    _ask_plane(page, "B3")
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "well-plane B3")
    assert view.focus_again_button.visible
    assert view.focus_again_button.label == FOCUS_AGAIN_LABEL.format(first="B2")
    assert view.focus_again_button.label == "Focus B2 again"
    assert view.focus_again_button.css_classes == [FOCUS_AGAIN_NAME]
    assert not view.focus_again_button.disabled
    assert seen_buttons(view, "Focus B2 again") == 1
    # Beside the one button, in its row.
    assert view.button_row.objects[:2] == [view.button, view.focus_again_button]
    # The third is the ended screen's, of a stand whose XY restarts (timelapse §4.5 D62), and
    # the last is ADR-0016's sentence, hidden while nothing is recorded (m5 §44 D8).
    assert view.button_row.objects[2:] == [
        view.ended_new_plate_button,
        view.journal_told,
    ]
    assert not view.journal_told.visible
    assert not view.ended_new_plate_button.visible
    # Enabled as the lock is: not while another activity goes.
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.tick()
    assert view.focus_again_button.disabled
    assert view.lock_button.disabled


def test_focus_again_is_hidden_at_the_first_wells_question_and_at_focus_map(
    page: PlatePage,
) -> None:
    connect(page)
    _ask_plane(page, "B2")
    view = shown(page)

    assert view.state is not None
    assert view.state.ask == "well-plane B2"
    assert view.lock_button.visible
    assert not view.focus_again_button.visible

    advance(page, "map", "focus-scan", "focus-scan", "Focus at the 40x.")
    update(view)
    assert view.state.ask == "focus-scan"
    assert not view.focus_again_button.visible


def test_a_stale_focus_again_press_warns_and_starts_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    _ask_plane(page, "B3")
    view = shown(page)
    assert view.focus_again_button.visible
    calls = _spy_focus_again(page, monkeypatch)
    # Another tab answered B3: the recipe went on and asks the 40x's focus.
    advance(page, "map", "focus-scan", "focus-scan", "Focus at the 40x.")
    before = events(page)

    view.focus_again_button.clicks += 1

    assert view.message.object == QUESTION_CHANGED
    assert calls == []
    assert events(page) == before
    assert view.state is not None
    assert view.state.ask == "focus-scan"
    assert not view.focus_again_button.visible


def test_a_focus_again_press_on_a_halted_stand_is_refused(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    _ask_plane(page, "B3")
    view = shown(page)
    calls = _spy_focus_again(page, monkeypatch)
    page.stop()
    view.tick()

    view.focus_again_button.clicks += 1

    assert view.message.object == SCAN_HALTED
    assert calls == []


def test_a_focus_again_the_session_refuses_is_said_on_the_warning_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    _ask_plane(page, "B3")
    view = shown(page)
    monkeypatch.setattr(
        page, "focus_first_again", lambda: page.session.say("not now, said the session")
    )

    view.focus_again_button.clicks += 1

    assert view.message.object == "not now, said the session"


def test_focus_again_during_live_ends_live_then_focuses_again(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    _ask_plane(page, "B3")
    view = shown(page)
    page.live(True)
    view.tick()
    assert page.is_live
    assert not view.focus_again_button.disabled
    calls = _spy_focus_again(page, monkeypatch)
    runs = spy_run_recipe(page, monkeypatch)

    view.focus_again_button.clicks += 1

    # Live is told to end and nothing is pressed yet: the focus again follows at the first
    # tick that finds nothing going, never by a wait in the handler (m5 §30 D6). The words
    # are the note's under the button, not the card's (m5 §30.15 D102).
    assert view.note.object == ENDING_LIVE
    assert ENDING_LIVE not in card_lines(view)
    assert calls == []
    settle(page)
    for _ in range(5):
        view.tick()

    assert calls == [1]
    # As a focus again, never as the recipe's *Run*, which would answer B3's question.
    assert runs == []
    assert ENDING_LIVE not in view.note.object
    assert not page.is_live


def test_a_focus_again_that_waited_for_live_is_dropped_when_a_stop_was_pressed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    _ask_plane(page, "B3")
    view = shown(page)
    page.live(True)
    view.tick()
    calls = _spy_focus_again(page, monkeypatch)
    view.focus_again_button.clicks += 1
    assert view.note.object == ENDING_LIVE

    page.stop()
    settle(page)
    for _ in range(5):
        view.tick()

    assert calls == []
    assert ENDING_LIVE not in view.note.object


def test_a_press_at_the_focus_question_with_live_going_ends_live_and_goes_on_at_the_tick_that_finds_nothing(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    lock(view)  # go on needs the operator's lock (m5 §28.13 D86)
    page.live(True)
    view.tick()
    assert page.is_live
    # Live is the operator's activity here: the button is not disabled by it.
    assert view.state is not None
    assert view.state.blocked == ""
    assert not view.button.disabled
    before = events(page)

    view.on_button()

    # The press told Live to end and answered nothing yet: the recipe goes on at the first
    # tick that finds nothing going, never by a wait in the handler (D6).
    assert view.note.object == ENDING_LIVE
    assert [e.kind for e in events(page)] == [e.kind for e in before]
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline and not [
        e for e in events(page) if e.kind == "answered"
    ]:
        view.tick()
        time.sleep(0.05)
    assert page.join(WAIT_S), "the recipe did not end"
    assert ("answered", "focus-map") in [(e.kind, e.step) for e in events(page)]
    assert not page.is_live


def test_a_press_while_another_activity_goes_names_it_and_runs_nothing(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    before = events(page)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.tick()

    assert view.button.disabled
    assert view.button.description == "slow is running"
    view.on_button()

    assert view.message.object == "slow is running"
    assert events(page) == before
    Slow.release.set()
    assert page.join(WAIT_S)


def test_a_closed_stand_in_the_middle_of_the_recipe_is_reconnected_by_the_press_not_answered(
    page: PlatePage,
) -> None:
    # The service restarted at the focus question: the stand is closed and the timeline is
    # at the question. An answer written now would have no operator's focus behind it.
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert view.button.label == LABEL_CONNECT
    before = events(page)

    view.on_button()
    assert page.join(WAIT_S), "the stand did not open"
    view.tick()

    assert page.connected
    assert events(page) == before
    assert view.state is not None
    assert view.state.screen == "focus"
    assert view.button.label == LABEL_FOCUSED
    # A Connect that works says nothing on the warning line.
    assert view.message.object == ""


#: What a stuck MTB's Connect raises: lines that are pasted one by one (#1102).
_STUCK_LINES = "MTB STUCK: paste these lines:\n$a | Stop-Service\n$a | x"
_STUCK_SAID = f"connect: CoreError: {_STUCK_LINES}"


@pytest.fixture
def refusing_page(tmp_path: Path) -> Iterator[PlatePage]:
    """``page`` on a stand whose every Connect raises, as a stuck MTB's or one that NIS-Elements holds does."""

    def refusing() -> Microscope:
        raise CoreError(_STUCK_LINES)

    controller = PlatePage.closed(
        _recipe_profile(), tmp_path / "run.json", opener=refusing
    )
    try:
        yield controller
    finally:
        controller.close()
        controller.release()


def _left_in_the_middle(page: PlatePage, screen: str) -> None:
    """The run document a service that restarted in the middle of the recipe finds, on ``screen``."""
    if screen == "focus":
        ask(page, "focus-map", "focus-map")
    elif screen == "ended":
        reach(page, "map")
        stamp(page, "started", "map")
        stamp(page, "ended", "map", how="failed", text="scan: the stage did not answer")
    else:
        cells = [cell_at(well, 0.0, 0.0) for well in CHOICE_WELLS]
        seed = seed_run(
            page.run_doc.parent,
            cells=cells,
            wells=CHOICE_WELLS,
            write_frames=False,
            classes=("single",),
        )
        _write_route(page, _route_of(seed, CHOICE_STOPS))
        ask(page, "choice", CHOICE_ASK, CHOICE_TEXT)


@pytest.mark.parametrize("screen", ["focus", "ended", "choice"])
def test_a_connect_that_fails_in_the_middle_of_the_recipe_is_said_line_for_line(
    refusing_page: PlatePage, screen: str
) -> None:
    # #1177: the press of a restarted service is `page.connect()`, whose outcome no screen
    # drew: a stuck MTB showed neither its diagnosis nor its commands.
    page = refusing_page
    _left_in_the_middle(page, screen)
    view = shown(page)
    assert view.state is not None
    assert (view.state.screen, view.state.label) == (screen, LABEL_CONNECT)
    before = events(page)
    other = shown(page)

    (view.choice_button if screen == "choice" else view.button).clicks += 1
    assert page.join(WAIT_S), "the connect did not end"
    view.tick()
    other.tick()

    assert view.message.object == _STUCK_SAID, view.message.object
    assert view.message.visible
    assert events(page) == before
    # Only the tab that pressed says it, as it says every other press of its own.
    assert other.message.object == ""
    # The next tick does not take it away, and does not say it again either: a line that
    # something else clears must not come back.
    view.tick()
    assert view.message.object == _STUCK_SAID
    view.message.object = ""
    view.tick()
    assert view.message.object == ""


def test_a_connect_that_fails_inside_the_press_is_said_and_kept(
    refusing_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-329: a worker that is over before the handler's own tick has its line said inside
    # the handler, whose guard takes away the line of a press that wrote none.
    page = refusing_page
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    connect_of_the_page = page.connect

    def connect_and_wait() -> None:
        connect_of_the_page()
        assert page.join(WAIT_S), "the connect did not end"

    monkeypatch.setattr(page, "connect", connect_and_wait)

    press(view)

    assert view.message.object == _STUCK_SAID, view.message.object
    view.tick()
    assert view.message.object == _STUCK_SAID


def test_the_connect_line_waits_for_the_connect_to_end_and_goes_with_one_that_works(
    tmp_path: Path,
) -> None:
    release = threading.Event()
    presses: list[None] = []

    def opener() -> Microscope:
        presses.append(None)
        if len(presses) == 1:
            assert release.wait(WAIT_S)
            raise CoreError(_STUCK_LINES)
        return Microscope.from_core(
            cast("Any", FakeCore.demo_like()), _recipe_profile()
        )

    page = PlatePage.closed(_recipe_profile(), tmp_path / "run.json", opener=opener)
    try:
        ask(page, "focus-map", "focus-map")
        view = shown(page)

        press(view)
        view.tick()
        assert view.message.object == "", "said before the connect ended"
        release.set()
        assert page.join(WAIT_S), "the connect did not end"
        view.tick()
        assert view.message.object == _STUCK_SAID

        press(view)
        assert page.join(WAIT_S), "the second connect did not end"
        view.tick()
        assert page.connected
        assert view.message.object == ""
    finally:
        release.set()
        page.close()
        page.release()


@pytest.fixture
def held_connect(tmp_path: Path) -> Iterator[tuple[PlatePage, threading.Event]]:
    """A page whose Connect waits for the event, as a hung login to the MTB server does (m1 §8 D24)."""
    release = threading.Event()

    def opener() -> Microscope:
        assert release.wait(WAIT_S)
        return Microscope.from_core(
            cast("Any", FakeCore.demo_like()), _recipe_profile()
        )

    page = PlatePage.closed(_recipe_profile(), tmp_path / "run.json", opener=opener)
    try:
        yield page, release
    finally:
        release.set()
        page.close()
        page.release()


def test_connecting_in_the_middle_of_a_recipe_says_so_and_counts_from_the_connect(
    held_connect: tuple[PlatePage, threading.Event],
) -> None:
    # #1204 D5: 60 s of `smc is waiting for you` over a disabled button, while the stand was
    # being opened. The time is the connect's own, not the time since the last stamp, which is
    # a question's here: asked ten minutes ago, it would read 10:00 one second after the press.
    page, release = held_connect
    at = datetime.now(timezone.utc)
    ask(page, "focus-map", "focus-map", utc=at - timedelta(minutes=10))
    view = shown(page)
    view._now = lambda: at

    press(view)
    view.tick()

    assert view.state is not None
    assert view.state.screen == "going"
    assert view.mode_chip.object == MODE_WORDS["working"]
    assert headline(view) == "Connecting to the stand\N{HORIZONTAL ELLIPSIS}"
    assert view.state_panel.words.object == "0:00 so far"
    assert not view.button.visible
    view._now = lambda: at + timedelta(seconds=7)
    view.tick()
    assert view.state_panel.words.object == "0:07 so far"

    release.set()
    assert page.join(WAIT_S), "the connect did not end"
    view.tick()

    assert view.state.screen == "focus"
    assert view.button.label == LABEL_FOCUSED
    # The next connect counts from its own start, not from this one's.
    assert view._connecting_since is None


def test_a_connect_that_ends_is_no_turn(
    held_connect: tuple[PlatePage, threading.Event],
) -> None:
    # m5 §40 D6: the question was already waiting before the press, so the operator is not
    # called back for it when the stand is open.
    page, release = held_connect
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    written = _turns(view)

    press(view)
    view.tick()
    assert view.state is not None
    assert view.state.screen == "going"
    release.set()
    assert page.join(WAIT_S), "the connect did not end"
    view.tick()

    assert view.state.screen == "focus"
    assert written == []


def test_the_recipe_running_is_the_going_screen_with_the_line_and_no_button(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    reach(page, "map")
    stamp(page, "started", "map")
    view = shown(page)
    status = page.status()
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(status, running=RUN_THE_RECIPE)
    )

    view.tick()

    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("going", "map")
    assert visible_screens(view) == []
    assert not view.button.visible
    assert halves(view)
    # The working panel's headline (m5 §30.15 D103); the lead is the ended screen's alone.
    assert headline(view) == "Going on\N{HORIZONTAL ELLIPSIS}"
    assert view.lead.object == ""


def test_a_stop_shows_resume_in_the_tool_and_resume_clears_it(page: PlatePage) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert not view.resume_button.visible

    page.stop()
    view.tick()
    assert view.resume_button.visible
    # *Try again* is refused until the halt is cleared; the tool does not send the expert away.
    view.on_resume()

    assert not view.resume_button.visible
    assert not page.status().halted


def test_a_finished_recipe_is_the_done_screen_with_no_button(page: PlatePage) -> None:
    connect(page)
    for key in KEYS:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    assert visible_screens(view) == ["done"]
    assert not view.button.visible
    # The minutes and the operator's actions are the stamps' (no answer was written here),
    # and no list for NIS was exported into this document: no link.
    assert view.done_line.object.startswith("Done in ")
    assert view.done_line.object.endswith(" min, 0 operator actions.")
    assert view.done_link.object == ""
    # No list was exported: nothing to say of it, and the line takes no height.
    assert view.done_notes.object == ""
    assert not view.done_notes.visible


def _done_with_an_export(page: PlatePage) -> None:
    """Every step ended done, and an export with no shift and no Z: two notes to say."""
    connect(page)
    for key in KEYS:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    then = datetime.now(timezone.utc)
    exported = NisExportResult(
        assumed=(), file="nis-export/0123456789ab.xml", positions=3, z_mode="none"
    )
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
            dry_run=False,
            smc_version="0",
            params={},
            result=exported.model_dump(mode="json"),
        ),
    )


def test_the_done_screen_draws_the_notes_under_the_done_line(page: PlatePage) -> None:
    # m5 §30.12 D57: what the list does not carry, one line each, under the time and above
    # the link, read from the run document's records (here an export with no shift and no Z).
    _done_with_an_export(page)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    # The notes name the profile's [recipe] objectives.
    names = {"map": TEN, "scan": FORTY}
    assert view.done_notes.object.split("\n") == [
        OFFSET_NOT_MEASURED.format(**names),
        NO_Z.format(**names),
    ]
    assert view.done_notes.visible
    order = list(view.done_screen.objects)
    assert (
        order.index(view.done_line)
        < order.index(view.done_notes)
        < order.index(view.done_link)
    )


def test_a_dry_runs_done_screen_draws_no_notes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A dry run makes no list: an export record left in its document by the bench is not one
    # the operator loads, and its notes would speak of a list the dry run did not write.
    _done_with_an_export(page)
    status = page.status()
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(status, dry_run=True)
    )
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    assert view.done_notes.object == ""
    assert not view.done_notes.visible


def test_a_dry_run_that_ended_after_the_map_says_what_the_recipe_says_and_offers_no_link(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    for key in KEYS[: KEYS.index("map") + 1]:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    status = page.status()
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(status, dry_run=True)
    )
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    # This process ran no recipe: nothing says why the run ended there but the tool's own
    # line, and the minutes of a run that stopped at the map are not the recipe's.
    assert view.done_line.object == DONE_DRY_RUN
    assert view.done_link.object == ""
    # A finished screen: the real done screen's own button, which starts the next plate (#911).
    assert view.done_screen.visible
    assert view.new_plate_button.visible
    assert view.new_plate_button.label == LABEL_NEW_PLATE
    assert not view.button.visible


def test_the_done_line_of_a_dry_run_is_the_recipes_sentence_without_its_step_prefix(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    for key in KEYS[: KEYS.index("map") + 1]:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    line = RecipeLine(
        recipe="Plate to NIS",
        step=7,
        steps=14,
        title="The focus map at Nikon 10X S Fluor",
        text="Step 7 of 14, The focus map at Nikon 10X S Fluor: a dry run ends after it",
        asking=False,
    )
    status = page.status()
    monkeypatch.setattr(
        page,
        "status",
        lambda: dataclasses.replace(status, dry_run=True, recipe=line),
    )
    view = shown(page)

    assert view.done_line.object == "A dry run ends after it."


@pytest.mark.parametrize(
    ("said", "shown_as"),
    [
        ("a dry run ends after it", "A dry run ends after it."),
        ("a dry run ends after it.", "A dry run ends after it."),
        ("it stopped!", "It stopped!"),
        ("did it stop?", "Did it stop?"),
    ],
)
def test_the_done_line_of_a_dry_run_ends_with_one_full_stop_and_never_two(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, said: str, shown_as: str
) -> None:
    # The recipe's lines have no final stop; a finished screen's sentence has one (#911).
    connect(page)
    for key in KEYS[: KEYS.index("map") + 1]:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    line = RecipeLine(
        recipe="Plate to NIS",
        step=7,
        steps=14,
        title="The focus map",
        text=f"Step 7 of 14, The focus map: {said}",
        asking=False,
    )
    status = page.status()
    monkeypatch.setattr(
        page,
        "status",
        lambda: dataclasses.replace(status, dry_run=True, recipe=line),
    )
    view = shown(page)

    assert view.done_line.object == shown_as


def test_the_done_line_falls_back_when_no_timeline_adds_up(page: PlatePage) -> None:
    connect(page)
    view = shown(page)

    view._timeline = None
    view._draw_done(page.status())

    assert view.done_line.object == DONE_FALLBACK


def test_the_line_above_the_button_is_words_whatever_the_stand_or_a_tool_wrote(
    page: PlatePage, browser_text: Callable[[Any], str]
) -> None:
    hostile = "<img src=x onerror=alert(1)> & $$x$$ \\(y\\) **not bold** 1. not a list"
    connect(page)
    ask(page, "focus-map", "focus-map", hostile)
    view = shown(page)

    assert browser_text(view.state_panel.headline) == hostile
    # Every other line the tool draws is the same kind of pane: the card's own lines (a step
    # and a why are a recipe's words, a third party's too), the working panel's, the chip, the
    # lead of the ended screen, the failure's words, the note, the ended step's title and
    # outcome (which carry the stand's and a tool's words, and a path), the done line and the
    # wells.
    for pane in (
        view.state_panel.steps,
        view.state_panel.press,
        view.state_panel.why,
        view.state_panel.still,
        view.state_panel.words,
        view.choice_panel.headline,
        view.mode_chip,
        view.lead,
        view.message,
        view.note,
        view.ended_title,
        view.ended_outcome,
        view.done_line,
        view.done_notes,
        view.wells_line,
    ):
        pane.object = hostile
        assert browser_text(pane) == hostile
    assert browser_text(view.strip) == view.strip.object


def test_the_link_to_the_nis_list_is_offered_for_a_file_of_the_run_folder_only(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ``files_html`` prints a file outside the folder as text, and a card with no file as a
    # sentence: neither is a link to offer, and the tool echoes no path (FM-139).
    connect(page)
    view = shown(page)
    view._view = cast("Any", SimpleNamespace(cards={"nis-export": object()}))

    monkeypatch.setattr(
        tool_page, "files_html", lambda cards, base: "<div>NIS list: /elsewhere/x</div>"
    )
    assert view._nis_link() == ""
    monkeypatch.setattr(
        tool_page, "files_html", lambda cards, base: "<div>No file yet</div>"
    )
    assert view._nis_link() == ""
    monkeypatch.setattr(
        tool_page,
        "files_html",
        lambda cards, base: '<a href="/run-files/list.txt">list.txt</a>',
    )
    assert view._nis_link() == '<a href="/run-files/list.txt">list.txt</a>'
    view._view = cast("Any", SimpleNamespace(cards={}))
    assert view._nis_link() == ""


def test_the_maps_of_the_tool_hide_their_tools_and_axes_and_draw_the_stage_on_the_ones_shown(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
    view = shown(page)
    crosses: list[Any] = []
    monkeypatch.setattr(
        view.big_map, "draw_cross", lambda xy, label: crosses.append((xy, label))
    )
    for hidden in (view.plate_map, view.well_map):
        monkeypatch.setattr(
            hidden,
            "draw_cross",
            lambda xy, label: pytest.fail("no small map is shown on the plate screen"),
        )

    view.tick()

    # No toolbar and no colour bar: the operator taps wells, and zooms with nothing else.
    for plate_map in (view.big_map, view.plate_map, view.well_map):
        assert plate_map.figure.toolbar_location is None
    # The two maps of the left half share it with the words: the titles are the large map's.
    assert view.big_map.figure.title.visible
    assert not view.plate_map.figure.title.visible
    assert not view.well_map.figure.title.visible
    # No axis, tick, axis label or grid on any of the three (D19); each its own name.
    for plate_map in (view.big_map, view.plate_map, view.well_map):
        figure = plate_map.figure
        assert [a.visible for a in (*figure.xaxis, *figure.yaxis)] == [False, False]
        assert [g.visible for g in (*figure.xgrid, *figure.ygrid)] == [False, False]
    assert [m.figure.name for m in (view.big_map, view.plate_map, view.well_map)] == [
        "smc-tool-big-map",
        "smc-tool-plate",
        "smc-tool-well",
    ]
    assert len(crosses) == 1

    # On the focus screen the cross is on the whole plate and the zoom, not the large map.
    advance(page, "plate-on", "focus-map", "focus-map")
    monkeypatch.setattr(
        view.big_map,
        "draw_cross",
        lambda xy, label: pytest.fail("the large map is not shown on the focus screen"),
    )
    shown_crosses: list[str] = []
    for name, plate_map in (("plate", view.plate_map), ("well", view.well_map)):
        monkeypatch.setattr(
            plate_map,
            "draw_cross",
            lambda xy, label, name=name: shown_crosses.append(name),
        )
    update(view)
    assert view.state is not None
    assert view.state.screen == "focus"
    assert shown_crosses == ["plate", "well"]


def test_a_refusal_of_the_page_is_the_line_and_a_defect_is_a_line_and_a_log(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    handler_failures: list[logging.LogRecord],
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)

    def refused(dz_um: float) -> None:
        raise RuntimeError("another activity is running")

    monkeypatch.setattr(page, "jog_z", refused)
    view.z_buttons[10].clicks += 1
    assert view.message.object == "another activity is running"
    assert view.message.visible
    assert not handler_failures

    def broken(dz_um: float) -> None:
        raise ZeroDivisionError("<b>" + "x" * 400)

    monkeypatch.setattr(page, "jog_z", broken)
    view.z_buttons[10].clicks += 1
    # The type and a cut of the words, as a line and as no exception (FM-98); the traceback
    # is in the server's log.
    assert view.message.object.startswith(
        "that action failed on the page: ZeroDivisionError: <b>xxx"
    )
    assert view.message.object.endswith(
        "\N{HORIZONTAL ELLIPSIS} (see the server's log)"
    )
    assert len(handler_failures) == 1
    handler_failures.clear()

    # The next press that works takes the line away.
    monkeypatch.setattr(page, "jog_z", lambda dz_um: None)
    view.z_buttons[10].clicks += 1
    assert view.message.object == ""
    assert not view.message.visible


def test_the_tick_reads_the_view_again_only_when_a_shared_state_changed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-145: building the plate's view is the costly read, and not for every tick.
    connect(page)
    ask(page, "plate-on", "plate-on")
    view = ToolView(page)
    reads: list[int] = []
    real_view = page.view

    def counted() -> Any:
        reads.append(1)
        return real_view()

    monkeypatch.setattr(page, "view", counted)

    view.tick()
    first = len(reads)
    for _ in range(5):
        view.tick()
    assert len(reads) == first
    page.select_text("B2")  # another tab's click: a shared state
    view.tick()
    assert len(reads) == first + 1
    assert view.wells_line.object == "Wells chosen: B2"


def test_two_views_of_the_server_and_the_bench_draw_the_one_page(
    page: PlatePage,
) -> None:
    # FM-151, m5 §30 D2: a well clicked on one tab is chosen on every other.
    connect(page)
    ask(page, "plate-on", "plate-on")
    page.choose_plate("96-well")
    one, other, bench = shown(page), shown(page), PlatePageView(page)
    bench.tick()

    one.on_tap(tap(one, "C4"))
    other.tick()
    bench.tick()

    assert page.selection == ("C4",)
    assert other.wells_line.object == "Wells chosen: C4"
    assert not other.button.disabled
    assert bench.select_input.value == "C4"


def hold_frames(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The page's latest frame is the one numbered ``number[0]``; change it to take a new one."""
    number = [7]
    image = np.full((8, 8), 100, dtype=np.uint8)

    def frame() -> Frame:
        return Frame(
            number=number[0],
            image=image,
            bit_depth=8,
            exposure_ms=None,
            pixel_size_um=0.5,
            xy_um=None,
            taken_utc=datetime.now(timezone.utc),
            summary=f"frame {number[0]}",
        )

    monkeypatch.setattr(page, "frame", frame)
    return number


def test_a_frame_taken_before_the_focus_screen_appeared_is_not_drawn(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The frame the page holds when the screen appears is the last field's, not the cells.
    connect(page)
    number = hold_frames(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    view = shown(page)

    view.frame_tick()
    assert view.image_view.figure.title.text == NO_FRAME_YET

    number[0] = 8
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 8")
    drawn = view.image_view.source.data["image"][0]
    assert drawn.shape == (8, 8)
    # The question is the same at the next ticks: the picture stays, it is not cleared at each.
    view.tick()
    view.tick()
    assert view.image_view.figure.title.text.startswith("frame 8")
    # The same frame is not drawn again.
    view.image_view.clear("cleared")
    view.frame_tick()
    assert view.image_view.figure.title.text == "cleared"


def test_a_second_focus_question_does_not_show_the_first_ones_picture(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The 40x question comes after the map, with the 10x Live frame still the page's latest:
    # the operator would be asked to focus up in front of a sharp picture of another objective.
    connect(page)
    number = hold_frames(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    number[0] = 8
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 8")

    # The recipe goes through the steps between (the screen of the tool is "going"), then asks
    # again: the page still holds frame 8.
    real_status = page.status
    running: list[str | None] = [RUN_THE_RECIPE]
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real_status(), running=running[0])
    )
    view.tick()
    assert view.state is not None
    assert view.state.screen == "going"
    advance(page, "focus-map", "focus-scan", "focus-scan")
    running[0] = None
    update(view)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-scan")
    assert view.image_view.figure.title.text == NO_FRAME_YET
    view.frame_tick()
    assert view.image_view.figure.title.text == NO_FRAME_YET

    # A frame taken after the question is drawn.
    number[0] = 9
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 9")


def test_a_question_that_follows_the_last_one_between_two_ticks_clears_the_picture_too(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A view that never drew the screen between the two questions (a slow tick, a tab that
    # waited) sees the focus screen with another ask: that is a new question as well.
    connect(page)
    number = hold_frames(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    number[0] = 8
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 8")

    advance(page, "focus-map", "focus-scan", "focus-scan")
    update(view)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-scan")
    assert view.image_view.figure.title.text == NO_FRAME_YET
    view.frame_tick()
    assert view.image_view.figure.title.text == NO_FRAME_YET
    number[0] = 9
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 9")


def test_the_same_question_coming_back_after_a_refused_press_keeps_its_picture(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The press ended Live and the recipe went (the "going" screen for a tick), then the worker
    # refused it with no stamp: the focus screen is back with the same question, and the picture
    # the operator focused on is still the question's, under the refusal's line.
    connect(page)
    number = hold_frames(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    number[0] = 8
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 8")

    real_status = page.status
    running: list[str | None] = [RUN_THE_RECIPE]
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real_status(), running=running[0])
    )
    view.tick()
    assert view.state is not None
    assert view.state.screen == "going"
    running[0] = None
    view.tick()

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-map")
    assert view.image_view.figure.title.text.startswith("frame 8")


def test_the_same_question_back_with_no_picture_says_the_questions_words_not_the_going_ones(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The same refused press, at a question where no frame was drawn yet: the going screen's
    # "The frames appear here ..." would be wrong under a question that waits for Live.
    connect(page)
    hold_frames(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert view.image_view.figure.title.text == NO_FRAME_YET

    real_status = page.status
    running: list[str | None] = [RUN_THE_RECIPE]
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real_status(), running=running[0])
    )
    view.tick()
    assert view.state is not None
    assert view.state.screen == "going"
    assert view.image_view.figure.title.text == GOING_NO_FRAME
    running[0] = None
    view.tick()

    assert (view.state.screen, view.state.ask) == ("focus", "focus-map")
    assert view.image_view.figure.title.text == NO_FRAME_YET


def test_no_frame_is_read_on_the_plate_ended_and_done_screens(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What the rule still prevents (D15): a frame read and sent, ten times a second, to an
    # image that is hidden. The focus and going screens show it; the three others do not.
    connect(page)
    ask(page, "plate-on", "plate-on")
    view = shown(page)
    real_frame = page.frame
    monkeypatch.setattr(
        page,
        "frame",
        lambda: pytest.fail("a screen with no image reads no frame"),  # type: ignore[arg-type,return-value]
    )
    view.frame_tick()

    stamp(page, "ended", "plate-on", how="stopped")
    update(view)
    assert view.state is not None
    assert view.state.screen == "ended"
    view.frame_tick()

    # Try again, and every step to the end done.
    for key in KEYS[KEYS.index("plate-on") :]:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    monkeypatch.setattr(page, "frame", real_frame)
    update(view)
    assert view.state.screen == "done"
    monkeypatch.setattr(
        page,
        "frame",
        lambda: pytest.fail("a screen with no image reads no frame"),  # type: ignore[arg-type,return-value]
    )
    view.frame_tick()


def going(page: PlatePage, monkeypatch: pytest.MonkeyPatch, **fields: Any) -> None:
    """The recipe's map step running: ``status()`` says ``fields`` over the page's own."""
    reach(page, "map")
    stamp(page, "started", "map")
    real_status = page.status
    monkeypatch.setattr(
        page,
        "status",
        lambda: dataclasses.replace(
            real_status(), **{"running": RUN_THE_RECIPE, **fields}
        ),
    )


def test_a_frame_is_drawn_on_the_going_screen_but_not_the_one_from_before_it(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    number = hold_frames(page, monkeypatch)
    going(page, monkeypatch)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "going"
    assert halves(view)
    # No Z row and no button: STOP is the header's (D4).
    assert not view.controls.visible
    assert view.image_view.figure.title.text == GOING_NO_FRAME

    # Frame 7 was the latest when the screen appeared: the operator's last Live frame.
    view.frame_tick()
    assert view.image_view.figure.title.text == GOING_NO_FRAME
    number[0] = 8
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 8")
    number[0] = 9
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 9")
    # The going screen's ticks keep the frame: it is not cleared at each.
    view.tick()
    assert view.image_view.figure.title.text.startswith("frame 9")


def _scan_status(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., None]:
    """The recipe in its map step, its scan running: ``set(done=..., xy_um=..., dry_run=...)`` changes what ``status()`` says."""
    reach(page, "map")
    stamp(page, "started", "map")
    real_status = page.status
    # The worker is the recipe's: this process ran it, so its line is published (a process
    # that never ran the recipe has no worker, and the scan would be the operator's, D30).
    line = RecipeLine(
        recipe=PLATE_TO_NIS.title,
        step=KEYS.index("map") + 1,
        steps=len(KEYS),
        title="The map",
        text="scan\N{HORIZONTAL ELLIPSIS}",
        asking=False,
    )
    said: dict[str, Any] = {"running": "scan", "progress": None, "recipe": line}

    def status() -> Any:
        return dataclasses.replace(real_status(), **said)

    monkeypatch.setattr(page, "status", status)

    def set_(*, done: int | None = None, **fields: Any) -> None:
        if done is not None:
            said["progress"] = Progress("scan", done, 12, f"B2_{done:04d}")
        said.update(fields)

    return set_


def _placed(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> None:
    """The page's view says its plate is registered: the cross names wells (the demo's is unplaced)."""
    real_view = page.view
    monkeypatch.setattr(
        page,
        "view",
        lambda: dataclasses.replace(real_view(), pose=MapPose("registered")),
    )


def _with_plan(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> PlanLayer:
    """The page's view holds a plan of twelve fields in B2 and C2 (the scan's numbering)."""
    real_view = page.view
    wells = {w.well: w.center_um for w in real_view().wells}
    fields = tuple(
        (wells[well][0] + 300.0 * i, wells[well][1])
        for well in ("B2", "C2")
        for i in range(-3, 3)
    )
    plan = PlanLayer(
        count=len(fields),
        wells=2,
        fov_um=(200.0, 200.0),
        fields=fields,
        well_names=("B2", "C2"),
    )
    monkeypatch.setattr(
        page, "view", lambda: dataclasses.replace(real_view(), plan=plan)
    )
    return plan


def _marks(plate_map: Any) -> int:
    return len(plate_map.imaged_source.data["x"])


def test_the_imaged_fields_follow_the_progress_on_the_whole_plate_and_the_zoom(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    plan = _with_plan(page, monkeypatch)
    say = _scan_status(page, monkeypatch)
    say(done=3)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "going"

    assert (_marks(view.plate_map), _marks(view.well_map)) == (3, 3)
    assert view.well_map.imaged_source.data["x"] == [x for x, _ in plan.fields[:3]]
    say(done=5)
    view.tick()
    assert (_marks(view.plate_map), _marks(view.well_map)) == (5, 5)


def test_a_dry_run_scan_marks_no_field_and_a_lower_done_redraws_from_the_start(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    _with_plan(page, monkeypatch)
    say = _scan_status(page, monkeypatch)
    say(done=5, dry_run=True)
    view = shown(page)
    assert (_marks(view.plate_map), _marks(view.well_map)) == (0, 0)

    say(done=5, dry_run=False)
    view.tick()
    assert _marks(view.well_map) == 5
    # A done below what was drawn is a new run: drawn from its start, not kept at 5.
    say(done=2)
    view.tick()
    assert (_marks(view.plate_map), _marks(view.well_map)) == (2, 2)


def test_a_redraw_during_a_scan_keeps_the_marks_of_the_progress(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another tab's click, a new stamp: the maps are drawn again from the view, whose own
    # layer is the record's (an older scan's: three frames here), and the marks of the scan
    # that runs stay.
    connect(page)
    page.choose_plate("96-well")
    plan = _with_plan(page, monkeypatch)
    recorded = dataclasses.replace(
        plan,
        frames=tuple(
            ImagedFrame(i, "B2", f"B2_{i:04d}", x_um, y_um)
            for i, (x_um, y_um) in enumerate(plan.fields[:3])
        ),
    )
    planned_view = page.view
    monkeypatch.setattr(
        page, "view", lambda: dataclasses.replace(planned_view(), plan=recorded)
    )
    say = _scan_status(page, monkeypatch)
    say(done=4)
    view = shown(page)
    assert _marks(view.well_map) == 4

    view.refresh()
    assert (_marks(view.plate_map), _marks(view.well_map)) == (4, 4)

    # The same count is not sent again at the ticks (FM-145).
    drawn: list[int] = []
    setattr(view.well_map, "draw_imaged", lambda fields: drawn.append(len(fields)))  # noqa: B010
    view.tick()
    view.tick()
    assert drawn == []
    delattr(view.well_map, "draw_imaged")

    # The scan ends: the count is forgotten, and the next refresh draws the record.
    say(running=RUN_THE_RECIPE)
    view.tick()
    view.refresh()
    assert (_marks(view.plate_map), _marks(view.well_map)) == (3, 3)

    # The next scan (the 40x one, or a resume) reports the same count first: it is drawn.
    say(running="scan", done=4)
    view.tick()
    assert (_marks(view.plate_map), _marks(view.well_map)) == (4, 4)


def _centre(page: PlatePage, well: str) -> tuple[float, float]:
    return next(w.center_um for w in page.view().wells if w.well == well)


def test_the_zoom_frames_the_well_under_the_stage_and_keeps_it_between_wells(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    page.select_text("C4, B3")
    _placed(page, monkeypatch)
    say = _scan_status(page, monkeypatch)
    say(xy_um=None)
    view = shown(page)
    # Before the stage was over any well, the page's first chosen well.
    assert page.selection[0] == "C4"
    assert view.well_map.framed_well == "C4"
    # The whole plate is the whole plate.
    assert view.plate_map.framed_well is None

    b3 = _centre(page, "B3")
    say(xy_um=b3)
    view.tick()
    assert view.well_map.framed_well == "B3"
    assert view.plate_map.framed_well is None
    # The whole plate's cross names the well: which well the zoom is on.
    assert view.plate_map.stage_source.data["text"] == ["over B3"]

    # Between two wells (a wall, the move): the zoom stays on the last.
    b4 = _centre(page, "B4")
    say(xy_um=((b3[0] + b4[0]) / 2.0, b3[1]))
    view.tick()
    assert view.plate_map.stage_source.data["text"] == [""]
    assert view.well_map.framed_well == "B3"
    say(xy_um=None)
    view.tick()
    assert view.well_map.framed_well == "B3"

    say(xy_um=_centre(page, "C4"))
    view.tick()
    assert view.well_map.framed_well == "C4"


def test_the_zoom_is_framed_again_only_when_the_well_changes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A frame is a reset of the ranges: at each tick it would undo the operator's wheel zoom,
    # and send the frame ten times a minute for nothing.
    connect(page)
    page.choose_plate("96-well")
    _placed(page, monkeypatch)
    say = _scan_status(page, monkeypatch)
    b3 = _centre(page, "B3")
    say(xy_um=b3)
    view = shown(page)
    assert view.well_map.framed_well == "B3"
    framed: list[str | None] = []
    real = view.well_map.frame_well

    def counted(well: str | None) -> None:
        framed.append(well)
        real(well)

    monkeypatch.setattr(view.well_map, "frame_well", counted)

    for dx in (0.0, 100.0, -100.0, 0.0):
        say(xy_um=(b3[0] + dx, b3[1]))
        view.tick()
    assert framed == []

    say(xy_um=_centre(page, "B4"))
    view.tick()
    view.tick()
    assert framed == ["B4"]


def test_the_zoom_frames_the_well_of_the_last_field_the_scan_reported_whatever_the_stage_read_says(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #911: the stand's position is served from the last stored read during a scan, so it is one
    # or two ticks old; at the first fields the zoom was still on a well the stage crossed.
    connect(page)
    page.choose_plate("96-well")
    _placed(page, monkeypatch)
    _with_plan(page, monkeypatch)
    say = _scan_status(page, monkeypatch)
    e7 = _centre(page, "E7")
    # In transit, before the first field: the stage's well.
    say(done=0, xy_um=e7)
    view = shown(page)
    assert view.well_map.framed_well == "E7"

    # The first field reported (B2's), the read still on the well the stage crossed: the zoom
    # is on the scan's well from the first field; the cross and its label are the stage's own.
    say(done=1, xy_um=e7)
    view.tick()
    assert view.well_map.framed_well == "B2"
    assert view.plate_map.framed_well is None
    assert view.plate_map.stage_source.data["text"] == ["over E7"]

    # The scan goes on to C2 (its first field is the seventh), the read late, in B2.
    say(done=7, xy_um=_centre(page, "B2"))
    view.tick()
    assert view.well_map.framed_well == "C2"
    assert view.plate_map.stage_source.data["text"] == ["over B2"]


def test_the_zoom_follows_the_stage_in_a_dry_run_and_with_no_plan_drawn(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    _placed(page, monkeypatch)
    plan = _with_plan(page, monkeypatch)
    say = _scan_status(page, monkeypatch)
    b2, c2 = _centre(page, "B2"), _centre(page, "C2")
    # A dry run takes no frame: its progress is not the field of a frame.
    say(done=7, dry_run=True, xy_um=b2)
    view = shown(page)
    assert view.well_map.framed_well == "B2"

    # The scan's fields are not drawn (past MAP_FIELDS_UP_TO, FM-140): the stage's well.
    undrawn = dataclasses.replace(plan, fields=())
    real_view = page.view
    monkeypatch.setattr(
        page, "view", lambda: dataclasses.replace(real_view(), plan=undrawn)
    )
    say(dry_run=False, done=7, xy_um=c2)
    view.refresh()
    view.tick()
    assert view.well_map.framed_well == "C2"


def test_the_zoom_is_framed_again_only_when_the_scans_well_changes_not_at_each_field(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    _placed(page, monkeypatch)
    _with_plan(page, monkeypatch)
    say = _scan_status(page, monkeypatch)
    say(done=1, xy_um=_centre(page, "B2"))
    view = shown(page)
    assert view.well_map.framed_well == "B2"
    framed: list[str | None] = []
    real = view.well_map.frame_well

    def counted(well: str | None) -> None:
        framed.append(well)
        real(well)

    monkeypatch.setattr(view.well_map, "frame_well", counted)

    # Six fields in B2 with a stage read that wanders (a move between two fields): no frame.
    for done, dx in zip(range(2, 7), (500.0, 0.0, -800.0, 300.0, 0.0), strict=True):
        b2 = _centre(page, "B2")
        say(done=done, xy_um=(b2[0] + dx, b2[1]))
        view.tick()
    assert framed == []

    say(done=7, xy_um=_centre(page, "B2"))
    view.tick()
    view.tick()
    assert framed == ["C2"]


def test_the_focus_and_going_screens_are_two_halves_and_the_others_one_column(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D13: the image on the right on the focus and going screens only; on the others the
    # right half is hidden and the left takes the page's width.
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "plate"
    assert not halves(view)
    row = view.layout.objects[-1]
    assert isinstance(row, pn.Row)
    # The choice screen's column is the screens' sibling, shown in place of theirs (m5 §34 D9).
    # The field editor's column likewise, in the choice's place (m5 §36.2 D1).
    assert row.objects == [
        view.left,
        view.choice_column,
        view.edit_column,
        view.right,
    ]
    assert not view.edit_column.visible
    assert not view.choice_column.visible
    assert view.left.visible
    assert view.left.sizing_mode == view.right.sizing_mode == "stretch_width"
    # The state's panel (the request card or the working panel, m5 §30.15 D99, D103), the
    # ended screen's lead, the button and the note are the left column's first rows on every
    # screen, the condenser's row and its line between the focus line and the note (m5 §31
    # D6), and the plate's folder line right under the button (m5 §33 D3).
    assert view.left.objects[:8] == [
        view.state_panel.panel,
        view.lead,
        view.button_row,
        view.files_line,
        view.focus_line,
        view.condenser_row,
        view.condenser_line,
        view.note,
    ]

    connect(page)
    ask(page, "focus-map", "focus-map")
    update(view)
    assert view.state.screen == "focus"
    assert halves(view)
    assert view.controls.visible

    stamp(page, "ended", "focus-map", how="stopped")
    update(view)
    assert view.state.screen == "ended"
    assert not halves(view)
    assert not view.controls.visible


def test_whole_plate_is_drawn_once_on_the_focus_screen_and_on_no_screen_that_has_no_maps(
    page: PlatePage,
) -> None:
    # #911: two maps side by side would draw the button twice. The count is of what a browser
    # draws: a button under a hidden ancestor is not seen. The plate screen has the large map's
    # own; the focus and going screens the tool's one, shared by their two maps; the ended and
    # done screens none.
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "plate"
    assert seen_buttons(view, WHOLE_PLATE_LABEL) == 1
    assert view.big_map.whole_plate_button in view.layout.select(pn.widgets.Button)
    # Two in the layout, each in one place only (FM-174): the large map's and the tool's.
    buttons = view.layout.select(pn.widgets.Button)
    assert [b.label for b in buttons].count(WHOLE_PLATE_LABEL) == 2
    assert view.whole_plate_button in buttons
    assert view.plate_map.whole_plate_button not in buttons
    assert view.well_map.whole_plate_button not in buttons

    connect(page)
    ask(page, "focus-map", "focus-map")
    update(view)
    assert view.state.screen == "focus"
    assert seen_buttons(view, WHOLE_PLATE_LABEL) == 1

    stamp(page, "ended", "focus-map", how="stopped")
    update(view)
    assert view.state.screen == "ended"
    assert seen_buttons(view, WHOLE_PLATE_LABEL) == 0

    finish(page)
    update(view)
    assert view.state.screen == "done"
    assert seen_buttons(view, WHOLE_PLATE_LABEL) == 0


def test_whole_plate_is_drawn_once_on_the_going_screen(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    say = _scan_status(page, monkeypatch)
    say(done=2)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "going"
    assert halves(view)
    assert seen_buttons(view, WHOLE_PLATE_LABEL) == 1


def test_the_two_maps_are_side_by_side_under_the_one_whole_plate_button_below_the_words(
    page: PlatePage,
) -> None:
    view = shown(page)
    # Last in the left column, below the words and the screen's own rows (D24).
    assert view.left.objects[-1] is view.maps
    button, row = view.maps.objects
    assert button is view.whole_plate_button
    assert isinstance(row, pn.Row)
    assert row.objects == [view.plate_map.panel(), view.well_map.panel()]
    # Side by side, each half the left half's width: the sizing modes that make it so.
    assert row.sizing_mode == view.maps.sizing_mode == "stretch_width"
    # Neither map draws a button of its own.
    assert view.plate_map.whole_plate_button not in row.select(pn.widgets.Button)
    assert view.well_map.whole_plate_button not in row.select(pn.widgets.Button)
    # Hidden with the right half, which is what the screens without maps do.
    assert not view.maps.visible
    connect(page)
    ask(page, "focus-map", "focus-map")
    update(view)
    assert view.maps.visible
    assert view.maps.visible == view.right.visible


def test_the_sizes_of_the_focus_and_going_screens_fit_the_stands_620_px_window() -> (
    None
):
    # #911: the two maps and every button were 15 px under an 800 px window and 195 px under the
    # stand's 620 px one. The sum of the left column's heights, and the image's box, against the
    # window's: a size that grows past it fails here, before a photograph says it.
    # `LEFT_ABOVE_MAPS_PX` is a measured number, not one derived from the layout: this keeps
    # the constants honest with one another, and `/ui-check`'s `on screen:` lines keep them
    # honest with the page.
    assert LEFT_ABOVE_MAPS_PX + max(PLATE_MAP_PX, WELL_MAP_PX) <= SHORT_WINDOW_PX
    # The request card takes 118 px where the one-line question took 49 (§30.15 D107): the maps
    # fell from 270 to the largest size that fits, never below 200, the plate screen's map to
    # one never below 330. A card that needs less than these is a plan deviation, not a smaller
    # font.
    assert min(PLATE_MAP_PX, WELL_MAP_PX) >= 200
    assert BIG_MAP_PX >= 330
    assert (PLATE_MAP_PX, WELL_MAP_PX, BIG_MAP_PX) == (205, 205, 330)
    assert FRAME_BELOW_PX + FRAME_MIN_PX <= SHORT_WINDOW_PX
    # The shift view's box is shorter by the room its three lines need (§37 D9), and the least
    # box still fits the window.
    assert SHIFT_ROOM_BELOW_PX > 0
    assert FRAME_BELOW_PX + SHIFT_ROOM_BELOW_PX + FRAME_MIN_PX <= SHORT_WINDOW_PX
    # What the header row, the image's bar and the Z row take, measured on the page (§30.9
    # D28): the box may not be given more of the window than there is.
    assert FRAME_BELOW_PX >= 128


def test_the_maps_and_the_images_box_are_sized_by_the_constants_the_test_above_pins(
    page: PlatePage,
) -> None:
    view = shown(page)
    assert view.plate_map.figure.height == PLATE_MAP_PX
    assert view.well_map.figure.height == WELL_MAP_PX
    assert view.big_map.figure.height == BIG_MAP_PX
    stylesheet = "".join(str(s) for s in view.image_view.panel().stylesheets)
    assert f"height: calc(100vh - {FRAME_BELOW_PX}px - var(" in stylesheet
    assert f"min-height: {FRAME_MIN_PX}px" in stylesheet


def test_the_lines_of_the_card_and_of_the_working_panel_take_the_card_margin_not_panels_default(
    page: PlatePage,
) -> None:
    # §30.15 D107: with Panel's 5 px above and below a pane the four lines of a card took 24 px
    # the stand's window cannot spare; the margin is the constant the budget was measured with.
    assert CARD_LINE_MARGIN == (2, 10)
    view = shown(page)
    for panel in (view.state_panel, view.choice_panel):
        for line in (
            panel.headline,
            panel.steps,
            panel.press,
            panel.why,
            panel.still,
            panel.words,
        ):
            assert tuple(line.margin) == CARD_LINE_MARGIN


def test_whole_plate_frames_the_zoom_and_the_whole_plate_on_the_whole_plate_and_the_zoom_stays_there(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    _placed(page, monkeypatch)
    say = _scan_status(page, monkeypatch)
    b3 = _centre(page, "B3")
    say(xy_um=b3)
    view = shown(page)
    assert view.well_map.framed_well == "B3"
    # The operator zoomed the whole plate's map by hand: the button undoes it too.
    view.plate_map.frame_well("B3")
    assert view.plate_map.framed_well == "B3"

    view.whole_plate_button.clicks += 1

    assert view.well_map.framed_well is None
    assert view.plate_map.framed_well is None
    # The stage stays over the well: nothing frames the zoom again at the ticks, so the
    # whole plate stays until the stage changes wells.
    view.tick()
    view.tick()
    assert view.well_map.framed_well is None
    say(xy_um=_centre(page, "B4"))
    view.tick()
    assert view.well_map.framed_well == "B4"


def test_a_press_of_whole_plate_on_a_screen_that_shows_no_map_frames_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A stale tab (FM-169): the handler reads the state again on the server.
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "plate"
    framed: list[str | None] = []
    for plate_map in (view.plate_map, view.well_map):
        monkeypatch.setattr(plate_map, "frame_well", framed.append)

    view.whole_plate_button.clicks += 1

    assert framed == []


def test_the_focus_line_says_how_to_see_single_pixels_on_the_focus_screen_only(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
    view = shown(page)
    assert not view.focus_line.visible

    advance(page, "plate-on", "focus-map", "focus-map")
    update(view)
    assert view.focus_line.visible
    assert view.focus_line.object == FOCUS_HINT
    assert FOCUS_HINT == (
        "Enlarge fills the window: turn the mouse wheel over the cells until single "
        "pixels show, focus with the Z buttons under the frame, then Reduce and go on."
    )
    # The Z row is under the frame, in the image view's root: it stays in the enlarged view.
    root = view.image_view.panel()
    assert view.controls in root.objects
    assert view.image_view.enlarge_toggle.visible

    real_status = page.status
    monkeypatch.setattr(
        page,
        "status",
        lambda: dataclasses.replace(real_status(), running=RUN_THE_RECIPE),
    )
    view.tick()
    assert view.state is not None
    assert view.state.screen == "going"
    assert not view.focus_line.visible


def _live_frames(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, side_px: int = 1412
) -> list[int]:
    """The page's latest frame is a ``side_px`` square numbered ``number[0]``, and Live goes."""
    number = [7]
    image = np.zeros((side_px, side_px), dtype=np.uint16)

    def frame() -> Frame:
        return Frame(
            number=number[0],
            image=image,
            bit_depth=12,
            exposure_ms=None,
            pixel_size_um=0.65,
            xy_um=None,
            taken_utc=datetime.now(timezone.utc),
            summary=f"live {number[0]}",
        )

    monkeypatch.setattr(page, "frame", frame)
    monkeypatch.setattr(type(page), "is_live", property(lambda self: True))
    return number


def _sent_shape(view: ToolView) -> tuple[int, ...]:
    return tuple(view.image_view.source.data["image"][0].shape)


def test_live_is_sent_whole_while_enlarged_and_strided_when_reduced(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #885: a strided frame has half the camera's pixels, which no zoom gives back.
    connect(page)
    ask(page, "focus-map", "focus-map")
    number = _live_frames(page, monkeypatch)
    view = shown(page)

    view.image_view.enlarge_toggle.value = True
    number[0] = 8
    view.frame_tick()
    assert _sent_shape(view) == (1412, 1412)

    view.image_view.enlarge_toggle.value = False
    number[0] = 9
    view.frame_tick()
    assert _sent_shape(view) == (706, 706)

    # Live not going: a still frame is sent whole, enlarged or not.
    monkeypatch.setattr(type(page), "is_live", property(lambda self: False))
    number[0] = 10
    view.frame_tick()
    assert _sent_shape(view) == (1412, 1412)


def test_the_going_screen_sends_each_frame_strided_enlarged_or_not(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D15, D16: the scan's frames come at Live's rate, and a whole one costs four times the
    # strided one to send; the operator follows the scan, and focuses nothing there.
    connect(page)
    number = _live_frames(page, monkeypatch)
    monkeypatch.setattr(type(page), "is_live", property(lambda self: False))
    going(page, monkeypatch)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "going"

    number[0] = 8
    view.frame_tick()
    assert _sent_shape(view) == (706, 706)
    view.image_view.enlarge_toggle.value = True
    number[0] = 9
    view.frame_tick()
    assert _sent_shape(view) == (706, 706)


def test_the_frame_tick_keeps_drawing_live_while_enlarged(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    number = _live_frames(page, monkeypatch, side_px=16)
    view = shown(page)
    view.image_view.enlarge_toggle.value = True

    for n in (8, 9, 10):
        number[0] = n
        view.frame_tick()
        view.tick()  # the screen's tick keeps the view enlarged
        assert view.image_view.figure.title.text.startswith(f"live {n}")
        assert view.image_view.enlarge_toggle.value is True


def test_the_image_is_reduced_at_a_change_of_screen(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D21: an ended screen after a STOP is drawn in the page, not behind the enlarged frame.
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    view.image_view.enlarge_toggle.value = True
    root = view.image_view.panel()
    assert "smc-image-enlarged" in root.css_classes

    stamp(page, "ended", "focus-map", how="stopped")
    update(view)

    assert view.state is not None
    assert view.state.screen == "ended"
    assert view.image_view.enlarge_toggle.value is False
    assert list(root.css_classes) == ["smc-image-fit"]
    assert not view.image_stop_button.visible


def test_the_images_stop_shows_while_enlarged_and_stops_the_stand(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert not view.image_stop_button.visible
    # In the image's bar, beside *Enlarge*: in view over the enlarged frame.
    bar = view.image_view.panel().objects[0]
    assert view.image_stop_button in bar.objects

    view.image_view.enlarge_toggle.value = True
    assert view.image_stop_button.visible
    view.image_stop_button.clicks += 1
    view.tick()
    assert page.status().halted
    assert view.resume_button.visible

    view.image_view.enlarge_toggle.value = False
    assert not view.image_stop_button.visible


# --- the presses that must not act, and the lines that say why ---------------------------


def settle(page: PlatePage) -> None:
    """Wait until no activity goes: Live, told to end, ends at its next frame."""
    deadline = time.monotonic() + WAIT_S
    while page.status().running is not None:
        assert time.monotonic() < deadline, "the activity did not end"
        time.sleep(0.02)


def spy_run_recipe(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, *, refuse: str | None = None
) -> list[int]:
    """Count the page's ``run_recipe`` calls; with ``refuse`` each one raises the page's refusal."""
    calls: list[int] = []
    real = page.run_recipe

    def spy(*args: Any, **kwargs: Any) -> None:
        calls.append(1)
        if refuse is not None:
            raise RuntimeError(refuse)
        real(*args, **kwargs)

    monkeypatch.setattr(page, "run_recipe", spy)
    return calls


def test_a_press_on_a_halted_stand_is_refused_and_writes_no_answer(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    page.stop()
    view.tick()
    assert view.resume_button.visible
    assert view.button.disabled
    assert view.button.description == SCAN_HALTED
    before = events(page)

    # A STOP is the operator's last word until Resume: an answer written now would stand.
    view.button.clicks += 1

    assert view.message.object == SCAN_HALTED
    assert events(page) == before
    assert page.status().running is None
    # Resume clears the halt, and the same press then answers, once locked again: STOP
    # switched the autofocus off (m5 §28.13 D86).
    view.resume_button.clicks += 1
    assert not page.status().halted
    lock(view)
    view.button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not end"
    assert ("answered", "focus-map") in [(e.kind, e.step) for e in events(page)]


def test_go_on_at_the_focus_question_without_a_lock_says_why_on_the_focus_screen(
    page: PlatePage,
) -> None:
    # m5 §28.13 D85, D86: the answer needs the operator's lock; refused, it is said where the
    # press was, nothing is stamped, and the question stays asked.
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert page.session._stand().require(Autofocus).is_locked() is False
    before = events(page)

    view.button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not end"
    view.tick()

    said = FOCUS_NOT_LOCKED.format(
        why="the autofocus does not read locked",
        well="the first well clicked",
        map=TEN,
    )
    assert view.message.object == said
    assert events(page) == before
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-map")

    # Locked, the same press answers and the recipe goes on past the question.
    lock(view)
    view.button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not end"
    assert ("answered", "focus-map") in [(e.kind, e.step) for e in events(page)]
    update(view)
    assert view.state.ask != "focus-map"


def test_a_stop_pressed_while_live_ends_cancels_the_press_that_waited_for_it(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    page.live(True)
    view.tick()
    calls = spy_run_recipe(page, monkeypatch)
    before = events(page)
    view.on_button()
    assert view.note.object == ENDING_LIVE

    page.stop()
    settle(page)
    for _ in range(5):
        view.tick()

    assert calls == []
    assert events(page) == before
    assert ENDING_LIVE not in view.note.object


def test_a_press_that_waited_for_live_runs_the_recipe_once_even_when_the_page_refuses(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    page.live(True)
    view.tick()
    calls = spy_run_recipe(page, monkeypatch, refuse="the page said no")

    view.on_button()
    settle(page)
    for _ in range(10):
        view.tick()

    # The screen stays the focus one after a refusal, so only the flag's own drop stops a
    # retry at every tick (a second *Run* is a second answer, FM-169).
    assert calls == [1]
    assert view.message.object == "the page said no"


def test_a_press_that_waited_for_live_is_dropped_when_another_activity_goes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another tab pressed first and the recipe runs: a second *Run* at its next question
    # would answer it for an operator who never saw it.
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    page.live(True)
    view.tick()
    calls = spy_run_recipe(page, monkeypatch)
    view.on_button()
    settle(page)
    real_status = page.status
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real_status(), running="slow")
    )

    view.tick()
    monkeypatch.setattr(page, "status", real_status)
    for _ in range(5):
        view.tick()

    assert calls == []
    assert ENDING_LIVE not in view.note.object


@pytest.mark.parametrize("status_read", ["while_it_went", "after_it_ended"])
def test_a_press_the_worker_refuses_before_it_writes_says_why(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, status_read: str
) -> None:
    # A run folder kept from before a version of the recipe: the worker refuses the click and
    # writes nothing, the screen is drawn from the stamps and would not change at all.
    #
    # Which tick says it depends on how fast the worker is: on a quiet machine the click's own
    # tick reads a status taken while the worker still goes and the next tick says it; on a
    # loaded runner the worker is over before the click's tick reads the status, which says it
    # inside the handler, and the handler's guard cleared it (#941: one run in six under
    # ``-n auto``). Both orders are forced here, so that neither depends on the runner.
    connect(page)
    ask(page, "focus-map", "focus-map", "Focus on the cells in B2.")
    document = json.loads(page.run_doc.read_text(encoding="utf-8"))
    document["recipe"]["version"] = PLATE_TO_NIS.version - 1
    page.run_doc.write_text(json.dumps(document), encoding="utf-8")
    view = shown(page)
    before = page.run_doc.read_bytes()
    real_run = page.run_recipe
    real_status = page.status

    def run_the_press(*args: Any, **kwargs: Any) -> None:
        real_run(*args, **kwargs)
        # The worker is over when the click's own tick runs, in both cases: what differs is
        # the status that tick reads, which a quiet machine takes while the worker still goes.
        assert page.join(WAIT_S), "the recipe did not end"
        if status_read == "while_it_went":
            busy = dataclasses.replace(real_status(), running=RUN_THE_RECIPE)
            monkeypatch.setattr(page, "status", lambda: busy)

    monkeypatch.setattr(page, "run_recipe", run_the_press)

    view.button.clicks += 1
    monkeypatch.setattr(page, "status", real_status)
    # Which tick said it is what the case forces: the click's own when its status was read
    # after the worker ended (and its guard kept the line), the next one otherwise.
    assert bool(view.message.object) == (status_read == "after_it_ended")
    assert page.join(WAIT_S), "the recipe did not end"
    view.tick()

    assert "this run document holds the timeline of plate-to-nis v" in (
        view.message.object
    )
    assert view.message.visible
    assert page.run_doc.read_bytes() == before
    # It is said once: the next tick does not say it again over a word of the operator's.
    view.message.object = "something else"
    view.tick()
    assert view.message.object == "something else"


def test_a_run_document_held_for_a_moment_keeps_the_screen_drawn_and_is_read_again(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A sync client or a scanner holds run.json for longer than the retries (FM-24): the
    # document reads as an empty one, whose timeline is the first screen, and nothing changes
    # while the recipe waits at a question, so a view that took it for the truth would stay
    # on the plate screen after the lock is gone.
    connect(page)
    ask(page, "focus-map", "focus-map", "Focus on the cells in B2.")
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "focus"
    real = page.session.document
    held = {"on": True}

    def document() -> Any:
        if held["on"]:
            return RunDocument.new(), f"{page.run_doc}: could not be read (held)"
        return real()

    monkeypatch.setattr(page.session, "document", document)

    page.select_text("B2")  # a shared state changed: the tick reads the document again
    view.tick()
    assert view.state.screen == "focus"
    assert headline(view) == "Focus on the cells in B2."
    assert "run document:" in view.note.object
    assert "could not be read (held)" in view.note.object

    held["on"] = False
    view.tick()
    assert view.state.screen == "focus"
    assert view.note.object == ""


def test_a_tab_that_fell_behind_answers_no_question_it_did_not_draw(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map", "Focus at the 10x.")
    behind, ahead = shown(page), shown(page)
    assert behind.state is not None
    assert behind.state.ask == "focus-map"
    # The other tab answered; the recipe went on and asks the 40x's focus.
    advance(page, "focus-map", "focus-scan", "focus-scan", "Focus at the 40x.")
    before = events(page)
    locks: list[bool] = []
    monkeypatch.setattr(page, "autofocus", locks.append)

    behind.button.clicks += 1
    assert behind.message.object == QUESTION_CHANGED
    behind.lock_button.clicks += 1

    assert events(page) == before
    assert page.status().running is None
    assert locks == []
    # The tab draws the question that waits now: its next press is the 40x's answer.
    assert behind.state.ask == "focus-scan"
    assert headline(behind) == "Focus at the 40x."
    # A tab that did not press draws it at its own next read, as a real tab does.
    assert ahead.state is not None
    assert ahead.state.ask == "focus-map"
    update(ahead)
    assert ahead.state.ask == "focus-scan"


def test_the_controls_of_the_focus_screen_act_on_the_page_with_their_own_arguments(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    jogs: list[float] = []
    lives: list[bool] = []
    locks: list[bool] = []
    monkeypatch.setattr(page, "jog_z", jogs.append)
    monkeypatch.setattr(page, "live", lives.append)
    monkeypatch.setattr(page, "autofocus", locks.append)

    for button in view.z_buttons.values():
        button.clicks += 1
    view.live_button.clicks += 1
    view.end_live_button.clicks += 1
    view.lock_button.clicks += 1

    # The sign of each step is the stage's direction: "Z +10" is up, "Z -10" down.
    assert jogs == [10.0, 1.0, -1.0, -10.0]
    assert lives == [True, False]
    assert locks == [True]
    assert view.message.object == ""


# --- a lock that does not come is said (#1134) --------------------------------------

#: The layer's words for a lock that did not come (``drive.engage_autofocus``).
NOT_LOCKED = "autofocus did not lock; it is off"


@pytest.fixture
def lock_page(tmp_path: Path) -> Iterator[PlatePage]:
    """``page`` whose lock wait is short, so that a refused lock costs 0.2 s and not the 5 s the layer assumes."""
    profile = _recipe_profile().model_copy(
        update={"autofocus": AutofocusSection(lock_timeout_s=0.2)}
    )
    yield from _closed_page(tmp_path, profile)


def at_the_lock(page: PlatePage, *, refused: int = 0) -> ToolView:
    """The tool at the map's focus question, over a stand whose next ``refused`` switch-ons never lock."""
    connect(page)
    cast("FakeCore", page.session._stand().core).refuse_locks(refused)
    ask(page, "focus-map", "focus-map")
    return shown(page)


def press_lock(view: ToolView) -> None:
    """*Lock the autofocus*, the engage's end and the next tick."""
    view.lock_button.clicks += 1
    assert view.page.join(WAIT_S), "the engage did not end"
    view.tick()


def test_a_lock_that_does_not_come_is_said_and_the_press_that_locks_says_nothing(
    lock_page: PlatePage,
) -> None:
    view = at_the_lock(lock_page, refused=1)

    press_lock(view)
    assert view.message.object == NOT_LOCKED
    assert view.message.visible
    assert view.lock_button.visible
    # The line stays through the ticks that follow.
    view.tick()
    assert view.message.object == NOT_LOCKED
    # Said once: another press that works takes it away, and no later tick brings it back.
    view.resume_button.clicks += 1
    view.tick()
    assert view.message.object == ""

    press_lock(view)
    assert lock_page.session._stand().require(Autofocus).is_locked()
    assert view.message.object == ""
    assert not view.message.visible


def test_a_lock_that_did_not_come_while_live_ran_it_is_said(
    lock_page: PlatePage,
) -> None:
    # The operator focuses with Live on, so the engage is handed to Live's worker: it is no
    # activity of its own, and neither a join nor the count of ended activities sees it.
    view = at_the_lock(lock_page, refused=1)
    view.live_button.clicks += 1
    assert lock_page.is_live
    view.lock_button.clicks += 1
    deadline = time.monotonic() + WAIT_S
    while lock_page.engage_answer is None:
        assert time.monotonic() < deadline, "Live did not run the engage"
        time.sleep(0.02)
    view.tick()

    assert view.message.object == NOT_LOCKED
    assert lock_page.is_live


def held_engage(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, *, raises_at: int | None = None
) -> tuple[threading.Event, threading.Event]:
    """The stand's engage, held at its start until released: ``(entered, release)``.

    ``raises_at`` is the number of the call that raises instead of engaging.
    """
    autofocus = page.session._stand().require(Autofocus)
    engage = autofocus.engage
    entered, release = threading.Event(), threading.Event()
    calls: list[None] = []

    def held(*args: Any, **kwargs: Any) -> bool:
        calls.append(None)
        entered.set()
        assert release.wait(WAIT_S), "the test never released the engage"
        if len(calls) == raises_at:
            raise HardwareError("no lock this time")
        return engage(*args, **kwargs)

    monkeypatch.setattr(autofocus, "engage", held)
    return entered, release


def test_a_tick_while_the_engage_goes_keeps_the_press(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A refused lock takes seconds at a stand, and the view ticks through every one of them.
    view = at_the_lock(lock_page, refused=1)
    entered, release = held_engage(lock_page, monkeypatch)
    view.lock_button.clicks += 1
    try:
        assert entered.wait(WAIT_S)
        view.tick()
        assert view.message.object == ""
    finally:
        release.set()
    assert lock_page.join(WAIT_S)
    view.tick()

    assert view.message.object == NOT_LOCKED


@pytest.mark.parametrize(
    ("refused", "raises_at", "line"),
    [
        pytest.param(1, None, "", id="the-second-locks"),
        pytest.param(
            0,
            2,
            "autofocus engage: HardwareError: no lock this time",
            id="the-second-fails",
        ),
    ],
)
def test_a_second_press_while_live_runs_the_first_engage_says_how_the_second_ended(
    lock_page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    refused: int,
    raises_at: int | None,
    line: str,
) -> None:
    # Live runs the first engage and keeps the second waiting. The first's end is not what
    # the stand comes to: saying it left `did not lock` over a locked autofocus.
    view = at_the_lock(lock_page, refused=refused)
    entered, release = held_engage(lock_page, monkeypatch, raises_at=raises_at)
    view.live_button.clicks += 1
    view.lock_button.clicks += 1
    try:
        assert entered.wait(WAIT_S), "Live did not take the first engage"
        view.lock_button.clicks += 1
        view.tick()
        assert view.message.object == ""
    finally:
        release.set()
    deadline = time.monotonic() + WAIT_S
    while (answer := lock_page.engage_answer) is None:
        assert time.monotonic() < deadline, "Live did not run both engages"
        time.sleep(0.02)
    view.tick()

    assert answer.number == 2
    assert view.message.object == line


# --- a press made right after the lock, with Live on (#1090) ------------------------


def tick_until(view: ToolView, done: Callable[[], bool], what: str) -> None:
    """The view's ticks, as the page's timer makes them, until ``done()``; ``what`` is said when it never comes."""
    deadline = time.monotonic() + WAIT_S
    while not done():
        assert time.monotonic() < deadline, what
        view.tick()
        time.sleep(0.02)


def test_go_on_pressed_right_after_the_lock_waits_for_it(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The session of 2026-12-20's order of presses: Live on, *Lock the autofocus*, *In focus: go
    # on* at once. Ending Live at the press dropped the engage it had not run yet, and the
    # question refused the answer for want of the lock just asked for.
    view = at_the_lock(lock_page)
    entered, release = held_engage(lock_page, monkeypatch)
    view.live_button.clicks += 1
    view.lock_button.clicks += 1
    try:
        assert entered.wait(WAIT_S), "Live did not take the engage"
        view.button.clicks += 1
        for _ in range(5):
            view.tick()
        assert lock_page.is_live
        event = lock_page.session._live_event
        assert event is not None
        assert not event.is_set(), "Live was told to end over the lock"
        assert view.note.object == ENDING_LIVE
        assert not [e for e in events(lock_page) if e.kind == "answered"]
    finally:
        release.set()
    tick_until(
        view,
        lambda: (
            ("answered", "focus-map") in [(e.kind, e.step) for e in events(lock_page)]
        ),
        "the press that waited for the lock was never carried out",
    )

    assert lock_page.join(WAIT_S), "the recipe did not end"
    assert not lock_page.is_live
    answer = lock_page.engage_answer
    assert answer is not None
    assert answer.reached
    assert ENDING_LIVE not in view.note.object


def test_go_on_pressed_before_live_took_the_lock_does_not_drop_it(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The engage still waits behind a frame: the end of Live drops an action that waits, and
    # only this half of ``handed_to_live`` says so.
    view = at_the_lock(lock_page)
    camera = lock_page.session._stand().require(Camera)
    snap = camera.snap
    entered, release = threading.Event(), threading.Event()

    def held(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(WAIT_S), "the test never released the frame"
        return snap(*args, **kwargs)

    monkeypatch.setattr(camera, "snap", held)
    view.live_button.clicks += 1
    try:
        assert entered.wait(WAIT_S), "Live took no frame"
        view.lock_button.clicks += 1
        assert lock_page.handed_to_live == "autofocus engage"
        view.button.clicks += 1
        view.tick()
    finally:
        release.set()
    tick_until(
        view,
        lambda: (
            ("answered", "focus-map") in [(e.kind, e.step) for e in events(lock_page)]
        ),
        "the press that waited for the lock was never carried out",
    )

    assert lock_page.join(WAIT_S), "the recipe did not end"
    answer = lock_page.engage_answer
    assert answer is not None
    assert answer.reached, answer.text


def test_go_on_behind_a_lock_that_did_not_come_is_dropped_and_live_stays_on(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = at_the_lock(lock_page, refused=1)
    entered, release = held_engage(lock_page, monkeypatch)
    runs = spy_run_recipe(lock_page, monkeypatch)
    before = events(lock_page)
    view.live_button.clicks += 1
    view.lock_button.clicks += 1
    try:
        assert entered.wait(WAIT_S), "Live did not take the engage"
        view.button.clicks += 1
    finally:
        release.set()
    tick_until(
        view, lambda: bool(view.message.object), "how the lock ended was never said"
    )
    for _ in range(5):
        view.tick()

    # The layer's words, which say why; the question's would only say that there is no lock.
    assert view.message.object == NOT_LOCKED
    assert lock_page.is_live
    event = lock_page.session._live_event
    assert event is not None
    assert not event.is_set()
    assert runs == []
    assert events(lock_page) == before
    assert ENDING_LIVE not in view.note.object

    # Dropped, not kept for the next lock: the operator presses again when he has one.
    view.lock_button.clicks += 1
    tick_until(
        view,
        lambda: lock_page.engage_answer is not None and lock_page.engage_answer.reached,
        "the second lock did not come",
    )
    for _ in range(5):
        view.tick()
    assert runs == []
    assert lock_page.is_live


@pytest.mark.parametrize(
    "ends", ["between the two reads", "after the press was looked at"]
)
def test_a_lock_that_fails_in_the_middle_of_a_tick_drops_go_on_too(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    # The engage ends on Live's thread, at any point of a tick. Between the read of what Live
    # holds and the read of the answer, Live was ended; after both, the line was said, the press
    # of the lock forgotten and the recipe run by the next tick, with no lock (#1090's review).
    view = at_the_lock(lock_page, refused=1)
    entered, release = held_engage(lock_page, monkeypatch)
    runs = spy_run_recipe(lock_page, monkeypatch)
    before = events(lock_page)
    view.live_button.clicks += 1
    view.lock_button.clicks += 1

    def end_the_engage() -> None:
        release.set()
        deadline = time.monotonic() + WAIT_S
        while (
            lock_page.session.engage_answer is None
            or lock_page.session.handed_to_live is not None
        ):
            assert time.monotonic() < deadline, "the engage did not end"
            time.sleep(0.01)

    try:
        assert entered.wait(WAIT_S), "Live did not take the engage"
        view.button.clicks += 1
        with monkeypatch.context() as patch:
            if ends == "between the two reads":

                def held_then_free(page: PlatePage) -> str | None:
                    end_the_engage()
                    return page.session.handed_to_live

                patch.setattr(PlatePage, "handed_to_live", property(held_then_free))
            else:
                follow = view._follow_mark_line

                def then_ends(*args: Any) -> None:
                    end_the_engage()
                    follow(*args)

                patch.setattr(view, "_follow_mark_line", then_ends)
            view.tick()
    finally:
        release.set()
    for _ in range(5):
        view.tick()

    assert view.message.object == NOT_LOCKED
    assert runs == []
    assert events(lock_page) == before
    assert lock_page.is_live
    event = lock_page.session._live_event
    assert event is not None
    assert not event.is_set()


def test_focus_again_pressed_right_after_the_lock_waits_and_a_failed_lock_does_not_drop_it(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(lock_page)
    cast("FakeCore", lock_page.session._stand().core).refuse_locks(1)
    _ask_plane(lock_page, "B3")
    view = shown(lock_page)
    entered, release = held_engage(lock_page, monkeypatch)
    calls = _spy_focus_again(lock_page, monkeypatch)
    lock_page.live(True)
    view.tick()
    view.lock_button.clicks += 1
    try:
        assert entered.wait(WAIT_S), "Live did not take the engage"
        view.focus_again_button.clicks += 1
        for _ in range(5):
            view.tick()
        event = lock_page.session._live_event
        assert event is not None
        assert not event.is_set(), "Live was told to end over the lock"
        assert view.note.object == ENDING_LIVE
        assert calls == []
    finally:
        release.set()
    tick_until(view, lambda: bool(calls), "the focus again was never carried out")

    # It needs no lock: the first well is focused again, whatever the engage came to.
    answer = lock_page.engage_answer
    assert answer is not None
    assert not answer.reached
    assert calls == [1]
    assert not lock_page.is_live


@pytest.mark.parametrize("pressed", ["go on", "focus again"])
def test_a_stop_while_a_press_waits_for_the_lock_drops_it(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch, pressed: str
) -> None:
    connect(lock_page)
    _ask_plane(lock_page, "B3")
    view = shown(lock_page)
    entered, release = held_engage(lock_page, monkeypatch)
    runs = spy_run_recipe(lock_page, monkeypatch)
    again = _spy_focus_again(lock_page, monkeypatch)
    before = events(lock_page)
    view.live_button.clicks += 1
    view.lock_button.clicks += 1
    button = view.button if pressed == "go on" else view.focus_again_button
    try:
        assert entered.wait(WAIT_S), "Live did not take the engage"
        button.clicks += 1
        assert view.note.object == ENDING_LIVE
        lock_page.stop()
        view.tick()
    finally:
        release.set()
    settle(lock_page)
    view.tick()
    assert ENDING_LIVE not in view.note.object

    # The STOP is the operator's last word: Resume does not bring the press back.
    view.resume_button.clicks += 1
    for _ in range(5):
        view.tick()
    assert not view.page.status().halted
    assert runs == []
    assert again == []
    assert events(lock_page) == before


def test_a_stop_while_go_on_waits_for_a_jog_drops_it(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Behind a lock the STOP fails the engage, which drops the press by itself: behind a jog only
    # the halt does.
    view = at_the_lock(lock_page)
    stage = lock_page.session._stand().require(ZStage)
    move = stage.move_by_um
    entered, release = threading.Event(), threading.Event()

    def held(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(WAIT_S), "the test never released the jog"
        return move(*args, **kwargs)

    monkeypatch.setattr(stage, "move_by_um", held)
    runs = spy_run_recipe(lock_page, monkeypatch)
    before = events(lock_page)
    view.live_button.clicks += 1
    view.z_buttons[1.0].clicks += 1
    try:
        assert entered.wait(WAIT_S), "Live did not take the jog"
        view.button.clicks += 1
        event = lock_page.session._live_event
        assert event is not None
        assert not event.is_set(), "Live was told to end over the jog"
        assert view.note.object == ENDING_LIVE
        lock_page.stop()
    finally:
        release.set()
    settle(lock_page)
    for _ in range(5):
        view.tick()

    assert runs == []
    assert events(lock_page) == before
    assert ENDING_LIVE not in view.note.object


def test_a_dry_runs_lock_says_nothing(dry_page: PlatePage) -> None:
    # A dry run's engage reports the commanded lock and switches nothing on: the answer is the
    # layer's (`DriveResult.reached`), never a read of the autofocus.
    view = at_the_lock(dry_page)
    press_lock(view)

    assert view.message.object == ""
    assert dry_page.session._stand().require(Autofocus).is_locked() is False
    answer = dry_page.engage_answer
    assert answer is not None
    assert answer.reached
    assert answer.text.startswith("[dry-run]")


@pytest.mark.parametrize(
    ("how", "line"),
    [
        ("one-shot", f"autofocus engage: {ONE_SHOT_AUTOFOCUS}"),
        (
            "halted",
            "autofocus engage: MicroscopeHaltedError: the microscope was stopped; "
            "press Resume to continue",
        ),
    ],
)
def test_a_lock_that_did_not_start_or_raised_is_said(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch, how: str, line: str
) -> None:
    view = at_the_lock(lock_page)
    if how == "one-shot":
        monkeypatch.setattr(
            lock_page.session, "autofocus_engage_lacks", lambda: ONE_SHOT_AUTOFOCUS
        )
    else:
        lock_page.session._stand().stop()

    press_lock(view)

    assert view.message.object == line


def test_a_press_says_nothing_of_a_lock_that_failed_before_it(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = at_the_lock(lock_page, refused=1)
    # The bench's button asked first, and that lock did not come.
    lock_page.autofocus(True)
    assert lock_page.join(WAIT_S)
    view.tick()
    assert view.message.object == ""
    # This view's press starts nothing at all: the older answer is not its own.
    monkeypatch.setattr(lock_page, "autofocus", lambda on: None)
    view.lock_button.clicks += 1
    view.tick()

    assert view.message.object == ""


def test_a_press_refused_while_another_activity_goes_keeps_no_lock_to_report(
    lock_page: PlatePage,
) -> None:
    view = at_the_lock(lock_page, refused=1)
    lock_page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.lock_button.clicks += 1
    assert view.message.object == "slow is running"
    Slow.release.set()
    assert lock_page.join(WAIT_S)
    # A later engage, asked from elsewhere, is not this view's press.
    lock_page.autofocus(True)
    assert lock_page.join(WAIT_S)
    view.tick()

    assert view.message.object == "slow is running"
    # The press that raised is not waited for: the later engage has its answer.
    answer = lock_page.engage_answer
    assert answer is not None
    assert answer.number == 1


def test_a_lock_said_inside_a_handlers_tick_keeps_its_line(
    lock_page: PlatePage,
) -> None:
    # A handler that ends in a tick (Resume here) can be the one to find the answer: its
    # guard takes the line of a press that worked away unless it went through `_warn` (FM-329).
    view = at_the_lock(lock_page, refused=1)
    view.lock_button.clicks += 1
    assert lock_page.join(WAIT_S)
    view.resume_button.clicks += 1

    assert view.message.object == NOT_LOCKED


def test_a_lock_said_inside_another_press_is_not_that_presss_refusal(
    lock_page: PlatePage,
) -> None:
    # The handler that ticks first finds the answer: the lock's failure is news of an earlier
    # press, and a press that was refused in the journal would be one the user never made.
    view = at_the_lock(lock_page, refused=1)
    lock_page.record_actions()
    view.lock_button.clicks += 1
    assert lock_page.join(WAIT_S)

    view.right_view.value = WELL_VIEW

    assert view.message.object == NOT_LOCKED
    assert lock_page.journal._flush(WAIT_S)
    lines = read_journal(journal_path(lock_page.run_doc)).lines
    assert [line.action for line in lines if isinstance(line, ActionMade)] == [
        "autofocus"
    ]


def test_only_the_view_that_pressed_says_the_lock_did_not_come(
    lock_page: PlatePage,
) -> None:
    view = at_the_lock(lock_page, refused=1)
    other = shown(lock_page)

    press_lock(view)
    other.tick()

    assert view.message.object == NOT_LOCKED
    assert other.message.object == ""


def test_a_new_run_document_forgets_the_lock_press(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    view = at_the_lock(lock_page, refused=1)
    engage = lock_page.autofocus
    # The press is kept and its engage has not ended when the next plate is started.
    monkeypatch.setattr(lock_page, "autofocus", lambda on: None)
    view.lock_button.clicks += 1
    # A new plate's document starts in a folder of its own.
    lock_page.session.new_run(tmp_path / "next" / "run.json")
    view.tick()
    engage(True)
    assert lock_page.join(WAIT_S)
    view.tick()

    assert view.message.object == ""


def test_labels_that_cannot_be_saved_are_said_once_a_plate_on_a_free_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    said = LABELS_NOT_SAVED.format(why="Is a directory")
    view = shown(page)
    monkeypatch.setattr(page.session, "labels_problem", lambda: said)
    # A refusal of the press just made is not taken away by the labels' line.
    view.message.object = "the stage is halted"
    view.tick()
    assert view.message.object == "the stage is halted"

    view.message.object = ""
    view.tick()
    assert view.message.object == said

    view.message.object = ""
    view.tick()
    assert view.message.object == "", "once a plate"

    page.session.new_run(tmp_path / "next" / "run.json")
    view.tick()
    assert view.message.object == said


# --- the warning line takes its height from the frame, and a lock made elsewhere (#1169) ---


def room_above(view: ToolView) -> str:
    """What the image's root tells its box the lines above it take."""
    return dict(view.image_view.panel().styles or {}).get("--smc-image-above", "0px")


@pytest.mark.parametrize(
    ("text", "px"),
    [
        ("", 0),
        (NOT_LOCKED, 27),
        ("a\nb\nc", 61),
        ("a\n\nb", 61),
        ("x" * 150, 27),
        ("x" * 151, 44),
        ("x" * 150 + "\n" + "y" * 301, 78),
    ],
)
def test_the_warning_lines_room_counts_its_lines(text: str, px: int) -> None:
    assert warning_room_px(text) == px


def test_the_frame_gives_up_the_warning_lines_height_while_it_is_shown(
    lock_page: PlatePage,
) -> None:
    # #1169: the line pushed the *Live*, Z and *Lock the autofocus* row under the window.
    view = at_the_lock(lock_page, refused=1)
    assert room_above(view) == "0px"

    press_lock(view)
    assert view.message.object == NOT_LOCKED
    assert room_above(view) == f"{warning_room_px(NOT_LOCKED)}px"
    view.tick()
    assert room_above(view) == "27px"

    # A press that works takes the line away, and the frame has its room back.
    view.resume_button.clicks += 1
    assert view.message.object == ""
    assert room_above(view) == "0px"


@pytest.mark.parametrize("elsewhere", ["another-tab", "bench"])
def test_a_lock_made_elsewhere_withdraws_the_line_that_said_it_did_not_come(
    lock_page: PlatePage, elsewhere: str
) -> None:
    view = at_the_lock(lock_page, refused=1)
    other = shown(lock_page)
    press_lock(view)
    assert view.message.object == NOT_LOCKED

    if elsewhere == "another-tab":
        other.lock_button.clicks += 1
    else:
        lock_page.autofocus(True)
    assert lock_page.join(WAIT_S)
    assert lock_page.session._stand().require(Autofocus).is_locked()
    view.tick()

    assert view.message.object == ""
    assert not view.message.visible
    assert room_above(view) == "0px"


def test_a_lock_that_does_not_come_elsewhere_either_leaves_the_line(
    lock_page: PlatePage,
) -> None:
    view = at_the_lock(lock_page, refused=2)
    press_lock(view)

    lock_page.autofocus(True)
    assert lock_page.join(WAIT_S)
    view.tick()

    assert view.message.object == NOT_LOCKED


def test_the_line_stays_while_a_lock_made_elsewhere_is_still_going(
    lock_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = at_the_lock(lock_page, refused=1)
    press_lock(view)
    entered, release = held_engage(lock_page, monkeypatch)
    lock_page.autofocus(True)
    try:
        assert entered.wait(WAIT_S)
        view.tick()
        assert view.message.object == NOT_LOCKED
    finally:
        release.set()
    assert lock_page.join(WAIT_S)
    view.tick()

    assert view.message.object == ""


def test_a_lock_made_elsewhere_leaves_another_warning_alone(
    lock_page: PlatePage,
) -> None:
    view = at_the_lock(lock_page, refused=1)
    press_lock(view)
    lock_page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.lock_button.clicks += 1
    assert view.message.object == "slow is running"
    view.tick()
    Slow.release.set()
    assert lock_page.join(WAIT_S)

    lock_page.autofocus(True)
    assert lock_page.join(WAIT_S)
    view.tick()

    assert view.message.object == "slow is running"


def test_stop_halts_the_stand_and_resume_clears_it_from_the_tools_own_buttons(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)

    view.stop_button.clicks += 1
    view.tick()
    assert page.status().halted
    assert view.resume_button.visible

    view.resume_button.clicks += 1
    assert not page.status().halted
    assert not view.resume_button.visible


def test_the_plate_screens_controls_act_on_the_page(page: PlatePage) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
    page.choose_plate("96-well")
    view = shown(page)
    x_um, y_um = next(
        w
        for w in plate_drawing(page.view(), label=None, frame_wells=()).wells
        if w.name == "B2"
    ).center_um

    # A tap on the map, as the browser raises it on the figure.
    figure = view.big_map.figure
    figure._trigger_event(Tap(figure, x=x_um, y=y_um, sx=0, sy=0))
    assert page.selection == ("B2",)

    view.clear_button.clicks += 1
    assert page.selection == ()


def test_every_handler_the_tool_registers_is_guarded(page: PlatePage) -> None:
    # FM-171: a handler runs on the server's loop, and a Bokeh model written there without
    # the document's lock fails in a place no test sees. The bench has this walk too.
    view = ToolView(page)
    registered: list[Any] = [
        watcher.fn
        for widget in view.layout.select(pn.widgets.Widget)
        for by_name in widget.param.watchers.values()
        for watchers in by_name.values()
        for watcher in watchers
    ]
    registered += view.big_map._tap_callbacks
    registered += view.image_view._tap_callbacks
    # Panel registers watchers of its own on the same widgets: ours are this module's,
    # which ``functools.wraps`` leaves a ``__wrapped__`` on.
    ours = [
        fn for fn in registered if getattr(fn, "__module__", "") == tool_page.__name__
    ]

    # STOP, the image's STOP, Resume, the one button, Start a new plate, Live, End Live, the
    # four Z steps, Lock, Set condenser, Clear, the plate list, Whole plate, the large map's
    # tap, and the well's: the two views, the well list, Back to the well and the click on the
    # picture, then the plate's folder (m5 §33): *Use this folder*, the typed text's watcher and
    # the suggestion button (m5 §38 D3.3),
    # then the choice's (m5 §34): its own *Save* button, *Choose again*, the band's typed number,
    # the well select and the layers' toggles, then the recipe's select (timelapse D35), and
    # *Focus {first} again* (m5 §30.13.8 D89), then the shift view's three (m5 §37): the switch,
    # the edge's select and the toggle, the marks screen's *Previous* and *Next* (timelapse
    # D52), then the field editor's eleven (m5 §36): *Look at the fields at the 40x*, its eight
    # buttons, its *Save* and *Back to the band*. The sheet's cards are built at a draw and
    # walked by their own test. The four XY arrows of ``find-plate`` and the ended screen's own
    # *Start a new plate* (timelapse §4.5 D62) are the last five. The editor's *Cells* and *All
    # right* (m5 §41 D4, D5) are two more.
    # A handler lost from the walk (a container, a screen) goes under it.
    assert len(ours) == 54
    assert [
        getattr(fn, "__qualname__", repr(fn))
        for fn in ours
        if not hasattr(fn, "__wrapped__")
    ] == []


def test_a_closed_tab_of_the_tool_ends_no_activity(page: PlatePage) -> None:
    # FM-146: the page is the server's and an activity is its, not the tab's: a view that is
    # dropped, with others built and dropped beside it, ends nothing.
    connect(page)
    ask(page, "focus-map", "focus-map")
    first = shown(page)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    ToolView(page)  # a second tab, built and dropped
    del first  # and the first one closed
    gc.collect()

    assert page.status().running == "slow"
    assert not page.status().halted
    Slow.release.set()
    assert page.join(WAIT_S)


# --- the server's routes ----------------------------------------------------------------


def test_the_tool_is_one_layout_with_two_periodic_callbacks_of_its_own(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    added: list[tuple[Any, int]] = []
    monkeypatch.setattr(
        pn.state,
        "add_periodic_callback",
        lambda callback, period: added.append((callback, period)),
    )

    layout = tool_page.build(page)

    assert isinstance(layout, pn.Column)
    assert [period for _, period in added] == [
        tool_page.TICK_MS,
        tool_page.FRAME_TICK_MS,
    ]
    # The first draw happened before the callbacks: a session opens on the screen, not blank.
    assert any(
        isinstance(obj, pn.widgets.Button) and obj.label == LABEL_CONNECT
        for obj in layout.select(pn.widgets.Button)
    )


def test_the_server_serves_the_tool_at_the_root_and_the_bench_at_bench(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui import plate_page

    class Thread:
        """``pn.serve(..., threaded=True)``'s, as far as ``serve`` uses it: Ctrl-C at the first wait."""

        def __init__(self) -> None:
            self.alive = True
            self.interrupted = False

        def is_alive(self) -> bool:
            return self.alive

        def wait_a_slice(self) -> None:
            # ``plate_page._wait_a_slice`` while this stub serves: the first wait is Ctrl-C.
            if not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt  # raised from the stub, never a signal (FM-44)

        def stop(self) -> None:
            self.alive = False

    built: dict[str, Any] = {}
    thread = Thread()

    def fake_serve(apps: dict[str, Any], **kwargs: Any) -> Thread:
        # What a browser's request for each route does: calls its factory, over the page.
        built.update({route: factory() for route, factory in apps.items()})
        return thread

    monkeypatch.setattr(pn, "serve", fake_serve)
    monkeypatch.setattr(plate_page, "_wait_a_slice", thread.wait_a_slice)
    monkeypatch.setattr("smc.cli._say", lambda text: None)
    monkeypatch.setattr(pn.state, "add_periodic_callback", lambda *a, **k: None)
    plate_page.serve(page, port=5099)

    assert list(built) == ["", "bench"]
    root, bench = built[""], built["bench"]
    labels = [button.label for button in root.select(pn.widgets.Button)]
    assert LABEL_CONNECT in labels
    # The bench has no *Run the recipe* any more, and the tool is not the bench.
    bench_labels = [button.label for button in bench.select(pn.widgets.Button)]
    assert RUN_THE_RECIPE not in bench_labels
    assert LABEL_CONNECT not in bench_labels
    assert "STOP" in labels
    assert "STOP" in bench_labels


# --- the next plate (#858) -------------------------------------------------------------------

DAY = date(2026, 12, 9)
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"


@pytest.fixture
def fixed_day(monkeypatch: pytest.MonkeyPatch) -> date:
    """The day the next plate's folder is named for, read once and never twice (D12)."""
    monkeypatch.setattr("smc.ui.controller._today", lambda: DAY)
    return DAY


@pytest.fixture
def recipe_page(tmp_path: Path) -> Iterator[PlatePage]:
    """``page``, with the two objectives of the recipe and a holder: the recipe runs to its first question."""
    opened: list[Microscope] = []
    profile = Profile.demo().model_copy(
        update={
            "recipe": RecipeSection(register_objective=TEN, scan_objective=FORTY),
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

    controller = PlatePage.closed(
        profile,
        tmp_path / "run.json",
        opener=opener,
        entry_points=[EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP)],
    )
    try:
        yield controller
    finally:
        controller.close()
        controller.release()
        for microscope in opened:
            microscope.close()


def finish(page: PlatePage) -> None:
    """Every step of the recipe started and ended done in the page's run document: the done screen."""
    for key in KEYS:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")


def press_new_plate(view: ToolView) -> None:
    """*Start a new plate* as a browser presses it: a click, which reaches a disabled button's handler too (FM-169)."""
    view.new_plate_button.clicks += 1


def test_the_done_screen_offers_start_a_new_plate_and_no_other_screen_does(
    page: PlatePage,
) -> None:
    connect(page)
    view = shown(page)
    assert not view.done_screen.visible
    ask(page, "focus-map", "focus-map")
    update(view)
    assert view.state is not None
    assert view.state.screen == "focus"
    assert not view.done_screen.visible

    finish(page)
    update(view)

    assert view.state.screen == "done"
    assert view.done_screen.visible
    assert view.new_plate_button.visible
    assert view.new_plate_button.label == LABEL_NEW_PLATE
    assert not view.new_plate_button.disabled
    assert view.new_plate_button.description is None
    # The one button of the other screens stays hidden on `done`; this one is the screen's own,
    # and in one place only of the layout (FM-174).
    assert not view.button.visible
    assert view.new_plate_button in view.done_screen.objects
    assert seen_buttons(view, LABEL_NEW_PLATE) == 1


def test_start_a_new_plate_makes_the_next_run_document_and_shows_the_plate_screen_with_no_well(
    recipe_page: PlatePage, tmp_path: Path, fixed_day: date
) -> None:
    page = recipe_page
    connect(page)
    page.choose_plate("24-well")
    page.select_text("A1")
    finish(page)
    old = page.run_doc
    before = old.read_bytes()
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "done"

    press_new_plate(view)
    assert page.join(WAIT_S), "the recipe did not stop at its question"
    view.tick()

    assert page.run_doc == tmp_path / "plate-2026-12-09-1" / "run.json"
    assert old.read_bytes() == before
    assert page.connected
    # The plate screen of the new plate, with its question on it, and no well chosen yet: the
    # press that follows is the plate's own, with the wells the operator taps (D6).
    assert view.state.screen == "plate"
    assert view.state.step == "plate-on"
    assert view.state.ask == "plate-on"
    assert visible_screens(view) == ["plate"]
    assert not view.done_screen.visible
    assert headline(view) == ASK_PLATE_ON.headline
    assert view.wells_line.object == "No well chosen yet."
    assert view.plate_select.value == "24-well"
    assert view.message.object == ""
    assert view.button.label == LABEL_PLATE_ON
    # What the page says it asked is what the document holds: one question, never answered.
    last = events(page)[-1]
    assert (last.kind, last.action) == ("asked", "ask plate-on")
    assert not [e for e in events(page) if e.kind == "answered"]
    # The next press, with a well tapped, goes on to the focus question of the map.
    view.on_tap(tap(view, "B2"))
    assert page.selection == ("B2",)


def test_start_a_new_plate_runs_the_recipe_once_when_the_stand_is_held_and_not_halted_and_never_otherwise(
    recipe_page: PlatePage, fixed_day: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = recipe_page
    runs: list[int] = []
    real_run = page.run_recipe

    def counted(*args: Any, **kwargs: Any) -> None:
        runs.append(1)
        real_run(*args, **kwargs)

    monkeypatch.setattr(page, "run_recipe", counted)
    finish(page)
    view = shown(page)

    # The stand closed: the first press of the new plate is *Connect the stand*, which posts the
    # question with the connect; nothing is run here.
    press_new_plate(view)
    assert runs == []
    assert page.run_doc.parent.name == "plate-2026-12-09-1"
    view.tick()
    assert view.button.label == LABEL_CONNECT

    # The stand held, the document new: one run, which stops at the plate's question.
    connect(page)
    finish(page)
    update(view)
    press_new_plate(view)
    assert page.join(WAIT_S)
    assert runs == [1]
    assert page.run_doc.parent.name == "plate-2026-12-09-2"

    # A stand that STOP halted: the question is not posted for the operator, who presses
    # Resume first; no activity starts.
    finish(page)
    update(view)
    page.stop()
    assert page.status().halted
    press_new_plate(view)
    assert runs == [1]
    assert page.run_doc.parent.name == "plate-2026-12-09-3"
    assert page.status().running is None
    page.resume()

    # A document that already holds a stamp is not posted to again.
    stamp(page, "started", "stand")
    view._post_the_question()
    assert runs == [1]


def test_a_new_plate_is_one_line_of_the_journal_and_the_question_smc_posts_none(
    recipe_page: PlatePage, fixed_day: date
) -> None:
    page = recipe_page
    connect(page)
    finish(page)
    view = shown(page)
    old = page.run_doc
    page.record_actions()

    press_new_plate(view)
    assert page.join(WAIT_S), "the recipe did not stop at its question"
    assert page.journal._flush(WAIT_S)

    def actions(run_doc: Path) -> list[str]:
        lines = read_journal(journal_path(run_doc)).lines
        return [line.action for line in lines if isinstance(line, ActionMade)]

    assert actions(old) == ["new-plate"]
    assert actions(page.run_doc) == []


@pytest.mark.parametrize("again", [False, True], ids=["go-on", "focus-again"])
def test_live_ended_for_a_press_that_waited_is_no_action_of_the_journal(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, again: bool
) -> None:
    connect(page)
    calls: list[int] = []
    if again:
        _ask_plane(page, "B3")
        view = shown(page)
        real = page.focus_first_again

        def focus_again() -> None:
            calls.append(1)
            real()

        monkeypatch.setattr(page, "focus_first_again", focus_again)
    else:
        ask(page, "focus-map", "focus-map")
        view = shown(page)
        lock(view)
        calls = spy_run_recipe(page, monkeypatch)
    page.record_actions()
    page.live(True)
    live_worker = page.session._worker
    assert live_worker is not None
    view.tick()

    (view.focus_again_button if again else view.button).clicks += 1
    deadline = time.monotonic() + WAIT_S
    while not calls:
        assert time.monotonic() < deadline, "the press was not carried out"
        view.tick()
        time.sleep(0.02)
    assert page.join(WAIT_S), "the activity did not end"
    # ``join`` waits for the latest worker alone, and Live's puts its line after the lock.
    live_worker.join(WAIT_S)
    assert not live_worker.is_alive(), "Live did not end"

    assert page.journal._flush(WAIT_S)
    lines = read_journal(journal_path(page.run_doc)).lines
    actions = [line for line in lines if isinstance(line, ActionMade)]
    # The tick ended Live, not the user: no *Live off*, which would have had no page.
    (live,) = [a for a in actions if a.action == "live"]
    assert live.what == {"on": True}
    assert [(a.action, a.page) for a in actions if a.action != "live"] == [
        ("focus-again" if again else "recipe", "tool")
    ]
    # How Live ended is still said, under the press that started it.
    assert live.id in [line.of for line in lines if isinstance(line, ActionEnded)]


def test_the_question_posted_at_a_new_plate_counts_as_a_press_of_the_new_document(
    recipe_page: PlatePage, fixed_day: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ``on_new_plate`` reads the new document before it posts the question: forgetting the
    # last document also forgets the press count, so a post made first would leave no count and
    # a refusal of the worker's (a click that stamps nothing) would never be told (FM-169).
    page = recipe_page
    connect(page)
    finish(page)
    view = shown(page)
    # The press as a worker that refuses it ends: it counts, writes nothing, starts nothing.
    monkeypatch.setattr(page, "run_recipe", lambda *args, **kwargs: None)

    press_new_plate(view)

    assert view._press == (0, page.activities_ended)


def test_the_question_is_not_posted_while_an_activity_goes_or_on_a_document_that_cannot_be_read(
    recipe_page: PlatePage, fixed_day: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = recipe_page
    runs: list[int] = []
    monkeypatch.setattr(page, "run_recipe", lambda *args, **kwargs: runs.append(1))
    connect(page)
    view = shown(page)
    view._post_the_question()
    assert runs == [1], (
        "the fresh document of a held, running-nothing stand is posted to"
    )

    # An activity goes (another tab's): the recipe's click would be refused by the worker.
    runs.clear()
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view._post_the_question()
    assert runs == []
    Slow.release.set()
    assert page.join(WAIT_S)

    # A document that is there and cannot be read reads as an empty one (FM-229): the recipe is
    # not run on it, whatever its text says.
    page.run_doc.write_text("{ this is not a run document", encoding="utf-8")
    assert page.session.document()[1] is not None
    view._post_the_question()
    assert runs == []


def test_a_stale_tab_pressing_start_a_new_plate_after_another_tab_did_makes_no_second_plate(
    recipe_page: PlatePage, tmp_path: Path, fixed_day: date
) -> None:
    page = recipe_page
    connect(page)
    finish(page)
    one, other = shown(page), shown(page)
    assert other.state is not None
    assert other.state.screen == "done"

    press_new_plate(one)
    assert page.join(WAIT_S)
    press_new_plate(other)

    assert page.run_doc == tmp_path / "plate-2026-12-09-1" / "run.json"
    assert not (tmp_path / "plate-2026-12-09-2").exists()
    # No line and no second plate: the tab draws where the page is.
    assert other.message.object == ""
    assert other.state.screen == "plate"
    assert not other.done_screen.visible


def test_start_a_new_plate_is_refused_while_an_activity_goes_with_the_sessions_words(
    page: PlatePage, tmp_path: Path, fixed_day: date
) -> None:
    connect(page)
    finish(page)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "done"
    assert view.new_plate_button.disabled
    assert view.new_plate_button.description == "slow is running"

    # A button drawn disabled still calls its handler (FM-169): the page says why, and nothing
    # is made, not the document and not its folder.
    press_new_plate(view)

    assert view.message.object == "slow is running"
    assert page.run_doc == tmp_path / "run.json"
    assert not (tmp_path / "plate-2026-12-09-1").exists()
    Slow.release.set()
    assert page.join(WAIT_S)
    view.tick()
    assert not view.new_plate_button.disabled


def test_a_second_tool_view_draws_the_new_plate_when_the_first_started_it(
    recipe_page: PlatePage, fixed_day: date
) -> None:
    # FM-151: the page holds the new document, and every tab draws it at its own tick.
    page = recipe_page
    connect(page)
    finish(page)
    one, other = shown(page), shown(page)

    press_new_plate(one)
    assert page.join(WAIT_S)
    other.tick()

    assert other.state is not None
    assert other.state.screen == "plate"
    assert other.state.ask == "plate-on"
    assert not other.done_screen.visible
    assert other._timeline is not None
    assert other._timeline.events[-1].kind == "asked"
    # The second tab draws the same card the first does, from the timeline's parts (FM-151).
    asked = events(page)[-1].ask
    assert asked is not None
    assert headline(other) == asked.headline
    one.tick()
    assert card_lines(other) == card_lines(one)


def test_a_tab_draws_a_new_plate_even_when_the_run_document_is_all_that_changed(
    page: PlatePage, fixed_day: date
) -> None:
    # No wells, captures, activity or recipe line differ between the last plate and the new one:
    # the document's own path is the one thing the tick compares (FM-145, FM-151).
    connect(page)
    finish(page)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "done"

    page.new_plate()
    view.tick()

    assert view.state.screen == "plate"
    assert view.state.step == "stand"
    assert visible_screens(view) == ["plate"]
    assert view._timeline is None


def test_a_view_forgets_the_last_plates_zoom_question_press_and_marks_when_the_document_changes(
    page: PlatePage, fixed_day: date
) -> None:
    connect(page)
    finish(page)
    view = shown(page)
    old = page.run_doc
    assert view._run_doc == old
    # What a view keeps of a document, set as the last plate left it.
    view._press = (999, page.activities_ended)
    view._drawn = ("old-step", "old-ask")
    view._focus_question = ("old-step", "old-ask")
    view._focus_frame = Frame(
        number=3,
        image=np.zeros((2, 2), dtype=np.uint8),
        bit_depth=8,
        exposure_ms=None,
        pixel_size_um=None,
        xy_um=None,
        taken_utc=datetime.now(timezone.utc),
        summary="the last plate's",
    )
    view._going_drew = True
    view._go_on_after_live = True
    view._imaged_drawn = 40
    view._imaged_fields = ((1.0, 2.0),)  # type: ignore[assignment]
    view._zoom_well = "C3"
    view._zoom_framed = "C3"
    view._unreadable = "run document: held"

    page.new_plate()
    # The refresh alone, not a tick: a tick redraws the screen and would put back some of what
    # the view forgot (``_drawn``, the marks), so a reset that is gone could not be seen.
    view.refresh()

    assert view._run_doc == page.run_doc != old
    assert view._press is None
    assert view._drawn is None
    assert view._focus_question is None
    assert view._focus_frame is None
    assert view._going_drew is False
    assert view._go_on_after_live is False
    assert view._imaged_drawn is None
    assert view._imaged_fields == ()
    assert view._zoom_well is None
    assert view._zoom_framed is None
    assert view._unreadable == ""


def test_the_last_plates_notes_are_not_drawn_when_the_next_plates_document_cannot_be_read(
    page: PlatePage, fixed_day: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §30.14 D79 (#988 item 8): the done screen's notes are state of a document. A new
    # plate whose document is held by a sync client or a scanner reads as unreadable, and the
    # refresh that follows keeps the notes as they are: so the forgetting must have emptied
    # them, or the last plate's lines would be drawn under the next plate's screen.
    _done_with_an_export(page)
    view = shown(page)
    assert view._done_notes, "the notes of the first plate were not read"
    assert view.done_notes.visible

    page.new_plate()
    held = RunDocument.new()
    monkeypatch.setattr(
        page.session, "document", lambda: (held, "held by another process")
    )
    view.refresh()

    assert view._run_doc == page.run_doc
    assert view._unreadable != ""
    assert view._done_notes == ()
    view.tick()
    assert view.done_notes.object == ""
    assert not view.done_notes.visible


def test_the_zoom_of_a_new_plate_starts_on_its_own_first_well_not_the_last_ones(
    page: PlatePage, fixed_day: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    page.select_text("B3")
    _placed(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    real_status = page.status
    stage: dict[str, tuple[float, float] | None] = {"xy": _centre(page, "B3")}
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real_status(), xy_um=stage["xy"])
    )
    view = shown(page)
    assert view.well_map.framed_well == "B3"

    # The next plate: its first well is C4, and the stage is over no well (off the plate).
    page.new_plate()
    page.select_text("C4")
    ask(page, "focus-map", "focus-map")
    stage["xy"] = None
    view.tick()

    assert view.state is not None
    assert view.state.screen == "focus"
    assert view.well_map.framed_well == "C4"


# --- a stand held before the recipe, a restart, a refusal (#892) ---------------------------


def press(view: ToolView) -> None:
    """The one button as a browser presses it: a click, which reaches a disabled button's handler too (FM-169)."""
    view.button.clicks += 1


def test_a_stand_held_before_the_recipe_says_begin_and_the_press_posts_the_question_and_answers_nothing(
    recipe_page: PlatePage,
) -> None:
    page = recipe_page
    connect(page)
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.step, view.state.ask) == (
        "plate",
        "stand",
        None,
    )
    assert view.button.label == LABEL_BEGIN
    assert view.button.visible
    assert not view.button.disabled
    # The card of a held stand with nothing stamped (m5 §30.15 D102): *Begin* is the one step,
    # and the why says that the recipe asks first and names every turn (D29).
    assert card_lines(view) == [
        BEGIN_HEADLINE,
        f'1. Press "{LABEL_BEGIN}"',
        f"Why: {BEGIN_WHY}",
    ]
    assert events(page) == []

    press(view)
    assert page.join(WAIT_S), "the recipe did not stop at its question"
    view.tick()

    # One press: the plate's question is posted, with the turns it names, and nothing is
    # answered: the operator reads them first (FM-14).
    last = events(page)[-1]
    assert (last.kind, last.action) == ("asked", "ask plate-on")
    assert not [e for e in events(page) if e.kind == "answered"]
    assert view.state.ask == "plate-on"
    assert view.button.label == LABEL_PLATE_ON
    # The card is the question's parts as the recipe wrote them (m5 §30.15 D99, D100): the
    # headline, the steps numbered, the press numbered last, the why that names the turns.
    assert last.ask is not None
    assert last.text == last.ask.sentence()
    lines = card_lines(view)
    assert lines[0] == ASK_PLATE_ON.headline == "Put the plate on the stage"
    assert lines[1:4] == [
        "1. Choose the plate in the list",
        "2. Put it on the stage with A1 at the back left",
        "3. Click the wells to scan on the map",
    ]
    assert lines[4] == f'4. Press "{LABEL_PLATE_ON}"'
    assert lines[5] == f"Why: {last.ask.why}"
    assert "every turn the recipe makes" in lines[5]
    # The button waits for the plate and the wells, and the press that follows answers.
    assert view.button.disabled
    page.choose_plate("96-well")
    page.select_text("B2")
    view.tick()
    assert not view.button.disabled
    press(view)
    assert page.join(WAIT_S), "the recipe did not end"
    assert ("answered", "plate-on") in [(e.kind, e.step) for e in events(page)]


def test_begin_posts_nothing_on_a_halted_stand_or_while_an_activity_goes(
    recipe_page: PlatePage,
) -> None:
    page = recipe_page
    connect(page)
    view = shown(page)

    # A halted stand: STOP is the operator's last word until Resume, and the press says so.
    page.stop()
    view.tick()
    assert view.button.label == LABEL_BEGIN
    assert view.button.disabled
    assert view.button.description == SCAN_HALTED
    press(view)
    assert view.message.object == SCAN_HALTED
    assert events(page) == []
    assert page.status().running is None
    page.resume()

    # Another activity goes: the press names it and runs nothing.
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.tick()
    assert view.button.disabled
    assert view.button.description == "slow is running"
    press(view)
    assert view.message.object == "slow is running"
    assert events(page) == []
    Slow.release.set()
    assert page.join(WAIT_S)


def test_a_tick_never_posts_the_question_on_its_own(
    recipe_page: PlatePage,
) -> None:
    # A tick that posted would stamp a run document with no press behind it, the expert's
    # bench session included, whenever a tool tab is open beside it (FM-145, FM-146).
    page = recipe_page
    connect(page)
    view, other = shown(page), shown(page)

    for _ in range(5):
        view.tick()
        other.tick()

    assert events(page) == []
    assert not page.run_doc.exists()
    assert page.status().running is None
    assert view.button.label == LABEL_BEGIN


def test_a_new_plate_on_a_halted_stand_says_begin_once_it_is_resumed(
    recipe_page: PlatePage, fixed_day: date
) -> None:
    page = recipe_page
    connect(page)
    finish(page)
    view = shown(page)
    page.stop()
    view.tick()

    # The question is not posted for a halted stand (D10), so the new plate's screen is the
    # held stand's with no stamp: *Begin*, which waits for Resume.
    press_new_plate(view)
    view.tick()
    assert events(page) == []
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("plate", "stand")
    assert view.button.label == LABEL_BEGIN
    assert view.button.disabled
    page.resume()
    view.tick()
    assert not view.button.disabled

    press(view)
    assert page.join(WAIT_S), "the recipe did not stop at its question"
    assert events(page)[-1].kind == "asked"
    assert not [e for e in events(page) if e.kind == "answered"]


def test_a_restarted_process_reads_a_live_of_the_bench_as_an_activity_not_as_the_recipes_worker(
    page: PlatePage,
) -> None:
    # The service restarted in the middle of the step ``register`` and the operator started
    # Live on the bench: no worker runs, since this process never pressed *Run the recipe*.
    # The activity's name is shared by the worker's actions and the expert's tools (FM-321).
    connect(page)
    reach(page, "register")
    stamp(page, "started", "register")
    assert page.status().recipe is None
    page.live(True)
    view = shown(page)
    assert page.is_live

    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "register")
    assert view.state.blocked == "live is running"
    assert visible_screens(view) == ["ended"]
    assert view.button.visible
    assert view.button.label == LABEL_TRY_AGAIN
    assert view.button.disabled
    assert view.button.description == "live is running"
    before = events(page)
    press(view)
    assert view.message.object == "live is running"
    assert events(page) == before
    page.live(False)
    settle(page)


def test_the_press_that_waited_for_live_does_not_say_the_status_of_before_the_run(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A press that found Live going runs the recipe at the first tick that finds nothing
    # going. The tick read its status before that run: a worker that refuses and has ended
    # by the time the run returns would be reported with the line an earlier press left, and
    # the press forgotten, so that the refusal's own words were never said (D31).
    connect(page)
    ask(page, "focus-map", "focus-map", "Focus on the cells in B2.")
    document = json.loads(page.run_doc.read_text(encoding="utf-8"))
    document["recipe"]["version"] = PLATE_TO_NIS.version - 1
    page.run_doc.write_text(json.dumps(document), encoding="utf-8")
    view = shown(page)
    earlier = RecipeLine(
        recipe=PLATE_TO_NIS.title,
        step=3,
        steps=len(KEYS),
        title="An earlier step",
        text="Step 3 of 14, An earlier step: the line an earlier press left",
        asking=False,
    )
    real_status = page.status
    left = {"patched": 1}

    def status() -> Any:
        real = real_status()
        if left["patched"]:
            left["patched"] -= 1
            return dataclasses.replace(real, recipe=earlier)
        return real

    real_run = page.run_recipe

    def run_and_join(*args: Any, **kwargs: Any) -> None:
        real_run(*args, **kwargs)
        assert page.join(WAIT_S), "the recipe did not end"

    monkeypatch.setattr(page, "run_recipe", run_and_join)
    # What a press that found Live going leaves (``on_button``, D6): the next tick runs.
    view._go_on_after_live = True
    monkeypatch.setattr(page, "status", status)

    view.tick()

    assert view.message.object != earlier.text
    assert view._press is not None, "the press is still recorded: the next tick says it"
    view.tick()

    assert "this run document holds the timeline of plate-to-nis v" in (
        view.message.object
    )
    assert view._press is None
    # Said once: the next tick does not say it again over a word of the operator's.
    view.message.object = "something else"
    view.tick()
    assert view.message.object == "something else"


def test_the_begin_press_posts_through_the_one_helper_and_not_through_the_recipes_run(
    recipe_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D29: the one place that posts a question on a fresh document is `_post_the_question`.
    # A press that fell to the recipe's run would act the same on a readable document, so
    # the call itself is what is pinned (the adversarial review of #892).
    page = recipe_page
    connect(page)
    view = shown(page)
    posted: list[bool] = []
    real_post = view._post_the_question

    def post() -> None:
        posted.append(True)
        real_post()

    monkeypatch.setattr(view, "_post_the_question", post)

    assert view.button.label == LABEL_BEGIN
    press(view)
    assert page.join(WAIT_S), "the recipe did not stop at its question"

    assert posted == [True]
    assert events(page)[-1].kind == "asked"


def test_a_begin_press_on_a_run_document_that_cannot_be_read_says_why_and_writes_nothing(
    recipe_page: PlatePage,
) -> None:
    # A document a sync client holds, or a hand-edit left unparsable, reads as an empty one,
    # whose first screen says *Begin*. Before Begin the press ran the recipe, whose refusal
    # said why on the warning line; the press that posts nothing must say it too, not leave
    # the reason to the note under the button alone (FM-311, FM-229).
    page = recipe_page
    connect(page)
    page.run_doc.write_text("{ not json", encoding="utf-8")
    view = shown(page)
    assert view.button.label == LABEL_BEGIN
    assert not view.button.disabled

    press(view)

    assert view.message.object.startswith("run document: ")
    assert "not valid JSON" in view.message.object
    assert page.run_doc.read_text(encoding="utf-8") == "{ not json"
    assert page.status().running is None
    # The line is kept by the guard, as the line of any handler that refuses and returns.
    view.tick()
    assert view.message.object.startswith("run document: ")


def test_a_connect_the_recipe_could_not_make_is_said_line_for_line(
    tmp_path: Path,
) -> None:
    # #1102: the operator has no terminal, and a block of commands to paste must be on the
    # page line for line, not joined into one line that runs nothing.
    def refusing() -> Microscope:
        raise CoreError("MTB STUCK: paste these lines:\n$a | Stop-Service\n$a | x")

    page = PlatePage.closed(_recipe_profile(), tmp_path / "run.json", opener=refusing)
    try:
        view = shown(page)
        press(view)
        assert page.join(WAIT_S), "the connect did not end"
        view.tick()

        assert view.message.object.endswith(
            "connect: CoreError: MTB STUCK: paste these lines:\n"
            "$a | Stop-Service\n"
            "$a | x"
        ), view.message.object
        assert view.message.styles["white-space"] == "pre-wrap"
        # the ``<pre>`` in the shadow root follows the sheet, not the host's style (#252).
        assert "white-space: pre-wrap" in view.message.stylesheets[0]
    finally:
        page.close()
        page.release()


def test_a_stand_that_failed_to_connect_still_offers_connect_and_says_the_step_failed(
    page: PlatePage,
) -> None:
    # A stand that lacks nothing and did not connect is not held: its retry is a connect that
    # may work, and the lead must not tell the operator that the tool cannot run here (the
    # adversarial review of #892; the card and the lead of a stand that lacks are m5 §35 D6's).
    stamp(page, "started", "stand")
    stamp(
        page,
        "ended",
        "stand",
        how="failed",
        text="connect: RuntimeError: the Micro-Manager server does not answer",
    )
    view = shown(page)

    assert not page.connected
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "stand")
    assert view.state.label == LABEL_CONNECT
    assert view.button.visible
    assert view.button.label == LABEL_CONNECT
    assert view.lead.object == "This step did not finish."


# --- the wells' mosaics on the right half (m5 §30.11 D43 to D48, #927) --------------------------
#
# The builder is the unit tests' (``test_well_mosaic.py``): two wells of four overlapping fields,
# the camera turned 30 degrees and mirrored. The page's ``mosaics()`` is a spy over a holder the
# test changes (the session builds it in ``test_stand_session_mosaics.py``).


class _Held:
    """What ``page.mosaics()`` answers; a test replaces ``builder`` to change it."""

    builder: WellMosaics | None = None


def hold_mosaics(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> _Held:
    held = _Held()
    monkeypatch.setattr(page, "mosaics", lambda: held.builder)
    return held


def _scan(
    page: PlatePage,
    wells: tuple[str, ...] = ("B2", "B3"),
    rows_um: tuple[float, ...] = (0.0,),
) -> tuple[WellMosaics, ScanPlanResult]:
    """A builder over the plan, with no frame yet, writing into the page's own run folder (never the working directory)."""
    plan = _mosaic_plan(wells=wells, rows_um=rows_um)
    return WellMosaics(page.run_doc.parent, plan, max_px=400), plan


def _fields_of(plan: ScanPlanResult, well: str) -> list[str]:
    return [f.name for f in plan.fields if f.well == well]


def _put(builder: WellMosaics, plan: ScanPlanResult, *names: str) -> None:
    for name in names:
        builder.put(_mosaic_shown(plan, name))


def _write_frames(page: PlatePage, plan: ScanPlanResult) -> None:
    """The files the frames name, under the page's run folder, each a 60 x 80 uint16 gradient."""
    gradient = np.arange(MOSAIC_SHAPE[0] * MOSAIC_SHAPE[1], dtype=np.uint16).reshape(
        MOSAIC_SHAPE
    )
    for field in plan.fields:
        path = (
            page.run_doc.parent
            / "scan"
            / MOSAIC_TOKEN
            / field.well
            / f"{field.name}.tif"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        tifffile.imwrite(path, gradient)


def _drawn(view: ToolView) -> np.ndarray:
    """The picture the image view holds now."""
    return np.asarray(view.image_view.source.data["image"][0])


def _title(view: ToolView) -> str:
    return str(view.image_view.figure.title.text)


def _note(view: ToolView) -> str:
    """The line under the image's title: the camera's tilt in the *Well* view, else nothing."""
    return str(view.image_view.note_title.text)


#: The note of the builders of this module, whose camera is turned 30 degrees (and mirrored):
#: written out, never read back from the page's own constant (FM-124).
TILT_30 = (
    "Camera 30.0° off the stage's axes: each frame is turned back, so its edges tilt"
)


def _show_calls(
    view: ToolView, monkeypatch: pytest.MonkeyPatch
) -> list[dict[str, Any]]:
    """Every call of the image view's ``show``, with its keywords, as the real one goes on."""
    calls: list[dict[str, Any]] = []
    real = view.image_view.show

    def spy(image: Any, **kwargs: Any) -> None:
        calls.append({"shape": image.shape, **kwargs})
        real(image, **kwargs)

    monkeypatch.setattr(view.image_view, "show", spy)
    return calls


def _focus_view(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> tuple[ToolView, _Held]:
    """The focus screen of a connected stand, with the page's mosaics held (none yet)."""
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    return shown(page), held


def _choose_well_view(view: ToolView) -> None:
    """The operator presses *Well* on the radio."""
    view.right_view.value = WELL_VIEW


def test_the_right_view_and_the_well_select_show_on_focus_and_going_only_with_a_mosaic(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    # With no mosaic the bar is as it was: nothing of the well is offered.
    assert (view.right_view.visible, view.mosaic_well.visible) == (False, False)
    assert view.mosaic_back.visible is False
    assert view.right_view.options == list(RIGHT_VIEWS)
    assert RIGHT_VIEWS == ("Frames", "Well")

    # The scan builds one: the two views are offered, on *Frames*, with no list of wells yet.
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, "B2_0000")
    view.tick()
    assert view.right_view.visible
    assert view.right_view.value == FRAMES_VIEW
    assert view.mosaic_well.visible is False

    # *Well* with one well: no list. With a second well imaged the list offers both, the one
    # imaged says so, and the view stays on the well it follows.
    _choose_well_view(view)
    assert view.mosaic_well.visible is False
    _put(builder, plan, *_fields_of(plan, "B2")[1:], "B3_0000")
    view.tick()
    assert view.mosaic_well.visible
    assert view.mosaic_well.options == {"B2": "B2", "B3 (imaging)": "B3"}
    assert view.mosaic_well.value == "B3"
    assert view.mosaic_back.visible is False


def test_the_right_view_is_hidden_on_the_plate_screen_even_with_a_mosaic(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    builder, plan = _scan(page)
    _put(builder, plan, "B2_0000")
    held.builder = builder

    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "plate"
    assert (view.right_view.visible, view.mosaic_well.visible) == (False, False)


def test_the_going_screen_offers_the_two_views_too(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    builder, plan = _scan(page)
    _put(builder, plan, "B2_0000")
    held.builder = builder
    going(page, monkeypatch)

    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "going"
    assert view.right_view.visible


@pytest.mark.parametrize(
    "flips",
    [MapFlips(), MapFlips(x=True), MapFlips(y=True), MapFlips(True, True)],
    ids=["none", "x", "y", "both"],
)
def test_the_well_view_draws_the_picture_flipped_as_the_maps_with_its_red_boxes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, flips: MapFlips
) -> None:
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    real_view = page.view
    monkeypatch.setattr(
        page, "view", lambda: dataclasses.replace(real_view(), facing=flips)
    )
    ask(page, "focus-map", "focus-map")
    builder, plan = _scan(page)
    # B2 lacks its third field (a failed one); B3 has all four.
    _put(builder, plan, "B2_0000", "B2_0001", "B2_0003", *_fields_of(plan, "B3"))
    assert builder.finish("done", page.run_doc) == ()
    held.builder = builder
    view = shown(page)

    _choose_well_view(view)

    picture = builder.picture("B2")
    assert picture is not None
    expected = picture.grey
    if flips.x:
        expected = expected[:, ::-1]
    if flips.y:
        expected = expected[::-1, :]
    assert np.array_equal(_drawn(view), expected)
    assert view.image_view.source.data["dw"] == [
        picture.canvas.width_px * picture.canvas.um_per_px
    ]
    assert _title(view) == (
        "B2: 3 of 4 fields; 1 missing, outlined in red; click a field to open its frame"
    )
    assert _note(view) == TILT_30
    data = view.image_view.boxes_source.data
    assert data["colour"] == [MISSING_COLOUR]
    assert data["text"] == ["2"]
    # The box is the missing field's footprint on the drawn picture, in micrometres.
    (box,) = missing_boxes(picture, flips)
    scale = picture.canvas.um_per_px
    assert (data["left"], data["right"]) == ([box.col0 * scale], [box.col1 * scale])
    assert (data["top"], data["bottom"]) == ([box.row0 * scale], [box.row1 * scale])
    assert box.col1 > box.col0
    assert box.row1 > box.row0


def test_a_well_read_back_from_its_record_says_how_many_fields_are_missing_and_outlines_none(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A service restarted after the map has no plan: the record knows how many fields are
    # missing and not where, so the title says the count and does not claim an outline.
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    _put(builder, plan, "B2_0000", "B2_0001", "B2_0003")
    builder.finish("done", page.run_doc)
    restored = WellMosaics.from_records(
        page.run_doc.parent, RunDocument.load(page.run_doc).mosaics
    )
    held.builder = restored
    view.tick()

    _choose_well_view(view)

    # The camera's matrix is the record's own: the restored picture says the same of it (#1048).
    assert _title(view) == (
        "B2: 3 of 4 fields; 1 missing; click a field to open its frame"
    )
    assert _note(view) == TILT_30
    assert view.image_view.boxes_source.data["colour"] == []


def test_a_well_with_no_missing_field_is_drawn_with_no_red_box_and_none_in_its_title(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    _put(builder, plan, *_fields_of(plan, "B2"))
    builder.finish("done", page.run_doc)
    held.builder = builder
    view.tick()

    _choose_well_view(view)

    assert view.image_view.boxes_source.data["colour"] == []
    assert _title(view) == "B2: 4 of 4 fields; click a field to open its frame"


def test_the_view_switches_to_the_well_once_when_the_maps_scan_ends_on_the_zooms_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    page.select_text("B2, B3")
    held = hold_mosaics(page, monkeypatch)
    _placed(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    # The stage is over B3 when the scan ends: the zoom is on B3.
    real_status = page.status
    monkeypatch.setattr(
        page,
        "status",
        lambda: dataclasses.replace(real_status(), xy_um=_centre(page, "B3")),
    )
    view = shown(page)
    assert view._zoom_well == "B3"
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, *_fields_of(plan, "B2"), "B3_0000")
    view.tick()

    # During the scan the view stays on what the operator chose: the frames.
    assert view.right_view.value == FRAMES_VIEW
    builder.finish("done", page.run_doc)
    view.tick()

    assert view.right_view.value == WELL_VIEW
    assert _title(view).startswith("B3: 1 of 4 fields; 3 missing, outlined in red")
    assert view.mosaic_well.value == "B3"

    # Once: the operator goes back to the frames, and the next ticks leave them there.
    view.right_view.value = FRAMES_VIEW
    view.tick()
    view.tick()
    assert view.right_view.value == FRAMES_VIEW
    # A scan of its own (a resume after a STOP) is another run of the builder: it switches again.
    again, plan = _scan(page)
    held.builder = again
    _put(again, plan, "B2_0000")
    view.tick()
    assert view.right_view.value == FRAMES_VIEW
    again.finish("done", page.run_doc)
    view.tick()
    assert view.right_view.value == WELL_VIEW


def test_the_switch_goes_to_the_first_scanned_well_when_the_zoom_has_no_picture(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    assert view._zoom_well is None
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, "B3_0000")
    view.tick()
    _put(builder, plan, "B2_0000")
    view.tick()
    builder.finish("done", page.run_doc)
    view.tick()

    assert builder.wells() == ("B3", "B2")
    assert view.right_view.value == WELL_VIEW
    assert view.mosaic_well.value == "B3"


def test_a_view_opened_after_the_scan_ended_shows_the_frames_and_offers_the_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    builder, plan = _scan(page)
    _put(builder, plan, *_fields_of(plan, "B2"))
    builder.finish("done", page.run_doc)
    held.builder = builder
    ask(page, "focus-map", "focus-map")

    view = shown(page)
    view.tick()

    assert view.right_view.visible
    assert view.right_view.value == FRAMES_VIEW
    assert _title(view) == NO_FRAME_YET


def test_a_scan_that_ended_stopped_or_with_no_frame_does_not_switch(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    held.builder = builder
    view.tick()
    # Running with no frame yet: the views are offered, the well has no picture to show.
    assert view.right_view.visible
    builder.finish("done", page.run_doc)
    view.tick()
    assert view.right_view.visible is False
    assert view.right_view.value == FRAMES_VIEW

    stopped, plan = _scan(page)
    held.builder = stopped
    _put(stopped, plan, "B2_0000")
    view.tick()
    stopped.finish("stopped", page.run_doc)
    view.tick()
    assert view.right_view.value == FRAMES_VIEW
    assert view.right_view.visible


def test_live_switches_back_to_the_frames(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    lives: list[bool] = []
    monkeypatch.setattr(page, "live", lives.append)
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, "B2_0000")
    view.tick()
    _choose_well_view(view)
    assert view._right == "well"

    view.live_button.clicks += 1

    assert lives == [True]
    assert view._right == "frames"
    assert view.right_view.value == FRAMES_VIEW
    # No frame was drawn yet: the screen's words, not the well.
    assert _title(view) == NO_FRAME_YET


def test_a_refused_live_leaves_the_view_where_it_was(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, "B2_0000")
    view.tick()
    _choose_well_view(view)

    def refuse(on: bool) -> None:
        raise RuntimeError("scan is running")

    monkeypatch.setattr(page, "live", refuse)
    view.live_button.clicks += 1

    assert view.message.object == "scan is running"
    assert view._right == "well"
    assert view.right_view.value == WELL_VIEW


def test_the_well_is_drawn_again_only_when_its_count_changed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, "B2_0000", "B2_0001")
    view.tick()
    _choose_well_view(view)
    calls = _show_calls(view, monkeypatch)

    # Nothing changed: no picture is sent, at any number of ticks.
    view.tick()
    view.tick()
    assert calls == []

    # A frame arrives: one picture, at the live stride while the well is imaged.
    _put(builder, plan, "B2_0002")
    view.tick()
    view.tick()
    assert len(calls) == 1
    assert calls[0]["max_side_px"] == LIVE_MAX_SIDE_PX
    assert calls[0]["bit_depth"] == 8
    assert _title(view).startswith("B2 (imaging): 3 of 4 fields")

    # The scan ends: the well is finished, sent whole, once.
    _put(builder, plan, "B2_0003")
    builder.finish("done", page.run_doc)
    view.tick()
    view.tick()
    assert len(calls) == 2
    assert calls[1]["max_side_px"] == STILL_MAX_SIDE_PX
    assert _title(view).startswith("B2: 4 of 4 fields")


def test_a_second_builder_with_the_same_count_is_drawn_again(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    first, plan = _scan(page)
    held.builder = first
    _put(first, plan, "B2_0000")
    view.tick()
    _choose_well_view(view)
    calls = _show_calls(view, monkeypatch)

    # The resume's builder holds one field of B2 too: the picture is another run's, so it is drawn.
    second, plan = _scan(page)
    held.builder = second
    _put(second, plan, "B2_0000")
    view.tick()

    assert len(calls) == 1


def test_the_well_follows_the_well_imaged_until_the_operator_chooses_one_and_holds_it(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, *_fields_of(plan, "B2")[:2])
    view.tick()
    _choose_well_view(view)
    assert view.mosaic_well.value == "B2"

    # The scan goes on to B3: the view follows it, as it has not been told otherwise.
    _put(builder, plan, *_fields_of(plan, "B2")[2:], "B3_0000")
    view.tick()
    assert view.mosaic_well.value == "B3"
    assert _title(view).startswith("B3 (imaging): 1 of 4 fields")

    # The operator chooses B2: the choice holds while B3 goes on.
    view.mosaic_well.value = "B2"
    assert _title(view).startswith("B2: 4 of 4 fields")
    _put(builder, plan, "B3_0001")
    view.tick()
    assert view.mosaic_well.value == "B2"
    assert _title(view).startswith("B2: 4 of 4 fields")

    # The next scan is another run of the builder: the choice is over, the imaged well is followed.
    again, plan = _scan(page)
    held.builder = again
    _put(again, plan, "B2_0000")
    view.tick()
    assert view.mosaic_well.value == "B2"
    _put(again, plan, *_fields_of(plan, "B2")[1:], "B3_0000")
    view.tick()
    assert view.mosaic_well.value == "B3"


def test_the_select_is_written_only_when_its_wells_changed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, "B2_0000", "B3_0000")
    view.tick()
    _choose_well_view(view)
    written: list[dict[str, str]] = []
    view.mosaic_well.param.watch(lambda event: written.append(event.new), "options")

    view.tick()
    view.tick()
    assert written == []

    _put(builder, plan, "B2_0001")
    view.tick()
    # The imaged well is B2 again (a frame of B2 after B3's: the scan returned, a resume's order).
    builder.finish("done", page.run_doc)
    view.tick()
    assert written[-1] == {"B2": "B2", "B3": "B3"}


def test_the_frame_tick_draws_no_frame_over_the_well_and_the_frames_come_back_by_the_same_rule(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    number = hold_frames(page, monkeypatch)
    held = hold_mosaics(page, monkeypatch)
    going(page, monkeypatch)
    view = shown(page)
    number[0] = 8
    view.frame_tick()
    assert _title(view).startswith("frame 8")
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, "B2_0000")
    view.tick()
    _choose_well_view(view)
    well_title = _title(view)
    seen = view._seen_frame

    # A frame taken while the operator looks at the well is not drawn over it, and not forgotten.
    number[0] = 9
    view.frame_tick()
    assert _title(view) == well_title
    assert view._seen_frame == seen

    # Back on the frames: the one that was drawn is there, and the newer one comes at the tick.
    view.right_view.value = FRAMES_VIEW
    assert _title(view).startswith("frame 8")
    view.frame_tick()
    assert _title(view).startswith("frame 9")


def test_the_well_stays_on_the_right_across_the_recipes_next_screens(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D46: the switch does not move the screen. After the map the recipe turns to the 40x
    # objective (going) and asks for its focus (focus): the well is still what the right half shows
    # until the operator chooses the frames, which then say what the question says.
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    reach(page, "map")
    stamp(page, "started", "map")
    real_status = page.status
    running: list[str | None] = [RUN_THE_RECIPE]
    monkeypatch.setattr(
        page,
        "status",
        lambda: dataclasses.replace(real_status(), running=running[0]),
    )
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "going"
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, *_fields_of(plan, "B2"))
    view.tick()
    builder.finish("done", page.run_doc)
    view.tick()
    assert view.right_view.value == WELL_VIEW
    well_title = _title(view)

    # The map ends, the recipe turns to the scan objective, and asks for its focus.
    stamp(page, "ended", "map", how="done")
    stamp(page, "started", "scan-objective")
    stamp(page, "ended", "scan-objective", how="done")
    _asks_at(page, "focus-scan", "focus-scan", "Do it.")
    view.tick()
    assert view.state.screen == "going"
    assert _title(view) == well_title
    running[0] = None
    update(view)
    assert (view.state.screen, view.state.ask) == ("focus", "focus-scan")
    assert _title(view) == well_title
    assert view.right_view.value == WELL_VIEW

    view.right_view.value = FRAMES_VIEW
    assert _title(view) == NO_FRAME_YET


@pytest.mark.parametrize(
    "flips",
    [MapFlips(), MapFlips(x=True), MapFlips(y=True), MapFlips(True, True)],
    ids=["none", "x", "y", "both"],
)
def test_a_click_on_a_field_opens_its_frame_whole_and_back_draws_the_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, flips: MapFlips
) -> None:
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    real_view = page.view
    monkeypatch.setattr(
        page, "view", lambda: dataclasses.replace(real_view(), facing=flips)
    )
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    # Two rows of fields, one each side of the well's middle line: a click that forgot the
    # vertical flip lands on the other row's field, where a field on the line would not tell.
    builder, plan = _scan(page, rows_um=(-500.0, 500.0))
    _write_frames(page, plan)
    _put(builder, plan, *_fields_of(plan, "B2"))
    builder.finish("done", page.run_doc)
    held.builder = builder
    view.tick()
    _choose_well_view(view)
    well_title = _title(view)
    picture = builder.picture("B2")
    assert picture is not None
    well_shape = _drawn(view).shape
    field = next(f for f in plan.fields if f.name == "B2_0005")
    # The click's data point on the picture as drawn: the canvas's pixel times its scale, from
    # the top left of the picture, flipped as the maps are (the field is not at the centre of the
    # well, so that a click that forgot the flips lands on another field or on none).
    canvas = picture.canvas
    x = field.x_um - canvas.x_min_um
    y = canvas.y_max_um - field.y_um
    if flips.x:
        x = canvas.width_px * canvas.um_per_px - x
    if flips.y:
        y = canvas.height_px * canvas.um_per_px - y

    view.image_view.figure._trigger_event(
        Tap(view.image_view.figure, x=x, y=y, sx=0, sy=0)
    )

    assert _title(view) == (
        "B2_0005 at full resolution: 80 x 60 uint16; Back to the well returns"
    )
    assert _drawn(view).shape == MOSAIC_SHAPE
    assert view.image_view.boxes_source.data["colour"] == []
    # A frame of the camera, in its pixels (5 um from the matrix), not the picture's scale.
    assert view.image_view.source.data["dw"] == [MOSAIC_SHAPE[1] * 5.0]
    assert view._right == "field"
    assert view.mosaic_back.visible
    # The tick does not draw the well over the field while it is open.
    view.tick()
    assert _title(view).startswith("B2_0005 at full resolution")

    view.mosaic_back.clicks += 1

    assert _title(view) == well_title
    assert _drawn(view).shape == well_shape
    assert view._right == "well"
    assert not view.mosaic_back.visible


@pytest.mark.parametrize(
    ("rows", "columns", "sent"),
    [
        # Above the live stride (1024) and below the still one (2048): sent whole, as the title says.
        (1100, 1300, (1100, 1300)),
        # Above the still stride: strided by 2, and the title still names the frame's own size.
        (2200, 2300, (1100, 1150)),
    ],
    ids=["a-1412-px-class-frame", "a-frame-over-2048"],
)
def test_a_field_opened_at_full_resolution_is_sent_at_the_stills_stride_not_the_lives(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    rows: int,
    columns: int,
    sent: tuple[int, int],
) -> None:
    # D43: a real camera's frame (a Prime 95B's is 1412 px) is sent whole to a zoom that reaches
    # the camera's own pixels; the tests above use 60 x 80 frames, which no stride touches.
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    _write_frames(page, plan)
    big = np.zeros((rows, columns), dtype=np.uint16)
    path = page.run_doc.parent / "scan" / MOSAIC_TOKEN / "B2" / "B2_0001.tif"
    tifffile.imwrite(path, big)
    _put(builder, plan, *_fields_of(plan, "B2"))
    builder.finish("done", page.run_doc)
    held.builder = builder
    view.tick()
    _choose_well_view(view)
    picture = builder.picture("B2")
    assert picture is not None
    field = next(f for f in plan.fields if f.name == "B2_0001")
    x = field.x_um - picture.canvas.x_min_um
    y = picture.canvas.y_max_um - field.y_um

    view.image_view.figure._trigger_event(
        Tap(view.image_view.figure, x=x, y=y, sx=0, sy=0)
    )

    assert _title(view).startswith(
        f"B2_0001 at full resolution: {columns} x {rows} uint16"
    )
    assert _drawn(view).shape == sent


def test_choosing_a_well_from_a_field_is_the_way_back_too(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    _write_frames(page, plan)
    _put(builder, plan, *_fields_of(plan, "B2"), *_fields_of(plan, "B3"))
    builder.finish("done", page.run_doc)
    held.builder = builder
    view.tick()
    _choose_well_view(view)
    picture = builder.picture("B2")
    assert picture is not None
    field = next(f for f in plan.fields if f.name == "B2_0002")
    view.on_mosaic_tap(
        field.x_um - picture.canvas.x_min_um, picture.canvas.y_max_um - field.y_um
    )
    assert view._right == "field"

    view.mosaic_well.value = "B3"

    assert view._right == "well"
    assert _title(view).startswith("B3: 4 of 4 fields")
    assert not view.mosaic_back.visible


@pytest.mark.parametrize(
    ("rotation_deg", "mirrored", "said"),
    [
        (0.0, False, None),
        (180.0, False, None),
        (-90.0, True, None),
        (0.4, False, None),
        (0.49, False, None),
        (0.51, False, "0.5°"),
        (0.6, False, "0.6°"),
        # The Ti2-E's kept calibration of 2026-12-07 (#1048): the owner saw tilted tiles.
        (177.53, False, "2.5°"),
        (30.0, True, "30.0°"),
    ],
)
def test_the_well_has_a_note_under_its_title_when_the_camera_is_turned_off_the_axes_and_none_otherwise(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    rotation_deg: float,
    mirrored: bool,
    said: str | None,
) -> None:
    view, held = _focus_view(page, monkeypatch)
    plan = _mosaic_plan(matrix=_mosaic_camera(rotation_deg, mirrored))
    builder = WellMosaics(page.run_doc.parent, plan, max_px=400)
    _put(builder, plan, *_fields_of(plan, "B2"))
    builder.finish("done", page.run_doc)
    held.builder = builder
    view.tick()

    _choose_well_view(view)

    assert _title(view) == "B2: 4 of 4 fields; click a field to open its frame"
    if said is None:
        assert _note(view) == ""
    else:
        assert _note(view) == (
            f"Camera {said} off the stage's axes: each frame is turned back, so its "
            "edges tilt"
        )


@pytest.mark.parametrize("tilt_deg", [0.5, -0.5])
def test_a_tilt_of_exactly_the_threshold_has_the_note_on_either_side_of_the_axis(
    monkeypatch: pytest.MonkeyPatch, tilt_deg: float
) -> None:
    # A real matrix never lands on 0.5 exactly: the boundary is the page's own, half a degree
    # inclusive, as the docs say.
    monkeypatch.setattr(tool_page_mod, "frame_tilt_deg", lambda matrix: tilt_deg)

    assert tool_page_mod._mosaic_note(_picture_with(UPRIGHT)) == (
        "Camera 0.5° off the stage's axes: each frame is turned back, so its edges tilt"
    )


@pytest.mark.parametrize(
    "matrix",
    [
        ((float("nan"), 0.0), (float("nan"), 1.0)),
        ((1.0, float("nan")), (0.0, 1.0)),
        ((float("inf"), 0.0), (0.0, 1.0)),
        ((0.0, 1.0), (0.0, 1.0)),
    ],
    ids=["nan column", "nan second column", "inf", "zero column"],
)
def test_a_matrix_that_cannot_say_gives_no_note_and_never_the_word_nan(
    matrix: Matrix2,
) -> None:
    # A hand-edited run document can carry any matrix (FM-125): unknown beats guessed.
    assert tool_page_mod._mosaic_note(_picture_with(matrix)) == ""


def _picture_with(matrix: Matrix2) -> WellPicture:
    """A picture of no pixel worth drawing, whose camera is ``matrix``: only the title reads it."""
    return WellPicture(
        well="B2",
        grey=np.zeros((1, 1), dtype=np.uint8),
        canvas=Canvas(
            x_min_um=0.0, y_max_um=0.0, um_per_px=1.0, width_px=1, height_px=1
        ),
        placed=4,
        planned=4,
        missing=(),
        imaging=False,
        matrix_um_per_px=matrix,
        image_shape_px=(1, 1),
    )


def test_the_note_is_there_while_the_well_is_imaged_and_leaves_a_field_and_the_frames_alone(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The note is about the camera, so it is there from the first frame, and it changes no pixel.
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    _put(builder, plan, "B2_0000", "B2_0001")
    held.builder = builder
    view.tick()

    _choose_well_view(view)

    assert _title(view) == "B2 (imaging): 2 of 4 fields"
    assert _note(view) == TILT_30
    picture = builder.picture("B2")
    assert picture is not None
    assert np.array_equal(_drawn(view), drawn_grey(picture, view._flips()))
    # The frames of the scan are not the well's: the note is the well's alone.
    view.right_view.value = FRAMES_VIEW
    view.tick()
    assert _note(view) == ""
    _choose_well_view(view)
    assert _note(view) == TILT_30


def test_a_click_off_every_field_or_on_an_unreadable_file_changes_no_picture(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    _write_frames(page, plan)
    _put(builder, plan, *_fields_of(plan, "B2"))
    builder.finish("done", page.run_doc)
    held.builder = builder
    view.tick()
    _choose_well_view(view)
    picture = builder.picture("B2")
    assert picture is not None
    before = _drawn(view).copy()
    well_title = _title(view)

    # A corner of the canvas: no field there. The sentence goes on the counts' line and the
    # camera's note stays the second (#1048).
    view.on_mosaic_tap(1.0, 1.0)
    assert _title(view) == f"{well_title}; {MOSAIC_NO_FIELD}"
    assert _note(view) == TILT_30
    assert np.array_equal(_drawn(view), before)
    assert view._right == "well"
    assert not view.mosaic_back.visible

    # A field whose file is gone: the system's words, with no path of this PC (FM-50).
    field = next(f for f in plan.fields if f.name == "B2_0001")
    x = field.x_um - picture.canvas.x_min_um
    y = picture.canvas.y_max_um - field.y_um
    gone = page.run_doc.parent / "scan" / MOSAIC_TOKEN / "B2" / "B2_0001.tif"
    gone.unlink()
    view.on_mosaic_tap(x, y)
    assert _title(view).startswith(f"{well_title}; B2_0001: ")
    assert _note(view) == TILT_30
    assert str(page.run_doc.parent) not in _title(view)
    assert np.array_equal(_drawn(view), before)
    assert view._right == "well"
    assert not view.mosaic_back.visible

    # A file that is not an image: the words are tifffile's, with no path either.
    gone.write_bytes(b"not a tiff at all")
    view.on_mosaic_tap(x, y)
    assert _title(view).startswith(f"{well_title}; B2_0001: ")
    assert str(page.run_doc.parent) not in _title(view)
    assert np.array_equal(_drawn(view), before)
    assert view._right == "well"


def test_a_click_on_a_field_the_scan_gave_no_file_or_a_file_outside_the_run_folder_says_so(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    names = _fields_of(plan, "B2")
    builder.put(_mosaic_shown(plan, names[0], file=""))
    builder.put(_mosaic_shown(plan, names[1], file="../outside.tif"))
    held.builder = builder
    view.tick()
    _choose_well_view(view)
    picture = builder.picture("B2")
    assert picture is not None

    def click(name: str) -> None:
        field = next(f for f in plan.fields if f.name == name)
        view.on_mosaic_tap(
            field.x_um - picture.canvas.x_min_um, picture.canvas.y_max_um - field.y_um
        )

    click(names[0])
    assert "the scan did not say which file holds this frame" in _title(view)
    click(names[1])
    assert _title(view) == (
        "B2 (imaging): 2 of 4 fields; B2_0001: '../outside.tif' has a '..' part; "
        "run-folder paths stay inside the run folder"
    )
    assert _note(view) == TILT_30
    assert str(page.run_doc.parent) not in _title(view)
    assert view._right == "well"


def test_a_click_takes_effect_only_in_the_well_view_on_a_screen_with_an_image(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    _write_frames(page, plan)
    _put(builder, plan, *_fields_of(plan, "B2"))
    held.builder = builder
    view.tick()
    picture = builder.picture("B2")
    assert picture is not None
    field = next(f for f in plan.fields if f.name == "B2_0001")
    x = field.x_um - picture.canvas.x_min_um
    y = picture.canvas.y_max_um - field.y_um

    # In *Frames* a click does nothing (it is the frames' picture that is there).
    frames_title = _title(view)
    view.on_mosaic_tap(x, y)
    assert (view._right, _title(view)) == ("frames", frames_title)

    # A tab whose screen moved to the plate question (a stale click) does nothing either.
    _choose_well_view(view)
    well_title = _title(view)
    monkeypatch.setattr(
        view,
        "_read",
        lambda: (
            view.page.status(),
            None,
            dataclasses.replace(view.state, screen="plate"),  # type: ignore[type-var]
        ),
    )
    view.on_mosaic_tap(x, y)
    assert (view._right, _title(view)) == ("well", well_title)


def test_a_failure_of_the_wells_drawing_is_a_line_and_one_log_and_costs_the_tick_nothing_else(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, "B2_0000")
    view.tick()
    _choose_well_view(view)

    def broken(self: WellMosaics, well: str) -> None:
        raise RuntimeError("the picture could not be made")

    monkeypatch.setattr(WellMosaics, "picture", broken)
    _put(builder, plan, "B2_0001")
    with caplog.at_level(logging.ERROR, logger="smc.ui.tool_page"):
        view.tick()
        view.tick()
        view.tick()

    failed = [r for r in caplog.records if "well view" in r.getMessage()]
    assert len(failed) == 1
    assert view.message.object == (
        "the well view failed: RuntimeError (see the server's log)"
    )
    # The rest of the tick drew: the strip is the page's.
    assert view.strip.object


def test_a_view_forgets_its_mosaic_state_when_the_document_changes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, fixed_day: date
) -> None:
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    finish(page)
    view = shown(page)
    # What a view keeps of the last plate's wells, set as the last scan left it.
    builder, plan = _scan(page)
    _put(builder, plan, "B2_0000")
    held.builder = builder
    view._right = "field"
    view._mosaic_well = "B2"
    view._mosaic_chosen = True
    view._mosaic_drawn = (builder.run_id, "B2", 1, True)
    view._mosaic_run = builder.run_id
    view._mosaic_switched = builder.run_id
    view._mosaic_options = (("B2", "B2"),)
    view._last_frame = Frame(
        number=3,
        image=np.zeros((2, 2), dtype=np.uint8),
        bit_depth=8,
        exposure_ms=None,
        pixel_size_um=None,
        xy_um=None,
        taken_utc=datetime.now(timezone.utc),
        summary="the last plate's",
    )
    view.right_view.value = WELL_VIEW
    view.right_view.visible = True
    view.mosaic_back.visible = True
    old = page.run_doc

    page.new_plate()
    held.builder = None
    # The refresh alone, not a tick: a tick would draw again what the view forgot.
    view.refresh()

    assert view._run_doc == page.run_doc != old
    assert view._right == "frames"
    assert view.right_view.value == FRAMES_VIEW
    assert (view._mosaic_well, view._mosaic_chosen, view._mosaic_drawn) == (
        None,
        False,
        None,
    )
    assert (view._mosaic_run, view._mosaic_switched) == (None, None)
    assert view._mosaic_options == ()
    assert view._last_frame is None
    assert view.mosaic_well.options == {}
    assert not (view.right_view.visible)
    assert not (view.mosaic_well.visible)
    assert not view.mosaic_back.visible


# --- the stale tab's guards and the well select's visibility (FM-169, #960) --------------------
#
# The handlers of the right half read the state again on the server: a tab that still draws the
# focus screen while the recipe moved on (another tab, the worker) must change nothing. Each test
# below fails on the mutant of the guard it names.


def _drawn_calls(view: ToolView, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the image view was told to draw from now on: ``show`` and ``clear``, by name."""
    calls: list[str] = []
    show, clear = view.image_view.show, view.image_view.clear

    def spy_show(image: Any, **kwargs: Any) -> None:
        calls.append("show")
        show(image, **kwargs)

    def spy_clear(text: str) -> None:
        calls.append("clear")
        clear(text)

    monkeypatch.setattr(view.image_view, "show", spy_show)
    monkeypatch.setattr(view.image_view, "clear", spy_clear)
    return calls


def _two_wells_in(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, *, well_view: bool
) -> tuple[ToolView, _Held, WellMosaics]:
    """The focus screen with B2 whole and B3 being imaged, on *Frames* or, when ``well_view``, on *Well* (following B3)."""
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, *_fields_of(plan, "B2"), "B3_0000")
    view.tick()
    if well_view:
        _choose_well_view(view)
    return view, held, builder


def _recipe_ended_under_the_tab(page: PlatePage, view: ToolView) -> None:
    """The step ended as failed while this tab still draws the focus screen: what the server reads now is the ``ended`` screen."""
    assert view.state is not None
    assert view.state.screen == "focus"
    stamp(page, "ended", "focus-map", how="failed", text="it did not work")
    assert view._read()[2].screen == "ended"
    assert view.state.screen == "focus"


@pytest.mark.parametrize(
    ("well_view", "press", "shown_now"),
    [(False, WELL_VIEW, FRAMES_VIEW), (True, FRAMES_VIEW, WELL_VIEW)],
    ids=["well-pressed-on-the-frames", "frames-pressed-on-the-well"],
)
def test_a_right_view_press_on_a_screen_with_no_image_changes_nothing_and_the_radio_goes_back(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    well_view: bool,
    press: str,
    shown_now: str,
) -> None:
    view, _held, _builder = _two_wells_in(page, monkeypatch, well_view=well_view)
    calls = _drawn_calls(view, monkeypatch)
    before = view._right
    _recipe_ended_under_the_tab(page, view)

    # The radio moved on a stale tab: a browser that did not draw the change yet, or a script.
    view.right_view.value = press

    assert view._right == before
    assert view.right_view.value == shown_now
    assert calls == []


@pytest.mark.parametrize("shown_now", [FRAMES_VIEW, WELL_VIEW])
def test_pressing_the_view_the_tab_already_shows_draws_nothing_again(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, shown_now: str
) -> None:
    view, _held, _builder = _two_wells_in(
        page, monkeypatch, well_view=shown_now == WELL_VIEW
    )
    calls = _drawn_calls(view, monkeypatch)

    # A second tab or a script sends the press the radio already shows.
    view.on_right_view(shown_now)

    assert calls == []
    assert view.right_view.value == shown_now


def test_a_well_chosen_on_a_stale_screen_or_one_the_scan_does_not_have_changes_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held, builder = _two_wells_in(page, monkeypatch, well_view=True)
    calls = _drawn_calls(view, monkeypatch)
    assert (view._mosaic_well, view._mosaic_chosen) == ("B3", False)

    # Not a well of the scan, or no well at all: the choice is refused on the server.
    for refused in ("C9", None, ""):
        view.on_mosaic_well(refused)
        assert (view._mosaic_well, view._mosaic_chosen) == ("B3", False)

    # The page holds no mosaic now (the document was forgotten under this tab).
    held.builder = None
    view.on_mosaic_well("B2")
    assert (view._mosaic_well, view._mosaic_chosen) == ("B3", False)
    held.builder = builder

    # The recipe moved on under the tab: a well of the scan is refused too.
    _recipe_ended_under_the_tab(page, view)
    view.on_mosaic_well("B2")
    assert (view._mosaic_well, view._mosaic_chosen) == ("B3", False)
    assert calls == []


def _the_well_of_a_finished_scan(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> tuple[ToolView, WellMosaics, ScanPlanResult]:
    """The focus screen, the map's scan finished (B2 and B3, the frames on disk) and the right half on *Well* (B2, the first scanned), the maps facing as the stage (no flips)."""
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    real_view = page.view
    monkeypatch.setattr(
        page, "view", lambda: dataclasses.replace(real_view(), facing=MapFlips())
    )
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    builder, plan = _scan(page)
    _write_frames(page, plan)
    _put(builder, plan, *_fields_of(plan, "B2"), "B3_0000")
    builder.finish("done", page.run_doc)
    held.builder = builder
    view.tick()
    _choose_well_view(view)
    assert (view._right, view.mosaic_back.visible) == ("well", False)
    return view, builder, plan


def _tap_the_field(
    view: ToolView, builder: WellMosaics, plan: ScanPlanResult, name: str
) -> None:
    """A click on the field ``name`` of B2's picture (the one drawn): its frame opens whole."""
    picture = builder.picture("B2")
    assert picture is not None
    field = next(f for f in plan.fields if f.name == name)
    x = field.x_um - picture.canvas.x_min_um
    y = picture.canvas.y_max_um - field.y_um
    view.image_view.figure._trigger_event(
        Tap(view.image_view.figure, x=x, y=y, sx=0, sy=0)
    )
    assert (view._right, view.mosaic_back.visible) == ("field", True)


def test_back_to_the_well_on_a_screen_with_no_image_or_outside_a_field_draws_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, builder, plan = _the_well_of_a_finished_scan(page, monkeypatch)
    calls = _drawn_calls(view, monkeypatch)

    # On the well, not on a field: there is no frame to come back from.
    view.on_mosaic_back()
    assert calls == []

    # A click opens B2_0001's frame (the picture is B2's: the first scanned well).
    _tap_the_field(view, builder, plan, "B2_0001")
    # With two wells the list stays on the field's frame, as on the well, and the next tick
    # (which reads the state again) keeps both the list and the way back.
    assert view.mosaic_well.visible
    view.tick()
    assert (view._right, view.mosaic_back.visible, view.mosaic_well.visible) == (
        "field",
        True,
        True,
    )
    calls.clear()

    # The recipe moved on under the tab: the way back is refused, the frame stays.
    _recipe_ended_under_the_tab(page, view)
    view.on_mosaic_back()
    assert (view._right, view.mosaic_back.visible) == ("field", True)
    assert calls == []


def test_the_radio_leaves_a_fields_frame_for_the_frames_and_comes_back_from_it_to_the_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, builder, plan = _the_well_of_a_finished_scan(page, monkeypatch)
    _tap_the_field(view, builder, plan, "B2_0001")
    # The radio keeps *Well* on a field's frame: the view it came from.
    assert view.right_view.value == WELL_VIEW

    # *Frames* leaves the field's frame; it is not swallowed as "the view the tab shows".
    view.right_view.value = FRAMES_VIEW
    assert (view._right, view.right_view.value) == ("frames", FRAMES_VIEW)
    assert view.mosaic_back.visible is False

    # *Well* sent while a field's frame is open (a second tab, a script: the radio shows *Well*
    # already) is the way back to the well, as *Back to the well*.
    _choose_well_view(view)
    _tap_the_field(view, builder, plan, "B2_0001")
    view.on_right_view(WELL_VIEW)
    assert (view._right, view.right_view.value) == ("well", WELL_VIEW)
    assert view.mosaic_back.visible is False


def test_the_going_screen_takes_the_radio_and_the_well_chosen_in_the_list(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The list is on the screen while the map's scan goes: a choice there must be taken (the
    # guards of the handlers name both image screens, and a stale tab is only refused on the others).
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    builder, plan = _scan(page)
    _put(builder, plan, *_fields_of(plan, "B2"), "B3_0000")
    held.builder = builder
    going(page, monkeypatch)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "going"

    _choose_well_view(view)
    assert (view._right, view._mosaic_well, view._mosaic_chosen) == (
        "well",
        "B3",
        False,
    )

    view.on_mosaic_well("B2")
    assert (view._mosaic_well, view._mosaic_chosen) == ("B2", True)


def test_the_well_select_is_shown_with_two_wells_in_the_well_views_on_the_image_screens_only(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _held, builder = _two_wells_in(page, monkeypatch, well_view=False)
    assert len(builder.wells()) == 2

    # *Frames*: two wells and no list.
    assert view.right_view.value == FRAMES_VIEW
    assert view.mosaic_well.visible is False

    # *Well*: the list.
    _choose_well_view(view)
    assert view.mosaic_well.visible is True

    # Back to the *Frames*: the list goes, the radio stays.
    view.right_view.value = FRAMES_VIEW
    assert view.mosaic_well.visible is False
    assert view.right_view.visible is True

    # *Well* on a screen that shows no image (the step ended; this tab has now read it): the
    # view keeps the well it was on and offers neither the radio nor the list.
    _choose_well_view(view)
    assert view.mosaic_well.visible is True
    _recipe_ended_under_the_tab(page, view)
    update(view)
    assert view._right == "well"
    assert view.state is not None
    assert view.state.screen == "ended"
    assert (view.right_view.visible, view.mosaic_well.visible) == (False, False)


def test_the_well_select_is_not_offered_with_a_single_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, held = _focus_view(page, monkeypatch)
    builder, plan = _scan(page)
    held.builder = builder
    _put(builder, plan, *_fields_of(plan, "B2"))
    view.tick()
    _choose_well_view(view)

    assert builder.wells() == ("B2",)
    assert view._right == "well"
    # One well: nothing to choose from, so no list; the radio is still there.
    assert view.right_view.visible is True
    assert view.mosaic_well.visible is False


# --- the marks screen (timelapse D27, #990) ----------------------------------------------------
#
# A toy recipe, ``PLATE_TO_NIS``'s steps through ``map`` and a step that asks ``MARKS_ASK``, set as
# the page's recipe (D34a). The map's scan is the mosaic builder of the section above, finished
# into the run document; the Z the scan read with each frame is given by hand (``_map_frames``).


def _marks_recipe() -> Recipe:
    steps = PLATE_TO_NIS.steps
    at = next(k for k, step in enumerate(steps) if step.key == "map") + 1
    marks = Step(
        "marks",
        lambda f: "The marks",
        (Ask(MARKS_ASK, lambda f: "Mark each embryo."),),
        lambda f: None,
    )
    return dataclasses.replace(
        PLATE_TO_NIS, name="toy-marks", steps=(*steps[:at], marks)
    )


@pytest.fixture
def a_marks_question(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> Recipe:
    """The page's recipe is the toy one; this module's stamps are written for it."""
    recipe = _marks_recipe()
    monkeypatch.setattr(page, "_recipe", recipe)
    monkeypatch.setitem(globals(), "PLATE_TO_NIS", recipe)
    monkeypatch.setitem(globals(), "KEYS", [step.key for step in recipe.steps])
    return recipe


NO_FLIPS = MapFlips()


def _z_of(plan: ScanPlanResult) -> dict[str, float]:
    """The Z the map's scan read with each field's frame: one per field, so a mark's Z names its field."""
    return {field.name: 100.0 + k for k, field in enumerate(plan.fields)}


def _marks_view(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    flips: MapFlips = NO_FLIPS,
    wells: tuple[str, ...] = ("B2", "B3"),
    before_the_question: Callable[[ToolView], None] | None = None,
) -> tuple[ToolView, ScanPlanResult]:
    """The marks screen on a connected stand, after a map scan of ``wells`` that ended done.

    ``before_the_question`` is called with the view, drawn once, before the question is asked.
    """
    connect(page)
    held = hold_mosaics(page, monkeypatch)
    real_view = page.view
    monkeypatch.setattr(
        page, "view", lambda: dataclasses.replace(real_view(), facing=flips)
    )
    builder, plan = _scan(page, wells=wells, rows_um=(-500.0, 500.0))
    _put(builder, plan, *(f.name for f in plan.fields))
    builder.finish("done", page.run_doc)
    held.builder = builder
    frames = tuple(
        ScanFrame(
            well=f.well,
            index=k,
            name=f.name,
            file=f"scan/{MOSAIC_TOKEN}/{f.well}/{f.name}.tif",
            x_um=f.x_um,
            y_um=f.y_um,
            z_um=z,
            focus="none",
            pfs_offset=None,
            t_s=0.0,
        )
        for k, (f, z) in enumerate(zip(plan.fields, _z_of(plan).values(), strict=True))
    )
    monkeypatch.setattr("smc.ui.session._map_frames", lambda doc: frames)
    view = None
    if before_the_question is not None:
        view = shown(page)
        view.tick()
        before_the_question(view)
    ask(page, "marks", MARKS_ASK, "Mark each embryo.")
    if view is None:
        view = shown(page)
    else:
        view.refresh()  # A drawn view does not see a recipe stamped by hand.
    view.tick()
    return view, plan


def _tap_mosaic(
    view: ToolView, x_um: float, y_um: float, flips: MapFlips = NO_FLIPS
) -> tuple[float, float]:
    """A tap on the drawn well's picture over the stage point; the data point it was at."""
    well = view._mosaic_well
    mosaics = view.page.mosaics()
    assert well is not None
    assert mosaics is not None
    picture = mosaics.picture(well)
    assert picture is not None
    canvas = picture.canvas
    x = x_um - canvas.x_min_um
    y = canvas.y_max_um - y_um
    if flips.x:
        x = canvas.width_px * canvas.um_per_px - x
    if flips.y:
        y = canvas.height_px * canvas.um_per_px - y
    view.image_view.figure._trigger_event(
        Tap(view.image_view.figure, x=x, y=y, sx=0, sy=0)
    )
    return x, y


def _field(plan: ScanPlanResult, name: str) -> Any:
    return next(f for f in plan.fields if f.name == name)


@pytest.mark.usefixtures("a_marks_question")
def test_the_marks_screen_shows_the_well_drive_and_live_and_waits_for_a_mark(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _marks_view(page, monkeypatch)

    assert view.state is not None
    assert (view.state.screen, view.state.label) == ("marks", LABEL_MARKED)
    assert halves(view)
    assert view._right == "well"
    assert view.marks_screen.visible
    assert view.drive_toggle.label == DRIVE_LABEL
    assert view.drive_toggle.value is False
    # The request card says the two clicks; the focus screen's hint is not this screen's.
    assert not view.focus_line.visible
    assert headline(view) == "Mark each embryo."
    assert view.mark_keys_line.object == MARK_KEYS_LINE
    assert view.mark_note.object == NO_MARK_TO_VISIT
    # Live and End Live under the mosaic, no Z: the Z is the field's.
    assert view.controls.visible
    assert view.live_button.visible
    assert view.end_live_button.visible
    assert not any(button.visible for button in view.z_buttons.values())
    # No radio: the right half follows Live by itself.
    assert not view.right_view.visible
    assert view.button.disabled
    assert view.button.description == NO_TICK_YET


@pytest.mark.parametrize(
    "flips",
    [MapFlips(), MapFlips(x=True), MapFlips(y=True), MapFlips(True, True)],
    ids=["none", "x", "y", "both"],
)
@pytest.mark.usefixtures("a_marks_question")
def test_a_tap_on_the_mosaic_places_a_mark_and_a_tap_on_it_removes_it(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, flips: MapFlips
) -> None:
    view, plan = _marks_view(page, monkeypatch, flips)
    # A field off the well's middle line, so that a tap that forgot a flip lands elsewhere.
    field = _field(plan, "B2_0005")
    z = _z_of(plan)["B2_0005"]

    x, y = _tap_mosaic(view, field.x_um + 3.0, field.y_um - 2.0, flips)

    (mark,) = page.marks()
    assert (mark.name, mark.well, mark.field) == ("B2_1", "B2", "B2_0005")
    assert mark.x_um == pytest.approx(field.x_um + 3.0)
    assert mark.y_um == pytest.approx(field.y_um - 2.0)
    assert mark.z_um == z
    assert view.mark_note.object.startswith("B2_1 marked at")
    # Drawn where the tap was, with its name; listed; and the button goes on.
    spots = view.image_view.spots_source.data
    assert spots["text"] == ["B2_1"]
    assert spots["x"][0] == pytest.approx(x)
    assert spots["y"][0] == pytest.approx(y)
    assert not view.button.disabled
    assert [
        m.name for m in plate_drawing(page.view(), label=None, frame_wells=()).marks
    ] == ["B2_1"]

    # A tap a few micrometres off the mark is on it: removed, and its number is never given again.
    _tap_mosaic(view, field.x_um + 5.0, field.y_um, flips)

    assert page.marks() == ()
    assert view.mark_note.object == "B2_1 removed"
    assert view.image_view.spots_source.data["text"] == []
    assert view.button.disabled

    _tap_mosaic(view, field.x_um, field.y_um, flips)
    assert [m.name for m in page.marks()] == ["B2_2"]


@pytest.mark.usefixtures("a_marks_question")
def test_with_drive_a_tap_on_a_mark_drives_once_and_disarms(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    field = _field(plan, "B2_0001")
    _tap_mosaic(view, field.x_um, field.y_um)
    driven: list[str] = []

    def drive(name: str) -> None:
        # ``goto_mark`` returns once the drive has started (or ended): an activity goes.
        driven.append(name)
        page.run("slow", [])

    monkeypatch.setattr(page, "goto_mark", drive)
    view.drive_toggle.value = True

    _tap_mosaic(view, field.x_um + 4.0, field.y_um)

    assert driven == ["B2_1"]
    assert view.drive_toggle.value is False
    assert view.mark_note.object == "Going to B2_1"
    # Drive is off: the mark is still there, nothing was removed by the drive's tap.
    assert [m.name for m in page.marks()] == ["B2_1"]


@pytest.mark.usefixtures("a_marks_question")
def test_with_drive_a_tap_off_every_mark_moves_nothing_and_says_so(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    field = _field(plan, "B2_0001")
    _tap_mosaic(view, field.x_um, field.y_um)
    driven: list[str] = []
    monkeypatch.setattr(page, "goto_mark", driven.append)
    view.drive_toggle.value = True
    other = _field(plan, "B2_0005")

    _tap_mosaic(view, other.x_um, other.y_um)

    assert driven == []
    assert view.mark_note.object == DRIVE_ON
    assert view.drive_toggle.value is True
    assert [m.name for m in page.marks()] == ["B2_1"]


@pytest.mark.usefixtures("a_marks_question")
def test_a_drive_refused_during_live_says_what_to_press_and_stays_armed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    field = _field(plan, "B2_0001")
    _tap_mosaic(view, field.x_um, field.y_um)
    view.drive_toggle.value = True
    monkeypatch.setattr(type(page), "is_live", property(lambda self: True))

    # The real one: Live refuses it with what to press.
    with pytest.raises(RuntimeError, match="End Live"):
        page.goto_mark("B2_1")
    _tap_mosaic(view, field.x_um, field.y_um)

    assert view.drive_toggle.value is True
    assert "End Live" in view.message.object


@pytest.mark.usefixtures("a_marks_question")
def test_a_mark_is_refused_while_another_activity_runs(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    field = _field(plan, "B2_0001")

    _tap_mosaic(view, field.x_um, field.y_um)

    assert view.mark_note.object == "slow is running: mark when it ends"
    assert page.marks() == ()
    assert RunDocument.load(page.run_doc).marks == ()

    # The line promised an end: it goes with the activity, whichever it was.
    Slow.release.set()
    assert page.join(WAIT_S)
    view.tick()
    assert view.mark_note.object == NO_MARK_TO_VISIT


@pytest.mark.usefixtures("a_marks_question")
def test_a_tap_off_every_frame_marks_nothing_and_says_why(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _marks_view(page, monkeypatch)
    picture = page.mosaics().picture("B2")  # type: ignore[union-attr]
    assert picture is not None
    canvas = picture.canvas

    # The canvas's top left corner: no field's frame reaches it.
    _tap_mosaic(view, canvas.x_min_um + 1.0, canvas.y_max_um - 1.0)

    assert view.mark_note.object == NO_FRAME_HERE
    assert page.marks() == ()


@pytest.mark.usefixtures("a_marks_question")
def test_the_marks_screen_shows_live_frames_while_live_goes_and_the_well_after(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _marks_view(page, monkeypatch)
    live = {"on": True}
    monkeypatch.setattr(type(page), "is_live", property(lambda self: live["on"]))

    view.tick()
    assert view._right == "frames"
    live["on"] = False
    view.tick()
    assert view._right == "well"
    assert _title(view).startswith("B2")


@pytest.mark.usefixtures("a_marks_question")
def test_the_tool_runs_the_pages_recipe(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, a_marks_question: Recipe
) -> None:
    # D34a: the button runs ``page.recipe()``, never ``PLATE_TO_NIS`` by name.
    view, plan = _marks_view(page, monkeypatch)
    field = _field(plan, "B2_0001")
    _tap_mosaic(view, field.x_um, field.y_um)
    ran: list[Recipe] = []
    monkeypatch.setattr(
        page.session, "run_recipe", lambda recipe, **kwargs: ran.append(recipe)
    )

    view.button.clicks += 1

    assert ran == [a_marks_question]


@pytest.mark.usefixtures("a_marks_question")
def test_a_drive_the_session_refuses_says_why_and_stays_armed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A refusal before the run starts is the session's outcome, never raised by ``run``: the
    # marks screen draws no outcome, so without the raise the tap said *Going to* for a stage
    # that never moved.
    view, plan = _marks_view(page, monkeypatch)
    field = _field(plan, "B2_0001")
    _tap_mosaic(view, field.x_um, field.y_um)
    view.drive_toggle.value = True
    refusal = "goto-point: the stand is not connected"
    monkeypatch.setattr(
        page.session, "goto_point", lambda x_um, y_um, z_um: page.session.say(refusal)
    )

    _tap_mosaic(view, field.x_um, field.y_um)

    assert view.drive_toggle.value is True
    assert refusal in view.message.object
    assert view.mark_note.object != "Going to B2_1"
    assert view._driving is None


@pytest.mark.usefixtures("a_marks_question")
def test_a_drive_that_ends_done_says_where_the_stage_is_and_one_that_does_not_why(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    field = _field(plan, "B2_0001")
    _tap_mosaic(view, field.x_um, field.y_um)
    monkeypatch.setattr(page, "goto_mark", lambda name: page.run("slow", []))
    view.drive_toggle.value = True

    _tap_mosaic(view, field.x_um, field.y_um)
    assert Slow.started.wait(WAIT_S)
    view.tick()
    assert view.mark_note.object == "Going to B2_1"

    Slow.release.set()
    assert page.join(WAIT_S)
    # The stand's words of a drive that ended done: the line says where the stage is, with
    # none of the outcome's `assumed: ...` words.
    real = page.status
    done = "Go to a mark done in 0.3 s; assumed: the autofocus was switched off"
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real(), outcome=done)
    )
    view.tick()
    assert view.mark_note.object == "B2_1: 1 of 1, to image"

    # A drive that did not get there says so, and why, once.
    monkeypatch.setattr(page, "status", real)
    view.drive_toggle.value = True
    Slow.release.clear()
    Slow.started.clear()
    _tap_mosaic(view, field.x_um, field.y_um)
    assert Slow.started.wait(WAIT_S)
    Slow.release.set()
    assert page.join(WAIT_S)
    failed = "Go to a mark failed: X is outside the soft limits"
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real(), outcome=failed)
    )
    view.tick()
    assert view.mark_note.object == (
        "B2_1 was not reached: X is outside the soft limits"
    )
    view.tick()
    assert view.mark_note.object == (
        "B2_1 was not reached: X is outside the soft limits"
    )


@pytest.mark.usefixtures("a_marks_question")
def test_a_mark_is_found_within_its_drawn_circle_at_the_browsers_zoom(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 600 screen pixels over 600 µm: the circle's 12 px are 12 µm.
    view, plan = _marks_view(page, monkeypatch)
    figure = view.image_view.figure
    field = _field(plan, "B2_0005")
    _tap_mosaic(view, field.x_um, field.y_um)
    figure.set_from_json("inner_width", 600)
    figure.x_range.start = 0.0
    figure.x_range.end = 600.0

    _tap_mosaic(view, field.x_um - 13.0, field.y_um)
    assert [m.name for m in page.marks()] == ["B2_1", "B2_2"]

    _tap_mosaic(view, field.x_um + 11.0, field.y_um)
    assert [m.name for m in page.marks()] == ["B2_2"]


@pytest.mark.usefixtures("a_marks_question")
def test_a_new_plate_disarms_drive(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Drive is a choice made on one plate's marks: the next plate's first tap marks.
    view, _plan = _marks_view(page, monkeypatch)
    view.drive_toggle.value = True

    page.new_plate()
    view.tick()

    assert view.drive_toggle.value is False


@pytest.mark.usefixtures("a_marks_question")
def test_marks_are_placed_while_live_goes_and_a_press_ends_live_then_goes_on(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Live is how the operator looks for the embryos (D27): it does not hold the marks back,
    # and *Chosen: go on* ends it and goes on at the first tick that finds nothing going.
    view, plan = _marks_view(page, monkeypatch)
    page.live(True)
    view.tick()
    assert page.is_live
    field = _field(plan, "B2_0001")

    line = page.click_mark("B2", field.x_um, field.y_um, radius_um=5.0)

    assert line.startswith("B2_1 marked at")
    assert [m.name for m in RunDocument.load(page.run_doc).marks] == ["B2_1"]
    view.tick()
    assert not view.button.disabled
    before = events(page)

    view.on_button()

    assert view.note.object == ENDING_LIVE
    assert [e.kind for e in events(page)] == [e.kind for e in before]
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline and not [
        e for e in events(page) if e.kind == "answered"
    ]:
        view.tick()
        time.sleep(0.05)
    assert not page.is_live
    assert [e for e in events(page) if e.kind == "answered"]


# --- the proposals' review: the sheet, the ticks and the visits (timelapse §4.4, #1068) ---------


def _put_marks(
    page: PlatePage, plan: ScanPlanResult, specs: list[tuple[str, str, bool]]
) -> None:
    """Marks written into the run document by hand: ``(name, field, ticked)``, each at its field's centre and Z.

    A mark that is not ticked is a proposal, as the session writes them (D47).
    """
    marks = []
    for name, field_name, ticked in specs:
        field = _field(plan, field_name)
        marks.append(
            Mark(
                name=name,
                well=field.well,
                x_um=field.x_um,
                y_um=field.y_um,
                z_um=_z_of(plan)[field_name],
                field=field_name,
                ticked=ticked,
                proposed=not ticked,
            )
        )
    write_marks(page.run_doc, marks)


def _circles(view: ToolView) -> dict[str, str]:
    """The circles drawn on the mosaic: each one's text (its name, in brackets while it is the current mark) and colour."""
    data = view.image_view.spots_source.data
    return dict(zip(data["text"], data["colour"], strict=True))


def _card_names(view: ToolView) -> list[str]:
    """The marks' names in the sheet's order, read from each card's checkbox label."""
    return [card[1].label.removesuffix(": image it") for card in view.sheet.objects]


THREE_MARKS = [
    ("B3_1", "B3_0001", True),
    ("B2_2", "B2_0005", False),
    ("B2_1", "B2_0001", True),
]


@pytest.mark.usefixtures("a_marks_question")
def test_the_sheet_has_a_card_per_mark_in_the_plates_order_with_its_ticks(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)

    view.tick()

    # D51: the plate's order and then the mark's number, whatever the file's order.
    assert _card_names(view) == ["B2_1", "B2_2", "B3_1"]
    assert [card[1].value for card in view.sheet.objects] == [True, False, True]
    assert [card[2].label for card in view.sheet.objects] == [
        "Go to B2_1",
        "Go to B2_2",
        "Go to B3_1",
    ]
    assert view.sheet_box.visible
    assert view.ticked_line.object == (
        "2 of 3 ticked: the time-lapse images them in this order"
    )
    assert view.mark_note.object == FIRST_STEP
    # The proposals' circles: cyan when ticked, amber when not.
    assert _circles(view) == {"B2_1": MARK_SPOT_COLOUR, "B2_2": MARK_UNTICKED_COLOUR}


@pytest.mark.usefixtures("a_marks_question")
def test_the_sheet_is_in_the_left_column_with_its_own_scroll_and_not_under_the_picture(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #1068 took 260 px off the picture for a sheet under it, which still ran under the window
    # (#1144): the sheet stands beside the picture and scrolls on its own (timelapse §4.6 D64).
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)

    view.tick()

    left = list(view.left.objects)
    assert left.index(view.marks_screen) < left.index(view.sheet_box)
    assert left.index(view.sheet_box) < left.index(view.maps)
    assert view.sheet not in list(view.right.select())
    assert view.sheet_box.styles == {
        "max-height": "max(250px, calc(100vh - 380px))",
        "overflow-y": "auto",
    }
    assert view.sheet_box.styles == SHEET_STYLES
    # Panel's own bound does nothing (it resolves to min(300px, 100%)): not used.
    assert not view.sheet_box.scroll
    assert view.sheet_box.max_height is None


def test_a_screen_that_is_not_the_marks_screen_has_no_sheet(
    page: PlatePage,
) -> None:
    view = shown(page)

    view.tick()

    assert not view.sheet_box.visible


@pytest.mark.usefixtures("a_marks_question")
def test_a_card_shows_the_crop_of_its_well_cut_from_the_picture_in_memory(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-145: no file is read to draw a card; D53: a card's PNG is kept while the picture, the
    # mark's point and the flips are the same, so a tick cuts nothing again.
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    first = view.sheet.objects[0]
    image = Image.open(io.BytesIO(first[0].object))

    assert image.size == (THUMB_PX, THUMB_PX)
    assert image.mode == "L"
    assert np.asarray(image).max() > 0
    kept = view._thumbs["B2_1"][4]

    view.sheet.objects[1][1].value = True

    assert view._thumbs["B2_1"][4] is kept
    assert view.sheet.objects[0][0].object is not None


def _png_of(crop: np.ndarray) -> list[list[int]]:
    """A card's crop as the browser gets it: encoded as a PNG and decoded again."""
    buffer = io.BytesIO()
    Image.fromarray(crop).save(buffer, format="PNG")
    return np.asarray(Image.open(io.BytesIO(buffer.getvalue()))).tolist()  # type: ignore[no-any-return]


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(
    "flips",
    [MapFlips(), MapFlips(x=True), MapFlips(y=True), MapFlips(x=True, y=True)],
    ids=["none", "x", "y", "both"],
)
def test_a_card_is_the_crop_of_the_picture_as_drawn_under_the_maps_flips(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, flips: MapFlips
) -> None:
    # D53: the card shows the object as the mosaic beside it does, so its crop is cut from the
    # picture flipped as the maps are, around the mark's point placed with the same flips. The
    # pure `thumbnail` is tested under each flip; this is the page's wiring of it (mutants that
    # dropped the flipped picture or the flips of the call passed every page test, which all ran
    # with the identity).
    view, plan = _marks_view(page, monkeypatch, flips)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    mosaics = page.mosaics()
    assert mosaics is not None
    distinct = 0
    for card, name in zip(view.sheet.objects, ["B2_1", "B2_2", "B3_1"], strict=True):
        mark = next(m for m in page.marks() if m.name == name)
        picture = mosaics.picture(mark.well)
        assert picture is not None
        expected = thumbnail(
            drawn_grey(picture, flips), picture.canvas, flips, mark.x_um, mark.y_um
        )
        shown = np.asarray(Image.open(io.BytesIO(card[0].object))).tolist()
        assert shown == _png_of(expected), name
        plain = thumbnail(
            drawn_grey(picture, NO_FLIPS),
            picture.canvas,
            NO_FLIPS,
            mark.x_um,
            mark.y_um,
        )
        distinct += _png_of(plain) != _png_of(expected)
    # Not vacuous: under a flip at least one card differs from the identity's.
    assert distinct > 0 or flips == NO_FLIPS


@pytest.mark.usefixtures("a_marks_question")
def test_a_cards_crop_is_cut_again_for_a_new_picture_a_moved_point_or_other_flips(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D53: kept while the picture, the mark's point and the flips are the same, and only then.
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    mosaics = page.mosaics()
    assert mosaics is not None
    mark = next(m for m in page.marks() if m.name == "B2_1")
    picture = mosaics.picture(mark.well)
    assert picture is not None
    first = view._thumb_png(mark, mosaics, NO_FLIPS, {})
    assert first is not None
    assert view._thumb_png(mark, mosaics, NO_FLIPS, {}) is first

    # A picture that is another array (a map scanned again) gives another crop. One array, held
    # by the test, so that the picture is the same one at every call below.
    turned = dataclasses.replace(
        picture, grey=np.ascontiguousarray(picture.grey[::-1, ::-1])
    )
    other = SimpleNamespace(picture=lambda well: turned)
    again = view._thumb_png(mark, other, NO_FLIPS, {})
    assert again is not None
    assert again is not first
    expected = thumbnail(
        np.ascontiguousarray(picture.grey[::-1, ::-1]),
        picture.canvas,
        NO_FLIPS,
        mark.x_um,
        mark.y_um,
    )
    assert np.asarray(Image.open(io.BytesIO(again))).tolist() == _png_of(expected)

    # The same picture and flips with the mark's point moved: cut again, around the new point.
    moved = mark.model_copy(update={"x_um": mark.x_um + 300.0})
    assert view._thumb_png(moved, other, NO_FLIPS, {}) is not again

    # The same picture and point under other flips: cut again (the picture is drawn flipped).
    flipped = view._thumb_png(moved, other, MapFlips(x=True), {})
    assert flipped is not None
    assert flipped != view._thumb_png(moved, other, NO_FLIPS, {})


@pytest.mark.usefixtures("a_marks_question")
def test_a_mark_of_a_well_with_no_picture_has_a_card_that_says_so(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, [("B2_1", "B2_0001", True)])
    stray = Mark(name="B4_1", well="B4", x_um=0.0, y_um=0.0, z_um=1.0, field="B4_0001")
    write_marks(page.run_doc, [*page.marks(), stray])

    view.tick()

    assert _card_names(view) == ["B2_1", "B4_1"]
    assert view.sheet.objects[1][0].object == "no picture of B4"


@pytest.mark.usefixtures("a_marks_question")
def test_ticking_a_card_ticks_the_mark_in_the_document_and_redraws_the_sheet_and_the_mosaic(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    assert view.button.disabled is False

    view.sheet.objects[1][1].value = True

    assert [
        m.ticked for m in RunDocument.load(page.run_doc).marks if m.name == "B2_2"
    ] == [True]
    assert view.mark_note.object == "B2_2 will be imaged"
    assert view.ticked_line.object.startswith("3 of 3 ticked")
    assert _circles(view) == {"B2_1": MARK_SPOT_COLOUR, "B2_2": MARK_SPOT_COLOUR}

    view.sheet.objects[1][1].value = False

    assert view.mark_note.object == "B2_2 will not be imaged"
    assert view.ticked_line.object.startswith("2 of 3 ticked")
    assert _circles(view) == {"B2_1": MARK_SPOT_COLOUR, "B2_2": MARK_UNTICKED_COLOUR}


@pytest.mark.usefixtures("a_marks_question")
def test_the_button_that_goes_on_waits_until_one_mark_is_ticked(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D49: the proposals alone are nothing to image; a tick is what the time-lapse takes.
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, [("B2_1", "B2_0001", False), ("B2_2", "B2_0005", False)])
    view.tick()

    assert view.button.disabled
    assert view.button.description == NO_TICK_YET

    view.sheet.objects[0][1].value = True

    assert not view.button.disabled
    view.sheet.objects[0][1].value = False
    assert view.button.disabled


@pytest.mark.usefixtures("a_marks_question")
def test_next_and_previous_go_through_the_marks_in_order_and_stop_at_each_end(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    visited: list[str] = []
    monkeypatch.setattr(page, "goto_mark", visited.append)

    view.next_button.clicks += 1
    assert visited == ["B2_1"]
    assert page.current_mark() == "B2_1"
    assert view.mark_note.object == "B2_1: 1 of 3, to image"

    view.next_button.clicks += 1
    assert visited == ["B2_1", "B2_2"]
    assert view.mark_note.object == "B2_2: 2 of 3, not to image"
    # The current mark is in brackets on the mosaic and its card has the current class.
    assert _circles(view) == {"B2_1": MARK_SPOT_COLOUR, "[B2_2]": MARK_UNTICKED_COLOUR}
    assert [CURRENT_CARD_NAME in card.css_classes for card in view.sheet.objects] == [
        False,
        True,
        False,
    ]

    # The next mark is in the other well: the well shown follows the visit (D52).
    view.next_button.clicks += 1
    assert visited == ["B2_1", "B2_2", "B3_1"]
    assert view._mosaic_well == "B3"
    assert view.mosaic_well.value == "B3"
    assert _title(view).startswith("B3")
    assert view.mark_note.object == "B3_1: 3 of 3, to image"

    # No wrap: at the last one nothing moves and the line says so.
    view.next_button.clicks += 1
    assert visited == ["B2_1", "B2_2", "B3_1"]
    assert view.mark_note.object == "B3_1 is the last one"
    assert page.current_mark() == "B3_1"

    view.previous_button.clicks += 1
    view.previous_button.clicks += 1
    assert visited[-2:] == ["B2_2", "B2_1"]
    view.previous_button.clicks += 1
    assert visited[-1] == "B2_1"
    assert len(visited) == 5
    assert view.mark_note.object == "B2_1 is the first one"


@pytest.mark.usefixtures("a_marks_question")
def test_previous_with_no_current_mark_goes_to_the_first_and_next_with_no_mark_says_so(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    visited: list[str] = []
    monkeypatch.setattr(page, "goto_mark", visited.append)

    view.next_button.clicks += 1

    assert visited == []
    assert view.mark_note.object == NO_MARK_TO_VISIT

    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    view.previous_button.clicks += 1

    assert visited == ["B2_1"]


@pytest.mark.usefixtures("a_marks_question")
def test_a_visit_the_guard_refuses_says_why_and_keeps_the_current_mark(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    monkeypatch.setattr(page, "goto_mark", lambda name: None)
    view.next_button.clicks += 1
    assert page.current_mark() == "B2_1"
    monkeypatch.delattr(page, "goto_mark")
    monkeypatch.setattr(type(page), "is_live", property(lambda self: True))

    view.next_button.clicks += 1

    assert "End Live" in view.message.object
    assert page.current_mark() == "B2_1"
    assert view._driving is None


@pytest.mark.usefixtures("a_marks_question")
def test_a_cards_go_to_button_is_a_visit_and_shows_the_marks_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    visited: list[str] = []

    def drive(name: str) -> None:
        visited.append(name)
        page.run("slow", [])

    monkeypatch.setattr(page, "goto_mark", drive)

    view.sheet.objects[2][2].clicks += 1

    assert visited == ["B3_1"]
    assert page.current_mark() == "B3_1"
    assert view._mosaic_well == "B3"
    assert view.mark_note.object == "Going to B3_1"
    Slow.release.set()
    assert page.join(WAIT_S)


@pytest.mark.usefixtures("a_marks_question")
def test_the_card_of_a_mark_another_tab_removed_says_so_and_changes_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-169: the card is of the document as it was drawn; the handler reads it again.
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    stale = view.sheet.objects[0]
    page.session.remove_mark("B2_1")
    before = RunDocument.load(page.run_doc).marks

    stale[1].value = False
    assert view.mark_note.object == "B2_1 is not a mark of this plate"
    assert RunDocument.load(page.run_doc).marks == before

    stale[2].clicks += 1
    assert "B2_1 is not a mark of this plate" in view.message.object
    assert page.current_mark() is None
    view.tick()
    assert _card_names(view) == ["B2_2", "B3_1"]


@pytest.mark.usefixtures("a_marks_question")
def test_a_tick_the_session_refuses_puts_the_box_back_to_the_documents_truth(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)

    view.sheet.objects[1][1].value = True

    assert "slow is running" in view.mark_note.object
    assert [m.ticked for m in page.marks() if m.name == "B2_2"] == [False]
    # The sheet was built again from the document: the box reads unticked once more.
    assert view.sheet.objects[1][1].value is False
    Slow.release.set()
    assert page.join(WAIT_S)


@pytest.mark.usefixtures("a_marks_question")
def test_every_handler_of_the_cards_is_guarded(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-171: the cards are built at a draw, so the registered-handlers walk of the view does
    # not see them.
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()

    for card in view.sheet.objects:
        ours = [
            watcher.fn
            for widget in card.select(pn.widgets.Widget)
            for by_name in widget.param.watchers.values()
            for watchers in by_name.values()
            for watcher in watchers
            if getattr(watcher.fn, "__module__", "") == tool_page.__name__
        ]
        assert len(ours) == 2
        assert all(hasattr(fn, "__wrapped__") for fn in ours)


@pytest.mark.usefixtures("a_marks_question")
def test_a_new_plate_forgets_the_sheet_the_current_mark_and_the_thumbnails(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    monkeypatch.setattr(page, "goto_mark", lambda name: None)
    view.next_button.clicks += 1
    assert page.current_mark() == "B2_1"

    page.new_plate()
    view.tick()

    assert page.current_mark() is None
    assert list(view.sheet.objects) == []
    assert view._thumbs == {}
    assert view.mark_note.object == ""
    assert view.ticked_line.object == ""


@pytest.mark.usefixtures("a_marks_question")
def test_a_visit_sets_the_current_mark_only_once_the_stage_was_sent(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()

    def refuse(name: str) -> None:
        raise RuntimeError("goto-point: the stand is not connected")

    monkeypatch.setattr(page, "goto_mark", refuse)
    with pytest.raises(RuntimeError, match="not connected"):
        page.visit_mark("B2_1")
    assert page.current_mark() is None

    monkeypatch.setattr(page, "goto_mark", lambda name: None)
    page.visit_mark("B2_1")
    assert page.current_mark() == "B2_1"


def _labelled_shown(page: PlatePage) -> list[str]:
    path = labels_path(page.run_doc)
    if not path.exists():
        return []
    return [line.item for line in read_labels(path).lines if isinstance(line, Shown)]


@pytest.mark.usefixtures("a_marks_question")
def test_a_mark_is_labelled_by_the_stand_at_the_press_not_by_an_older_read(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the drive goes, ``status()`` serves the read kept before the STOP, or before the resume."""
    _at_the_marks(page, monkeypatch)
    # The drive is still going when the press returns, and no newer read of the stand lands.
    go = threading.Event()
    run_plugin = page.session._run_plugin

    def held(*args: Any, **kwargs: Any) -> Any:
        assert go.wait(WAIT_S), "the test never let the drive go"
        return run_plugin(*args, **kwargs)

    monkeypatch.setattr(page.session, "_run_plugin", held)
    monkeypatch.setattr(page.session, "_start_stand_read", lambda: None)

    assert page.status().halted is False
    page.stop()
    page.visit_mark("B2_1")
    go.set()
    assert page.join(WAIT_S)
    assert _labelled_shown(page) == []

    go.clear()
    assert page.status().halted is True
    page.resume()
    page.visit_mark("B2_1")
    go.set()
    assert page.join(WAIT_S)
    assert _labelled_shown(page) == ["B2_1"]


@pytest.mark.usefixtures("a_marks_question")
def test_a_mark_is_labelled_shown_only_when_the_stage_was_sent_to_it(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A halted stand takes the press and refuses the move: the object was not seen (m5 §42.1 D6)."""
    _at_the_marks(page, monkeypatch)

    page.stop()
    page.visit_mark("B2_1")
    assert page.join(WAIT_S)
    assert _labelled_shown(page) == []

    page.resume()
    page.visit_mark("B2_1")
    assert page.join(WAIT_S)
    assert _labelled_shown(page) == ["B2_1"]

    # A drive that has already ended where it began, as its answer says.
    unmoved = threading.Event()
    unmoved.set()
    monkeypatch.setattr(page, "goto_mark", lambda name: unmoved)
    page.visit_mark("B2_2")
    assert _labelled_shown(page) == ["B2_1"]


def _scan_record(result: dict[str, Any] | None) -> StageRecord:
    then = datetime(2026, 12, 11, tzinfo=timezone.utc)
    return StageRecord(
        plugin="scan",
        provides="scan",
        attempt="s1",
        status=StageStatus.done,
        started_utc=then,
        finished_utc=then,
        profile="demo",
        dry_run=False,
        smc_version="0",
        params={},
        result=result,
    )


@pytest.mark.parametrize(
    "result", [None, {}, {"frames": "not frames"}], ids=["none", "empty", "wrong"]
)
def test_a_scan_record_that_holds_no_frames_gives_the_marks_no_frame(
    tmp_path: Path, result: dict[str, Any] | None
) -> None:
    # FM-125: a record this smc cannot read is no frame, never an exception at a tap.
    path = tmp_path / "run.json"
    assert _map_frames(RunDocument.load_or_new(path)) == ()
    write_stage(path, _scan_record(result))
    assert _map_frames(RunDocument.load(path)) == ()


def test_a_document_that_cannot_be_stated_keeps_the_marks_last_read(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A sync client or an antivirus holds the file for a moment (FM-145): the marks drawn stay.
    mark = Mark(name="B2_1", well="B2", x_um=1.0, y_um=2.0, z_um=3.0, field="B2_0000")
    write_marks(page.run_doc, [mark])
    assert page.marks() == (mark,)
    real_stat = Path.stat
    run_doc = page.run_doc

    def held(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == run_doc:
            raise PermissionError(13, "held by another program", str(self))
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", held)
    assert page.marks() == (mark,)


def test_a_held_document_is_read_once_a_tick_for_its_marks_and_its_release_brings_them_back(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-145 and m5 D35: the bench reads a document it cannot read once a tick, and the marks'
    # own check must not read it a second time. A sync client often releases the file with
    # the same stamp: the next read that succeeds files its marks.
    mark = Mark(name="B2_1", well="B2", x_um=1.0, y_um=2.0, z_um=3.0, field="B2_0000")
    write_marks(page.run_doc, [mark])
    assert page.marks() == (mark,)
    real = RunDocument.load_or_new
    loads: list[Path] = []

    def held(path: Path) -> RunDocument:
        loads.append(path)
        raise RunDocumentError(path, "the file is held by another program")

    monkeypatch.setattr(RunDocument, "load_or_new", staticmethod(held))
    page.session._marks_read = None  # the stamp's first read finds the file held
    assert page.marks() == ()
    assert page.marks() == ()
    assert len(loads) == 1

    monkeypatch.setattr(RunDocument, "load_or_new", staticmethod(real))
    _doc, unreadable = page.session.document()
    assert unreadable is None
    assert page.marks() == (mark,)


# --- the marks screen at the keyboard (timelapse §4.6 D66 to D69, #1144) -----------------------


def _key(view: ToolView, key: str) -> None:
    """The message the browser sends for one key; a key outside the listener's list is dropped."""
    view.keys._handle_msg({"key": key, "shift": False})


def _ticks(page: PlatePage) -> dict[str, bool]:
    """Each mark's tick, read back from the run document."""
    return {m.name: m.ticked for m in RunDocument.load(page.run_doc).marks}


def _with_current(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    steps: int,
) -> tuple[ToolView, list[str]]:
    """The marks screen with ``THREE_MARKS``, ``steps`` presses of ``N`` in, and every visit recorded instead of driven."""
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    visited: list[str] = []
    monkeypatch.setattr(page, "goto_mark", visited.append)
    for _ in range(steps):
        _key(view, "n")
    return view, visited


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(("forward", "back"), [("n", "p"), ("PageDown", "PageUp")])
def test_n_and_p_do_what_next_and_previous_do(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, forward: str, back: str
) -> None:
    view, visited = _with_current(page, monkeypatch, 0)

    _key(view, forward)
    _key(view, forward)
    _key(view, back)

    assert visited == ["B2_1", "B2_2", "B2_1"]
    assert view.mark_note.object == "B2_1: 1 of 3, to image"
    _key(view, back)
    assert visited == ["B2_1", "B2_2", "B2_1"]
    assert view.mark_note.object == "B2_1 is the first one"


@pytest.mark.usefixtures("a_marks_question")
def test_k_keeps_and_d_drops_the_current_mark_and_never_removes_it(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, visited = _with_current(page, monkeypatch, 2)
    assert page.current_mark() == "B2_2"
    assert _ticks(page)["B2_2"] is False

    _key(view, "k")
    assert _ticks(page)["B2_2"] is True
    assert view.mark_note.object == "B2_2 will be imaged"
    # A second K is the same answer, never a flip.
    _key(view, "k")
    assert _ticks(page)["B2_2"] is True
    _key(view, "d")
    assert _ticks(page)["B2_2"] is False
    assert view.mark_note.object == "B2_2 will not be imaged"
    _key(view, "Delete")
    assert _ticks(page) == {"B3_1": True, "B2_2": False, "B2_1": True}

    # K and D do not go on to the next one.
    assert visited == ["B2_1", "B2_2"]
    assert page.current_mark() == "B2_2"


@pytest.mark.usefixtures("a_marks_question")
def test_k_and_d_with_no_current_mark_write_nothing_and_say_to_press_n(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _visited = _with_current(page, monkeypatch, 0)
    before = RunDocument.load(page.run_doc).marks

    for key in ("k", "d", "Delete"):
        view._say_mark("something said before")
        _key(view, key)
        assert view.mark_note.object == FIRST_STEP

    assert RunDocument.load(page.run_doc).marks == before
    assert page.current_mark() is None

    # A current mark that another tab removed is no current mark (FM-169).
    _key(view, "n")
    page.session.remove_mark("B2_1")
    left = RunDocument.load(page.run_doc).marks
    view._say_mark("something said before")
    _key(view, "k")
    assert view.mark_note.object == FIRST_STEP
    assert RunDocument.load(page.run_doc).marks == left


@pytest.mark.usefixtures("a_marks_question")
def test_escape_leaves_the_review_and_moves_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, visited = _with_current(page, monkeypatch, 1)
    view.drive_toggle.value = True
    assert "[B2_1]" in _circles(view)
    # The last action's words go with the review: the line says to press N again.
    _key(view, "k")
    assert view.mark_note.object == "B2_1 will be imaged"

    _key(view, "Escape")

    assert page.current_mark() is None
    assert view.drive_toggle.value is False
    assert visited == ["B2_1"]
    assert view.mark_note.object == FIRST_STEP
    assert "[B2_1]" not in _circles(view)
    assert not any(CURRENT_CARD_NAME in card.css_classes for card in view.sheet.objects)


@pytest.mark.usefixtures("a_marks_question")
def test_a_key_while_a_visit_goes_is_dropped_and_said(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, visited = _with_current(page, monkeypatch, 1)
    real = page.status
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real(), running="goto-point")
    )
    before = RunDocument.load(page.run_doc).marks

    for key in ("n", "p", "k", "d"):
        view._say_mark("something said before")
        _key(view, key)
        assert view.mark_note.object == "Still going to B2_1"

    # Nothing was queued, nothing was written, and the current mark is the same.
    assert visited == ["B2_1"]
    assert RunDocument.load(page.run_doc).marks == before
    assert page.current_mark() == "B2_1"
    # Leaving the review is never dropped.
    _key(view, "Escape")
    assert page.current_mark() is None


def _install_goto_point(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> None:
    """``goto-point`` as installed: the real plugin, beside the page's two test plugins."""
    installed = EntryPoint(
        name="goto-point",
        value="smc.plugins.goto_point:GotoPointPlugin",
        group=GROUP,
    )
    monkeypatch.setattr(
        page.session,
        "_entry_points",
        [*(page.session._entry_points or []), installed],
    )


def _held_goto_point(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> tuple[threading.Event, threading.Event]:
    """``goto-point`` as installed, its XY move held until released: ``(entered, release)``."""
    _install_goto_point(page, monkeypatch)
    stage = page.session._stand().require(XYStage)
    move = stage.move_to_um
    entered, release = threading.Event(), threading.Event()

    def held(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(WAIT_S), "the test never released the move"
        return move(*args, **kwargs)

    monkeypatch.setattr(stage, "move_to_um", held)
    return entered, release


def _tick_the_proposal(view: ToolView, plan: ScanPlanResult) -> None:
    """The card of ``B2_2``, the one proposal of ``THREE_MARKS``, ticked in the browser."""
    card = next(c for c in view.sheet.objects if c[1].label.startswith("B2_2"))
    card[1].value = True


def _click_an_empty_field(view: ToolView, plan: ScanPlanResult) -> None:
    field = _field(plan, "B2_0003")
    _tap_mosaic(view, field.x_um, field.y_um)


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(
    "press",
    [_tick_the_proposal, _click_an_empty_field],
    ids=["a-cards-tick", "a-click"],
)
def test_a_refusal_said_while_a_drive_goes_goes_when_the_drive_ends_done(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    press: Callable[[ToolView, ScanPlanResult], None],
) -> None:
    # The press comes before the stage arrives: a done drive leaves the line saying where the
    # stage is, not that a drive still runs (D69).
    said = "goto-point is running: mark when it ends"
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    entered, release = _held_goto_point(page, monkeypatch)
    try:
        _key(view, "n")
        assert entered.wait(WAIT_S)
        assert view.mark_note.object == "Going to B2_1"

        press(view, plan)

        assert view.mark_note.object == said
        view.tick()
        assert view.mark_note.object == said
    finally:
        release.set()
    assert page.join(WAIT_S)
    view.tick()

    assert view.mark_note.object == "B2_1: 1 of 3, to image"
    assert _ticks(page) == {"B3_1": True, "B2_2": False, "B2_1": True}

    # A tick made after the drive keeps its own words.
    _tick_the_proposal(view, plan)
    view.tick()
    assert view.mark_note.object == "B2_2 will be imaged"


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(
    ("ends", "line"),
    [
        ("before-the-answer", "B2_2 will be imaged"),
        ("after-the-answer", "B2_1: 1 of 3, to image"),
    ],
)
def test_a_drive_that_ends_in_the_middle_of_a_tick_leaves_no_wrong_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, ends: str, line: str
) -> None:
    # A tick the session accepted keeps its words; a refusal it gave goes, though the drive
    # ended before the view could ask whether one still goes.
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    entered, release = _held_goto_point(page, monkeypatch)
    tick_mark = page.tick_mark

    def ending(name: str, ticked: bool) -> str:
        if ends == "before-the-answer":
            release.set()
            assert page.join(WAIT_S)
        words = tick_mark(name, ticked)
        release.set()
        assert page.join(WAIT_S)
        return words

    monkeypatch.setattr(page, "tick_mark", ending)
    try:
        _key(view, "n")
        assert entered.wait(WAIT_S)
        _tick_the_proposal(view, plan)
    finally:
        release.set()
    view.tick()

    assert view.mark_note.object == line


# --- what a visit that did not get there leaves current (timelapse §4.7 D79, #1172) -------------


def _at_the_marks(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    """The marks screen with ``THREE_MARKS`` and ``goto-point`` installed; no visit yet."""
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    _install_goto_point(page, monkeypatch)
    return view


def _at_the_first_mark(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    """``_at_the_marks``, after a first visit to ``B2_1`` that ended done."""
    view = _at_the_marks(page, monkeypatch)
    _drive(page, view, "n")
    assert page.current_mark() == "B2_1"
    assert view.mark_note.object == "B2_1: 1 of 3, to image"
    return view


def _drive(page: PlatePage, view: ToolView, key: str) -> None:
    """The key's visit, its end waited for and the tick that reads it."""
    _key(view, key)
    assert page.join(WAIT_S)
    view.tick()


def _refused(*args: Any, **kwargs: Any) -> Any:
    raise SafetyRefusedError("XY target is outside the soft limits")


def _current_cards(view: ToolView) -> list[bool]:
    return [CURRENT_CARD_NAME in card.css_classes for card in view.sheet.objects]


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(
    "ends",
    ["a-guard-refuses", "a-guard-refuses-and-xy-reads-0.5-um-off", "stop-before"],
)
def test_a_visit_that_moved_nothing_gives_back_the_mark_before_it(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    view = _at_the_first_mark(page, monkeypatch)
    stage = page.session._stand().require(XYStage)
    move, read = stage.move_to_um, stage.position_um
    reads: list[None] = []

    def stopped(*args: Any, **kwargs: Any) -> Any:
        page.stop()
        return move(*args, **kwargs)

    def drifting() -> XY:
        at = read()
        if threading.current_thread().name != "smc-ui-goto-point":
            return at
        reads.append(None)
        return at if len(reads) == 1 else XY(at.x_um + 0.5, at.y_um)

    monkeypatch.setattr(
        stage, "move_to_um", stopped if ends == "stop-before" else _refused
    )
    if ends.endswith("um-off"):
        monkeypatch.setattr(stage, "position_um", drifting)

    _drive(page, view, "n")

    assert page.current_mark() == "B2_1"
    assert view.mark_note.object.startswith("B2_2 was not reached: ")
    assert _current_cards(view) == [True, False, False]
    if ends.endswith("um-off"):
        assert len(reads) == 2  # the second one is the reading that was compared
    if ends == "stop-before":
        # The activity's STOP reached the run: a stop, not a failure, is said.
        assert page.status().outcome == "Go to a mark stopped by STOP"

    monkeypatch.setattr(stage, "move_to_um", move)
    monkeypatch.setattr(stage, "position_um", read)
    if ends == "stop-before":
        page.resume()
    _drive(page, view, "n")

    assert page.current_mark() == "B2_2"
    assert view.mark_note.object == "B2_2: 2 of 3, not to image"


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(
    "ends", ["z-fails", "stop-in-the-travel", "z-fails-after-a-move-along-x"]
)
def test_a_visit_that_failed_after_xy_moved_keeps_the_new_mark(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    view = _at_the_first_mark(page, monkeypatch)
    stand = page.session._stand()
    stage, focus = stand.require(XYStage), stand.require(ZStage)
    move = stage.move_to_um

    def stopped_after(*args: Any, **kwargs: Any) -> Any:
        move(*args, **kwargs)
        raise MotionStoppedError("xy_stage XY")

    def z_fails(*args: Any, **kwargs: Any) -> Any:
        raise HardwareError("the focus drive did not answer")

    if ends == "stop-in-the-travel":
        monkeypatch.setattr(stage, "move_to_um", stopped_after)
    else:
        monkeypatch.setattr(focus, "move_to_um", z_fails)

    if ends == "z-fails-after-a-move-along-x":
        marks = {m.name: m for m in page.marks()}
        assert marks["B3_1"].y_um == marks["B2_1"].y_um
        view.sheet.objects[2][2].clicks += 1  # the card's *Go to* B3_1
        assert page.join(WAIT_S)
        view.tick()
        reached, lit = "B3_1", [False, False, True]
    else:
        _drive(page, view, "n")
        reached, lit = "B2_2", [False, True, False]

    assert view.mark_note.object.startswith(f"{reached} was not reached: ")
    assert page.current_mark() == reached
    assert _current_cards(view) == lit


@pytest.mark.usefixtures("a_marks_question")
def test_a_first_visit_refused_leaves_no_current_mark(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _at_the_marks(page, monkeypatch)
    stage = page.session._stand().require(XYStage)
    move = stage.move_to_um
    monkeypatch.setattr(stage, "move_to_um", _refused)

    _drive(page, view, "n")

    assert view.mark_note.object.startswith("B2_1 was not reached: ")
    assert page.current_mark() is None
    assert _current_cards(view) == [False, False, False]

    monkeypatch.setattr(stage, "move_to_um", move)
    _drive(page, view, "n")
    assert page.current_mark() == "B2_1"


@pytest.mark.usefixtures("a_marks_question")
def test_two_refused_visits_keep_the_mark_before_them(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _at_the_first_mark(page, monkeypatch)
    stage = page.session._stand().require(XYStage)
    monkeypatch.setattr(stage, "move_to_um", _refused)
    _drive(page, view, "n")

    view.sheet.objects[2][2].clicks += 1  # the card's *Go to* B3_1
    assert page.join(WAIT_S)
    view.tick()

    assert view.mark_note.object.startswith("B3_1 was not reached: ")
    assert page.current_mark() == "B2_1"


@pytest.mark.usefixtures("a_marks_question")
def test_a_done_visit_keeps_the_new_mark_though_xy_reads_unchanged(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A dry run, or a mark at the point the stage is on: nothing to move and it ends done.
    view = _at_the_first_mark(page, monkeypatch)
    stage = page.session._stand().require(XYStage)
    monkeypatch.setattr(stage, "move_to_um", lambda *a, **k: stage.position_um())
    before = stage.position_um()

    _drive(page, view, "n")

    assert stage.position_um() == before
    assert page.current_mark() == "B2_2"


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize("unread", ["before-the-drive", "after-the-drive"])
def test_a_visit_with_an_unreadable_xy_keeps_the_new_mark(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    unread: str,
) -> None:
    view = _at_the_first_mark(page, monkeypatch)
    stage = page.session._stand().require(XYStage)
    read = stage.position_um
    reads: list[None] = []
    bad = 1 if unread == "before-the-drive" else 2

    def unreadable() -> XY:
        if threading.current_thread().name != "smc-ui-goto-point":
            return read()
        reads.append(None)
        if len(reads) == bad:
            raise HardwareError("the XY stage did not answer")
        return read()

    monkeypatch.setattr(stage, "position_um", unreadable)
    monkeypatch.setattr(stage, "move_to_um", _refused)

    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        _drive(page, view, "n")

    assert page.current_mark() == "B2_2"
    assert "XY could not be read: HardwareError: the XY stage did not answer" in (
        caplog.text
    )
    # The drive's words are the refusal's, not the read's.
    outcome = page.status().outcome
    assert outcome is not None
    assert "outside the soft limits" in outcome
    assert "did not answer" not in outcome


def _hold_then_refuse(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> tuple[threading.Event, threading.Event]:
    """The next XY moves wait for ``release`` and are then refused: ``(entered, release)``."""
    stage = page.session._stand().require(XYStage)
    entered, release = threading.Event(), threading.Event()

    def held_then_refused(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(WAIT_S), "the test never released the move"
        return _refused()

    monkeypatch.setattr(stage, "move_to_um", held_then_refused)
    return entered, release


@pytest.mark.usefixtures("a_marks_question")
def test_a_visit_pressed_as_a_refused_drive_ends_keeps_the_mark_before_both(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The mark before is read once the new drive has started, when the one before it has ended
    # and its answer is in: read before, it would be the refused mark, never reached (D79).
    view = _at_the_first_mark(page, monkeypatch)
    entered, release = _hold_then_refuse(page, monkeypatch)
    refuse_if_busy = page.session.refuse_if_busy

    def as_it_ends() -> None:
        release.set()
        assert page.join(WAIT_S)
        refuse_if_busy()

    try:
        _key(view, "n")  # B2_2, held
        assert entered.wait(WAIT_S)
        monkeypatch.setattr(page.session, "refuse_if_busy", as_it_ends)
        page.visit_mark("B3_1")
    finally:
        release.set()
    assert page.join(WAIT_S)

    assert page.current_mark() == "B2_1"


@pytest.mark.usefixtures("a_marks_question")
def test_escape_during_a_drive_that_is_refused_leaves_no_current_mark(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _at_the_first_mark(page, monkeypatch)
    entered, release = _hold_then_refuse(page, monkeypatch)
    try:
        _key(view, "n")
        assert entered.wait(WAIT_S)
        _key(view, "Escape")
    finally:
        release.set()
    assert page.join(WAIT_S)
    view.tick()

    assert page.current_mark() is None


# --- the line never asks for a press that is refused, the sheet follows (timelapse §4.8, #1185) ----


def _at_three_marks(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> tuple[ToolView, ScanPlanResult]:
    """The marks screen with ``THREE_MARKS``, none current, and every visit recorded as none at all."""
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    monkeypatch.setattr(page, "goto_mark", lambda name: None)
    return view, plan


def _marks_of(view: ToolView) -> list[tuple[str, ...]]:
    """Each card's classes that name a mark, in the sheet's order."""
    return [
        tuple(c for c in card.css_classes if c.startswith("smc-mark-"))
        for card in view.sheet.objects
    ]


def _halt(page: PlatePage) -> None:
    page.stop()


def _close_the_stand(page: PlatePage) -> None:
    page.disconnect()
    assert page.join(WAIT_S)


def _go_live(page: PlatePage) -> None:
    page.live(True)


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(
    ("hold", "line"),
    [
        (_halt, "press Resume, then N to go to the first object"),
        (_close_the_stand, "press Connect the stand, then N to go to the first object"),
        (_go_live, "press End Live, then N to go to the first object"),
    ],
    ids=["halted", "closed", "live"],
)
def test_the_line_asks_for_resume_connect_or_end_live_before_n(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    hold: Callable[[PlatePage], None],
    line: str,
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    assert view.mark_note.object == FIRST_STEP
    # The word of the line is the button's own.
    assert view.resume_button.label == "Resume"

    hold(page)
    view.tick()

    assert view.mark_note.object == line
    # K and D with none current say the same line, never the old "press N" (§4.8 D81).
    for key in ("k", "d"):
        view._say_mark("something said before")
        _key(view, key)
        assert view.mark_note.object == line
    if hold is _go_live:
        page.live(False)
        settle(page)


@pytest.mark.usefixtures("a_marks_question")
def test_next_with_no_mark_during_live_says_the_mosaic_is_not_there_to_click(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _marks_view(page, monkeypatch)
    page.live(True)
    view.tick()
    try:
        view.next_button.clicks += 1

        assert view.mark_note.object == NO_MARK_DURING_LIVE
    finally:
        page.live(False)
        settle(page)


@pytest.mark.usefixtures("a_marks_question")
def test_escape_while_a_drive_goes_says_it_still_goes_until_it_ends(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    entered, release = _held_goto_point(page, monkeypatch)
    try:
        _key(view, "n")
        assert entered.wait(WAIT_S)
        _key(view, "Escape")
        assert view.mark_note.object == "Still going to B2_1"
        view.tick()
        assert view.mark_note.object == "Still going to B2_1"
    finally:
        release.set()
    assert page.join(WAIT_S)
    view.tick()

    assert view.mark_note.object == FIRST_STEP


@pytest.mark.usefixtures("a_marks_question")
def test_a_cards_go_to_during_a_drive_is_said_on_the_marks_line_and_gone_when_it_ends(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    entered, release = _held_goto_point(page, monkeypatch)
    try:
        _key(view, "n")
        assert entered.wait(WAIT_S)

        view.sheet.objects[2][2].clicks += 1  # the card's *Go to* B3_1

        assert view.mark_note.object == "Still going to B2_1"
        # Never the warning line, which would keep the words after the drive (timelapse D66).
        assert view.message.object == ""
    finally:
        release.set()
    assert page.join(WAIT_S)
    view.tick()

    assert view.mark_note.object == "B2_1: 1 of 3, to image"
    assert view.message.object == ""
    assert page.current_mark() == "B2_1"


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize("field", ["B2_0005", "B2_0003"], ids=["on-a-mark", "off"])
def test_a_drive_tap_during_a_drive_stays_armed_and_leaves_the_warning_line_empty(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    entered, release = _held_goto_point(page, monkeypatch)
    try:
        _key(view, "n")
        assert entered.wait(WAIT_S)
        view.drive_toggle.value = True
        at = _field(plan, field)

        _tap_mosaic(view, at.x_um, at.y_um)

        assert view.drive_toggle.value is True
        assert view.mark_note.object == "Still going to B2_1"
        assert view.message.object == ""
    finally:
        release.set()
    assert page.join(WAIT_S)
    assert page.current_mark() == "B2_1"
    assert [m.name for m in page.marks()] == ["B3_1", "B2_2", "B2_1"]


def _run_slow(page: PlatePage) -> None:
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(
    ("hold", "line"),
    [
        (_halt, "press Resume, then N to go to the first object"),
        (_close_the_stand, "press Connect the stand, then N to go to the first object"),
        (_run_slow, "slow is running: press N when it ends"),
    ],
    ids=["halted", "closed", "another-activity"],
)
def test_drive_on_is_not_said_while_the_stand_is_held(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    hold: Callable[[PlatePage], None],
    line: str,
) -> None:
    # "click a mark to go to it" would invite a drive the session refuses (timelapse §4.8).
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    hold(page)
    view.tick()
    view.drive_toggle.value = True
    empty = _field(plan, "B2_0003")

    _tap_mosaic(view, empty.x_um, empty.y_um)

    assert view.mark_note.object == line
    assert view.drive_toggle.value is True
    Slow.release.set()
    assert page.join(WAIT_S)


@pytest.mark.usefixtures("a_marks_question")
def test_going_to_is_gone_when_the_drive_ended_though_live_started(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    _put_marks(page, plan, THREE_MARKS)
    view.tick()
    entered, release = _held_goto_point(page, monkeypatch)
    try:
        _key(view, "n")
        assert entered.wait(WAIT_S)
        view.tick()
        assert view.mark_note.object == "Going to B2_1"
    finally:
        release.set()
    assert page.join(WAIT_S)
    # Another activity started before this tick: the drive is over all the same.
    page.live(True)
    view.tick()

    assert view.mark_note.object == "B2_1: 1 of 3, to image"
    page.live(False)
    settle(page)


@pytest.mark.usefixtures("a_marks_question")
def test_another_tabs_visit_takes_this_tabs_words(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _at_three_marks(page, monkeypatch)
    view.next_button.clicks += 1
    _key(view, "k")
    assert view.mark_note.object == "B2_1 will be imaged"
    view.tick()
    assert view.mark_note.object == "B2_1 will be imaged"

    page.visit_mark("B3_1")  # another tab's visit
    view.tick()

    assert view.mark_note.object == "B3_1: 3 of 3, to image"


@pytest.mark.usefixtures("a_marks_question")
def test_words_said_while_stopped_go_once_resumed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _at_the_first_mark(page, monkeypatch)
    stage = page.session._stand().require(XYStage)
    move = stage.move_to_um

    def stopped(*args: Any, **kwargs: Any) -> Any:
        page.stop()
        return move(*args, **kwargs)

    monkeypatch.setattr(stage, "move_to_um", stopped)
    _drive(page, view, "n")
    assert view.mark_note.object.startswith("B2_2 was not reached: ")
    view.tick()
    assert view.mark_note.object.startswith("B2_2 was not reached: ")

    view.resume_button.clicks += 1

    assert view.mark_note.object == "B2_1: 1 of 3, to image"


@pytest.mark.usefixtures("a_marks_question")
def test_a_tab_with_no_well_chosen_shows_the_current_marks_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _at_three_marks(page, monkeypatch)
    other = shown(page)
    assert other.mosaic_well.value == "B2"  # the plate's first, no mark current yet

    view.sheet.objects[2][2].clicks += 1  # this tab goes to B3_1
    other.tick()

    assert other.mosaic_well.value == "B3"
    assert _title(other).startswith("B3")
    # A page loaded again shows it too.
    assert shown(page).mosaic_well.value == "B3"
    # A well the operator chose holds, whatever the current mark is.
    other.on_mosaic_well("B2")
    page.visit_mark("B3_1")
    other.tick()
    assert other.mosaic_well.value == "B2"


@pytest.mark.usefixtures("a_marks_question")
def test_the_sheets_scroller_is_told_the_current_card(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _at_three_marks(page, monkeypatch)
    assert view.sheet_box.css_classes == [SHEET_BOX_NAME]
    assert view.sheet_scroll.box == SHEET_BOX_NAME
    assert view.sheet_scroll in view.layout.objects
    assert view.sheet_scroll.target == ""

    _key(view, "n")
    assert view.sheet_scroll.target == mark_card_class("B2_1") == "smc-mark-B2_1"
    assert _marks_of(view) == [("smc-mark-B2_1",), (), ()]

    _key(view, "n")
    assert view.sheet_scroll.target == "smc-mark-B2_2"
    assert _marks_of(view) == [(), ("smc-mark-B2_2",), ()]

    _key(view, "Escape")
    assert view.sheet_scroll.target == ""
    assert _marks_of(view) == [(), (), ()]

    _key(view, "n")
    assert view.sheet_scroll.target == "smc-mark-B2_1"
    page.new_plate()
    view.tick()
    assert view.sheet_scroll.target == ""


@pytest.mark.usefixtures("a_marks_question")
def test_a_press_of_next_or_previous_asks_the_sheet_again_though_nothing_changed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _at_three_marks(page, monkeypatch)
    _key(view, "n")
    asked = view.sheet_scroll.presses
    target = view.sheet_scroll.target

    view.previous_button.clicks += 1  # at the start: nothing moves
    assert view.mark_note.object == "B2_1 is the first one"
    assert (view.sheet_scroll.presses, view.sheet_scroll.target) == (asked + 1, target)
    _key(view, "p")
    assert view.sheet_scroll.presses == asked + 2
    # Ticks, keep, drop and Escape ask nothing: the user's own scroll stays.
    for key in ("k", "d", "Escape"):
        _key(view, key)
    view.tick()
    assert view.sheet_scroll.presses == asked + 2

    # A press that comes while a drive goes asks too: the user may have scrolled away.
    real = page.status
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real(), running="goto-point")
    )
    _key(view, "n")
    assert view.sheet_scroll.presses == asked + 3
    monkeypatch.setattr(page, "status", real)

    # Off the marks screen a press asks nothing.
    finish(page)
    view.on_mark_step(1)
    assert view.sheet_scroll.presses == asked + 3


@pytest.mark.parametrize("key", sorted(MARK_KEYS))
def test_the_marks_keys_do_nothing_off_the_marks_screen(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    connect(page)
    calls: list[str] = []
    for name in ("visit_mark", "tick_mark", "clear_current_mark"):
        monkeypatch.setattr(page, name, lambda *a, _n=name: calls.append(_n))
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "plate"

    _key(view, key)

    assert calls == []
    assert view.mark_note.object == ""


@pytest.mark.usefixtures("a_marks_question")
def test_a_key_of_a_tab_whose_marks_screen_is_over_does_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, visited = _with_current(page, monkeypatch, 1)
    # Another tab went on: this one has not ticked since (FM-169).
    finish(page)

    _key(view, "n")
    _key(view, "d")
    # The buttons of that tab read the screen on the server too.
    view.on_mark_step(1)

    assert visited == ["B2_1"]
    assert _ticks(page)["B2_1"] is True


def _hold_the_run_document(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every read of the run document fails: a sync client or a virus scanner holds it (FM-24)."""

    def held(path: Path) -> RunDocument:
        raise RunDocumentError(path, "the file is held by another program")

    monkeypatch.setattr(RunDocument, "load_or_new", staticmethod(held))


@pytest.mark.usefixtures("a_marks_question")
@pytest.mark.parametrize(
    "act",
    [
        lambda view: _key(view, "n"),
        lambda view: _key(view, "d"),
        lambda view: view.on_mark_step(1),
    ],
    ids=["key-n", "key-d", "button-next"],
)
def test_a_key_or_a_button_on_a_held_run_document_says_why_and_writes_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, act: Callable[[ToolView], None]
) -> None:
    # An unreadable document reads as an empty one, whose screen is the plate's: a key that
    # was dropped there with no word would leave the operator believing it was taken.
    view, visited = _with_current(page, monkeypatch, 1)
    with monkeypatch.context() as held:
        _hold_the_run_document(held)
        act(view)

        assert view.mark_note.object.startswith("run document: ")
        assert "held by another program" in view.mark_note.object

    assert visited == ["B2_1"]
    assert _ticks(page)["B2_1"] is True


def test_a_well_key_on_a_held_run_document_says_why(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    with monkeypatch.context() as held:
        _hold_the_run_document(held)
        _key(view, "n")

        assert view.message.object.startswith("run document: ")
    assert view.choice_well.value == "A1"


@pytest.mark.usefixtures("a_marks_question")
def test_the_first_well_of_the_sheet_is_shown_when_the_marks_question_comes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A view that drew the scan's wells before the question holds the scan's first one (B3),
    # and the sheet starts at B2 (the plate's order, D51).
    view, _plan = _marks_view(
        page, monkeypatch, wells=("B3", "B2"), before_the_question=lambda view: None
    )
    assert view.mosaic_well.value == "B2"

    # The operator's own choice holds from then on.
    view.on_mosaic_well("B3")
    view.tick()
    assert view.mosaic_well.value == "B3"


@pytest.mark.usefixtures("a_marks_question")
def test_a_well_the_operator_chose_before_the_marks_question_stays_shown(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _marks_view(
        page,
        monkeypatch,
        wells=("B3", "B2"),
        before_the_question=lambda view: view._pick_well("B3"),
    )

    assert view.mosaic_well.value == "B3"


@pytest.mark.usefixtures("a_marks_question")
def test_the_marks_screen_has_one_status_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, plan = _marks_view(page, monkeypatch)
    monkeypatch.setattr(page, "goto_mark", lambda name: None)

    assert list(view.marks_screen.objects)[1:] == [view.mark_keys_line, view.mark_note]
    assert view.mark_note.object == NO_MARK_TO_VISIT
    field = _field(plan, "B2_0001")
    _tap_mosaic(view, field.x_um, field.y_um)
    assert view.mark_note.object.startswith("B2_1 marked at ")
    _key(view, "n")
    view.tick()
    assert view.mark_note.object == "B2_1: 1 of 1, to image"
    # The focus screen's line is not drawn on this screen, and the sheet's count is a count.
    assert not view.focus_line.visible

    # The screen is left: the line holds none of its words.
    view._say_mark("B2_1 will be imaged")
    finish(page)
    update(view)
    assert view.mark_note.object == ""


def test_the_row_of_drive_and_step_buttons_wraps_in_a_narrow_window(
    page: PlatePage,
) -> None:
    # The column is half the window: below about 1094 px the row is wider than it, and Next
    # was drawn under the picture, with no scroll to reach it (FM-385).
    assert ToolView(page).visit_row.styles == {"flex-wrap": "wrap"}


@pytest.mark.usefixtures("a_marks_question")
def test_the_marks_well_select_lists_the_wells_in_plate_order(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The scan visits B3 first: the select lists the plate's order, as the sheet does (D68).
    view, _plan = _marks_view(page, monkeypatch, wells=("B3", "B2"))

    assert list(view.mosaic_well.options.values()) == ["B2", "B3"]


@pytest.mark.usefixtures("a_marks_question")
def test_the_marks_title_says_what_a_click_does_and_the_other_screens_keep_theirs(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #1204 D7: `click a field to open its frame` over the marks screen, whose card says that a
    # click adds an object. The picture is the same on the two screens, so the title alone
    # has to be drawn again when the screen changes.
    said = _with_line(page, monkeypatch)
    seen: list[tuple[str, str | None]] = []

    def on_the_going_screen(view: ToolView) -> None:
        reach(page, "map")
        stamp(page, "started", "map")
        said.update(running=RUN_THE_RECIPE)
        update(view)
        assert view.state is not None
        assert view.state.screen == "going"
        _choose_well_view(view)
        view.tick()
        seen.append((_title(view), view._mosaic_well))
        said.clear()

    view, _plan = _marks_view(
        page, monkeypatch, before_the_question=on_the_going_screen
    )
    ((going_title, going_well),) = seen

    assert going_title.endswith("; click a field to open its frame")
    assert view.state is not None
    assert view.state.screen == "marks"
    assert view._mosaic_well == going_well
    assert _title(view).endswith(
        "; click to add an object, click a circle to remove it"
    )
    # And back: the going screen says again what a click does there.
    said.update(running=RUN_THE_RECIPE)
    view.tick()
    assert view.state.screen == "going"
    assert _title(view).endswith("; click a field to open its frame")


@pytest.mark.usefixtures("a_marks_question")
def test_the_browser_gets_the_plate_order_after_the_scan_screen_drew_the_scans_order(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The server's value alone says nothing: param takes a reorder for no change and Panel
    # then sends nothing, so the browser kept B3 before B2 (seen by /ui-check, FM-161).
    browser: list[Any] = []

    def draw_in_a_browser(view: ToolView) -> None:
        browser.append(view.mosaic_well.get_root(Document()))
        assert [value for _label, value in browser[0].options] == ["B3", "B2"]

    _marks_view(
        page, monkeypatch, wells=("B3", "B2"), before_the_question=draw_in_a_browser
    )

    assert [value for _label, value in browser[0].options] == ["B2", "B3"]


def test_the_browser_gets_the_choices_wells_in_the_order_the_keys_walk_them(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    model = view.choice_well.get_root(Document())
    view._sync_choice_well(("A1", "A2"), {}, listed=False)
    assert [value for _label, value in model.options] == ["A1", "A2"]

    # A new route that visits the same wells the other way round: the same labels and values.
    view._sync_choice_well(("A2", "A1"), {}, listed=False)

    assert [value for _label, value in model.options] == ["A2", "A1"]


def test_an_empty_select_on_a_page_is_written_without_recursing() -> None:
    # #1204 D3: a STOP in the wells' scan left the well select with no option and the tool said
    # `the well view failed: RecursionError`. A trigger by hand of an empty `options` recurses
    # in a widget that a document holds, and in no other: without the Document this cannot fail.
    for before in ((), (("B2", "B2"), ("B3", "B3"))):
        select = pn.widgets.Select(options=dict(before))
        select.get_root(Document())

        tool_page_mod._set_options(select, ())

        assert select.options == {}, before


def test_the_warning_line_carries_the_class_ui_check_reads_it_by(
    page: PlatePage,
) -> None:
    # #1204 D3: without the class `/ui-check` reads `warning line: none` over a red line.
    view = shown(page)

    assert tool_page_mod.WARNING_LINE_NAME in view.message.css_classes


def test_the_same_wells_in_another_order_still_reach_the_browser() -> None:
    # FM-384 holds after D3: param takes a reorder for no change and Panel sends nothing.
    select = pn.widgets.Select(options={"B3": "B3", "B2": "B2"})
    model = select.get_root(Document())

    tool_page_mod._set_options(select, (("B2", "B2"), ("B3", "B3")))

    assert [value for _label, value in model.options] == ["B2", "B3"]


def test_n_and_p_go_through_the_choice_screens_wells_and_stop_at_each_end(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    assert view.choice_well.value == "A1"
    assert view.choice_keys_line.visible
    assert view.choice_keys_line.object == "Keys: N next well, P previous well"

    _key(view, "n")
    assert view.choice_well.value == "A2"
    assert view.image_view.figure.title.text.startswith("A2")
    _key(view, "n")
    assert view.choice_well.value == "A2"
    _key(view, "PageUp")
    assert view.choice_well.value == "A1"
    _key(view, "p")
    assert view.choice_well.value == "A1"
    _key(view, "PageDown")
    assert view.choice_well.value == "A2"
    # A key of the marks' table that the wells do not use changes nothing.
    _key(view, "d")
    assert view.choice_well.value == "A2"


def test_the_done_screen_has_no_well_key(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch, asked=False)
    assert view.state is not None
    assert view.state.screen == "done"
    assert view.choice_well.value == "A1"

    _key(view, "n")

    assert view.choice_well.value == "A1"
    assert not view.choice_keys_line.visible


def test_the_choices_keys_line_is_not_shown_for_a_single_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch, wells=("A1",), stops=(("A1", 0, 3),))
    assert view.choice_well.value == "A1"

    assert not view.choice_keys_line.visible


def test_n_and_p_do_nothing_in_the_shift_view_whose_well_select_is_hidden(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _record, _seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    assert view._shift_view
    assert not view.choice_keys_line.visible

    _key(view, "n")

    view.shift_switch.value = SHIFT_SWITCH[0]
    assert view.choice_well.value == "A1"
    assert view.choice_keys_line.visible


def test_n_and_p_in_the_editor_still_go_to_the_next_field_not_the_next_well(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, calls = _editing(page, monkeypatch)
    well = view.choice_well.value

    _key(view, "n")

    assert calls[-1] == ("visit_field", "A1_r001")
    assert view.choice_well.value == well


# --- the choice screen (m5 §34, #947) ----------------------------------------------------------
#
# The page's recipe is ``PLATE_TO_NIS`` at version 9: its step ``choice`` asks ``CHOICE_ASK``. The
# run document holds what the steps before it leave: the plan, the scan and the cells of
# ``seed_run`` (two wells, the upright camera of ``tests/select_fields_seed.py``) and a ``route``
# record written by hand, with the stops the tests count; the wells' mosaics are a builder over
# the seed's plan, held on the page. Nothing runs: the record is what the survey would have left.

CHOICE_WELLS = ("A1", "A2")
CHOICE_TEXT = "Check the fields on each well, then save the list"
#: Each stop: its well, the index of the field of the seed's plan it sits on, the objects it holds.
CHOICE_STOPS = (("A1", 0, 3), ("A1", 3, 2), ("A2", 1, 4))
STARTED = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
TOOK_S = 68.0


def _route_of(seed: Seed, stops: tuple[tuple[str, int, int], ...]) -> RouteResult:
    positions = []
    for order, (well, index, objects) in enumerate(stops):
        field = next(f for f in seed.plan.fields if (f.well, f.index) == (well, index))
        positions.append(
            RoutePosition(
                order=order,
                well=well,
                name=f"{well}_r{order:03d}",
                x_um=field.x_um,
                y_um=field.y_um,
                z_um=None,
                pfs_offset=None,
                counts={"single": objects},
            )
        )
    return RouteResult(
        objective=FORTY,
        matrix_um_per_px=UPRIGHT,
        image_shape_px=SEED_SHAPE,
        fov_um=(400.0, 300.0),
        labels=("single",),
        positions=tuple(positions),
        uncovered={},
        distance_um=0.0,
        travel_s=None,
    )


def _write_route(
    page: PlatePage,
    result: RouteResult | None,
    *,
    status: StageStatus = StageStatus.done,
    band_um: float = WALL_MARGIN_UM,
    started: datetime = STARTED,
    took_s: float = TOOK_S,
    params: dict[str, Any] | None = None,
) -> None:
    """The ``route`` record of a choice: ``done`` with its result, or ``stopped``, ``failed`` or ``running`` with none."""
    write_stage(
        page.run_doc,
        StageRecord(
            plugin="route",
            provides="route",
            attempt="r1",
            status=status,
            started_utc=started,
            finished_utc=None
            if status is StageStatus.running
            else started + timedelta(seconds=took_s),
            profile=Profile.demo().microscope.name,
            dry_run=False,
            smc_version="0",
            params={"wall_margin_um": band_um, "selector": "low-mag-survey"}
            if params is None
            else params,
            result=result.model_dump(mode="json")
            if result is not None and status is StageStatus.done
            else None,
        ),
    )


def _the_choice(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    *,
    mosaic: bool = True,
    band_um: float = WALL_MARGIN_UM,
    status: StageStatus = StageStatus.done,
    stops: tuple[tuple[str, int, int], ...] = CHOICE_STOPS,
    asked: bool = True,
    flips: MapFlips | None = None,
    missing: int = 0,
    wells: tuple[str, ...] = CHOICE_WELLS,
) -> tuple[ToolView, Seed]:
    """The choice screen on a connected stand, drawn: a view that has read the document and ticked once.

    ``asked=False`` leaves every step ended (the done screen), the records the same. ``missing``
    leaves that many of A1's fields out of the mosaic (frames that did not come).
    """
    connect(page)
    cells = [
        cell_at(well, dx, dy)
        for well in wells
        for dx, dy in ((0.0, 0.0), (100.0, -50.0), (-200.0, 300.0))
    ]
    seed = seed_run(
        page.run_doc.parent,
        cells=cells,
        wells=wells,
        write_frames=False,
        classes=("single",),
    )
    held = hold_mosaics(page, monkeypatch)
    if mosaic:
        builder = WellMosaics(page.run_doc.parent, seed.plan, max_px=400)
        left_out = {f.name for f in seed.plan.fields if f.well == "A1"}
        left_out = set(sorted(left_out)[:missing])
        for field in seed.plan.fields:
            if field.name not in left_out:
                builder.put(_mosaic_shown(seed.plan, field.name))
        builder.finish("done", page.run_doc)
        held.builder = builder
    if flips is not None:
        real_view = page.view
        monkeypatch.setattr(
            page, "view", lambda: dataclasses.replace(real_view(), facing=flips)
        )
    _write_route(page, _route_of(seed, stops), band_um=band_um, status=status)
    if asked:
        ask(page, "choice", CHOICE_ASK, CHOICE_TEXT)
    else:
        finish(page)
    return shown(page), seed


def _choosing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, *, elapsed_s: float = 75.0
) -> None:
    """The page reports a ``route`` activity that has run ``elapsed_s``: a choice being made again."""
    real = page.status
    monkeypatch.setattr(
        page,
        "status",
        lambda: dataclasses.replace(
            real(),
            running="route",
            clock=RunClock(elapsed_s=elapsed_s, first=None, last=None),
        ),
    )


def _drawn_outlines(view: ToolView) -> int:
    return len(view.image_view.overlay_sources["outlines"].data["xs"])


def test_the_choice_screen_is_a_narrow_left_column_and_the_picture_on_the_right(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)

    assert view.state is not None
    assert (view.state.screen, view.state.label) == ("choice", LABEL_SAVE_LIST)
    # The column is shown in place of the screens' own, by visibility (m5 §34 D9); the right
    # half holds the picture, and the two maps of the focus screen are not drawn.
    assert view.choice_column.visible
    assert not view.left.visible
    assert view.choice_column.width == CHOICE_LEFT_PX == 360
    assert view.right.visible
    assert not view.maps.visible
    # Its own words and button: one Save is seen, the screens' is in the hidden column.
    # The card is the screen's own, in the choice column, with the press of its own button
    # (m5 §30.15 D99); the screens' card is hidden with its column (FM-174).
    assert view.choice_panel.headline.object == CHOICE_TEXT
    assert view.choice_panel.press.object == f'1. Press "{LABEL_SAVE_LIST}"'
    assert view.choice_panel.panel.visible
    assert not view.state_panel.panel.visible
    assert seen_buttons(view, LABEL_SAVE_LIST) == 1
    assert seen_buttons(view, CHOOSE_AGAIN_LABEL) == 1
    assert (view.choice_button.label, view.choice_button.disabled) == (
        LABEL_SAVE_LIST,
        False,
    )
    assert view.choice_button.description is None
    assert (view.band_input.start, view.band_input.end, view.band_input.step) == (
        0.0,
        5000.0,
        50.0,
    )
    assert view.band_input.css_classes == ["smc-tool-band"]
    assert view.choose_again_button.css_classes == ["smc-tool-choose-again"]
    assert view.choice_well.css_classes == ["smc-tool-choice-well"]
    assert view.choice_layers.css_classes == ["smc-tool-choice-layers"]
    assert view.choice_layers.options == list(CHOICE_LAYERS)
    assert view.choice_layers.value == list(CHOICE_LAYERS)
    # The other screens' own rows are away, and the right half's bar offers the well and the layers.
    assert not view.controls.visible
    assert view.choice_well.visible
    assert view.choice_layers.visible
    assert not view.right_view.visible


@pytest.mark.parametrize(
    ("band_um", "line"),
    [
        (
            WALL_MARGIN_UM,
            BAND_IN_USE_MEASURED.format(band=WALL_MARGIN_UM),
        ),
        (
            600.0,
            BAND_IN_USE_CHANGED.format(band=600.0, stand=WALL_MARGIN_UM),
        ),
    ],
    ids=["the stands own", "changed"],
)
def test_the_band_line_says_measured_at_800_and_changed_otherwise(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, band_um: float, line: str
) -> None:
    view, _seed = _the_choice(page, monkeypatch, band_um=band_um)

    assert view.band_line.object == line
    # The input is filled with the value in use when the screen appears (m5 §34 D3).
    assert view.band_input.value == band_um
    # The words of the design, as the operator reads them.
    assert BAND_IN_USE_MEASURED.format(band=800.0) == (
        "In use: 800 um, measured on the Ti2-E's 10x frames of 2026-11-24"
    )
    assert BAND_IN_USE_CHANGED.format(band=600.0, stand=800.0) == (
        "In use: 600 um, changed from the stand's 800 um"
    )


def test_the_band_in_use_is_read_from_the_record_and_not_remembered(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-151: another tab chose again at 600; this tab's next refresh says what the record says.
    view, seed = _the_choice(page, monkeypatch)
    assert view.band_input.value == 800.0

    _write_route(page, _route_of(seed, CHOICE_STOPS), band_um=600.0, took_s=70.0)
    update(view)

    assert view.band_line.object == BAND_IN_USE_CHANGED.format(band=600.0, stand=800.0)
    assert view.band_input.value == 600.0


def test_the_layers_are_the_records_on_the_well_with_the_first_stops_well_chosen(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)

    # A1 holds two of the three stops, the objects of the well's cells (three) are drawn, the
    # route runs through the two in the list's order, the fields carry the list's numbers.
    names = view.image_view.overlay_names
    assert names == {"Band", "Cells", "Fields", "Route"}
    assert view.choice_well.value == "A1"
    assert _drawn_outlines(view) == 2
    assert view.image_view.overlay_sources["outline_texts"].data["text"] == ["1", "2"]
    assert len(view.image_view.overlay_sources["points"].data["x"]) == 3
    assert len(view.image_view.overlay_sources["path"].data["x"]) == 2
    assert view.image_view.overlay_sources["ring"].data["xs"]
    assert view.image_view.figure.title.text == CHOICE_TITLE.format(
        well="A1", band=800.0
    )
    # The order numbers are the route's yellow and the legend and the zoom's hint say the colours.
    texts = view.image_view.overlay_renderers["outlines"][1]
    assert texts.text_color == "#ffd54f"
    assert view.legend_line.object == LAYERS_LEGEND.format(scan=FORTY)
    assert view.legend_line.object == (
        f"orange: the band left out; cyan: the objects found; green: the {FORTY} fields; "
        "yellow: the route and its order"
    )
    picture = page.mosaics().picture("A1")  # type: ignore[union-attr]
    assert picture is not None
    assert view.zoom_hint.object == ZOOM_HINT.format(um=picture.canvas.um_per_px)
    assert view.zoom_hint.object.startswith(
        "Wheel: zoom in to the mosaic's own pixels ("
    )


@pytest.mark.parametrize(
    "flips",
    [MapFlips(), MapFlips(x=True), MapFlips(y=True), MapFlips(True, True)],
    ids=["none", "x", "y", "both"],
)
def test_the_cells_are_drawn_where_the_picture_faces_the_operator(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, flips: MapFlips
) -> None:
    from smc.ui.well_mosaic import drawn_point

    view, seed = _the_choice(page, monkeypatch, flips=flips)

    mosaics = page.mosaics()
    assert mosaics is not None
    picture = mosaics.picture("A1")
    assert picture is not None
    scale = picture.canvas.um_per_px
    cells = [c for c in seed.cells if c.well == "A1"]
    points = view.image_view.overlay_sources["points"].data
    expected = [drawn_point(picture.canvas, flips, c.x_um, c.y_um) for c in cells]
    assert points["x"] == pytest.approx([col * scale for _row, col in expected])
    assert points["y"] == pytest.approx([row * scale for row, _col in expected])


def test_the_well_select_lists_every_well_with_its_counts(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)

    assert view.choice_well.options == {
        "A1: 2 fields, 5 objects": "A1",
        "A2: 1 field, 4 objects": "A2",
    }
    assert view.choice_line.object == CHOICE_COUNTS.format(
        band=800.0, fields="3 fields", objects="9 objects", wells="2 wells"
    )
    assert view.choice_line.object == "At 800 um: 3 fields holding 9 objects in 2 wells"

    # The operator's choice holds across ticks (FM-151), and draws that well.
    view.choice_well.value = "A2"
    assert view.choice_well.value == "A2"
    view.tick()
    view.tick()
    assert view.choice_well.value == "A2"
    assert _drawn_outlines(view) == 1
    assert view.image_view.figure.title.text == CHOICE_TITLE.format(
        well="A2", band=800.0
    )


def test_a_well_with_no_stop_says_so_and_the_first_well_with_a_stop_is_drawn(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch, stops=(("A2", 1, 4),))

    assert view.choice_well.options == {
        "A1: no field": "A1",
        "A2: 1 field, 4 objects": "A2",
    }
    assert view.choice_well.value == "A2"
    assert view.choice_line.object == "At 800 um: 1 field holding 4 objects in 1 well"
    # A well with no stop is a picture all the same: the band, the cells, no field.
    view.choice_well.value = "A1"
    assert _drawn_outlines(view) == 0
    assert view.image_view.overlay_names == {"Band", "Cells", "Fields", "Route"}


def test_a_well_the_operator_never_chose_follows_the_next_choice_to_its_first_well_with_a_stop(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The tick writes the select to show the well it drew; that write is not a choice (FM-145,
    # FM-151): the next choice, with no stop in A1, moves the picture to A2. Only a well the
    # operator picked holds.
    view, seed = _the_choice(page, monkeypatch)
    assert view.choice_well.value == "A1"
    assert view._choice_well_chosen is False

    _write_route(page, _route_of(seed, (("A2", 1, 4),)), took_s=70.0)
    update(view)

    assert view.choice_well.value == "A2"
    assert view._choice_well_chosen is False
    assert view.image_view.figure.title.text == CHOICE_TITLE.format(
        well="A2", band=800.0
    )

    view.choice_well.value = "A1"
    assert view._choice_well_chosen is True
    _write_route(page, _route_of(seed, (("A2", 1, 4),)), took_s=71.0)
    update(view)
    assert view.choice_well.value == "A1"


def test_the_choice_keeps_the_red_boxes_of_the_fields_the_mosaic_lacks_and_draws_it_unstretched(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D7 keeps the missing fields' outline of the well's mosaic (§30.11 D41), and D39 draws the
    # mosaic's own 8 bits: its dark grey for the pixels no frame reached must reach the screen
    # as it is, which a second stretch of the view would turn white.
    view, _seed = _the_choice(page, monkeypatch, missing=1)

    assert view.choice_well.value == "A1"
    assert view.image_view.boxes_source.data["colour"] == [MISSING_COLOUR]
    assert _title(view) == (
        f"{CHOICE_TITLE.format(well='A1', band=800.0)}; "
        f"{MOSAIC_MISSING_OUTLINED.format(count=1)}"
    )
    mosaics = page.mosaics()
    assert mosaics is not None
    picture = mosaics.picture("A1")
    assert picture is not None
    assert np.array_equal(_drawn(view), drawn_grey(picture, view._flips()))
    assert (_drawn(view) == UNPLACED_GREY).any()


def test_a_failure_of_the_choice_drawing_is_a_line_and_one_log_and_costs_the_tick_nothing_else(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    view, seed = _the_choice(page, monkeypatch)

    def broken(self: WellMosaics, well: str) -> None:
        raise RuntimeError("the picture could not be made")

    monkeypatch.setattr(WellMosaics, "picture", broken)
    _write_route(page, _route_of(seed, CHOICE_STOPS), took_s=70.0)
    with caplog.at_level(logging.ERROR, logger="smc.ui.tool_page"):
        update(view)
        view.tick()
        view.tick()

    failed = [r for r in caplog.records if "choice screen" in r.getMessage()]
    assert len(failed) == 1
    assert view.message.object == (
        "the choice view failed: RuntimeError (see the server's log)"
    )
    # The rest of the tick drew: the strip is the page's, and the screen is still the choice.
    assert view.strip.object
    assert view.state is not None
    assert view.state.screen == "choice"


def test_a_layer_unticked_is_hidden_and_the_picture_stays(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, seed = _the_choice(page, monkeypatch)
    calls = _show_calls(view, monkeypatch)
    before = _drawn(view).copy()

    view.choice_layers.value = ["Cells", "Route"]

    renderers = view.image_view.overlay_renderers
    assert [
        renderers[kind][0].visible for kind in ("ring", "points", "outlines", "path")
    ] == [
        False,
        True,
        False,
        True,
    ]
    # The picture is not drawn again for a toggle, and the picture is the same.
    assert calls == []
    assert np.array_equal(_drawn(view), before)
    # A new choice keeps what the operator unticked: the layers are the view's.
    _write_route(page, _route_of(seed, CHOICE_STOPS), took_s=70.0)
    update(view)
    assert len(calls) == 1
    assert renderers["ring"][0].visible is False
    assert renderers["points"][0].visible is True


def test_the_picture_is_drawn_again_only_when_what_it_is_made_of_changed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-145: a tick that finds the record, the well, the flips and the mosaic the same draws nothing,
    # and the scan is read once for the cells record and the route record it was read for (D12).
    loads: list[Path] = []
    real_load = tool_page.load_scan

    def counting(path: Path) -> Any:
        loads.append(path)
        return real_load(path)

    monkeypatch.setattr(tool_page, "load_scan", counting)
    view, seed = _the_choice(page, monkeypatch)
    calls = _show_calls(view, monkeypatch)
    assert len(loads) == 1

    for _ in range(3):
        view.tick()
    view.refresh()
    view.tick()
    assert calls == []
    assert len(loads) == 1

    # Another well: drawn once, and the scan is not read again for it.
    view.choice_well.value = "A2"
    assert len(calls) == 1
    assert len(loads) == 1
    # A new route record: drawn once, the scan read again for it.
    _write_route(page, _route_of(seed, CHOICE_STOPS), took_s=70.0)
    update(view)
    assert len(calls) == 2
    assert len(loads) == 2
    view.tick()
    assert len(calls) == 2


def test_choose_again_waits_only_for_a_number_and_while_an_activity_goes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)

    # Open for the band in use too: a number typed reaches the server when the press blurs the
    # input, and a button drawn disabled at that moment swallows the click (measured by
    # ``/ui-check``, #947). The press says "in use" instead (the next test).
    assert not view.choose_again_button.disabled
    assert view.choose_again_button.description is None
    view.band_input.value = 1500.0
    assert not view.choose_again_button.disabled
    view.band_input.value = 800.0
    assert not view.choose_again_button.disabled
    view.band_input.value = None
    assert view.choose_again_button.disabled
    assert view.choose_again_button.description == BAND_NOT_TYPED
    # An activity that goes holds it back, with its name, whatever is typed.
    view.band_input.value = 1500.0
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.tick()
    assert view.choose_again_button.disabled
    assert view.choose_again_button.description == "slow is running"
    assert view.band_input.disabled
    Slow.release.set()
    assert page.join(WAIT_S)
    view.tick()
    assert not view.choose_again_button.disabled
    assert not view.band_input.disabled


def test_the_tools_picture_leaves_no_padding_so_the_choice_fills_the_height(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §34 D9: the choice's well is drawn as tall as the figure's frame. With Bokeh's
    # padding it was 564 px of 620 (`/ui-check`, #947). Both ranges: one alone stretches it.
    view, _seed = _the_choice(page, monkeypatch)

    assert view.image_view.figure.x_range.range_padding == 0.0
    assert view.image_view.figure.y_range.range_padding == 0.0


def test_pressing_choose_again_with_the_band_in_use_says_so_and_starts_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    sent: list[float] = []
    monkeypatch.setattr(page, "choose_again", sent.append)

    view.choose_again_button.clicks += 1

    assert sent == []
    assert view.message.object == BAND_SAME
    # Another band goes through.
    view.band_input.value = 1500.0
    view.choose_again_button.clicks += 1
    assert sent == [1500.0]


def test_pressing_choose_again_after_a_choice_that_failed_runs_it_with_the_same_band(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The way out of a choice that was stopped (D5): the band in use is the attempt's, and the
    # press is a retry, not a refusal.
    view, _seed = _the_choice(page, monkeypatch)
    _write_route(page, None, status=StageStatus.stopped, band_um=1500.0, took_s=12.0)
    update(view)
    sent: list[float] = []
    monkeypatch.setattr(page, "choose_again", sent.append)
    assert view.band_input.value == 1500.0

    view.choose_again_button.clicks += 1

    assert sent == [1500.0]


def test_a_band_being_typed_is_not_overwritten_by_a_tick(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-145: the input is filled with the value in use when it changes, never over what is typed.
    view, _seed = _the_choice(page, monkeypatch)

    view.band_input.value = 1500.0
    for _ in range(3):
        view.tick()
    view.refresh()
    view.tick()

    assert view.band_input.value == 1500.0
    # The line says the value in use, which is not what is typed.
    assert view.band_line.object == BAND_IN_USE_MEASURED.format(band=800.0)


def test_choose_again_sends_the_typed_band_to_the_page(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    sent: list[float] = []

    def accepted(band_um: float) -> None:
        # What the session does on a start: the strip's line is its own, not the last
        # activity's (``say``), so that the view takes nothing for a refusal.
        sent.append(band_um)
        page.session.say("")

    monkeypatch.setattr(page, "choose_again", accepted)

    view.band_input.value = 1500.0
    view.choose_again_button.clicks += 1

    assert sent == [1500.0]
    assert view.message.object == ""


def test_a_choice_that_started_and_ended_inside_the_press_is_not_taken_for_a_refusal(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A route that takes less than the call: nothing runs when the press looks, and the strip
    # holds the outcome of an activity that did start. Only the count of ended activities tells it
    # from a refusal, which is what goes to the warning line (FM-151).
    view, _seed = _the_choice(page, monkeypatch)

    def quick(band_um: float) -> None:
        Slow.release.set()
        page.run("slow", [])
        assert page.join(WAIT_S)

    monkeypatch.setattr(page, "choose_again", quick)

    view.band_input.value = 1500.0
    view.choose_again_button.clicks += 1

    assert page.status().running is None
    assert page.status().outcome
    assert view.message.object == ""


def test_a_press_of_choose_again_with_no_number_typed_raises_the_words_the_page_shows(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The button is drawn disabled while the box is empty, but a browser that did not draw it
    # yet (or a script) presses it: the handler says why, in words, and sends nothing.
    view, _seed = _the_choice(page, monkeypatch)
    sent: list[float] = []
    monkeypatch.setattr(page, "choose_again", sent.append)
    view.band_input.value = None

    with pytest.raises(ValueError, match=re.escape(BAND_NOT_TYPED)):
        view.on_choose_again()

    assert sent == []


def test_a_well_picked_on_a_stale_choice_screen_changes_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-169: the select is read again on the server; after the export failed the screen is the
    # *ended* one, and a pick from a tab that still draws the choice moves no picture.
    view, _seed = _the_choice(page, monkeypatch)
    stamp(page, "answered", "choice")
    stamp(page, "started", "export")
    stamp(page, "ended", "export", how="failed")
    before = (view._choice_well, view._choice_well_chosen)

    view.on_choice_well("A2")

    assert (view._choice_well, view._choice_well_chosen) == before


def test_a_press_of_choose_again_off_the_choice_question_does_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-169: a tab that still draws the choice after the list was saved changes nothing.
    view, _seed = _the_choice(page, monkeypatch)
    sent: list[float] = []
    monkeypatch.setattr(page, "choose_again", sent.append)
    view.band_input.value = 1500.0
    finish(page)

    view.on_choose_again()

    assert sent == []
    assert view.state is not None
    assert view.state.screen == "done"


@pytest.mark.parametrize("typed", [-5.0, float("nan"), 9000.0])
def test_a_band_the_session_refuses_is_said_on_the_warning_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, typed: float
) -> None:
    # The session reads the state itself and says what it refuses (m5 §34 D4); nothing started.
    view, _seed = _the_choice(page, monkeypatch)
    before = page.activities_ended

    view.band_input.value = typed
    view.choose_again_button.clicks += 1

    assert view.message.object.startswith("Choose again: the band is ")
    assert "give a number from 0 to 5000 um" in view.message.object
    assert page.status().running is None
    assert page.activities_ended == before


def test_a_choice_that_cannot_start_for_another_activity_says_its_name(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)

    view.band_input.value = 1500.0
    view.choose_again_button.clicks += 1

    assert view.message.object == "slow is running"


def test_the_choosing_line_says_the_elapsed_time_and_the_last_choices(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, seed = _the_choice(page, monkeypatch)
    # Another tab (or the press of this one) started a choice at 1500 um: its record is running.
    _write_route(
        page,
        None,
        status=StageStatus.running,
        band_um=1500.0,
        started=STARTED + timedelta(minutes=10),
    )
    with monkeypatch.context() as running:
        _choosing(page, running, elapsed_s=75.0)
        view.tick()
        _the_choosing_is_said(view)
    # The choice ends done at 1500: its layers replace the last ones, its band is in use.
    _write_route(
        page,
        _route_of(seed, (("A1", 0, 3),)),
        band_um=1500.0,
        started=STARTED + timedelta(minutes=10),
        took_s=90.0,
    )
    update(view)
    assert view.band_line.object == BAND_IN_USE_CHANGED.format(band=1500.0, stand=800.0)
    assert view.band_input.value == 1500.0
    assert view.image_view.figure.title.text == CHOICE_TITLE.format(
        well="A1", band=1500.0
    )
    assert _drawn_outlines(view) == 1
    assert view.choice_line.object == CHOICE_COUNTS.format(
        band=1500.0, fields="1 field", objects="3 objects", wells="1 well"
    )


def _the_choosing_is_said(view: ToolView) -> None:
    """What the screen says 75 s into a choice at 1500 um that follows one of 68 s at 800 um."""
    assert view.choice_line.object == CHOOSING.format(
        band=1500.0, elapsed="1:15", last="1:08"
    )
    assert view.choice_line.object == (
        "Choosing the fields again with a band of 1500 um: 1:15 so far; the last choice "
        "took 1:08. STOP ends it once the selector has read the wells."
    )
    # Everything that would start another choice or write the list waits, the typed band too.
    assert view.band_input.disabled
    assert view.choose_again_button.disabled
    assert view.choice_button.disabled
    assert view.choice_button.description == "route is running"
    # The picture keeps the last choice's layers, titled with both bands (D5).
    assert view.image_view.overlay_names == {"Band", "Cells", "Fields", "Route"}
    assert view.image_view.figure.title.text == CHOICE_TITLE_AGAIN.format(
        well="A1", band=800.0, new=1500.0
    )
    # The band in use stays the last choice's until the new one ends.
    assert view.band_line.object == BAND_IN_USE_MEASURED.format(band=800.0)


def test_the_first_choice_a_view_sees_says_no_time_to_compare_with(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A tab opened in the middle of a choice never saw the last one end: no "last choice took",
    # and the picture is the mosaic and the band the choice is made with, no field.
    _the_choice(page, monkeypatch)
    _write_route(
        page,
        None,
        status=StageStatus.running,
        band_um=1500.0,
        started=STARTED + timedelta(minutes=10),
    )
    _choosing(page, monkeypatch, elapsed_s=5.0)

    view = shown(page)

    assert view.choice_line.object == CHOOSING_FIRST.format(band=1500.0, elapsed="0:05")
    assert view.image_view.overlay_names == {"Band"}
    assert view.image_view.figure.title.text == CHOICE_TITLE_FIRST.format(
        well="A1", new=1500.0
    )


def test_a_choice_that_was_stopped_leaves_the_band_alone_and_save_waits(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, seed = _the_choice(page, monkeypatch)
    assert not view.choice_button.disabled

    _write_route(page, None, status=StageStatus.stopped, band_um=1500.0, took_s=12.0)
    update(view)

    why = "the last run of route ended stopped; run it again"
    assert view.choice_line.object == CHOICE_NOT_USABLE.format(why=why)
    assert view.choice_button.disabled
    assert view.choice_button.description == CHOICE_NOT_USABLE.format(why=why)
    # The picture is the mosaic and the band of the attempt: no field, no cell, no route.
    assert view.image_view.overlay_names == {"Band"}
    assert view.image_view.figure.title.text == CHOICE_TITLE_NONE.format(
        well="A1", band=1500.0
    )
    # The options carry no counts (there is no choice to count), the band typed is the attempt's,
    # and *Choose again* is open for the same number: that is the way out (D5).
    assert view.choice_well.options == {"A1": "A1", "A2": "A2"}
    assert view.band_input.value == 1500.0
    assert not view.choose_again_button.disabled
    # Pressing Save is refused with the same words, and writes no answer.
    calls = spy_run_recipe(page, monkeypatch)
    view.choice_button.clicks += 1
    assert calls == []
    # The next choice ends done: Save is open again, the layers are drawn.
    _write_route(page, _route_of(seed, CHOICE_STOPS), band_um=1500.0, took_s=80.0)
    update(view)
    assert not view.choice_button.disabled
    assert view.image_view.overlay_names == {"Band", "Cells", "Fields", "Route"}


def test_save_is_refused_for_a_choice_another_tab_replaced(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The list is written from the latest ``route`` record: a Save drawn for another one would
    # write a choice the operator never saw (m5 §34 D1, FM-169).
    view, seed = _the_choice(page, monkeypatch)
    calls = spy_run_recipe(page, monkeypatch, refuse="the recipe was run")
    before = events(page)

    _write_route(page, _route_of(seed, CHOICE_STOPS), band_um=600.0, took_s=70.0)
    view.choice_button.clicks += 1

    assert view.message.object == CHOICE_CHANGED
    assert calls == []
    assert events(page) == before
    # The tab drew the new record meanwhile: the next Save reaches the recipe.
    view.choice_button.clicks += 1
    assert calls == [1]
    assert view.message.object == "the recipe was run"


def test_try_again_on_a_tab_that_never_drew_the_choice_reaches_the_recipe(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The stale-Save guard belongs to the choice screen alone: after a failed save a tab opened
    # now draws the *ended* screen with a ``route`` record on disk and no choice drawn, and the
    # operator's way out is *Try again*, which must reach the recipe (FM-43: the guard's other side).
    _view, _seed = _the_choice(page, monkeypatch)
    stamp(page, "answered", "choice")
    stamp(page, "started", "export")
    stamp(page, "ended", "export", how="failed")
    fresh = shown(page)
    calls = spy_run_recipe(page, monkeypatch, refuse="the recipe was run")

    assert fresh.state is not None
    assert fresh.state.screen == "ended"
    fresh.button.clicks += 1

    assert calls == [1]
    assert fresh.message.object == "the recipe was run"


def test_a_save_pressed_before_the_tab_drew_anything_is_not_called_stale(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A view that never ticked holds no route key to compare: it has nothing drawn that the
    # record could have replaced, so the press is the recipe's (``_drawn`` is the guard's first
    # condition).
    _the_choice(page, monkeypatch)
    never_drawn = ToolView(page)
    calls = spy_run_recipe(page, monkeypatch, refuse="the recipe was run")

    never_drawn.choice_button.clicks += 1

    assert never_drawn.message.object != CHOICE_CHANGED
    assert calls == [1]


def _write_shift(
    page: PlatePage,
    measured: ObjectiveShiftResult,
    *,
    started: datetime = STARTED - timedelta(hours=1),
    reads: dict[str, ReadRecord | None] | None = None,
) -> None:
    """``objective-shift``'s record in the run document, as the recipe's stage wrote it an hour before the choice (``started`` another time: another measure; ``reads``: the attempts it read)."""
    write_stage(
        page.run_doc,
        StageRecord(
            plugin="objective-shift",
            provides="objective-shift",
            attempt="s1",
            status=StageStatus.done,
            started_utc=started,
            finished_utc=started + timedelta(minutes=10),
            profile=Profile.demo().microscope.name,
            dry_run=False,
            smc_version="0",
            params={},
            reads={} if reads is None else reads,
            result=measured.model_dump(mode="json"),
        ),
    )


def _write_walls(page: PlatePage, attempt: str) -> None:
    """A record of a stage whose slot another stage read: a new ``attempt`` of it leaves that other stage stale."""
    write_stage(
        page.run_doc,
        StageRecord(
            plugin="walls-stub",
            provides="walls-stub",
            attempt=attempt,
            status=StageStatus.done,
            started_utc=STARTED - timedelta(hours=2),
            finished_utc=STARTED - timedelta(hours=2),
            profile=Profile.demo().microscope.name,
            dry_run=False,
            smc_version="0",
            params={},
            result={},
        ),
    )


def test_the_shift_line_says_the_lists_own_rule(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, seed = _the_choice(page, monkeypatch)

    # No shift measured on this plate: said, with nis-export's own line (D8).
    assert view.shift_line.object == SHIFT_NOT_ADDED.format(
        map=TEN,
        line=(
            f"the shift between {TEN} and {FORTY} was not measured on this plate "
            "(objective-shift): the list is not corrected for it"
        ),
    )
    assert view.shift_line.object.endswith(
        "In NIS-Elements the cells may lie off the centre of their fields."
    )
    # The left column is the same in both views of the choice (m5 §37 D1), so its line names no
    # drawing of one of them: the shift view draws no cell and no field.
    assert view.shift_line.object.startswith("The fields are chosen on the ")

    well = ShiftWell(
        well="A1",
        edges=(),
        origin_centre_xy_um=None,
        target_centre_xy_um=None,
        radius_um=None,
        rms_um=None,
        shift_xy_um=(12.5, -3.0),
        problem=None,
    )
    measured = ObjectiveShiftResult(
        origin=TEN,
        target=FORTY,
        wells=(well,),
        shift_xy_um=(12.5, -3.0),
        spread_um=None,
        max_spread_um=5.0,
        problem=None,
        profile_xy_um=None,
        calibration_origin="the run document",
        calibration_target="the run document",
        frames=8,
        folder=None,
        elapsed_s=1.0,
        # As this code writes it: a shift measured from the texture is the one applied.
        measured_from="texture",
    )
    _write_shift(page, measured)
    # The same choice, the scan read again for the shift it did not hold: a new route record.
    _write_route(page, _route_of(seed, CHOICE_STOPS), took_s=70.0)
    update(view)

    assert view.shift_line.object == SHIFT_ADDED.format(
        map=TEN, scan=FORTY, dx=12.5, dy=-3.0
    )
    assert "(+12.5, -3.0) um" in view.shift_line.object
    assert view.shift_line.object.startswith("The fields are chosen on the ")
    assert view.shift_line.object.endswith(f"so that {FORTY} images the same places.")

    # The same record as the code of before #1043 wrote it, no `measured_from`: the shift
    # is the walls' fit, and the line says that it is not added (m3 §34.8 D17).
    walls = measured.model_copy(update={"measured_from": None})
    _write_shift(page, walls)
    _write_route(page, _route_of(seed, CHOICE_STOPS), took_s=71.0)
    update(view)

    assert view.shift_line.object == SHIFT_NOT_ADDED.format(
        map=TEN,
        line=(
            f"the shift between {TEN} and {FORTY} in this run document was measured "
            "from the walls' edges alone, which the two objectives do not see at one "
            "place: the list is not corrected for it; run objective-shift again"
        ),
    )
    assert "(+12.5, -3.0)" not in view.shift_line.object


def test_a_shift_that_rounds_to_zero_is_said_with_no_minus_sign(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The demo measures a shift of a few hundredths of a micrometre: "(-0.0, +0.0) um" was what
    # the first ui-check of the choice screen photographed.
    view, seed = _the_choice(page, monkeypatch)
    monkeypatch.setattr(
        tool_page, "offset_for", lambda route, scan, shift: ((-0.04, 0.02), "")
    )
    _write_route(page, _route_of(seed, CHOICE_STOPS), took_s=70.0)
    update(view)

    assert "(+0.0, +0.0) um" in view.shift_line.object


def test_a_well_with_no_mosaic_is_drawn_on_its_outline_and_titled_so(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, seed = _the_choice(page, monkeypatch, mosaic=False)

    canvas = canvas_of(well_geometry(seed.plan.plate_plan, "A1"), 2000)
    picture = _drawn(view)
    assert picture.shape == (canvas.height_px, canvas.width_px)
    assert (picture == UNPLACED_GREY).all()
    assert view.image_view.figure.title.text == NO_MOSAIC.format(well="A1")
    # The layers are the record's: the picture is only the background.
    assert view.image_view.overlay_names == {"Band", "Cells", "Fields", "Route"}
    assert _drawn_outlines(view) == 2


def test_a_scan_the_document_cannot_load_says_why_in_the_title_without_the_run_folder(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-50, FM-125: the document is data; its refusal is words, never a path of this PC.
    def refuse(path: Path) -> Any:
        raise RuntimeError(f"{path}: the scan record holds no result")

    monkeypatch.setattr(tool_page, "load_scan", refuse)
    view, _seed = _the_choice(page, monkeypatch)

    title = view.image_view.figure.title.text
    assert title.startswith("A1: the choice cannot be drawn: ")
    assert "the scan record holds no result" in title
    assert str(page.run_doc.parent) not in title
    assert CHOICE_NOT_DRAWN.format(well="A1", why="x").startswith("A1: the choice")
    assert view.image_view.overlay_names == frozenset()
    # The select still lists the route's wells, and Save is not held back for a picture.
    assert view.choice_well.options == {
        "A1: 2 fields, 5 objects": "A1",
        "A2: 1 field, 4 objects": "A2",
    }
    assert not view.choice_button.disabled


def test_the_done_screen_shows_the_choice_read_only_with_the_band_saved(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch, band_um=600.0, asked=False)

    assert view.state is not None
    assert view.state.screen == "done"
    # The left column keeps its own, and the right shows the picture, the well, the layers.
    assert view.left.visible
    assert not view.choice_column.visible
    assert view.right.visible
    assert view.done_screen.visible
    assert view.image_view.overlay_names == {"Band", "Cells", "Fields", "Route"}
    assert view.choice_well.visible
    assert view.choice_layers.visible
    # No input and no *Choose again*, and the band is said as the list's (D10).
    assert seen_buttons(view, CHOOSE_AGAIN_LABEL) == 0
    assert seen_buttons(view, LABEL_SAVE_LIST) == 0
    assert view.band_saved_line.visible
    assert view.band_saved_line.object == BAND_SAVED.format(
        band=600.0, changed=BAND_SAVED_CHANGED.format(stand=800.0)
    )
    assert view.band_saved_line.object == (
        "The list was saved with a band of 600 um, changed from the stand's 800 um"
    )
    # The well can still be looked at.
    view.choice_well.value = "A2"
    assert _drawn_outlines(view) == 1
    # A layer can be hidden too.
    view.choice_layers.value = ["Fields"]
    assert view.image_view.overlay_renderers["outlines"][0].visible is True
    assert view.image_view.overlay_renderers["points"][0].visible is False


def test_the_done_screen_says_nothing_of_a_band_the_stand_made(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch, asked=False)

    assert view.band_saved_line.object == "The list was saved with a band of 800 um"


def test_a_dry_runs_done_screen_has_no_picture_of_a_choice(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A dry run takes no frame and keeps no choice: the done screen is as it was (D10).
    view, _seed = _the_choice(page, monkeypatch, asked=False)
    status = page.status()
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(status, dry_run=True)
    )
    view.tick()
    assert not view.right.visible
    assert view.band_saved_line.object == ""
    assert not view.choice_well.visible


def test_a_done_screen_whose_document_holds_no_route_has_no_right_half(
    page: PlatePage,
) -> None:
    connect(page)
    finish(page)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    assert not view.right.visible
    assert not halves(view)
    assert view.band_saved_line.object == ""


def test_the_picture_of_the_choice_is_taken_off_when_the_screen_goes_on(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A frame drawn after the choice carries no layer of it (m5 §34.3): the save fails, the
    # screen is *ended*, and what comes back is drawn again from nothing.
    view, _seed = _the_choice(page, monkeypatch)
    assert view.image_view.overlay_names

    stamp(page, "answered", "choice")
    stamp(page, "started", "export")
    stamp(page, "ended", "export", how="failed")
    update(view)

    assert view.state is not None
    assert view.state.screen == "ended"
    assert not view.right.visible
    assert view.image_view.overlay_names == frozenset()
    assert not view.choice_well.visible
    assert not view.choice_layers.visible
    assert view.legend_line.object == ""
    assert view.shift_line.object == ""
    assert view.left.visible
    assert not view.choice_column.visible


def test_a_new_document_forgets_the_wells_and_the_layers_chosen(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, fixed_day: date
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    view.choice_well.value = "A2"
    view.choice_layers.value = ["Cells"]
    view.band_input.value = 1500.0
    assert view._choice_well == "A2"
    assert view._route is not None

    page.new_plate()
    # The refresh alone, not a tick: a tick would draw again what the view forgot.
    view.refresh()

    assert view._choice_well is None
    assert view._choice_well_chosen is False
    assert view.choice_layers.value == list(CHOICE_LAYERS)
    assert view.choice_well.options == {}
    assert not view.choice_well.visible
    # The new document holds no ``route`` record: nothing is kept of the old one, and the
    # document is read, so its problem is the words for a record that is not there.
    assert (view._route, view._route_good) == (None, None)
    assert view._route_problem is not None
    assert "no route" in view._route_problem
    assert view._choice_s is None
    assert view._choice_scan is None
    assert view._choice_drawn is None
    assert view._band_drawn is None
    assert view._choice_options == ()
    assert view.legend_line.object == ""


def test_the_route_problem_reaches_the_pure_state_from_the_document_read_at_each_press(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The route problem reaches the pure state from the document read on the server at each press.
    view, _seed = _the_choice(page, monkeypatch, status=StageStatus.stopped)

    assert view.state is not None
    assert view.state.blocked.startswith("The fields could not be chosen: ")
    _status, _timeline, fresh = view._read()
    assert fresh.blocked == view.state.blocked


# --- the choice's second view: the shift's two frames overlaid (m5 §37, #1056) ---------------
#
# The record is written by hand, its frames are those of ``test_objective_shift_texture``'s
# scene under the run folder where ``objective-shift`` keeps them. The picture the page draws is
# compared with the one ``draw_edge`` makes of the same record, which ``test_shift_overlay``
# proves against the scene's own shift: here it is the page's wiring that is tested.


@functools.cache
def _shift_frames() -> tuple[Any, Any]:
    """The two frames of the scene the shift tests share, as the camera's 16-bit counts (built once)."""
    scene = _scene()
    return _u16(scene[0]), _u16(scene[3])


def _a_shift_record(*, first_without: bool = False) -> ObjectiveShiftResult:
    """A texture record of the choice's two wells: A1's ``+Y`` has the scene's shift, A1's ``-X`` none, A2's ``+Y`` another.

    ``first_without`` puts A1's edge with no shift first: the view opens on the first that has one.
    """
    with_shift = _shift_edge("+Y")
    without = _shift_edge("-X", shift=None, texture_problem="too little of the well")
    return _shift_record_of(
        (
            _shift_well(
                "A1", (without, with_shift) if first_without else (with_shift, without)
            ),
            _shift_well("A2", (_shift_edge("+Y", shift=(16.04, -39.96)),)),
        )
    )


def _the_shift(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    *,
    record: ObjectiveShiftResult | None = None,
    frames: bool = True,
    asked: bool = True,
    flips: MapFlips | None = None,
) -> tuple[ToolView, ObjectiveShiftResult, Seed]:
    """The choice screen of ``_the_choice`` over a plate that measured the shift: its record and its frames written, and the view has read them (the second view is not pressed)."""
    view, seed = _the_choice(page, monkeypatch, asked=asked, flips=flips)
    measured = _a_shift_record() if record is None else record
    if frames:
        origin, target = _shift_frames()
        for side in ("+Y", "-X"):
            _write_shift_frame(page.run_doc.parent, "origin", f"B2_{side}.tif", origin)
            _write_shift_frame(page.run_doc.parent, "target", f"B2_{side}.tif", target)
    _write_shift(page, measured)
    # The scan is read once for each choice: the list's line and the words of an edge read the
    # shift from the scan's own document, so the choice is made again, as a measure that came
    # before it would have been there for the first (as ``test_the_shift_line_says_the_lists_own_rule``).
    _write_route(page, _route_of(seed, CHOICE_STOPS), took_s=70.0)
    update(view)
    return view, measured, seed


def _colour_drawn(view: ToolView) -> Any:
    """The colour picture the right half holds as ``(h, w, 3)`` ``uint8``, read back from the packed pixels; ``None`` when it holds none."""
    drawn = view.image_view.colour_source.data["image"]
    if len(drawn) == 0:
        return None
    packed = np.asarray(drawn[0])
    return np.stack([(packed >> shift) & 255 for shift in (0, 8, 16)], axis=-1).astype(
        np.uint8
    )


def _room(view: ToolView) -> bool:
    """Whether the image's box has given up its room for the shift view's lines (the root's class)."""
    return "smc-image-room" in view.image_view.panel().css_classes


def _edge_drawn(
    page: PlatePage,
    record: ObjectiveShiftResult,
    well: str,
    side: Any,
    *,
    applied: bool = True,
    flips: MapFlips | None = None,
) -> Any:
    """What ``draw_edge`` makes of ``record`` for the edge: the picture the page must be drawing."""
    return draw_edge(
        record,
        page.run_doc.parent,
        well,
        side,
        applied=applied,
        flips=MapFlips() if flips is None else flips,
        list_adds_xy_um=None,
    )


def test_the_shift_view_is_offered_on_the_choice_screen_only_for_a_texture_record(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    fields_title = view.image_view.figure.title.text
    fields_legend = view.legend_line.object

    # No record: the left column's line says the list is not corrected, and no view is offered.
    for widget in (view.shift_switch, view.shift_edge, view.shift_applied):
        assert not widget.visible
    assert view.shift_words.object == ""
    assert "was not measured on this plate" in view.shift_line.object

    # A record measured from the walls (written before #1043): no picture means anything.
    walls = _a_shift_record().model_copy(update={"measured_from": None})
    _write_shift(page, walls, started=STARTED - timedelta(hours=3))
    update(view)
    assert not view.shift_switch.visible

    # A texture record that holds no edge: nothing to choose.
    _write_shift(page, _shift_record_of(()), started=STARTED - timedelta(hours=2))
    update(view)
    assert not view.shift_switch.visible

    # A texture record with edges: the switch is offered, on *The fields*, which are as they were.
    _write_shift(page, _a_shift_record(), started=STARTED - timedelta(minutes=30))
    update(view)
    assert view.shift_switch.visible
    assert list(view.shift_switch.options) == list(SHIFT_SWITCH)
    assert view.shift_switch.value == SHIFT_SWITCH[0]
    assert not view.shift_edge.visible
    assert not view.shift_applied.visible
    assert view.choice_well.visible
    assert view.choice_layers.visible
    assert view.image_view.figure.title.text == fields_title
    assert view.legend_line.object == fields_legend
    assert view.shift_words.object == ""
    assert view.image_view.colour_source.data["image"] == []


def test_the_done_screen_and_a_dry_run_offer_no_shift_view(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The done screen is read only (m5 §34 D10): the list is saved, the picture a look back.
    view, _record, _seed = _the_shift(page, monkeypatch, asked=False)

    assert view.state is not None
    assert view.state.screen == "done"
    assert view.right.visible
    for widget in (view.shift_switch, view.shift_edge, view.shift_applied):
        assert not widget.visible
    assert view.shift_words.object == ""


def test_pressing_the_shift_draws_the_overlay_and_the_fields_come_back_redrawn(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, record, _seed = _the_shift(page, monkeypatch)
    fields_title = view.image_view.figure.title.text
    fields_legend, fields_hint = view.legend_line.object, view.zoom_hint.object
    fields_names = view.image_view.overlay_names
    assert fields_names

    assert not _room(view)

    view.shift_switch.value = SHIFT_SWITCH[1]

    # The lines under the picture are three, two of them two lines long: the box gives up
    # SHIFT_ROOM_BELOW_PX of its height for as long as the view is on, so that the edge's words
    # stay in the stand's 620 px window (measured by /ui-check, m5 §37 D9).
    assert _room(view)
    stylesheet = "".join(str(s) for s in view.image_view.panel().stylesheets)
    assert f"calc(100vh - {FRAME_BELOW_PX + SHIFT_ROOM_BELOW_PX}px - var(" in stylesheet
    # The right half is the shift's: its own select and toggle in place of the fields' (D1).
    assert view.shift_edge.visible
    assert view.shift_applied.visible
    assert not view.choice_well.visible
    assert not view.choice_layers.visible
    assert view.shift_edge.value == "A1 +Y"
    assert dict(view.shift_edge.options) == {
        "A1 +Y (wall at the top): +13.7, -21.3 um": "A1 +Y",
        "A1 -X (wall at the left): no shift": "A1 -X",
        "A2 +Y (wall at the top): +16.0, -40.0 um": "A2 +Y",
    }
    # The picture is the edge's two frames, in colour, with its shift applied (D2, D3).
    expected = _edge_drawn(page, record, "A1", "+Y")
    assert expected.image is not None
    assert np.array_equal(_colour_drawn(view), expected.image)
    assert len(view.image_view.source.data["image"]) == 0
    assert view.image_view.overlay_names == frozenset()
    assert view.image_view.figure.title.text == expected.title
    assert (
        SHIFT_STATE_APPLIED.format(dx=13.7, dy=-21.3)
        in view.image_view.figure.title.text
    )
    # Its legend, its hint and its words; the list's own line stays in the left column (D5, D8).
    assert view.legend_line.object == legend_of(record)
    assert view.zoom_hint.object == SHIFT_ZOOM_HINT.format(um=expected.pixel_size_um)
    assert view.shift_words.object.startswith(
        f"{FORTY} sees this edge (+13.7, -21.3) um from {TEN}"
    )
    assert (
        "The list adds (+13.7, -21.3) um, 0.0 um from this edge's."
        in view.shift_words.object
    )
    assert view.shift_line.object == SHIFT_ADDED.format(
        map=TEN, scan=FORTY, dx=13.7, dy=-21.3
    )

    view.shift_switch.value = SHIFT_SWITCH[0]

    # The fields are drawn again as they were: their key would have found itself unchanged
    # over the shift's picture (FM-145), and their box is the page's own again.
    assert not _room(view)
    assert not view.shift_edge.visible
    assert not view.shift_applied.visible
    assert view.choice_well.visible
    assert view.choice_layers.visible
    assert view.image_view.colour_source.data["image"] == []
    assert len(view.image_view.source.data["image"]) == 1
    assert view.image_view.figure.title.text == fields_title
    assert view.image_view.overlay_names == fields_names
    assert view.legend_line.object == fields_legend
    assert view.zoom_hint.object == fields_hint
    assert view.shift_words.object == ""


def test_the_edge_select_opens_on_the_first_edge_with_a_shift_and_holds_the_operators_choice(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _a_shift_record(first_without=True)
    view, _record, seed = _the_shift(page, monkeypatch, record=record)

    view.shift_switch.value = SHIFT_SWITCH[1]

    # A1's first edge gave no shift: the view opens on the first that did (D7).
    assert list(view.shift_edge.options.values()) == ["A1 -X", "A1 +Y", "A2 +Y"]
    assert view.shift_edge.value == "A1 +Y"
    # The page's own write of the default edge is not the operator's choice (FM-145): the
    # handler of the select does nothing for a write of the tick's.
    assert not view._shift_edge_chosen

    view.shift_edge.value = "A2 +Y"

    assert view._shift_edge_chosen
    title = view.image_view.figure.title.text
    assert title.startswith("A2, +Y wall: ")
    assert SHIFT_STATE_APPLIED.format(dx=16.04, dy=-39.96) in title
    # Ticks, a refresh and the choice made again over the same measure leave the edge chosen.
    for _ in range(2):
        view.tick()
    update(view)
    _write_route(page, _route_of(seed, CHOICE_STOPS), took_s=71.0)
    update(view)
    assert view.shift_edge.value == "A2 +Y"
    assert view.image_view.figure.title.text.startswith("A2, +Y wall: ")

    # Another measure of the shift: the edge was of the last one, and the view opens as it did.
    _write_shift(page, record, started=STARTED - timedelta(minutes=30))
    update(view)

    assert view._shift_view
    assert view.shift_edge.value == "A1 +Y"
    assert not view._shift_edge_chosen
    assert view.image_view.figure.title.text.startswith("A1, +Y wall: ")


def test_without_the_shift_draws_the_frames_unmoved_and_an_edge_that_gave_none_has_no_toggle(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, record, _seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    moved = _colour_drawn(view)

    view.shift_applied.value = SHIFT_APPLIED[1]

    # The same frames as the stage read them: the proof that something was measured (D3).
    unmoved = _edge_drawn(page, record, "A1", "+Y", applied=False)
    assert unmoved.image is not None
    assert np.array_equal(_colour_drawn(view), unmoved.image)
    assert not np.array_equal(moved, unmoved.image)
    assert view.image_view.figure.title.text == unmoved.title
    assert SHIFT_STATE_UNMOVED in view.image_view.figure.title.text
    # The edge's words are its own whatever the toggle says.
    assert view.shift_words.object.startswith(
        f"{FORTY} sees this edge (+13.7, -21.3) um from {TEN}"
    )

    view.shift_applied.value = SHIFT_APPLIED[0]
    assert np.array_equal(_colour_drawn(view), moved)

    # An edge whose texture gave no shift is drawn unmoved with the record's reason, and there
    # is nothing to apply: the toggle is not offered (D3, D4).
    view.shift_edge.value = "A1 -X"

    assert not view.shift_applied.visible
    assert SHIFT_STATE_UNMOVED in view.image_view.figure.title.text
    assert view.shift_words.object == SHIFT_NONE.format(
        problem="too little of the well"
    )
    view.shift_edge.value = "A2 +Y"
    assert view.shift_applied.visible


def test_a_tick_that_finds_the_same_key_does_not_read_the_frames_again(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-145: the frames are read on the server's loop, once for each thing the picture is of.
    view, _record, _seed = _the_shift(page, monkeypatch)
    reads: list[str] = []
    real = shift_overlay.read_edge_frame

    def counting(*args: Any, **kwargs: Any) -> Any:
        reads.append(str(args[2]))
        return real(*args, **kwargs)

    monkeypatch.setattr(shift_overlay, "read_edge_frame", counting)

    view.shift_switch.value = SHIFT_SWITCH[1]
    assert reads == ["origin", "target"]

    for _ in range(3):
        view.tick()
    update(view)
    assert reads == ["origin", "target"]

    # Another toggle is another picture.
    view.shift_applied.value = SHIFT_APPLIED[1]
    assert reads == ["origin", "target"] * 2


def test_the_shift_view_is_forgotten_on_leaving_the_choice(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _record, _seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    view.shift_edge.value = "A2 +Y"
    view.shift_applied.value = SHIFT_APPLIED[1]
    assert view._shift_edge_chosen

    # The save fails and the screen is *ended*: what comes back is drawn again from nothing.
    stamp(page, "answered", "choice")
    stamp(page, "started", "export")
    stamp(page, "ended", "export", how="failed")
    update(view)

    assert view.state is not None
    assert view.state.screen == "ended"
    assert not view._shift_view
    assert not _room(view)
    assert view._shift_edge is None
    assert not view._shift_edge_chosen
    assert not view._shift_without
    for widget in (view.shift_switch, view.shift_edge, view.shift_applied):
        assert not widget.visible
    assert view.shift_switch.value == SHIFT_SWITCH[0]
    assert view.shift_applied.value == SHIFT_APPLIED[0]
    assert view.shift_words.object == ""
    assert view.image_view.colour_source.data["image"] == []


def test_a_record_that_offers_no_view_any_more_ends_the_shift_view_and_gives_the_room_back(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The measure is run again while the shift view is on, and the new record is a walls' one
    # (or holds no edge): the screen is still the choice, so only the record says that no view
    # is offered, and the fields' picture, its box and its lines come back.
    view, record, _seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    assert view._shift_view
    assert _room(view)

    walls = record.model_copy(update={"measured_from": None})
    _write_shift(page, walls, started=STARTED + timedelta(minutes=5))
    update(view)

    assert view.state is not None
    assert view.state.screen == "choice"
    assert not view._shift_view
    assert not _room(view)
    for widget in (view.shift_switch, view.shift_edge, view.shift_applied):
        assert not widget.visible
    assert view.shift_switch.value == SHIFT_SWITCH[0]
    assert view.choice_well.visible
    assert view.shift_words.object == ""
    assert view.image_view.colour_source.data["image"] == []
    assert len(view.image_view.source.data["image"]) == 1


def test_a_new_document_forgets_the_shift_view_with_the_rest(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, fixed_day: date
) -> None:
    view, _record, _seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    view.shift_edge.value = "A2 +Y"
    assert view._shift_result is not None
    assert view._shift_view

    page.new_plate()
    # The refresh alone, not a tick: a tick would draw again what the view forgot.
    view.refresh()

    assert view._shift_result is None
    assert view._shift_key is None
    assert not view._shift_view
    assert view._shift_edge is None
    assert not view._shift_edge_chosen
    assert view._shift_drawn is None
    assert view.shift_edge.options == {}
    assert view.shift_switch.value == SHIFT_SWITCH[0]
    for widget in (view.shift_switch, view.shift_edge, view.shift_applied):
        assert not widget.visible
    assert view.shift_words.object == ""


def test_a_new_document_forgets_the_shift_record_of_the_last(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, fixed_day: date
) -> None:
    # The view parses a record again only when its stamps change (D6), so a new plate whose
    # record has the stamps of the last one's would show the last plate's shift.
    view, record, _seed = _the_shift(page, monkeypatch)
    assert view._shift_result is not None

    page.new_plate()
    page.run_doc.write_text("{not json", encoding="utf-8")
    view.refresh()
    assert view._shift_result is None

    page.run_doc.unlink()
    other = record.model_copy(update={"shift_xy_um": (99.0, -99.0)})
    _write_shift(page, other)
    view.refresh()

    assert view._shift_result is not None
    assert view._shift_result.shift_xy_um == (99.0, -99.0)


def test_a_shift_record_gone_stale_with_the_same_stamps_hides_the_second_view(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What a record says of itself is its status and its two times; whether this stand can still
    # use it is not in them: a stage it read from that has run again leaves them as they were.
    view, record, _seed = _the_shift(page, monkeypatch)
    _write_walls(page, "w1")
    _write_shift(
        page,
        record,
        reads={"walls-stub": ReadRecord(plugin="walls-stub", attempt="w1")},
    )
    update(view)
    assert view.shift_switch.visible

    _write_walls(page, "w2")
    update(view)

    assert view._shift_result is None
    assert not view.shift_switch.visible


def test_a_press_from_a_tab_whose_screen_is_not_the_choice_sets_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-169: the recipe moved on in another tab, and these two have not refreshed since: one on
    # the fields, one on the shift, their widgets still on the screen. Each press is read again
    # on the server, and the tab that has not refreshed keeps drawing the screen it knows, so the
    # press that was refused is seen in what it left unset.
    view, _record, _seed = _the_shift(page, monkeypatch)
    on_the_fields = shown(page)
    view.shift_switch.value = SHIFT_SWITCH[1]
    stamp(page, "answered", "choice")
    stamp(page, "started", "export")
    stamp(page, "ended", "export", how="failed")

    on_the_fields.on_shift_switch(SHIFT_SWITCH[1])
    view.on_shift_edge("A2 +Y")
    view.on_shift_applied(SHIFT_APPLIED[1])

    assert not on_the_fields._shift_view
    assert on_the_fields.image_view.colour_source.data["image"] == []
    assert view._shift_view
    assert view._shift_edge == ("A1", "+Y")
    assert not view._shift_edge_chosen
    assert not view._shift_without
    assert view.image_view.figure.title.text.startswith("A1, +Y wall: ")
    assert view.message.object == ""

    # Refreshed, both tabs find the ended screen with nothing of the shift view left.
    for tab in (view, on_the_fields):
        update(tab)
        assert tab.state is not None
        assert tab.state.screen == "ended"
        assert not tab._shift_view
        assert not tab.shift_switch.visible


def test_a_tap_on_the_shift_picture_changes_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A tap opens a field on the screens that show the well's mosaic; the choice's picture takes none.
    view, _record, _seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    before = (
        view.image_view.figure.title.text,
        view._right,
        _colour_drawn(view).tobytes(),
    )

    figure = view.image_view.figure
    figure._trigger_event(Tap(figure, x=10.0, y=10.0, sx=0, sy=0))

    assert view.image_view.figure.title.text == before[0]
    assert view._right == before[1]
    assert _colour_drawn(view).tobytes() == before[2]
    assert view.message.object == ""


def test_save_and_the_band_stay_in_the_left_column_in_the_shift_view(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _record, _seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    calls = spy_run_recipe(page, monkeypatch, refuse="the recipe was run")

    assert view.choice_column.visible
    assert view.choice_button.visible
    assert not view.choice_button.disabled
    assert view.band_input.value == WALL_MARGIN_UM
    view.choice_button.clicks += 1

    # The press is the recipe's, as on the fields' view: the list is written from the record.
    assert calls == [1]
    assert view.message.object == "the recipe was run"
    assert view._shift_view


def test_choosing_the_fields_again_leaves_the_shift_view_as_it_is(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _record, seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    view.shift_edge.value = "A2 +Y"
    view.shift_applied.value = SHIFT_APPLIED[1]
    picture = _colour_drawn(view)
    drawn: list[Any] = []
    real_draw = tool_page.draw_edge
    monkeypatch.setattr(
        tool_page,
        "draw_edge",
        lambda *args, **kwargs: drawn.append(args[3]) or real_draw(*args, **kwargs),
    )
    update(view)
    # A tick over the same record, edge, toggle, flips and scan draws nothing (FM-145).
    assert drawn == []

    # The choice made again: a new ``route`` record over the same measure of the shift.
    _write_route(page, _route_of(seed, CHOICE_STOPS), band_um=600.0, took_s=71.0)
    update(view)

    # The scan is read again with it, and the words that say what the list adds are drawn
    # again from it, once: the key holds the scan's as well as the record's.
    assert drawn == ["+Y"]
    assert view._shift_view
    assert view.shift_switch.value == SHIFT_SWITCH[1]
    assert view.shift_edge.value == "A2 +Y"
    assert view.shift_applied.value == SHIFT_APPLIED[1]
    assert np.array_equal(_colour_drawn(view), picture)
    assert view.shift_line.object == SHIFT_ADDED.format(
        map=TEN, scan=FORTY, dx=13.7, dy=-21.3
    )


def test_a_failed_draw_of_the_shift_is_a_line_and_not_an_exception(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A run folder that kept no frames (scrubbed, or measured on another PC): the system's
    # words with no path of this PC (FM-50), and the operator can choose another edge.
    view, _record, _seed = _the_shift(page, monkeypatch, frames=False)

    view.shift_switch.value = SHIFT_SWITCH[1]

    assert view.image_view.colour_source.data["image"] == []
    assert view.image_view.figure.title.text == "A1, +Y wall: nothing to overlay"
    assert view.shift_words.object.startswith(
        "The frames of this edge could not be read: "
    )
    assert str(page.run_doc.parent) not in view.shift_words.object
    assert view.shift_edge.visible
    assert view.message.object == ""

    # A defect of the drawing is the choice view's line, once, and costs the tick nothing else.
    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(tool_page, "draw_edge", boom)
    view.shift_edge.value = "A2 +Y"

    # The press that drew it keeps the line: ``_guarded`` takes away that of a press that worked.
    assert view.message.object == (
        "the choice view failed: RuntimeError (see the server's log)"
    )
    assert view.shift_switch.visible


def test_the_flips_of_the_stand_face_the_picture_as_the_map_is(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    flips = MapFlips(x=True, y=True)
    view, record, _seed = _the_shift(page, monkeypatch, flips=flips)

    view.shift_switch.value = SHIFT_SWITCH[1]

    # The wall is named where the stand's flips put it (FM-189), and the picture faces the same way.
    assert next(iter(view.shift_edge.options)) == (
        "A1 +Y (wall at the bottom): +13.7, -21.3 um"
    )
    faced = _edge_drawn(page, record, "A1", "+Y", flips=flips)
    plain = _edge_drawn(page, record, "A1", "+Y")
    assert np.array_equal(_colour_drawn(view), faced.image)
    assert not np.array_equal(_colour_drawn(view), plain.image)


def test_a_change_of_the_flips_draws_the_shift_picture_again(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The view is read again with the document: a profile that now says another facing is a new key.
    view, record, _seed = _the_shift(page, monkeypatch)
    view.shift_switch.value = SHIFT_SWITCH[1]
    plain = _colour_drawn(view)
    flips = MapFlips(x=True)
    real_view = page.view
    monkeypatch.setattr(
        page, "view", lambda: dataclasses.replace(real_view(), facing=flips)
    )

    update(view)

    faced = _edge_drawn(page, record, "A1", "+Y", flips=flips)
    assert np.array_equal(_colour_drawn(view), faced.image)
    assert not np.array_equal(_colour_drawn(view), plain)
    assert next(iter(view.shift_edge.options)) == (
        "A1 +Y (wall at the top): +13.7, -21.3 um"
    )
    assert "A1 -X (wall at the right): no shift" in view.shift_edge.options


# --- the second recipe: the choice and the time-lapse's end (timelapse D34, D35, #861) ------


def stamp_lapse(
    page: PlatePage,
    kind: str,
    step: str,
    action: str | None = None,
    *,
    recipe: str = PLATE_TO_TIMELAPSE.name,
    version: int = PLATE_TO_TIMELAPSE.version,
    **fields: Any,
) -> None:
    """One event of the time-lapse recipe's timeline, written as the worker writes it."""
    append_recipe_event(
        page.run_doc,
        recipe=recipe,
        version=version,
        event=RecipeEvent(
            utc=datetime.now(timezone.utc),
            kind=kind,  # type: ignore[arg-type]
            step=step,
            action=action,
            **fields,
        ),
    )


def finish_lapse(page: PlatePage) -> None:
    """Every step of the time-lapse recipe started and ended done."""
    for step in PLATE_TO_TIMELAPSE.steps:
        stamp_lapse(page, "started", step.key)
        stamp_lapse(page, "ended", step.key, how="done")


def a_lapse_record(
    page: PlatePage,
    *,
    assumed: tuple[str, ...] = (),
    companion: bool = True,
    **fields: Any,
) -> str:
    """The time-lapse's record in the run document, and its root companion in the folder; the companion's relative path."""
    folder = "timelapse/abc123"
    result = TimelapseResult(
        folder=folder,
        positions=("B2_1",),
        channels=("DAPI",),
        time_points_planned=3,
        time_points_done=3,
        overruns=(),
        drift_um={"B2_1": (0.0, 0.0, 0.0)},
        tracker="synthetic",
        tracker_identity="synthetic",
        tracked={"B2_1": "tracking"},
        pixel_size_um=1.0,
        calibration_objective=TEN,
        assumed=assumed,
        **fields,
    )
    then = datetime.now(timezone.utc)
    write_stage(
        page.run_doc,
        StageRecord(
            plugin="timelapse",
            provides="timelapse",
            attempt="t1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile=Profile.demo().microscope.name,
            dry_run=False,
            smc_version="0",
            params={},
            result=result.model_dump(mode="json"),
        ),
    )
    relative = f"{folder}/{COMPANION_NAME}"
    if companion:
        target = page.plate_folder / relative
        target.parent.mkdir(parents=True)
        target.write_text("<OME/>", encoding="utf-8")
    return relative


def test_the_plate_screen_offers_the_recipes_until_the_first_stamp_and_names_the_one_it_follows_after(
    page: PlatePage,
) -> None:
    connect(page)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "plate"
    assert view.recipe_select.visible
    assert view.recipe_select.options == {
        recipe.title: recipe.name for recipe in RECIPES
    }
    assert view.recipe_select.value == RECIPES[0].name
    assert not view.recipe_line.visible
    assert view.recipe_line.object == ""

    # The first stamp fixes the recipe: the select gives way to the line that says it.
    ask(page, "plate-on", "plate-on")
    update(view)

    assert view.state.screen == "plate"
    assert not view.recipe_select.visible
    assert view.recipe_line.visible
    assert view.recipe_line.object == RECIPE_LINE.format(title=PLATE_TO_NIS.title)


def test_the_select_makes_the_chosen_recipe_the_one_the_button_runs(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    page.choose_plate("96-well")
    page.select_text("B2")
    view = shown(page)
    ran: list[Recipe] = []
    monkeypatch.setattr(
        page.session, "run_recipe", lambda recipe, **kwargs: ran.append(recipe)
    )

    view.recipe_select.value = PLATE_TO_TIMELAPSE.name

    assert page.recipe() is PLATE_TO_TIMELAPSE
    assert view.recipe_select.value == PLATE_TO_TIMELAPSE.name
    view.button.clicks += 1
    assert ran == [PLATE_TO_TIMELAPSE]


def test_a_choice_another_tab_made_is_drawn_at_the_next_tick_and_a_stale_press_is_refused(
    page: PlatePage,
) -> None:
    connect(page)
    view = shown(page)
    other = shown(page)
    other.recipe_select.value = PLATE_TO_TIMELAPSE.name
    assert view.recipe_select.value == RECIPES[0].name

    view.tick()

    # The page's choice is every tab's: this tab draws it, and moving it again is the page's.
    assert view.recipe_select.value == PLATE_TO_TIMELAPSE.name
    # A stamp written meanwhile (a press in another tab): the choice is refused in the page's
    # words and the select goes back to the recipe the document follows (FM-169).
    ask(page, "plate-on", "plate-on")
    view.recipe_select.value = PLATE_TO_NIS.name

    assert page.recipe() is PLATE_TO_NIS
    assert view.recipe_select.value == PLATE_TO_NIS.name
    assert view.message.object == RECIPE_CHOICE_FOLLOWS.format(title=PLATE_TO_NIS.title)


def test_the_select_moved_off_the_plate_screen_asks_the_page_for_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "focus"
    asked: list[str] = []
    monkeypatch.setattr(page, "choose_recipe", lambda name: asked.append(name) or "")

    view.on_choose_recipe(PLATE_TO_TIMELAPSE.name)

    assert asked == []
    assert page.recipe() is PLATE_TO_NIS


def test_the_done_screen_of_the_timelapse_says_where_it_is_what_it_assumed_and_links_the_companion(
    page: PlatePage,
) -> None:
    connect(page)
    finish_lapse(page)
    relative = a_lapse_record(
        page, assumed=("the autofocus was switched off for the run",)
    )
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    assert view.done_line.object.startswith("Done in ")
    assert view.done_notes.object.split("\n") == [
        "The time-lapse is in timelapse/abc123",
        "The objects were followed by the tracker synthetic",
        "the autofocus was switched off for the run",
    ]
    assert view.done_notes.visible
    # The recipe's result is a file of the run folder, served as a result card's file is, and
    # the NIS list's row (the path to paste into NIS-Elements) has nothing to show.
    assert f'href="/run-files/{relative}"' in view.done_link.object
    assert COMPANION_LABEL in view.done_link.object
    assert not view.list_row.visible
    assert view.new_plate_button.visible
    assert not view.recipe_select.visible
    assert view.recipe_line.object == RECIPE_LINE.format(title=PLATE_TO_TIMELAPSE.title)


def test_a_new_plate_with_no_stamp_yet_offers_the_select_again_and_clears_the_last_plates_line(
    page: PlatePage,
) -> None:
    # FM-322: the line says the recipe a document follows, per document. A new plate on a halted
    # stand posts no question (D10), so its document has no timeline: the line of the last plate
    # must not stay beside a select that is open again.
    connect(page)
    finish_lapse(page)
    a_lapse_record(page)
    view = shown(page)
    assert view.recipe_line.object == RECIPE_LINE.format(title=PLATE_TO_TIMELAPSE.title)
    assert not view.recipe_select.visible
    page.stop()
    view.tick()

    press_new_plate(view)
    view.tick()

    assert view.state is not None
    assert view.state.screen == "plate"
    assert view.recipe_select.visible
    assert view.recipe_line.object == ""


def test_a_companion_the_plugin_could_not_write_is_no_link(page: PlatePage) -> None:
    connect(page)
    finish_lapse(page)
    a_lapse_record(page, companion=False)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    assert view.done_notes.object.startswith("The time-lapse is in timelapse/abc123")
    assert view.done_link.object == ""


def test_the_run_files_route_serves_the_companion_of_the_timelapse(
    page: PlatePage,
) -> None:
    connect(page)
    finish_lapse(page)
    relative = a_lapse_record(page)

    served = page.run_file(relative)

    assert served is not None
    assert served.resolve() == (page.plate_folder / relative).resolve()
    assert served.read_text(encoding="utf-8") == "<OME/>"


def test_a_timeline_of_a_recipe_this_smc_does_not_know_is_the_ended_screen_with_no_button(
    page: PlatePage,
) -> None:
    connect(page)
    stamp_lapse(page, "started", "stand", recipe="plate-to-the-moon", version=3)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "ended"
    assert visible_screens(view) == ["ended"]
    assert not view.button.visible
    assert not view.recipe_select.visible
    assert view.recipe_line.object == RECIPE_LINE.format(title="plate-to-the-moon v3")
    assert view.ended_title.object == "A recipe this smc does not know"
    assert "plate-to-the-moon v3" in view.ended_outcome.object


# --- the state in words, the request card and the working panel (m5 §30.15, #1042) -------

#: D98's four colours, written out: the chip's background and the panel's border for each mode.
MODE_COLOURS = {
    "working": "#1565c0",
    "waiting": "#ffb300",
    "stopped": "#c62828",
    "done": "#2e7d32",
}
#: The rest of each mode's look, written out as well (D98): the chip's text, white on the three
#: dark backgrounds and dark brown on amber (4.5:1 or better), and the tint of the panel that
#: says the state. A change of either is a decision of the design, not a line of the view.
MODE_TEXT_AND_TINT = {
    "working": ("#ffffff", "#e8f0fb"),
    "waiting": ("#2b1d00", "#fff6dc"),
    "stopped": ("#ffffff", "#fdeaea"),
    "done": ("#ffffff", "#e9f5ea"),
}
TEN_LABEL = "the 10x"


def chip(view: ToolView) -> tuple[str, str]:
    """What the chip says and the colour behind it: the state as a tab shows it.

    The whole ``styles`` dict is checked at every read (FM-161): a draw that wrote fewer keys
    than another leaves the last mode's text colour, padding and shape in a browser, which
    keeps an inline key that a changed dict dropped.
    """
    styles = view.mode_chip.styles
    assert set(styles) == set(_chip_styles("waiting")), styles
    (mode,) = [
        m for m, colour in MODE_COLOURS.items() if colour == styles["background"]
    ]
    assert styles["color"] == MODE_TEXT_AND_TINT[mode][0], (mode, styles)
    return str(view.mode_chip.object), str(styles["background"])


def parts_at_focus_map(well: str = "B2") -> AskText:
    return ASK_FOCUS_MAP.format(well=well, map=TEN_LABEL)


def test_the_chip_is_the_first_of_the_header_and_names_the_state_in_words(
    page: PlatePage,
) -> None:
    view = shown(page)

    header = view.layout.objects[0]
    assert isinstance(header, pn.Row)
    assert header.objects[0] is view.mode_chip
    assert view.mode_chip.css_classes == [MODE_CHIP_NAME]
    assert view.mode_chip.width == MODE_CHIP_PX
    # The words are ASCII and name the state without the colour (FM-20).
    assert chip(view) == (MODE_WORDS["waiting"], MODE_COLOURS["waiting"])
    assert dict(MODE_WORDS) == {
        "working": "smc is working",
        "waiting": "smc is waiting for you",
        "stopped": "smc stopped",
        "done": "smc is done",
    }
    assert all(words.isascii() for words in MODE_WORDS.values())
    # The longest of them fits the chip's width at its bold 1em (210 px, 6 px padding a side).
    assert max(len(words) for words in MODE_WORDS.values()) * 8 + 20 <= MODE_CHIP_PX


def test_the_chip_says_waiting_where_smc_asks_and_done_at_the_end(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "focus"
    assert chip(view) == (MODE_WORDS["waiting"], MODE_COLOURS["waiting"])
    # The request card takes the waiting tint (amber, with the dark text of the chip).
    assert (
        view.state_panel.panel.styles["background"] == MODE_TEXT_AND_TINT["waiting"][1]
    )

    finish(page)
    update(view)
    assert view.state.screen == "done"
    assert chip(view) == (MODE_WORDS["done"], MODE_COLOURS["done"])


def test_the_chip_says_working_while_the_recipe_runs(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _scan_status(page, monkeypatch)
    say(done=2)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "going"
    assert chip(view) == (MODE_WORDS["working"], MODE_COLOURS["working"])
    # The working panel takes the working tint and the border of the chip's colour.
    assert (
        view.state_panel.panel.styles["background"] == MODE_TEXT_AND_TINT["working"][1]
    )
    assert view.state_panel.panel.styles["border-left"] == (
        f"6px solid {MODE_COLOURS['working']}"
    )


def test_the_chip_says_stopped_for_a_step_that_did_not_finish(
    page: PlatePage,
) -> None:
    connect(page)
    reach(page, "register")
    stamp(page, "started", "register")
    stamp(page, "ended", "register", how="failed", text="it did not reach")
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "ended"
    assert chip(view) == (MODE_WORDS["stopped"], MODE_COLOURS["stopped"])


def test_the_chip_says_stopped_for_a_halt_until_resume(page: PlatePage) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert chip(view) == (MODE_WORDS["waiting"], MODE_COLOURS["waiting"])

    page.stop()
    view.tick()
    assert view.state is not None
    assert view.state.screen == "focus"
    assert chip(view) == (MODE_WORDS["stopped"], MODE_COLOURS["stopped"])
    assert view.resume_button.visible
    view.resume_button.clicks += 1
    view.tick()
    assert chip(view) == (MODE_WORDS["waiting"], MODE_COLOURS["waiting"])


def test_a_halt_after_the_end_leaves_the_chip_done(page: PlatePage) -> None:
    connect(page)
    finish(page)
    view = shown(page)
    page.stop()
    view.tick()

    assert view.state is not None
    assert view.state.screen == "done"
    assert chip(view) == (MODE_WORDS["done"], MODE_COLOURS["done"])


def test_the_screens_that_end_the_work_carry_the_colour_of_their_state(
    page: PlatePage,
) -> None:
    view = shown(page)

    assert (
        view.ended_screen.styles["border-left"]
        == f"6px solid {MODE_COLOURS['stopped']}"
    )
    assert view.done_screen.styles["border-left"] == f"6px solid {MODE_COLOURS['done']}"
    assert view.ended_screen.styles["background"] == MODE_TEXT_AND_TINT["stopped"][1]
    assert view.done_screen.styles["background"] == MODE_TEXT_AND_TINT["done"][1]
    # Every key a panel's look sets is set whatever the mode, so that none stays behind in
    # a browser that keeps an inline key a changed dict dropped (FM-161).
    looks = [
        view.state_panel.panel.styles,
        view.ended_screen.styles,
        view.done_screen.styles,
    ]
    assert len({frozenset(look) for look in looks}) == 1


def test_every_style_key_of_the_chip_and_the_panels_is_written_whole_at_every_draw(
    page: PlatePage,
) -> None:
    # FM-161: a browser keeps an inline key that a changed dict dropped. The card, the working
    # panel and the hidden panel each write the same keys, in either order.
    view = shown(page)
    panel = view.state_panel
    card = request_card_of(parts_at_focus_map(), "focus-map")

    seen: dict[str, set[frozenset[str]]] = {}
    chips: set[frozenset[str]] = set()
    for draw in ("card", "work", "card", "hide", "card", "work"):
        if draw == "card":
            panel.show_card(card)
        elif draw == "work":
            panel.show_work("Going on", STILL_LINE, 40, "4 of 10 (0:10 so far)")
        else:
            panel.hide()
        for name, pane in (
            ("panel", panel.panel),
            ("headline", panel.headline),
        ):
            seen.setdefault(name, set()).add(frozenset(pane.styles))
        for mode in MODE_COLOURS:
            chips.add(frozenset(_chip_styles(mode)))  # type: ignore[arg-type]
    assert all(len(keys) == 1 for keys in seen.values()), seen
    assert len(chips) == 1
    # The card's lines and the working panel's are drawn in a face each, whole.
    panel.show_card(card)
    assert panel.headline.styles["font-size"] == "1.3em"
    assert panel.headline.styles["font-weight"] == "bold"
    assert panel.steps.styles["font-size"] == "1.1em"
    assert panel.press.styles["font-weight"] == "bold"
    assert panel.why.styles["font-size"] == "0.9em"
    assert panel.why.styles["color"] == "#444444"
    panel.show_work("Going on", "", None, "")
    assert panel.headline.styles["font-weight"] == "normal"


def request_card_of(parts: AskText, ask_key: str) -> RequestCard:
    """The card the view would draw for ``parts`` at a held stand's focus question."""
    state = ToolState("focus", "focus-map", ask_key, LABEL_FOCUSED, "")
    return request_card(parts, parts.sentence(), state, connected=True)


def test_the_focus_question_is_a_card_with_numbered_steps_the_press_and_the_why(
    page: PlatePage,
) -> None:
    parts = parts_at_focus_map()
    connect(page)
    ask(page, "focus-map", "focus-map", parts.sentence(), ask=parts)
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-map")
    assert card_lines(view) == [
        f"Focus on the cells in B2 at {TEN_LABEL}",
        "1. Find the cells with Live and the Z buttons",
        "2. Lock the autofocus there",
        f'3. Press "{LABEL_FOCUSED}"',
        "Why: smc locks the autofocus again only where you lock it now.",
    ]
    # The card holds nothing of the status: the files, the hint, the note stay below the button.
    assert view.state_panel.still.object == ""
    assert not view.state_panel.bar.visible
    assert view.state_panel.panel.styles["border-left"] == (
        f"6px solid {MODE_COLOURS['waiting']}"
    )
    # The card is the left column's first row, above the button.
    assert view.left.objects[0] is view.state_panel.panel
    assert view.lead.object == ""
    # The old sentence is not drawn anywhere on the page: every line of the tool is a TextPane
    # (a ``pn.pane.Str``, which is no ``pn.pane.HTML``: a select of that class finds the links
    # only), and the card's own steps are among the lines read.
    drawn = [str(pane.object) for pane in view.layout.select(TextPane)]
    assert any("1. Find the cells with Live" in text for text in drawn), drawn
    assert not any("; lock the autofocus there." in text for text in drawn)


def test_the_plate_question_is_a_card_that_names_the_turns_in_its_why(
    recipe_page: PlatePage,
) -> None:
    page = recipe_page
    connect(page)
    view = shown(page)
    press(view)
    assert page.join(WAIT_S), "the recipe did not stop at its question"
    view.tick()

    lines = card_lines(view)
    assert lines[0] == "Put the plate on the stage"
    assert lines[-1].startswith(
        "Why: Going on confirms every turn the recipe makes: it turns to "
    )
    # Every line is one the operator can read at the column's width: no step is a paragraph.
    assert max(len(line) for line in lines[:-1]) <= 80


def test_a_question_with_no_parts_is_drawn_as_a_headline_with_the_press_and_no_why(
    page: PlatePage,
) -> None:
    # An older run document, or a recipe of a third party (m5 §30.15 D102).
    connect(page)
    ask(page, "focus-map", "focus-map", "Focus where you like.")
    view = shown(page)

    assert card_lines(view) == [
        "Focus where you like.",
        f'1. Press "{LABEL_FOCUSED}"',
    ]
    assert not view.state_panel.steps.visible
    assert not view.state_panel.why.visible


def test_the_hint_of_the_z_buttons_is_not_drawn_where_the_card_says_to_turn_the_knob(
    page: PlatePage,
) -> None:
    # D106: at a well's plane the autofocus is locked and the Z buttons move a drive the relock
    # undoes (#839): a hint that said to focus with them would contradict the card.
    assert shows_the_hint("focus-map")
    assert shows_the_hint("focus-scan")
    assert shows_the_hint(None)
    assert not shows_the_hint("well-plane B3")
    assert not shows_the_hint("well-plane H12")

    connect(page)
    plane = FOCUS_PLANE_BY_HAND.format(well="B3", map=TEN_LABEL, why="no peak")
    _ask_plane(page, "B3")
    update(shown(page))
    stamp(page, "asked", "map", "ask well-plane B3", text=plane.sentence(), ask=plane)
    view = shown(page)
    assert view.state is not None
    assert view.state.ask == "well-plane B3"
    assert view.focus_line.object == ""
    assert card_lines(view)[0] == f"Focus on the cells in B3 at {TEN_LABEL}"

    advance(page, "map", "focus-scan", "focus-scan", "Focus at the 40x.")
    update(view)
    assert view.state.ask == "focus-scan"
    assert view.focus_line.object == FOCUS_HINT


def test_the_working_panel_says_the_stand_does_not_move_of_an_offline_activity_only(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D103, D104: the claim is made from the plugin's own ``offline`` attribute, and of no
    # other activity: a scan drives the stand, and a tool smc does not know may.
    assert page.session.offline_tools() == frozenset({"still", "fields-edit"})
    say = _scan_status(page, monkeypatch)
    view = shown(page)

    for running, claimed in (("still", True), ("scan", False), ("slow", False)):
        say(done=3, running=running)
        view.tick()
        assert view.state is not None
        assert view.state.screen == "going"
        assert view.state_panel.still.object == (STILL_LINE if claimed else ""), running
        assert view.state_panel.still.visible == claimed
        assert chip(view) == (MODE_WORDS["working"], MODE_COLOURS["working"])


def test_the_working_panel_shows_how_far_the_activity_is_and_how_long_it_has_run(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _scan_status(page, monkeypatch)
    # The steps before began an hour earlier than the action that runs now (stamped as a step
    # that began again does): the time is the last stamp's, not the first's and not the run's,
    # so a second tab and a restart show the same value (FM-366).
    first = events(page)[0].utc
    stamp(page, "started", "map", utc=first + timedelta(hours=1))
    view = shown(page)
    started = events(page)[-1].utc
    assert started - first >= timedelta(hours=1)
    view._now = lambda: started + timedelta(seconds=125)
    panel = view.state_panel

    # A report with a total: a determinate bar and "done of total: message (m:ss so far)".
    say(done=3)
    view.tick()
    assert panel.panel.visible
    assert panel.headline.object == "scan\N{HORIZONTAL ELLIPSIS}"
    assert panel.bar.visible
    assert panel.bar.value == 25
    assert panel.words.object == "3 of 12: B2_0003 (2:05 so far)"
    assert not panel.steps.visible
    assert not panel.press.visible

    # The time is the timeline's last stamp to the view's clock, and it moves at every tick.
    view._now = lambda: started + timedelta(seconds=185)
    view.tick()
    assert panel.words.object == "3 of 12: B2_0003 (3:05 so far)"

    # No total: an indeterminate bar (-1) and the count alone.
    say(progress=Progress("scan", 3, None, "B3"))
    view.tick()
    assert panel.bar.value == -1
    assert panel.words.object == "3: B3 (3:05 so far)"

    # No report yet: an indeterminate bar and the time alone.
    say(progress=None)
    view.tick()
    assert panel.bar.value == -1
    assert panel.bar.visible
    assert panel.words.object == "3:05 so far"

    # A clock behind the stamp (a worker's and the server's differ) never reads negative.
    view._now = lambda: started - timedelta(seconds=30)
    view.tick()
    assert panel.words.object == "0:00 so far"


def test_the_bar_never_leaves_its_range_whatever_the_count_says(
    page: PlatePage,
) -> None:
    # A resumed scan adds the checkpoint's fields back, and a report can say more done than the
    # total: the bar stays within 0 to 100 and -1 is kept for the bar that cannot say how far.
    panel = shown(page).state_panel
    for percent, drawn in (
        (130, 100),
        (100, 100),
        (0, 0),
        (-5, 0),
        (42, 42),
        (None, -1),
    ):
        panel.show_work("Going on", "", percent, "words")
        assert panel.bar.value == drawn, percent
        assert panel.bar.visible


def test_a_second_view_draws_the_same_chip_card_and_working_panel(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-151: the chip and the panels are drawn from the state at each tab's own tick.
    parts = parts_at_focus_map()
    connect(page)
    ask(page, "focus-map", "focus-map", parts.sentence(), ask=parts)
    one, other = shown(page), shown(page)

    assert chip(one) == chip(other) == (MODE_WORDS["waiting"], MODE_COLOURS["waiting"])
    assert card_lines(one) == card_lines(other)
    page.stop()
    one.tick()
    other.tick()
    assert chip(one) == chip(other) == (MODE_WORDS["stopped"], MODE_COLOURS["stopped"])
    # The card is still the question's: a halt does not take it away.
    assert card_lines(one) == card_lines(other)
    assert card_lines(one)[0].startswith("Focus on the cells in B2")


def test_the_screens_with_no_request_and_nothing_running_draw_no_panel(
    page: PlatePage,
) -> None:
    connect(page)
    finish(page)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    assert not view.state_panel.panel.visible
    assert not view.choice_panel.panel.visible
    assert view.state_panel.panel.styles["border-left"] == "6px solid transparent"


# --- the field editor at the 40x (m5 §36) ---------------------------------------------


def _visit_of(name: str | None, well: str = "A1", frame: int | None = 1) -> Any:
    from smc.ui.field_editor import FieldVisit

    return FieldVisit(
        name=name,
        well=well,
        target_um=(0.0, 0.0),
        reached_um=(0.0, 0.0),
        frame_number=frame,
        asked_s=time.monotonic(),
        move_s=0.01,
        frame_s=0.02,
        channel="DAPI",
    )


def _calls(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """Every call of the editor's to the page, recorded instead of made."""
    calls: list[tuple[Any, ...]] = []
    for name in (
        "visit_field",
        "visit_point",
        "delete_field",
        "add_field_here",
        "undo_field_edit",
        "redo_field_edit",
        "retake_field",
        "live",
    ):
        monkeypatch.setattr(
            page,
            name,
            lambda *args, _name=name, **kwargs: calls.append((_name, *args)),
        )
    monkeypatch.setattr(
        page,
        "recentre_field",
        lambda name, dx, dy, *, frame_number: calls.append(
            ("recentre_field", name, round(dx, 3), round(dy, 3), frame_number)
        ),
    )
    return calls


def _editing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, visit: Any = None
) -> tuple[ToolView, list[tuple[Any, ...]]]:
    view, _seed = _the_choice(page, monkeypatch)
    calls = _calls(page, monkeypatch)
    shown_visit = _visit_of("A1_r000") if visit is None else visit
    monkeypatch.setattr(page, "field_visit", lambda: shown_visit)
    view.walk_button.clicks += 1
    return view, calls


def _field_edits(page: PlatePage, *edits: Any) -> None:
    from smc.run import FieldEdits, write_field_edits
    from smc.run.document import ReadRecord

    write_field_edits(
        page.run_doc,
        FieldEdits(
            proposal=ReadRecord(plugin="route", attempt="r1"),
            done=tuple(edits),
            added_given={"A1": 1},
        ),
    )


def _delete(name: str, well: str = "A1") -> Any:
    from smc.run import FieldEdit

    return FieldEdit(
        kind="delete",
        name=name,
        well=well,
        utc=STARTED + timedelta(hours=1),
        from_um=(0.0, 0.0),
    )


def test_walk_shows_the_editor_columns_and_back_the_band(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, calls = _editing(page, monkeypatch)

    assert calls == [("visit_field", "A1_r000")]
    assert view.edit_column.visible
    assert not view.choice_column.visible
    assert view.right.visible
    assert view.field_line.object == "A1_r000: field 1 of 3, A1"
    assert "DAPI" in view.light_line.object

    view.back_button.clicks += 1
    assert not view.edit_column.visible
    assert view.choice_column.visible
    assert calls == [("visit_field", "A1_r000")]


def test_the_editors_light_line_is_the_visits_and_says_live_while_live_goes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_editor import (
        LIGHT_LEFT,
        LIGHT_LINE,
        LIGHT_LIVE,
        LIGHT_UNKNOWN,
    )

    live = {"on": False}
    monkeypatch.setattr(type(page), "is_live", property(lambda self: live["on"]))
    held = {"visit": dataclasses.replace(_visit_of("A1_r000"), auto_shutter=False)}
    view, _calls_made = _editing(page, monkeypatch, held["visit"])
    monkeypatch.setattr(page, "field_visit", lambda: held["visit"])
    assert view.light_line.object == LIGHT_LEFT.format(channel="DAPI")

    held["visit"] = dataclasses.replace(held["visit"], auto_shutter=True)
    update(view)
    assert view.light_line.object == LIGHT_LINE.format(channel="DAPI")

    live["on"] = True
    update(view)
    assert view.light_line.object == LIGHT_LIVE.format(channel="DAPI")

    live["on"] = False
    held["visit"] = dataclasses.replace(held["visit"], auto_shutter=None)
    update(view)
    assert view.light_line.object == LIGHT_UNKNOWN.format(channel="DAPI")


def test_the_editor_column_asks_first_then_save_and_the_way_back_then_the_picture(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §38 D3.4 (#1072, F6): the editor asks as every other screen asks. Its card, the one
    # button and the way back come first, where the stand's 620 px window shows them (they were
    # at y 813 and 871); the three lines the operator reads last come last, small and quiet.
    view, _calls_made = _editing(page, monkeypatch)

    objects = list(view.edit_column.objects)
    assert objects[:4] == [
        view.edit_panel.panel,
        view.edit_save_button,
        view.back_button,
        view.edit_map.panel(),
    ]
    assert objects[-3:] == [view.time_line, view.light_line, view.edit_focus_line]
    # One card, drawn by the same rule as the others: its steps numbered, its press after them.
    panel = view.edit_panel
    assert panel.panel.visible
    assert [
        str(pane.object) for pane in (panel.headline, panel.steps, panel.press)
    ] == [
        EDIT_CARD.headline,
        f"1. {EDIT_CARD.steps[0]}\n2. {EDIT_CARD.steps[1]}",
        f"3. {EDIT_CARD.press}",
    ]
    assert not panel.why.visible
    # The three lines are a side note in the page's small quiet face; the whole dict is there.
    for line in (view.time_line, view.light_line, view.edit_focus_line):
        assert line.styles["font-size"] == SMALL_EM
        assert line.styles["color"] == QUIET
    # Save is the editor's one action, in the blue and no wider than any other (D1.4, D3.8).
    assert primary_buttons(view) == [(SAVE_LABEL, ACTION_MAX_PX)]
    assert view.back_button.button_type != "primary"


def test_the_editors_map_has_no_toolbar_and_its_wheel_still_zooms(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _calls_made = _editing(page, monkeypatch)

    figure = view.edit_map.figure
    assert figure.toolbar_location is None
    assert type(figure.toolbar.active_scroll).__name__ == "WheelZoomTool"
    # The choice's picture and the focus screen's keep the toolbar they had.
    assert view.image_view.figure.toolbar_location == "right"


def test_the_editors_buttons_are_two_rows_of_four_of_one_width(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §39 D1 (#1150): at 1280 x 620 the four rows of two were under the window. Four of a
    # fixed width fit the 360 px column (a stretched one ran to x 366 and overlapped).
    view, _calls_made = _editing(page, monkeypatch)

    b = view.edit_buttons
    rows = [o for o in view.edit_column.objects if isinstance(o, pn.Row)]
    assert [list(row.objects) for row in rows[:2]] == [
        [b["previous"], b["next"], b["delete"], b["add"]],
        [b["undo"], b["redo"], b["retake"], b["live"]],
    ]
    assert EDIT_BUTTON_PX == 86
    for made in b.values():
        assert made.width == EDIT_BUTTON_PX
        assert made.sizing_mode in (None, "fixed")
        assert made.margin == (2, 2)
        assert EDIT_NAME in made.css_classes
        sheets = "".join(str(s) for s in made.stylesheets)
        assert "padding-left: 2px" in sheets
        assert "padding-right: 2px" in sheets
    # Four of them and their margins are exactly the column.
    assert 4 * (EDIT_BUTTON_PX + 2 * 2) == CHOICE_LEFT_PX


def test_the_editors_problems_line_stands_over_the_step(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §39 D4: the problems' line is read before Save, and the step is a setting.
    view, _calls_made = _editing(page, monkeypatch)

    objects = list(view.edit_column.objects)
    rows = [o for o in objects if isinstance(o, pn.Row)]
    assert len(rows) == 3, rows
    at = objects.index
    assert at(view.field_line) < at(rows[0]) < at(rows[1])
    assert at(rows[1]) + 1 == at(view.edit_problems_line)
    assert at(view.edit_problems_line) + 1 == at(rows[2])
    assert list(rows[2].objects)[-1] is view.nudge_step
    assert objects[-3:] == [view.time_line, view.light_line, view.edit_focus_line]


def test_the_editors_map_follows_the_window_between_its_two_heights(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §39 D2 and D3: 150 to 340 px as the window allows, and no scale bar over the well.
    view, _calls_made = _editing(page, monkeypatch)

    root = view.edit_map.panel()
    stylesheet = "".join(str(s) for s in root.stylesheets)
    assert "height: calc(100vh - 460px - var(" in stylesheet
    assert "min-height: 150px" in stylesheet
    assert "max-height: 340px" in stylesheet
    assert "smc-image-fit" in root.css_classes
    # Drawn, with a pixel size (the case where the default view shows the bar).
    assert view.edit_map.source.data["image"]
    assert not view.edit_map.scale_bar.visible
    # The 40x frame beside it, the one the operator judges, keeps its bar.
    view.image_view.show(
        np.zeros((4, 4), dtype=np.uint16), bit_depth=16, pixel_size_um=0.5
    )
    assert view.image_view.scale_bar.visible


def test_the_steps_words_are_given_the_room_to_stay_on_one_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §39 (#1150): the words need 159 px and Panel's own margins left them 151, so they wrapped
    # and the step's row ran to y 618 of the stand's 620 px. No margin between the two words and
    # buttons gives them 171 (measured in Chromium, `/ui-check`'s `step's words`).
    view, _calls_made = _editing(page, monkeypatch)

    (row,) = [
        o
        for o in view.edit_column.objects
        if isinstance(o, pn.Row) and view.nudge_step in o.objects
    ]
    words = row.objects[0]
    assert words.margin == (5, 0, 5, 10)
    assert view.nudge_step.margin == (5, 10, 5, 0)


def test_an_arrow_moves_by_the_step_picked_in_the_button_group(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §39 D5: a focused select kept the arrows, so a picked step nudged nothing. A focused
    # button takes none; a browser proves it (`/ui-check`'s `arrow after the step`, FM-161).
    from smc.ui.field_editor import NUDGE_STEPS_UM, STEP_LABEL, nudge_delta

    view, calls = _editing(page, monkeypatch, visit=_visit_of("A1_r001"))
    calls.clear()

    assert isinstance(view.nudge_step, pn.widgets.RadioButtonGroup)
    assert list(view.nudge_step.options) == [f"{step:g} um" for step in NUDGE_STEPS_UM]
    assert view.nudge_step.value == 10.0
    (row,) = [
        o
        for o in view.edit_column.objects
        if isinstance(o, pn.Row) and view.nudge_step in o.objects
    ]
    assert row.objects[0].object == STEP_LABEL

    view.nudge_step.value = 50.0
    view.keys._handle_msg({"key": "ArrowRight", "shift": False})

    right = nudge_delta("right", 50.0, matrix=cast("Matrix2", UPRIGHT))
    assert calls == [
        ("recentre_field", "A1_r001", *map(lambda v: round(v, 3), right), None)
    ]


def test_no_line_the_tool_says_names_a_path_of_the_repository() -> None:
    # m5 §38 D3.6 (#1072, F11): the band's line sent the operator to
    # `docs/algorithms/low-mag-survey.md`, a file the stand's PC does not have. A line the
    # operator reads says where a value was measured, never where it is written for developers.
    said = {
        name: words
        for name, words in vars(tool_page).items()
        if name.isupper() and isinstance(words, str)
    }
    assert "BAND_IN_USE_MEASURED" in said
    paths = {
        name: words
        for name, words in said.items()
        if any(mark in words for mark in ("docs/", ".md", "src/smc"))
    }
    assert paths == {}
    assert tool_page.BAND_IN_USE_MEASURED.format(band=800.0) == (
        "In use: 800 um, measured on the Ti2-E's 10x frames of 2026-11-24"
    )


def test_the_marks_screens_previous_and_next_name_their_keys_as_the_editors_do(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # timelapse §4.6 D65: N and P mean the same on both, so their buttons say the same.
    from smc.ui import field_editor

    view, _calls_made = _editing(page, monkeypatch)
    assert view.edit_buttons["next"].label == field_editor.NEXT_LABEL == "Next (N)"
    assert view.edit_buttons["previous"].label == field_editor.PREVIOUS_LABEL
    assert view.next_button.label == field_editor.NEXT_LABEL
    assert view.previous_button.label == field_editor.PREVIOUS_LABEL == "Previous (P)"


def test_lives_last_frame_no_tick_drew_is_titled_ended_and_ts_frame_read_early_is_the_fields(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #1135: Live's thread takes frames faster than the tick, so its last frame is often one
    # that no tick drew; the pane kept the Live title with Live ended (Windows' CI met it).
    from smc.ui.field_editor import LIVE_ENDED_TITLE, LIVE_TITLE

    visit = [_visit_of("A1_r000", frame=7)]
    view, _calls_made = _editing(page, monkeypatch)
    monkeypatch.setattr(page, "field_visit", lambda: visit[0])
    number = _live_frames(page, monkeypatch, side_px=64)
    live = {"on": True}
    monkeypatch.setattr(type(page), "is_live", property(lambda self: live["on"]))

    def title() -> str:
        return str(view.image_view.figure.title.text)

    number[0] = 8
    view.frame_tick()
    assert LIVE_TITLE.format(title="") in title()

    # Frame 9 comes after the last tick, then Live ends.
    number[0] = 9
    live["on"] = False
    view.frame_tick()
    assert view._edit_frame is not None
    assert view._edit_frame.number == 9
    assert LIVE_ENDED_TITLE.format(title="") in title()

    # T's frame, read before the visit names it, is Live's last for one tick, then the field's.
    number[0] = 10
    view.frame_tick()
    visit[0] = _visit_of("A1_r000", frame=10)
    view.frame_tick()
    assert view._edit_frame.number == 10
    assert not view._edit_frame_is_live
    assert "Live" not in title()


def test_each_key_of_the_table_reaches_its_handler_and_none_off_the_editor(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_editor import EDIT_KEYS, nudge_delta

    view, _seed = _the_choice(page, monkeypatch)
    calls = _calls(page, monkeypatch)
    monkeypatch.setattr(page, "field_visit", lambda: _visit_of("A1_r001"))
    # Off the editor, no key acts.
    for key in EDIT_KEYS:
        view.keys._handle_msg({"key": key, "shift": False})
    assert calls == []

    view.walk_button.clicks += 1
    calls.clear()
    matrix = cast("Matrix2", UPRIGHT)
    right = nudge_delta("right", 10.0, matrix=matrix)
    up_five = nudge_delta("up", 50.0, matrix=matrix)
    expected = {
        "n": ("visit_field", "A2_r002"),
        "PageDown": ("visit_field", "A2_r002"),
        "p": ("visit_field", "A1_r000"),
        "PageUp": ("visit_field", "A1_r000"),
        "d": ("delete_field", "A1_r001"),
        "Delete": ("delete_field", "A1_r001"),
        "a": ("add_field_here",),
        "ArrowRight": (
            "recentre_field",
            "A1_r001",
            *map(lambda v: round(v, 3), right),
            None,
        ),
        "z": ("undo_field_edit",),
        "y": ("redo_field_edit",),
        "t": ("retake_field",),
        "l": ("live", True),
    }
    for key, call in expected.items():
        calls.clear()
        view.keys._handle_msg({"key": key, "shift": False})
        assert calls == [call], key
    calls.clear()
    view.keys._handle_msg({"key": "ArrowUp", "shift": True})
    assert calls == [
        ("recentre_field", "A1_r001", round(up_five[0], 3), round(up_five[1], 3), None)
    ]
    view.keys._handle_msg({"key": "Escape", "shift": False})
    assert not view.edit_column.visible


def _cells_of(number: int, *, state: str = "done") -> Any:
    from smc.inference.detector import Detection
    from smc.plugins.cells.propose import FrameProposal
    from smc.ui.field_cells import FieldCells

    found = (Detection(100.0, 100.0, 200.0, 200.0, "single", 0.93),)
    proposal = FrameProposal(
        number=number,
        state=cast("Any", state),
        classes=("single", "doublet", "debris"),
        cells=found if state == "done" else (),
        after_s=0.84,
    )
    return FieldCells(proposal=proposal, check=None, before=False)


def _the_frame(page: PlatePage, monkeypatch: pytest.MonkeyPatch, number: int) -> None:
    """The visit's frame: number ``number``, of the list's own shape, 0.25 um a pixel."""
    shown = Frame(
        number=number,
        image=np.zeros(SEED_SHAPE, dtype=np.uint16),
        bit_depth=12,
        exposure_ms=None,
        pixel_size_um=0.25,
        xy_um=None,
        taken_utc=datetime.now(timezone.utc),
        summary="",
    )
    monkeypatch.setattr(page, "frame", lambda: shown)


def _cells_editor(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, *, state: str = "done"
) -> tuple[ToolView, list[tuple[Any, ...]], list[Any]]:
    """The editor on frame 7 with its cells drawn, and what it asked of the page."""
    started: list[str] = []
    monkeypatch.setattr(page, "start_cells", lambda: started.append("start_cells"))
    cells = [_cells_of(7, state=state)]
    monkeypatch.setattr(page, "field_cells", lambda: cells[0])
    view, calls = _editing(page, monkeypatch, visit=_visit_of("A1_r000", frame=7))
    assert started == ["start_cells"], "the model is started before the first visit"
    monkeypatch.setattr(
        page,
        "click_cell",
        lambda row, col, *, frame_number: (
            calls.append(("click_cell", round(row, 1), round(col, 1), frame_number))
            or ""
        ),
    )
    monkeypatch.setattr(
        page,
        "accept_cells",
        lambda *, frame_number: calls.append(("accept_cells", frame_number)) or "",
    )
    _the_frame(page, monkeypatch, 7)
    calls.clear()
    view.frame_tick()
    return view, calls, cells


def _key(view: ToolView, key: str) -> None:
    view.keys._handle_msg({"key": key, "shift": False})


def _boxes(view: ToolView) -> list[str]:
    return list(view.image_view.boxes_source.data["text"])


def test_a_click_in_the_cells_mode_never_moves_the_field(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, calls, _cells = _cells_editor(page, monkeypatch)
    _key(view, "c")
    assert view.cells_button.value

    # The frame is 0.25 um a pixel: a click in the figure's units is the frame's pixel times it.
    view.on_frame_tap(150.0 * 0.25, 120.0 * 0.25)
    view.on_frame_tap(400.0 * 0.25, 300.0 * 0.25)
    _key(view, "v")

    assert calls == [
        ("click_cell", 120.0, 150.0, 7),
        ("click_cell", 300.0, 400.0, 7),
        ("accept_cells", 7),
    ]


def test_a_click_out_of_the_mode_still_recentres(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, calls, _cells = _cells_editor(page, monkeypatch)
    view.on_frame_tap(150.0 * 0.25, 120.0 * 0.25)
    _key(view, "v")

    assert [c[0] for c in calls] == ["recentre_field", "accept_cells"]
    assert calls[0][4] == 7


def test_the_field_keys_are_refused_in_the_cells_mode(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_editor import CELLS_MODE_ON

    view, calls, _cells = _cells_editor(page, monkeypatch)
    view.cells_button.value = True  # the button, as the key
    for key in ("d", "Delete", "a", "ArrowLeft", "ArrowRight", "ArrowUp", "z", "y"):
        view.message.object = ""
        _key(view, key)
        assert view.message.object == CELLS_MODE_ON, key
    view.edit_buttons["delete"].clicks += 1
    assert calls == []

    for key, name in (
        ("n", "visit_field"),
        ("t", "retake_field"),
        ("l", "live"),
    ):
        calls.clear()
        _key(view, key)
        assert [c[0] for c in calls] == [name], key
    _key(view, "Escape")
    assert not view.edit_column.visible
    assert not view.cells_row.visible


def test_the_mode_is_the_views_own(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, calls, _cells = _cells_editor(page, monkeypatch)
    other = ToolView(page)
    other.tick()
    other.walk_button.clicks += 1
    other.frame_tick()
    _key(view, "c")
    calls.clear()

    other.on_frame_tap(150.0 * 0.25, 120.0 * 0.25)

    assert not other.cells_button.value
    assert [c[0] for c in calls] == ["recentre_field"]
    # On from field to field, off again when the editor opens.
    monkeypatch.setattr(page, "field_visit", lambda: _visit_of("A1_r001", frame=8))
    _the_frame(page, monkeypatch, 8)
    view.frame_tick()
    assert view.cells_button.value
    view.back_button.clicks += 1
    view.walk_button.clicks += 1
    assert not view.cells_button.value


def test_the_classes_arrive_without_the_picture_sent_again(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _calls_made, cells = _cells_editor(page, monkeypatch, state="looking")
    assert view.cells_row.visible
    assert view.cells_line.object == "Looking for the cells"
    assert _boxes(view) == []
    sent: list[str] = []
    view.image_view.source.on_change("data", lambda a, o, n: sent.append("picture"))
    title = view.image_view.figure.title.text

    cells[0] = _cells_of(7)
    view.frame_tick()

    assert _boxes(view) == ["single 0.93"]
    assert view.cells_line.object.startswith("1 cell: 1 single (the model's, 0.84 s")
    assert sent == []
    assert view.image_view.figure.title.text == title
    # Drawn once: nothing is sent at the next ticks.
    writes: list[str] = []
    view.image_view.boxes_source.on_change("data", lambda a, o, n: writes.append("b"))
    view.frame_tick()
    view.frame_tick()
    assert writes == []


def test_nothing_is_judged_before_it_is_drawn(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_cells import NOT_YET

    view, calls, cells = _cells_editor(page, monkeypatch, state="looking")
    cells[0] = _cells_of(7)  # the answer came, no frame tick yet

    _key(view, "v")

    assert calls == []
    assert view.message.object == NOT_YET
    assert _boxes(view) == ["single 0.93"], "drawn by the press, judged at the next"
    _key(view, "v")
    assert calls == [("accept_cells", 7)]


def test_a_click_before_the_boxes_are_drawn_judges_nothing(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, calls, cells = _cells_editor(page, monkeypatch, state="looking")
    _key(view, "c")
    cells[0] = _cells_of(7)

    view.on_frame_tap(150.0 * 0.25, 120.0 * 0.25)
    assert calls == []
    view.on_frame_tap(150.0 * 0.25, 120.0 * 0.25)

    assert calls == [("click_cell", 120.0, 150.0, 7)]


def test_a_press_on_a_frame_with_no_classes_says_why(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, calls, _cells = _cells_editor(page, monkeypatch, state="failed")

    _key(view, "v")

    assert calls == []
    assert view.message.object.startswith("No classes")


def test_the_boxes_stay_when_the_list_changes_under_the_frame(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _calls_made, _cells = _cells_editor(page, monkeypatch)
    assert _boxes(view) == ["single 0.93"]
    sent: list[str] = []
    view.image_view.source.on_change("data", lambda a, o, n: sent.append("picture"))

    _field_edits(page, _delete("A1_r001"))  # the picture is sent again, boxes and all
    update(view)

    assert sent, "the frame was drawn again"
    assert _boxes(view) == ["single 0.93"]


def test_a_live_frame_has_no_boxes_and_a_click_there_is_not_a_cell(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_cells import NO_LIVE_CELLS

    view, calls, _cells = _cells_editor(page, monkeypatch)
    assert _boxes(view) == ["single 0.93"]
    _key(view, "c")
    _the_frame(page, monkeypatch, 9)
    monkeypatch.setattr(type(page), "is_live", property(lambda self: True))
    view.frame_tick()

    assert _boxes(view) == []
    assert view.cells_line.object == ""
    view.on_frame_tap(150.0 * 0.25, 120.0 * 0.25)
    _key(view, "v")
    assert calls == []
    assert view.message.object == NO_LIVE_CELLS


def _card_words(view: ToolView) -> list[str]:
    panel = view.edit_panel
    return [str(pane.object) for pane in (panel.headline, panel.steps, panel.press)]


def _words_of(card: RequestCard) -> list[str]:
    steps = f"1. {card.steps[0]}\n2. {card.steps[1]}"
    return [card.headline, steps, f"3. {card.press}"]


def test_the_editors_card_follows_the_cells_mode_in_its_own_view(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §43 D4 (#1194): the card says what a click does in the mode the editor is in, at the
    # press of C and not at the next tick only; a second view keeps its own (FM-151).
    view, _calls_made, _cells = _cells_editor(page, monkeypatch)
    other = ToolView(page)
    other.tick()
    other.walk_button.clicks += 1
    assert _card_words(view) == _words_of(EDIT_CARD)

    with monkeypatch.context() as held:
        held.setattr(view, "tick", lambda: None)
        _key(view, "c")
        assert _card_words(view) == _words_of(EDIT_CARD_CELLS)

    other.tick()
    assert _card_words(other) == _words_of(EDIT_CARD)
    view.tick()
    assert _card_words(view) == _words_of(EDIT_CARD_CELLS)

    _key(view, "c")
    assert _card_words(view) == _words_of(EDIT_CARD)


def test_a_refusal_is_read_in_the_enlarged_view(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §43 D3 (#1194): the full-window view covers the warning line, so its words are said
    # under the picture too, while the view is enlarged and no longer.
    from smc.ui.field_editor import CELLS_MODE_ON

    view, _calls_made, _cells = _cells_editor(page, monkeypatch)
    view.message.object = ""  # the walk's stubbed visit left the connect's outcome
    view.image_view.enlarge_toggle.value = True
    assert not view.enlarged_line.visible

    _key(view, "c")
    _key(view, "d")
    assert view.enlarged_line.visible
    assert view.enlarged_line.object == CELLS_MODE_ON

    _key(view, "c")  # a press that works takes the line away
    assert view.message.object == ""
    assert not view.enlarged_line.visible

    _key(view, "c")
    _key(view, "d")
    view.image_view.enlarge_toggle.value = False
    assert view.message.object == CELLS_MODE_ON
    assert not view.enlarged_line.visible
    assert view.enlarged_line.object == ""
    view.image_view.enlarge_toggle.value = True
    assert view.enlarged_line.object == CELLS_MODE_ON


def test_the_visits_problem_is_read_in_the_enlarged_editor(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §43 D3: the end of the field's line, a STOP or a write that failed, is behind the
    # enlarged view too; a warning takes its place while there is one.
    from smc.ui.field_editor import CELLS_MODE_ON

    view, _calls_made, _cells = _cells_editor(page, monkeypatch)
    view.message.object = ""  # the walk's stubbed visit left the connect's outcome
    view.image_view.enlarge_toggle.value = True
    assert not view.enlarged_line.visible

    visit = dataclasses.replace(
        _visit_of("A1_r000", frame=7), problem="stopped: the field was not reached"
    )
    monkeypatch.setattr(page, "field_visit", lambda: visit)
    view.tick()
    assert view.enlarged_line.object == visit.problem

    _key(view, "c")
    _key(view, "d")
    assert view.enlarged_line.object == CELLS_MODE_ON
    _key(view, "c")
    assert view.enlarged_line.object == visit.problem

    # Out of the editor the visit's problem is not the screen's: the warning line's alone.
    _key(view, "Escape")
    assert not view.enlarged_line.visible


def test_a_warning_is_read_in_the_enlarged_view_on_the_choice_too(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §43 D3: the full-window view covers the warning line on every screen, not only the
    # editor's.
    view, _seed = _the_choice(page, monkeypatch)
    monkeypatch.setattr(page, "choose_again", lambda band: None)
    view.image_view.enlarge_toggle.value = True

    view.choose_again_button.clicks += 1

    assert view.message.object == BAND_SAME
    assert view.enlarged_line.visible
    assert view.enlarged_line.object == BAND_SAME


def test_the_enlarged_line_stands_in_the_image_view_once(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _editing(page, monkeypatch)[0]

    root = view.image_view.panel()
    assert root.objects[2] is view.enlarged_line, "the first of the view's below"
    for where in (view.right, view.layout):
        found = [o for o in where.select(TextPane) if o is view.enlarged_line]
        assert len(found) == 1
    assert view.enlarged_line.styles["color"] == view.message.styles["color"]


def test_a_key_while_a_field_goes_is_dropped_and_said_busy(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_editor import BUSY, FIELD_ACTIVITY

    view, calls = _editing(page, monkeypatch)
    calls.clear()
    monkeypatch.setattr(type(page), "running", property(lambda self: FIELD_ACTIVITY))

    view.keys._handle_msg({"key": "n", "shift": False})
    view.edit_buttons["delete"].clicks += 1

    assert calls == []
    assert view.message.object == BUSY.format(name="A1_r000")


def _picture_click(view: ToolView, x_um: float, y_um: float) -> tuple[float, float]:
    """Where a click on the editor's picture of the well lands on the stage point ``(x_um, y_um)``, in the figure's units."""
    from smc.ui.well_mosaic import drawn_point

    assert view._edit_map_of is not None, "the well's picture was not drawn"
    canvas, flips, _well = view._edit_map_of
    row, col = drawn_point(canvas, flips, x_um, y_um)
    return col * canvas.um_per_px, row * canvas.um_per_px


def test_without_fields_edit_the_editor_does_not_open_and_nothing_moves(
    unreinstalled_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_editor import NO_FIELDS_EDIT

    view, _seed = _the_choice(unreinstalled_page, monkeypatch)
    calls = _calls(unreinstalled_page, monkeypatch)

    view.walk_button.clicks += 1

    assert view.message.object == NO_FIELDS_EDIT
    assert calls == []
    assert not view.edit_column.visible
    assert view.choice_column.visible


def test_a_key_or_a_click_in_the_editor_reads_no_stand_before_it_asks(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A status reads the stand (133 to 464 ms at the Ti2-E): read before the ask, it would
    # be left out of the key-to-image time the visit is stamped for (D13).
    view, calls = _editing(page, monkeypatch)
    _the_frame(page, monkeypatch, 1)
    view.frame_tick()
    stop = view._edit_route().positions[1]  # type: ignore[union-attr]
    at = _picture_click(view, stop.x_um, stop.y_um)
    real, real_session = page.status, page.session.status
    monkeypatch.setattr(page, "status", lambda: calls.append(("status",)) or real())
    monkeypatch.setattr(
        page.session,
        "status",
        lambda: calls.append(("status",)) or real_session(),
    )

    for asked, press in (
        ("visit_field", lambda: view.on_action("next", shift=False)),
        ("recentre_field", lambda: view.on_frame_tap(150.0 * 0.25, 120.0 * 0.25)),
        ("visit_field", lambda: view.on_map_tap(*at)),
    ):
        calls.clear()
        press()
        assert calls[0][0] == asked, calls


def test_a_click_on_the_wells_picture_visits_the_field_or_the_point(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_editor import field_at

    view, calls = _editing(page, monkeypatch)
    monkeypatch.setattr(
        page, "visit_point", lambda *args: calls.append(("visit_point", *args))
    )
    route = view._edit_route()
    assert route is not None
    assert view._edit_map_of is not None
    well = view._edit_map_of[2]
    stop = next(p for p in route.positions if p.well == well)
    calls.clear()

    view.on_map_tap(*_picture_click(view, stop.x_um, stop.y_um))
    assert calls == [("visit_field", stop.name)]

    # A point of the well that no field's footprint holds: the stage goes there.
    off = (stop.x_um, stop.y_um + 2000.0)
    assert field_at(route, well, *off) is None
    calls.clear()
    view.on_map_tap(*_picture_click(view, *off))

    assert [c[:2] for c in calls] == [("visit_point", well)]
    assert calls[0][2:] == pytest.approx(off)


def test_a_click_on_a_frame_of_another_shape_is_refused_with_both_sizes(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One matrix for the editor's geometry, the proposal's: on a frame of another shape the click
    # would land elsewhere than where it was made, so it moves nothing and says both sizes.
    from smc.ui.field_editor import SHAPE_DIFFERS

    view, calls = _editing(page, monkeypatch)
    height, width = SEED_SHAPE
    wide = Frame(
        number=1,
        image=np.zeros((height, width + 8), dtype=np.uint16),
        bit_depth=12,
        exposure_ms=None,
        pixel_size_um=0.25,
        xy_um=None,
        taken_utc=datetime.now(timezone.utc),
        summary="",
    )
    monkeypatch.setattr(page, "frame", lambda: wide)
    view.frame_tick()
    calls.clear()

    view.on_frame_tap(10.0, 10.0)

    assert calls == []
    assert view.message.object == SHAPE_DIFFERS.format(
        h=height, w=width + 8, H=height, W=width
    )


def test_a_click_while_a_field_goes_is_dropped_and_said_busy(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_editor import BUSY, FIELD_ACTIVITY

    view, calls = _editing(page, monkeypatch)
    _the_frame(page, monkeypatch, 1)
    view.frame_tick()
    stop = view._edit_route().positions[1]  # type: ignore[union-attr]
    at = _picture_click(view, stop.x_um, stop.y_um)
    monkeypatch.setattr(type(page), "running", property(lambda self: FIELD_ACTIVITY))

    for press in (
        lambda: view.on_frame_tap(150.0 * 0.25, 120.0 * 0.25),
        lambda: view.on_map_tap(*at),
    ):
        calls.clear()
        view.message.object = ""
        press()
        assert calls == []
        assert view.message.object == BUSY.format(name="A1_r000")


def test_the_editor_draws_its_pictures_again_only_when_they_changed(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-145: the frame callback runs ten times a second and the tick once a second; a picture
    # rebuilt at each is a page that cannot keep up with the stage.
    view, _calls_made = _editing(page, monkeypatch)
    _the_frame(page, monkeypatch, 1)
    drawn: list[str] = []
    for name, pane in (("map", view.edit_map), ("frame", view.image_view)):
        real = pane.show

        def show(
            *args: Any, _name: str = name, _real: Any = real, **kwargs: Any
        ) -> Any:
            drawn.append(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(pane, "show", show)
    view.frame_tick()
    update(view)
    assert "frame" in drawn
    drawn.clear()

    for _ in range(3):
        view.frame_tick()
        view.tick()
    update(view)
    assert drawn == []

    # A list that changed is drawn again, both pictures, once.
    _field_edits(page, _delete("A1_r001"))
    update(view)
    view.frame_tick()
    view.tick()
    assert sorted(drawn) == ["frame", "map"]


def test_save_is_refused_when_another_tab_swapped_the_last_edit(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _calls_made = _editing(page, monkeypatch)
    ran: list[Any] = []
    monkeypatch.setattr(page, "run_recipe", lambda *a, **k: ran.append(a))
    _field_edits(page, _delete("A1_r001"))
    update(view)
    # Another tab undid that edit and made another: as many edits as this tab drew, not the same.
    other = _delete("A1_r000").model_copy(update={"utc": STARTED + timedelta(hours=2)})
    _field_edits(page, other)

    view.edit_save_button.clicks += 1

    assert ran == []
    assert view.message.object == tool_page.CHOICE_CHANGED


def test_the_first_fields_time_starts_at_the_press_of_the_walk_button(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    clock = {"now": 100.0}
    view._monotonic = lambda: clock["now"]
    real_refresh = view.refresh

    def refresh() -> None:
        clock["now"] = 105.0  # what the walk reads before it asks takes time
        real_refresh()

    monkeypatch.setattr(view, "refresh", refresh)
    asked: list[float | None] = []
    monkeypatch.setattr(
        page.session,
        "visit_field",
        lambda name, *, page, asked_s=None: asked.append(asked_s),
    )

    view.walk_button.clicks += 1

    assert asked == [100.0]


def test_the_problems_line_counts_and_names_and_does_not_block_save(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.run import FieldEdit

    view, _calls_made = _editing(page, monkeypatch)
    first = view._edit_route().positions[0]  # type: ignore[union-attr]
    _field_edits(
        page,
        FieldEdit(
            kind="add",
            name="A1_a001",
            well="A1",
            utc=STARTED + timedelta(hours=1),
            to_um=(first.x_um + 10.0, first.y_um),
            after=first.name,
        ),
    )
    update(view)

    line = view.edit_problems_line.object
    # The seed's own two fields of A1 overlap already; the one added over the first is a
    # second pair with it, and a third with the other.
    assert line.startswith("3 overlaps and 0 fields outside"), line
    assert "A1_r000 and A1_a001" in line
    assert not view.edit_save_button.disabled


def _editing_with_params(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, params: dict[str, Any]
) -> ToolView:
    """The editor opened on a choice whose ``route`` record holds ``params``."""
    view, seed = _the_choice(page, monkeypatch)
    _write_route(page, _route_of(seed, CHOICE_STOPS), params=params)
    update(view)
    _calls(page, monkeypatch)
    monkeypatch.setattr(page, "field_visit", lambda: _visit_of("A1_r000"))
    view.walk_button.clicks += 1
    return view


def test_the_editor_judges_the_band_the_proposal_was_made_with(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.run import FieldEdit

    bands: dict[str, float] = {}
    real_map, real_outline = tool_page.map_layers, tool_page.outline_of

    def map_layers(*args: Any, band_um: float, **kwargs: Any) -> Any:
        bands["map"] = band_um
        return real_map(*args, band_um=band_um, **kwargs)

    def outline_of(geometry: Any, *, margin_um: float) -> Any:
        bands["allowed"] = margin_um
        return real_outline(geometry, margin_um=margin_um)

    monkeypatch.setattr(tool_page, "map_layers", map_layers)
    monkeypatch.setattr(tool_page, "outline_of", outline_of)
    # A record that names no band: route's own default, 0, which fields-edit judges with.
    # The choice screen's ``band_of`` reads the stand's 800 um of the same record.
    view = _editing_with_params(page, monkeypatch, {"selector": "low-mag-survey"})
    geometry = view._choice_scan_of().geometry["A1"]  # type: ignore[union-attr]
    near_the_wall = (
        geometry.center_um[0] + geometry.size_um[0] / 2.0 - 400.0,
        geometry.center_um[1],
    )
    _field_edits(
        page,
        FieldEdit(
            kind="add",
            name="A1_a001",
            well="A1",
            utc=STARTED + timedelta(hours=1),
            to_um=near_the_wall,
            after="A1_r000",
        ),
    )
    update(view)
    _the_frame(page, monkeypatch, 1)
    view.frame_tick()

    assert "A1_a001" not in view.edit_problems_line.object
    assert bands == {"map": 0.0, "allowed": 0.0}


def test_the_excluded_centre_of_the_proposal_reaches_the_problems_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _editing_with_params(
        page,
        monkeypatch,
        {
            "wall_margin_um": 0.0,
            "exclude_centre_um": 3000.0,
            "selector": "low-mag-survey",
        },
    )

    # A2's one field overlaps nothing: it is named only for lying in the excluded centre.
    assert "A2_r002" in view.edit_problems_line.object


def test_save_is_refused_when_the_edits_changed_since_the_tab_drew(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _calls_made = _editing(page, monkeypatch)
    ran: list[Any] = []
    monkeypatch.setattr(page, "run_recipe", lambda *a, **k: ran.append(a))
    # Another tab deleted a field since this one drew.
    _field_edits(page, _delete("A1_r001"))

    view.edit_save_button.clicks += 1

    assert ran == []
    assert view.message.object == tool_page.CHOICE_CHANGED


def test_choose_again_with_edits_needs_a_second_press_within_ten_seconds(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.ui.field_editor import CHOOSE_AGAIN_DROPS

    view, _seed = _the_choice(page, monkeypatch)
    _field_edits(page, _delete("A1_r001"))
    update(view)
    sent: list[tuple[float, bool]] = []
    monkeypatch.setattr(
        page,
        "choose_again",
        lambda band, *, drop_edits=False: sent.append((band, drop_edits)),
    )
    clock = [100.0]
    view._monotonic = lambda: clock[0]
    view.band_input.value = 1500.0

    view.choose_again_button.clicks += 1
    assert sent == []
    assert view.message.object == CHOOSE_AGAIN_DROPS.format(n=1)
    # Too late: armed again, nothing sent.
    clock[0] += 10.5
    view.choose_again_button.clicks += 1
    assert sent == []
    clock[0] += 9.0
    view.choose_again_button.clicks += 1
    assert sent == [(1500.0, True)]


def test_a_new_view_draws_the_edited_list(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _seed = _the_choice(page, monkeypatch)
    _field_edits(page, _delete("A1_r001"))

    fresh = ToolView(page)
    fresh.tick()

    listed = fresh._edit_route()
    assert listed is not None
    assert [p.name for p in listed.positions] == ["A1_r000", "A2_r002"]
    assert fresh._route_problem is None
    # The document's proposal is unchanged: the edits are their own record.
    record = RunDocument.load(page.run_doc).stages["route"]
    assert len(record.result["positions"]) == 3  # type: ignore[index]
    del view


def test_the_chip_and_the_rail_fade_to_their_new_colour(page: PlatePage) -> None:
    # m5 §38 D1.3: a colour that changes fades (150 ms) instead of jumping, on the chip, on the
    # panel and on every segment of the rail; the whole dict and the whole style are written at
    # each draw (FM-161), so a tab that never saw the first draw still fades.
    view = shown(page)

    assert view.mode_chip.styles["transition"] == tool_page.TRANSITION
    assert view.state_panel.panel.styles["transition"] == tool_page.TRANSITION
    assert view.rail.visible
    assert f"transition: {tool_page.TRANSITION};" in str(view.rail.object)


def test_the_row_of_the_screens_asks_for_no_minimum_width_of_its_own(
    page: PlatePage,
) -> None:
    # #1072, F1: Panel adds the fixed widths of a row's children into the row's minimum, the two
    # hidden columns' 360 px each and the plate row's 300 + 200 + 140 included, so the tool was
    # 1360 px wide in a 1280 px window on every screen (`/ui-check` said x 0 to 1360 of 1280).
    # The minimum is what the browser keeps when the window is narrower than the page: only the
    # screen shown takes room, so the row that holds the screens sets it to 0. The browser's sum is
    # not a number a Bokeh model carries, so the guard is the setting itself; the page's width is
    # `/ui-check`'s `page width:` fact on every `tool-*` state.
    view = shown(page)

    rows = [
        item
        for item in view.layout.objects
        if isinstance(item, pn.Row)
        and list(item.objects)
        == [view.left, view.choice_column, view.edit_column, view.right]
    ]
    assert len(rows) == 1
    assert rows[0].min_width == 0
    # No model of the page asks for more than the window has on its own either.
    from bokeh.document import Document

    root = view.layout.get_root(Document())
    wide = [
        (type(model).__name__, model.min_width)
        for model in root.references()
        if (getattr(model, "min_width", None) or 0) > 1280
    ]
    assert wide == []


# --- the rail (m5 §38 D2, #1072) -----------------------------------------------------------


def _line(step: int, title: str, *, steps: int | None = None, text: str = "") -> Any:
    """A recipe line as the session publishes it: ``Step k of n, <title>: <detail>`` unless ``text`` is given."""
    count = len(KEYS) if steps is None else steps
    return RecipeLine(
        recipe=PLATE_TO_NIS.title,
        step=step,
        steps=count,
        title=title,
        text=text or f"Step {step} of {count}, {title}: scan\N{HORIZONTAL ELLIPSIS}",
        asking=False,
    )


def _with_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch, **changes: Any
) -> dict[str, Any]:
    """``page.status()`` says what ``changes`` say, and the dict it returns changes what it says next."""
    real_status = page.status
    said: dict[str, Any] = dict(changes)
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real_status(), **said)
    )
    return said


def rail(view: ToolView) -> tuple[str, list[str]]:
    """What the rail says and the colour of each of its segments, as the HTML a browser gets."""
    markup = str(view.rail.object)
    found = re.search(
        rf'class="{tool_page.RAIL_WORDS_NAME}" title="[^"]*" style="[^"]*">(.*?)</div>',
        markup,
    )
    assert found, markup
    colours = re.findall(r"background-color: (#[0-9a-f]{6});", markup)
    return html.unescape(found.group(1)), colours


def test_the_rail_is_in_the_header_after_the_chip_and_is_no_text_pane(
    page: PlatePage,
) -> None:
    view = shown(page)

    header = view.layout.objects[0]
    assert isinstance(header, pn.Row)
    assert header.objects[:3] == [view.mode_chip, view.rail, view.strip]
    assert view.rail.css_classes == [tool_page.RAIL_NAME]
    assert view.rail.width == RAIL_PX
    # No `pre` joins the panes: `/ui-check` finds the strip as the first one.
    assert isinstance(view.rail, pn.pane.HTML)
    assert not isinstance(view.rail, TextPane)


def test_the_header_row_is_the_one_with_the_chip_and_the_rail(
    page: PlatePage,
) -> None:
    # #1179: `/ui-check` reads this row's height by its class on every tool state.
    view = shown(page)

    named = [
        row
        for row in view.layout.objects
        if tool_page.HEADER_ROW_NAME in row.css_classes
    ]

    assert len(named) == 1
    assert view.mode_chip in named[0].objects
    assert view.rail in named[0].objects


def primary_buttons(view: ToolView) -> list[tuple[str, int | None]]:
    """The ``(label, max width)`` of each primary button the operator sees: those with no hidden ancestor, as a browser draws them."""

    def found(item: Any, hidden: bool) -> list[tuple[str, int | None]]:
        hidden = hidden or not item.visible
        if isinstance(item, pn.widgets.Button):
            if hidden or item.button_type != "primary":
                return []
            return [(item.label, item.max_width)]
        return [
            seen
            for child in getattr(item, "objects", ())
            for seen in found(child, hidden)
        ]

    return found(view.layout, False)


def _plate_screen(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    return shown(page)


def _plate_on_screen(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    connect(page)
    ask(page, "plate-on", "plate-on")
    return shown(page)


def _focus_screen(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    connect(page)
    ask(page, "focus-map", "focus-map")
    return shown(page)


def _going_screen(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    say = _scan_status(page, monkeypatch)
    say(done=2)
    return shown(page)


def _ended_screen(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    connect(page)
    reach(page, "register")
    stamp(page, "started", "register")
    stamp(page, "ended", "register", how="failed", text="it did not reach")
    return shown(page)


def _done_screen(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    connect(page)
    finish(page)
    return shown(page)


def _choice_screen(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    return _the_choice(page, monkeypatch)[0]


def _editor_screen(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> ToolView:
    return _editing(page, monkeypatch)[0]


@pytest.mark.parametrize(
    ("screen", "label"),
    [
        (_plate_screen, LABEL_CONNECT),
        (_plate_on_screen, LABEL_PLATE_ON),
        (_focus_screen, LABEL_FOCUSED),
        (_ended_screen, LABEL_TRY_AGAIN),
        (_choice_screen, LABEL_SAVE_LIST),
        (_editor_screen, SAVE_LABEL),
        (_done_screen, LABEL_NEW_PLATE),
    ],
)
def test_one_primary_button_is_visible_on_each_screen_and_it_is_not_a_banner(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    screen: Callable[[PlatePage, pytest.MonkeyPatch], ToolView],
    label: str,
) -> None:
    # m5 §38 D1.4 and D3.8 (#1072, F13): the next action is the one button in the blue, drawn up
    # to ACTION_MAX_PX wide: a bar the window's full width reads as a banner, not as a button.
    view = screen(page, monkeypatch)

    assert primary_buttons(view) == [(label, ACTION_MAX_PX)]


@pytest.mark.usefixtures("a_marks_question")
def test_the_marks_screen_has_one_primary_button_too(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _plan = _marks_view(page, monkeypatch)

    assert primary_buttons(view) == [(LABEL_MARKED, ACTION_MAX_PX)]


def test_the_going_screen_and_a_stand_that_lacks_something_have_no_primary_button(
    page: PlatePage, bare_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    going = _going_screen(page, monkeypatch)
    assert going.state is not None
    assert going.state.screen == "going"
    assert primary_buttons(going) == []

    # The lacks card has no button at all: nothing to press, so nothing in the blue (D6 of §35).
    lacking = shown(bare_page)
    assert lacking._lacks
    assert primary_buttons(lacking) == []


def test_the_plate_row_keeps_its_widths_after_the_first_stamp(page: PlatePage) -> None:
    # m5 §38 D3.2 (#1072, F3): the recipe select gives way to a line of its own width, so *Plate*
    # and *Clear the wells* stay where the operator found them (a stretched line pushed them to
    # the window's right edge, and *Clear the wells* was cut there).
    view = shown(page)
    row = view.plate_screen.objects[3]
    assert isinstance(row, pn.Row)
    order = [view.recipe_select, view.recipe_line, view.plate_select, view.clear_button]
    assert list(row.objects) == order
    assert view.recipe_select.visible
    assert not view.recipe_line.visible
    widths = [item.width for item in order]
    assert widths == [tool_page.RECIPE_SELECT_PX, tool_page.RECIPE_SELECT_PX, 200, 140]

    connect(page)
    ask(page, "plate-on", "plate-on")
    update(view)

    assert not view.recipe_select.visible
    assert view.recipe_line.visible
    assert list(row.objects) == order
    assert [item.width for item in order] == widths
    # A fixed width, never a stretch: the stretch is what pushed the two buttons away.
    assert view.recipe_line.sizing_mode == "fixed"


def test_the_strip_of_the_tool_has_no_position_and_is_the_pages_small_quiet_sans_serif(
    page: PlatePage,
) -> None:
    # m5 §38 D3.7 (#1072, F12): the maps show the stage by their cross; the bench keeps XY and Z.
    connect(page)
    view = shown(page)

    line = str(view.strip.object)
    assert line.startswith(page.status().stand)
    assert "XY" not in line
    assert not re.search(r"\bZ [-0-9?]", line)
    assert "autofocus" in line
    assert view.strip.styles["font-size"] == SMALL_EM
    assert view.strip.styles["color"] == QUIET
    # The page's own face: the `pre` inherits the family, and wraps in its own width.
    assert view.strip.stylesheets == [tool_page._PROSE_SHEET]
    assert view.strip.sizing_mode == "stretch_width"
    bench = PlatePageView(page)
    assert "XY (" in bench.status_text.object


def test_the_rail_before_the_first_stamp_names_the_recipe_and_its_steps(
    page: PlatePage,
) -> None:
    view = shown(page)

    words, colours = rail(view)
    assert words == f"{PLATE_TO_NIS.title}: {len(KEYS)} steps"
    assert colours == [RAIL_LEFT] * len(KEYS)
    assert view.rail.visible

    # The select's other recipe: the rail names it and counts its own steps (the line is not
    # the status's: nothing was stamped, so nothing began).
    view.recipe_select.value = PLATE_TO_TIMELAPSE.name
    view.tick()

    words, colours = rail(view)
    n = len(PLATE_TO_TIMELAPSE.steps)
    assert words == f"{PLATE_TO_TIMELAPSE.title}: {n} steps"
    assert colours == [RAIL_LEFT] * n


def test_a_line_left_by_an_earlier_document_says_nothing_before_the_first_stamp(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_line(page, monkeypatch, recipe=_line(9, "An earlier plate's step"))
    view = shown(page)

    words, colours = rail(view)
    assert words == f"{PLATE_TO_NIS.title}: {len(KEYS)} steps"
    assert colours == [RAIL_LEFT] * len(KEYS)


def test_the_rail_follows_the_recipe_line(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    reach(page, "map")
    stamp(page, "started", "map")
    said = _with_line(
        page, monkeypatch, running=RUN_THE_RECIPE, recipe=_line(9, "The map")
    )
    view = shown(page)

    words, colours = rail(view)
    assert words == "Step 9 of 17: The map"
    # Eight steps done, the ninth in the chip's colour (the recipe works), eight to come.
    working = MODE_COLOURS["working"]
    assert colours == [MODE_COLOURS["done"]] * 8 + [working] + [RAIL_LEFT] * 8

    said["recipe"] = _line(11, "The scan objective's focus")
    view.tick()

    words2, colours2 = rail(view)
    assert words2 == "Step 11 of 17: The scan objective's focus"
    assert colours2 == [MODE_COLOURS["done"]] * 10 + [working] + [RAIL_LEFT] * 6
    assert words2 != words


def test_the_current_segment_takes_the_chips_colour_where_smc_waits_and_where_it_stopped(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    _with_line(page, monkeypatch, recipe=_line(4, "The focus map"))
    view = shown(page)

    _words, colours = rail(view)
    assert colours[3] == MODE_COLOURS["waiting"]

    page.stop()
    view.tick()

    _words, colours = rail(view)
    assert colours[3] == MODE_COLOURS["stopped"]


def test_the_rail_on_the_done_screen_marks_every_step_done(page: PlatePage) -> None:
    connect(page)
    finish(page)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    # This process never ran the recipe: no line, and the document says where it stands.
    words, colours = rail(view)
    assert words == "Done: 17 of 17 steps"
    assert colours == [MODE_COLOURS["done"]] * len(KEYS)


def test_the_rail_after_a_dry_run_says_it_ended_after_its_step(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    for key in KEYS[: KEYS.index("map") + 1]:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    _with_line(page, monkeypatch, dry_run=True, recipe=_line(9, "The map"))
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    words, colours = rail(view)
    assert words == "Ended after step 9 of 17"
    assert colours == [MODE_COLOURS["done"]] * 9 + [RAIL_LEFT] * 8


def test_the_rail_of_a_process_that_never_ran_the_recipe_reads_where_the_document_stands(
    page: PlatePage,
) -> None:
    # A restart in the middle of the recipe: the stamps are there, the status holds no line.
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)

    assert page.status().recipe is None
    words, colours = rail(view)
    at = KEYS.index("focus-map") + 1
    assert words == f"Step {at} of {len(KEYS)}: focus map"
    assert colours.count(MODE_COLOURS["waiting"]) == 1
    assert colours.index(MODE_COLOURS["waiting"]) == at - 1


def test_the_rail_of_a_dry_run_after_a_restart_still_ends_after_its_step(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    for key in KEYS[: KEYS.index("map") + 1]:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    _with_line(page, monkeypatch, dry_run=True)
    view = shown(page)

    words, _colours = rail(view)
    assert words == "Ended after step 9 of 17"


def test_a_line_out_of_range_draws_no_rail_and_does_not_fail_the_tick(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    said = _with_line(page, monkeypatch, recipe=_line(4, "The focus map", steps=0))
    view = shown(page)

    assert not view.rail.visible

    said["recipe"] = _line(4, "The focus map")
    view.tick()

    assert view.rail.visible
    assert rail(view)[0] == "Step 4 of 17: The focus map"


def test_a_timeline_of_a_recipe_this_smc_does_not_know_draws_no_rail(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    document = json.loads(page.run_doc.read_text(encoding="utf-8"))
    document["recipe"]["recipe"] = "a-recipe-from-another-lab"
    page.run_doc.write_text(json.dumps(document), encoding="utf-8")

    view = shown(page)

    assert not view.rail.visible


def test_the_rail_says_a_recipe_authors_words_as_words(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "focus-map", "focus-map")
    _with_line(page, monkeypatch, recipe=_line(4, '<b onclick="x()">a & "b"</b>'))
    view = shown(page)

    markup = str(view.rail.object)
    assert "<b" not in markup
    assert rail(view)[0] == 'Step 4 of 17: <b onclick="x()">a & "b"</b>'


def test_the_rail_writes_its_whole_styles_dict_at_every_draw(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-161: a browser keeps an inline key that a changed dict dropped.
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    first = dict(view.rail.styles)
    view.rail.styles = {"color": "red"}

    view.tick()

    assert view.rail.styles == first
    assert set(first) == set(tool_page._rail_styles())


def test_the_going_headline_has_no_step_count(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The rail says it; the step's title and the detail stay where they were.
    connect(page)
    reach(page, "map")
    stamp(page, "started", "map")
    _with_line(
        page,
        monkeypatch,
        running=RUN_THE_RECIPE,
        recipe=_line(
            9,
            "The focus map at Nikon 10X S Fluor",
            text="Step 9 of 17, The focus map at Nikon 10X S Fluor: scan\N{HORIZONTAL ELLIPSIS}",
        ),
    )
    view = shown(page)

    assert headline(view) == (
        "The focus map at Nikon 10X S Fluor: scan\N{HORIZONTAL ELLIPSIS}"
    )
    assert "Step 9 of 17" not in headline(view)
    assert rail(view)[0] == "Step 9 of 17: The focus map at Nikon 10X S Fluor"


# --- a stand whose XY restarts at each power-on (timelapse §4.5 D60, D62, #1153) -----------------

LAPSE_KEYS = [step.key for step in PLATE_TO_TIMELAPSE.steps]


def _sided(
    right: str | None,
    back: str | None,
    *,
    restarts: bool = True,
    jog_um: float = 5000.0,
) -> Profile:
    """The recipes' profile with the stand's sides, its XY rule and its jog limit."""
    base = _recipe_profile()
    holder: dict[str, Any] = {"xy_restarts_at_power_on": restarts}
    if right is not None and back is not None:
        holder |= {"right": right, "back": back, "directions_measured": "a test"}
    return base.model_copy(
        update={
            "holder": HolderSection.model_validate(holder),
            "safety": base.safety.model_copy(update={"max_jog_um": jog_um}),
        }
    )


@pytest.fixture
def zeiss_page(tmp_path: Path) -> Iterator[PlatePage]:
    """A closed page whose stand has the Zeiss's sides and an XY that restarts."""
    yield from _closed_page(tmp_path, _sided("+X", "-Y"))


def reach_lapse(page: PlatePage, step: str) -> None:
    for key in LAPSE_KEYS[: LAPSE_KEYS.index(step)]:
        stamp_lapse(page, "started", key)
        stamp_lapse(page, "ended", key, how="done")


def ask_lapse(page: PlatePage, step: str) -> None:
    """``step`` of the time-lapse recipe reached and its question asked."""
    reach_lapse(page, step)
    _asks_lapse(page, step)


def _asks_lapse(page: PlatePage, step: str) -> None:
    """``step`` started, its actions before the question done, and the question asked."""
    stamp_lapse(page, "started", step)
    (recipe_step,) = [s for s in PLATE_TO_TIMELAPSE.steps if s.key == step]
    for action in recipe_step.actions:
        name = action_name(action)
        if name.startswith("ask "):
            break
        stamp_lapse(page, "started", step, name)
        stamp_lapse(page, "ended", step, name, how="done")
    stamp_lapse(page, "asked", step, f"ask {step}", text="Do it.")


def _xy(page: PlatePage) -> tuple[float, float]:
    at = page.session._stand().require(XYStage).position_um()
    return (at.x_um, at.y_um)


def _press_arrow(view: ToolView, name: str) -> tuple[float, float]:
    """How far one press of the arrow took the stage."""
    before = _xy(view.page)
    view.arrow_buttons[name].clicks += 1
    assert view.page.join(WAIT_S), "the jog did not end"
    after = _xy(view.page)
    return (after[0] - before[0], after[1] - before[1])


def test_the_xy_arrows_are_drawn_at_find_plate_only(zeiss_page: PlatePage) -> None:
    page = zeiss_page
    connect(page)
    ask_lapse(page, "find-plate")
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "find-plate")
    assert view.arrows.visible
    assert view.controls.visible
    assert not view.lock_button.visible
    assert view.button.label == LABEL_PLATE_SHOWN
    # Nothing says where the plate is: a cross on a well of this map would be steered by.
    assert page.view().pose.kind == "unplaced"
    assert view.plate_map.stage_source.data["x"] == []
    # Nor while a place is held: at a second plate's question it is the last plate's.
    # The stage stands at (0, 0), and that place puts B2 there.
    held = page.session._stand()
    held.place_plate_um(0.0, 0.0)
    (b2,) = [w for w in page.view().wells if w.well == "B2"]
    held.place_plate_um(-b2.center_um[0], -b2.center_um[1])
    view.tick()
    assert well_under(page.view().wells, page.view().pose, _xy(page)) == "B2"
    assert view._zoom_well is None
    assert page.view().pose.kind == "estimated"
    assert view.plate_map.stage_source.data["x"] == []
    # The Z buttons' hint would contradict the card: nothing is focused here.
    assert not view.focus_line.visible
    assert "smc-image-room" in view.image_view.panel().css_classes
    # The room stays from tick to tick: the choice's own rule does not take it back.
    view.tick()
    assert "smc-image-room" in view.image_view.panel().css_classes

    stamp_lapse(page, "answered", "find-plate", "ask find-plate")
    stamp_lapse(page, "ended", "find-plate", how="done")
    _asks_lapse(page, "focus-map")
    update(view)

    assert view.state.ask == "focus-map"
    assert view.controls.visible
    assert not view.arrows.visible
    assert view.plate_map.stage_source.data["x"] == [0.0]
    assert "smc-image-room" not in view.image_view.panel().css_classes
    # An arrow a stale tab still draws moves nothing (FM-169).
    assert _press_arrow(view, "Right") == (0.0, 0.0)
    assert view.message.object == QUESTION_CHANGED


def test_shows_the_arrows_at_one_question() -> None:
    assert shows_the_arrows("find-plate")
    for other in (
        None,
        "",
        "focus-map",
        "focus-eye",
        "well-plane B3",
        "marks",
        "choice",
    ):
        assert not shows_the_arrows(other), other
    assert not shows_the_hint("find-plate")


@pytest.mark.parametrize(
    ("right", "back", "ways"),
    [
        # The Zeiss (#1037), the Ti2 (session 5), and a stand that states no side.
        (
            "+X",
            "-Y",
            {"Left": (-1, 0), "Right": (1, 0), "Back": (0, -1), "Front": (0, 1)},
        ),
        (
            "-X",
            "-Y",
            {"Left": (1, 0), "Right": (-1, 0), "Back": (0, -1), "Front": (0, 1)},
        ),
        (
            None,
            None,
            {"X -": (-1, 0), "X +": (1, 0), "Y -": (0, -1), "Y +": (0, 1)},
        ),
    ],
)
def test_each_arrow_drives_the_way_its_name_says_on_this_stand(
    tmp_path: Path,
    right: str | None,
    back: str | None,
    ways: dict[str, tuple[int, int]],
) -> None:
    for page in _closed_page(tmp_path, _sided(right, back)):
        connect(page)
        ask_lapse(page, "find-plate")
        view = shown(page)

        assert [button.label for button in view.arrow_buttons.values()] == list(ways)
        for name, (x, y) in ways.items():
            assert _press_arrow(view, name) == (1000.0 * x, 1000.0 * y), name
        view.arrow_step.value = 100.0
        first = next(iter(ways))
        assert _press_arrow(view, first) == (100.0 * ways[first][0], 0.0)


def test_the_sides_of_the_two_stands_are_the_ones_the_arrow_test_uses() -> None:
    folder = Path(__file__).resolve().parents[2] / "profiles"
    for name, sides in (("zeiss-observer7", ("+X", "-Y")), ("nikon-ti2", ("-X", "-Y"))):
        holder = Profile.load(folder / f"{name}.toml").holder
        assert (holder.right, holder.back) == sides, name


@pytest.mark.parametrize(
    ("limit_um", "steps", "first"),
    [
        (5000.0, [100.0, 1000.0, 5000.0], 1000.0),
        (2000.0, [100.0, 1000.0], 1000.0),
        (500.0, [100.0], 100.0),
        (50.0, [50.0], 50.0),
    ],
)
def test_no_arrow_step_is_above_the_jog_limit(
    tmp_path: Path, limit_um: float, steps: list[float], first: float
) -> None:
    assert ARROW_STEPS_UM == (100.0, 1000.0, 5000.0)
    for page in _closed_page(tmp_path, _sided("+X", "-Y", jog_um=limit_um)):
        view = ToolView(page)
        assert list(view.arrow_step.options.values()) == steps
        assert view.arrow_step.value == first


def test_the_arrows_drive_during_live_and_wait_for_a_stand(
    zeiss_page: PlatePage,
) -> None:
    page = zeiss_page
    ask_lapse(page, "find-plate")
    view = shown(page)
    assert all(arrow.disabled for arrow in view.arrow_buttons.values())
    connect(page)
    page.live(True)
    view.tick()
    assert page.is_live
    assert not any(arrow.disabled for arrow in view.arrow_buttons.values())
    before = _xy(page)

    view.arrow_buttons["Back"].clicks += 1

    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline and _xy(page) == before:
        time.sleep(0.02)
    assert _xy(page) == (before[0], before[1] - 1000.0)
    assert page.is_live
    page.live(False)
    assert page.join(WAIT_S)


def _fail_register(page: PlatePage) -> None:
    reach_lapse(page, "register")
    stamp_lapse(page, "started", "register")
    stamp_lapse(page, "ended", "register", how="refused", text="found no well of row D")


def test_the_ended_screen_of_a_stand_whose_xy_restarts_offers_a_new_plate_beside_try_again(
    zeiss_page: PlatePage, fixed_day: date
) -> None:
    page = zeiss_page
    connect(page)
    _fail_register(page)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "ended"
    assert view.button.visible
    assert view.button.label == LABEL_TRY_AGAIN
    assert seen_buttons(view, LABEL_NEW_PLATE) == 1
    assert not view.ended_new_plate_button.disabled
    old = page.run_doc

    view.ended_new_plate_button.clicks += 1
    assert page.join(WAIT_S)
    view.tick()

    assert page.run_doc != old
    assert view.state.screen == "plate"
    assert not view.ended_new_plate_button.visible


def test_the_ended_screens_new_plate_waits_for_resume_on_a_halted_stand(
    zeiss_page: PlatePage,
) -> None:
    page = zeiss_page
    connect(page)
    _fail_register(page)
    page.stop()
    view = shown(page)
    assert view.ended_new_plate_button.disabled
    assert view.ended_new_plate_button.description == SCAN_HALTED
    old = page.run_doc

    view.ended_new_plate_button.clicks += 1  # a disabled button still calls (FM-169)

    assert page.run_doc == old
    assert view.message.object == SCAN_HALTED


def test_the_ended_screen_of_a_halted_stand_says_resume_then_try_again(
    page: PlatePage,
) -> None:
    # #1204 D4: after a STOP, `This step did not finish.` stood over a disabled *Try again*
    # and the way on was in a parenthesis of a technical paragraph.
    connect(page)
    reach(page, "map")
    stamp(page, "started", "map")
    stamp(page, "ended", "map", how="stopped", text="STOP was pressed")
    page.stop()
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "ended"
    assert card_lines(view) == [
        "STOP was pressed",
        "1. Press Resume (top right)",
        '2. Press "Try again"',
        "Why: Try again does this step again. A scan keeps the wells it finished, "
        "and takes again the one it was in.",
    ]
    assert not view.lead.visible
    assert view.button.disabled
    assert view.mode_chip.object == MODE_WORDS["stopped"]

    view.resume_button.clicks += 1
    view.tick()

    assert not view.state_panel.panel.visible
    assert view.lead.object == "This step did not finish."
    assert not view.button.disabled


def test_a_halted_stand_that_lacks_a_need_has_no_stop_card(
    bare_page: PlatePage,
) -> None:
    # The lacks' own words stay: no press of any kind could change them (D4).
    page = bare_page
    connect(page)
    stamp(page, "started", "stand")
    stamp(page, "ended", "stand", how="failed", text="connect: refused")
    page.stop()
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.label) == ("ended", None)
    assert page.status().halted
    assert not view.state_panel.panel.visible
    assert view.lead.object == lacks_line(PLATE_TO_NIS.title, _bare_lacks())


def test_a_halted_stand_whose_place_is_lost_has_no_stop_card(
    zeiss_page: PlatePage,
) -> None:
    # Only a new plate gets the operator out: no card says to press *Try again*.
    page = zeiss_page
    ask_lapse(page, "focus-eye")
    connect(page)
    page.stop()
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.label) == ("ended", None)
    assert view.ended_title.object == PLACE_LOST_TITLE
    assert page.status().halted
    assert not view.state_panel.panel.visible


def test_a_stand_that_lacks_a_need_is_not_offered_a_new_plate_that_would_lack_it_too(
    tmp_path: Path,
) -> None:
    demo = Profile.demo()  # no ``[recipe]`` objectives
    profile = demo.model_copy(
        update={"holder": HolderSection(xy_restarts_at_power_on=True)}
    )
    for page in _closed_page(tmp_path, profile):
        connect(page)
        _fail_register(page)
        view = shown(page)
        assert view._lacks
        assert view.state is not None
        assert view.state.screen == "ended"
        assert seen_buttons(view, LABEL_NEW_PLATE) == 0


def test_a_stand_that_keeps_its_origin_has_no_new_plate_on_its_ended_screen(
    tmp_path: Path,
) -> None:
    # D62: nothing changes there, and a press a stale tab sends starts no plate.
    profile = _recipe_profile()
    for page in _closed_page(tmp_path, profile):
        connect(page)
        _fail_register(page)
        view = shown(page)
        assert view.state is not None
        assert view.state.screen == "ended"
        assert seen_buttons(view, LABEL_NEW_PLATE) == 0
        old = page.run_doc

        view.on_new_plate()

        assert page.run_doc == old


def test_a_lost_place_is_the_ended_screen_with_a_new_plate_in_place_of_the_button(
    zeiss_page: PlatePage, fixed_day: date
) -> None:
    # D60: the plate was found, then the stand was connected again; the question that waits
    # must not be answered, and the one way out is a new plate.
    page = zeiss_page
    ask_lapse(page, "focus-eye")
    view = shown(page)
    # A closed stand first: its button is the way to the connection that decides.
    assert view.state is not None
    assert (view.state.screen, view.state.label) == ("focus", LABEL_CONNECT)
    connect(page)
    view.tick()

    assert (view.state.screen, view.state.label) == ("ended", None)
    assert not view.button.visible
    assert seen_buttons(view, LABEL_NEW_PLATE) == 1
    assert view.ended_new_plate_button.color == "primary"
    assert view.ended_title.object == PLACE_LOST_TITLE
    assert view.ended_outcome.object == PLACE_LOST
    assert not view.arrows.visible
    stamped = events(page)
    view.on_button()
    assert events(page) == stamped
    old = page.run_doc

    view.ended_new_plate_button.clicks += 1
    assert page.join(WAIT_S)
    view.tick()

    assert page.run_doc != old
    assert view.state.screen == "plate"
    # This page never chose the recipe (a process restarted after a power-on follows the
    # document's): the new plate keeps it, and its question is asked at once.
    assert page.recipe() is PLATE_TO_TIMELAPSE
    assert view.state.ask == "plate-on"


def test_the_map_shows_the_well_asked_for_at_find_plate(zeiss_page: PlatePage) -> None:
    # #1204 D6, F9: at a second plate the zoom framed the well the stage was last seen in, of
    # the last plate's place, while the question asks for the first well clicked.
    page = zeiss_page
    connect(page)
    page.choose_plate("96-well")
    page.select_text("B2,C3")
    ask_lapse(page, "find-plate")
    view = ToolView(page)
    view._zoom_well = "C3"
    view.tick()

    assert view.state is not None
    assert view.state.ask == "find-plate"
    assert view.well_map.framed_well == "B2"
    # The next ticks do not give the zoom back to the last well seen.
    view._zoom_well = "C3"
    view.tick()
    assert view.well_map.framed_well == "B2"


def test_a_plate_found_on_this_connection_is_not_lost(zeiss_page: PlatePage) -> None:
    page = zeiss_page
    connect(page)
    ask_lapse(page, "focus-eye")
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-eye")
    assert view.button.visible


def test_a_well_is_clicked_on_the_plate_screen_while_nothing_says_where_the_plate_is(
    zeiss_page: PlatePage,
) -> None:
    # The wells are chosen before the plate is found: the map is drawn unplaced, and a tap on it
    # is a well all the same.
    page = zeiss_page
    connect(page)
    page.choose_plate("24-well")
    reach_lapse(page, "plate-on")
    stamp_lapse(page, "started", "plate-on")
    stamp_lapse(page, "asked", "plate-on", "ask plate-on", text="Do it.")
    view = shown(page)
    assert page.view().pose.kind == "unplaced"

    view.on_tap(tap(view, "B2"))

    assert page.selection == ("B2",)


# --- the time left, and the turn (m5 §40, #1143) -----------------------------------------------


def _keep(page: PlatePage, *, wells: int = 2, seconds_each: float = 600.0) -> None:
    """A last finished run of this stand's ``plate-to-nis``: ``seconds_each`` a step, ended at noon UTC."""
    keep_times(
        RecipeTimes(
            profile=page.session.profile.microscope.name,
            recipe=PLATE_TO_NIS.name,
            recipe_version=PLATE_TO_NIS.version,
            ended_utc=datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc),
            wells=wells,
            seconds={step.key: seconds_each for step in PLATE_TO_NIS.steps},
        )
    )


def time_of(view: ToolView) -> tuple[str, str]:
    """The time on the rail's bar line and its title, as the HTML a browser gets; ``("", "")`` when the rail draws none."""
    found = re.search(
        rf'class="{tool_page.RAIL_TIME_NAME}"(?: title="([^"]*)")? style="[^"]*">(.*?)</span>',
        str(view.rail.object),
    )
    if found is None:
        return "", ""
    return html.unescape(found.group(2)), html.unescape(found.group(1) or "")


def _minutes_left(seconds: float) -> str:
    """``about {m} min`` or ``about {h} h {mm} min`` for ``seconds``, rounded up (m5 §40 D4)."""
    minutes = int(-(-seconds // 60))
    if seconds < 3600:
        return f"about {minutes} min left"
    return f"about {minutes // 60} h {minutes % 60:02d} min left"


def test_the_rail_draws_the_time_left_from_the_kept_run(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    _keep(page)
    view = shown(page)
    # Before the first stamp: every step, and the last run's wells since none is answered.
    words, title = time_of(view)
    assert words == f"{_minutes_left(600.0 * len(KEYS))} (last run: 2 wells)"
    assert title == (
        "smc's own work, as timed in the run of 2026-11-01 on this stand. "
        "The time you take is not in it."
    )
    # The time's line is taller than the bar: 1 px above it keeps the header row's height, which
    # 3 px did not (m5 §40.1, measured in a browser: 41.1 px against 42.1).
    assert "align-items: center; margin-top: 1px;" in view.rail.object

    # A question: what the step's own work took before it counts, the hour it has waited does not.
    reach(page, "focus-map")
    now = datetime.now(timezone.utc)

    def ago(seconds: float) -> datetime:
        return now - timedelta(seconds=seconds)

    # The step's work is an action that goes for 120 s: only what an action does counts over
    # more than a moment (m5 §40 D1, rule 5).
    stamp(page, "started", "focus-map", utc=ago(3720))
    stamp(page, "started", "focus-map", "goto-well", utc=ago(3720))
    stamp(page, "ended", "focus-map", "goto-well", how="done", utc=ago(3600))
    stamp(
        page,
        "asked",
        "focus-map",
        "ask focus-map",
        text="Focus it.",
        utc=ago(3600),
    )
    view._now = lambda: now
    update(view)
    assert view.state is not None
    assert view.state.screen == "focus"
    later = 600.0 * (len(KEYS) - KEYS.index("focus-map") - 1)
    words, _ = time_of(view)
    assert words == f"{_minutes_left(480.0 + later)} (last run: 2 wells)"

    # Answered with the last run's number of wells: the count is not said any more, and while
    # the recipe goes the step's time runs on to now.
    stamp(
        page,
        "answered",
        "focus-map",
        utc=ago(60),
        plate="24-well",
        wells=["B2", "B3"],
    )
    stamp(page, "started", "focus-map", "lock", utc=ago(60))
    _with_line(
        page, monkeypatch, running=RUN_THE_RECIPE, recipe=_line(4, "The focus plane")
    )
    update(view)
    assert view.state.screen == "going"
    words, _ = time_of(view)
    step_keys = KEYS[3:]
    # The line says step 4; 120 s of its own work before the question, 60 s since the answer.
    assert words == _minutes_left(600.0 - 180.0 + 600.0 * (len(step_keys) - 1))


def test_the_rail_says_more_than_once_the_step_outlasts_the_last_run(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    _keep(page, seconds_each=60.0)
    now = datetime.now(timezone.utc)
    reach(page, "map")
    stamp(page, "started", "map", utc=now - timedelta(seconds=200))
    stamp(page, "started", "map", "map", utc=now - timedelta(seconds=200))
    _with_line(
        page,
        monkeypatch,
        running=RUN_THE_RECIPE,
        recipe=_line(KEYS.index("map") + 1, "The map"),
    )
    view = ToolView(page)
    view._now = lambda: now
    view.tick()

    words, _ = time_of(view)
    later = 60.0 * (len(KEYS) - KEYS.index("map") - 1)
    assert words.startswith(f"more than {int(-(-later // 60))} min left")


def test_the_rail_says_the_time_is_not_known_without_a_kept_run_and_nothing_when_done(
    page: PlatePage,
) -> None:
    view = shown(page)
    words, title = time_of(view)
    assert words == "time left not known yet"
    assert title == ""

    finish(page)
    update(view)

    assert view.state is not None
    assert view.state.screen == "done"
    assert time_of(view) == ("", "")


def test_the_store_is_not_read_at_a_tick(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[str] = []
    real = page.session.recipe_times

    def counted(recipe: Any) -> Any:
        reads.append(recipe.name)
        return real(recipe)

    monkeypatch.setattr(page.session, "recipe_times", counted)
    view = shown(page)
    assert reads == [PLATE_TO_NIS.name]

    for _ in range(3):
        view.tick()

    assert reads == [PLATE_TO_NIS.name]

    # Another tab's choice of recipe is read at the next tick: the kept times are of one recipe.
    assert page.choose_recipe(PLATE_TO_TIMELAPSE.name) == ""
    view.tick()

    assert reads == [PLATE_TO_NIS.name, PLATE_TO_TIMELAPSE.name]


def test_an_offline_step_says_its_pace_and_a_scan_does_not(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _scan_status(page, monkeypatch)
    # Reports at 10 s (1 of 12) and 25 s (4 of 12): 5 s a field, 8 left.
    clock = RunClock(elapsed_s=30.0, first=(10.0, 1), last=(25.0, 4))
    say(done=4, clock=clock, running="still")
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "going"
    assert "about 0:40 left at this pace" in str(view.state_panel.words.object)

    say(running="scan")
    view.tick()

    assert "left at this pace" not in str(view.state_panel.words.object)


def test_the_tab_title_follows_the_chip(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _with_line(page, monkeypatch)
    view = shown(page)
    assert view.turn_notice.page_title == "smc: waiting for you"

    ask(page, "focus-map", "focus-map")
    say.update(running=RUN_THE_RECIPE, recipe=_line(4, "The focus plane"))
    update(view)
    assert view.turn_notice.page_title == "smc: working"

    say["halted"] = True
    view.tick()
    assert view.turn_notice.page_title == "smc: stopped"

    say.update(halted=False, running=None, recipe=None)
    finish(page)
    update(view)
    assert view.turn_notice.page_title == "smc: done"


def test_the_notice_is_in_the_layout_of_the_view(page: PlatePage) -> None:
    view = shown(page)

    assert view.turn_notice in view.layout.objects


def _turns(view: ToolView) -> list[list[str]]:
    """Every ``turn`` written from here on, the same value written twice included."""
    written: list[list[str]] = []
    view.turn_notice.param.watch(
        lambda event: written.append(list(event.new)), "turn", onlychanged=False
    )
    return written


def test_a_question_after_work_is_one_turn_and_none_while_it_holds(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _with_line(
        page, monkeypatch, running=RUN_THE_RECIPE, recipe=_line(1, "The stand")
    )
    view = shown(page)
    written = _turns(view)

    ask(page, "focus-map", "focus-map")
    say.update(running=None, recipe=_line(4, "The focus plane"))
    update(view)
    for _ in range(3):
        view.tick()

    assert len(written) == 1
    identity, title, body = written[0]
    last = events(page)[-1]
    assert identity == f"{last.utc.isoformat()} waiting"
    assert title == "smc: waiting for you"
    assert body == rail(view)[0]


def test_the_end_of_the_recipe_after_work_is_one_turn(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _with_line(
        page, monkeypatch, running=RUN_THE_RECIPE, recipe=_line(1, "The stand")
    )
    view = shown(page)
    written = _turns(view)

    finish(page)
    say.update(running=None, recipe=None)
    update(view)
    view.tick()

    assert view.state is not None
    assert view.state.screen == "done"
    assert [turn[1] for turn in written] == ["smc: done"]


def test_a_step_cut_off_by_a_dead_process_does_not_count_the_hours_since(
    page: PlatePage,
) -> None:
    # The service restarted in the middle of the scan hours ago: the page is not going, and
    # the time since the last stamp is not work (m5 §40 D1).
    _keep(page)
    reach(page, "map")
    hours_ago = datetime.now(timezone.utc) - timedelta(hours=3)
    stamp(page, "started", "map", utc=hours_ago)
    stamp(page, "started", "map", "scan", utc=hours_ago)
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "ended"
    later = 600.0 * (len(KEYS) - KEYS.index("map") - 1)
    words, _ = time_of(view)
    assert words == f"{_minutes_left(600.0 + later)} (last run: 2 wells)"


def test_two_tabs_give_one_turn_the_same_identity(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _with_line(
        page, monkeypatch, running=RUN_THE_RECIPE, recipe=_line(1, "The stand")
    )
    one, two = shown(page), shown(page)

    ask(page, "focus-map", "focus-map")
    say.update(running=None, recipe=_line(4, "The focus plane"))
    update(one)
    update(two)

    assert one.turn_notice.turn == two.turn_notice.turn != []


def test_a_stop_is_one_turn_once_the_step_ended(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _scan_status(page, monkeypatch)
    view = shown(page)
    written = _turns(view)

    # STOP is pressed while the step runs: the chip says stopped, and the step has not ended.
    say(halted=True)
    view.tick()
    assert view.turn_notice.page_title == "smc: stopped"
    assert written == []

    stamp(page, "ended", "map", how="stopped")
    say(running=None)
    update(view)
    view.tick()

    assert len(written) == 1
    assert written[0][1] == "smc: stopped"


def test_a_page_opened_on_a_question_has_no_turn_and_a_refused_press_is_none(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _with_line(page, monkeypatch)
    ask(page, "focus-map", "focus-map")
    view = shown(page)
    assert view.turn_notice.turn == []
    written = _turns(view)
    view.tick()
    assert written == []

    # A press that the worker refuses: the screen goes and comes back with nothing stamped,
    # as Live started and ended at a question does.
    say.update(running=RUN_THE_RECIPE, recipe=_line(4, "The focus plane"))
    view.tick()
    assert view.state is not None
    assert view.state.screen == "going"
    say.update(running=None, recipe=None)
    view.tick()

    assert written == []


def test_no_turn_is_told_from_a_document_that_cannot_be_read(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    say = _scan_status(page, monkeypatch)
    view = shown(page)
    written = _turns(view)
    real_document = page.session.document
    unreadable = True

    def document() -> Any:
        doc, problem = real_document()
        return (doc, "held by a sync client") if unreadable else (doc, problem)

    monkeypatch.setattr(page.session, "document", document)
    say(running=None)
    update(view)
    assert written == []

    unreadable = False
    stamp(page, "ended", "map", how="failed")
    update(view)

    assert [turn[1] for turn in written] == ["smc: stopped"]


# --- a second click before a tool that can go on is left (timelapse §4.5.5 D76, #1202) -----------


def _stopped_lapse(page: PlatePage, **changes: Any) -> None:
    """A time-lapse stopped with a checkpoint, and its step ended: *Try again* continues it."""
    then = datetime.now(timezone.utc)
    record = StageRecord(
        plugin="timelapse",
        provides="timelapse",
        attempt="t1",
        status=StageStatus.stopped,
        started_utc=then,
        finished_utc=then,
        profile=page.session.profile.microscope.name,
        dry_run=False,
        smc_version="0",
        params={},
        checkpoint={"at": 1},
    )
    write_stage(page.run_doc, record.model_copy(update=changes))
    last = LAPSE_KEYS[-1]
    reach_lapse(page, last)
    stamp_lapse(page, "started", last)
    stamp_lapse(page, "ended", last, how="stopped", text="stopped")


LEAVES_THE_LAPSE = (
    "Time-lapse stopped and can go on with Try again. Press Start a new plate again within "
    "10 s to leave it there"
)


def test_a_new_plate_over_a_tool_that_can_go_on_asks_twice(
    zeiss_page: PlatePage, fixed_day: date
) -> None:
    page = zeiss_page
    connect(page)
    _stopped_lapse(page)
    view = shown(page)
    clock = [100.0]
    view._monotonic = lambda: clock[0]
    assert view.state is not None
    assert view.state.screen == "ended"
    old = page.run_doc
    written = old.read_bytes()

    view.ended_new_plate_button.clicks += 1

    assert page.run_doc == old
    assert old.read_bytes() == written
    assert view.message.object == LEAVES_THE_LAPSE
    assert view.message.object == NEW_PLATE_LEAVES.format(tool="Time-lapse")

    clock[0] += 10.0
    view.ended_new_plate_button.clicks += 1
    assert page.join(WAIT_S)
    assert page.run_doc != old
    assert old.read_bytes() == written


def test_the_second_click_after_ten_seconds_asks_again(
    zeiss_page: PlatePage, fixed_day: date
) -> None:
    page = zeiss_page
    connect(page)
    _stopped_lapse(page)
    view = shown(page)
    clock = [100.0]
    view._monotonic = lambda: clock[0]
    old = page.run_doc
    view.ended_new_plate_button.clicks += 1

    clock[0] += 10.1
    view.ended_new_plate_button.clicks += 1
    assert page.run_doc == old
    assert view.message.object == LEAVES_THE_LAPSE

    clock[0] += 1.0  # armed again by the late click
    view.ended_new_plate_button.clicks += 1
    assert page.join(WAIT_S)
    assert page.run_doc != old


@pytest.mark.parametrize("case", ["lost", "no-checkpoint", "done"])
def test_a_lost_place_or_nothing_to_go_on_with_asks_once(
    zeiss_page: PlatePage, fixed_day: date, case: str
) -> None:
    # A place lost is the way out of a stand that may have been switched off: its checkpoint is
    # of the frame before. No checkpoint, or a tool that ended, leaves nothing behind.
    page = zeiss_page
    changes: dict[str, Any] = {
        "lost": {},
        "no-checkpoint": {"checkpoint": None},
        "done": {"status": StageStatus.done},
    }[case]
    if case != "lost":
        connect(page)
    _stopped_lapse(page, **changes)
    if case == "lost":
        connect(page)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "ended"
    assert (view.ended_title.object == PLACE_LOST_TITLE) == (case == "lost")
    old = page.run_doc

    view.ended_new_plate_button.clicks += 1
    assert page.join(WAIT_S)

    assert page.run_doc != old


def test_the_done_screens_new_plate_asks_once_whatever_was_left(
    zeiss_page: PlatePage, fixed_day: date
) -> None:
    # D76: the recipe ended, so there is no *Try again* to go on with.
    page = zeiss_page
    connect(page)
    _stopped_lapse(page)
    finish_lapse(page)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "done"
    old = page.run_doc

    view.on_new_plate()
    assert page.join(WAIT_S)

    assert page.run_doc != old


def test_the_tool_draws_no_cross_on_a_plate_registered_before_the_connection(
    zeiss_page: PlatePage,
) -> None:
    page = zeiss_page
    page.choose_plate("24-well")
    result = PlateResult.model_validate(
        {
            "plate": "24-well",
            "a1_center_xy_um": (0.0, 0.0),
            "rotation_deg": 0.0,
            "method": "wall-images",
            "residual_um": 0.02,
            "scale_error": 0.0,
            "n_refs": 2,
            "refs": [
                {"well": "A1", "x_um": 0.0, "y_um": 0.0},
                {"well": "D6", "x_um": 95_000.0, "y_um": -57_000.0},
            ],
            "objective": TEN,
        }
    )
    connect(page)

    def cross(finished: datetime) -> list[float]:
        record = StageRecord(
            plugin="plate-walls",
            provides="plate",
            attempt=f"p-{finished.isoformat()}",
            status=StageStatus.done,
            started_utc=finished,
            finished_utc=finished,
            profile=page.session.profile.microscope.name,
            dry_run=False,
            smc_version="0",
            params={},
            result=result.model_dump(mode="json"),
        )
        write_stage(page.run_doc, record)
        view = shown(page)
        update(view)
        assert page.view().pose.kind == "registered"
        return list(view.big_map.stage_source.data["x"]) or list(
            view.plate_map.stage_source.data["x"]
        )

    now = datetime.now(timezone.utc)
    assert cross(now) == [0.0]
    assert cross(now - timedelta(hours=1)) == []


# --- a time-lapse that cannot take an image says so (timelapse §4.9, #1233) -------------------


def _z_frame_reads(monkeypatch: pytest.MonkeyPatch, absolute: bool) -> None:
    """Every stand's focus says that its frame is absolute, or in doubt."""
    frame = ZFrame(absolute, None, "" if absolute else "Focus says so", "")
    monkeypatch.setattr(Microscope, "z_frame", lambda _self: frame)


def _at_the_plate_question(page: PlatePage) -> None:
    parts = ASK_PLATE_ON.format(turns=f"turns to {TEN}")
    stamp_lapse(page, "started", "stand")
    stamp_lapse(page, "ended", "stand", how="done")
    stamp_lapse(page, "started", "plate-on")
    stamp_lapse(
        page, "asked", "plate-on", "ask plate-on", text=parts.sentence(), ask=parts
    )


TURN_FIRST = "Before the plate goes on, turn the objective once"


def test_the_turn_advice_goes_when_the_stand_reads_absolute(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    _z_frame_reads(monkeypatch, absolute=False)
    connect(page)
    _at_the_plate_question(page)
    stored = page.run_doc.read_bytes()
    view = shown(page)

    lines = card_lines(view)
    assert lines[0] == TURN_FIRST
    assert "start it again: Disconnect then Connect is not enough" in "\n".join(lines)
    question = ASK_PLATE_ON.format(turns=f"turns to {TEN}")
    # The turn that the press confirms is named on the card, in doubt as out of it (FM-14).
    assert question.why in "\n".join(lines)
    # The question's own steps are still there, after the turn's.
    for step in question.steps:
        assert step[1:] in "\n".join(lines)

    _z_frame_reads(monkeypatch, absolute=True)
    view.tick()

    assert card_lines(view)[0] == question.headline
    assert "Disconnect then Connect" not in "\n".join(card_lines(view))
    # Never from the stored question: the document says the same in doubt and out of it.
    assert page.run_doc.read_bytes() == stored


def test_a_dry_run_and_the_other_recipe_show_no_turn_advice(
    dry_page: PlatePage, page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    _z_frame_reads(monkeypatch, absolute=False)
    connect(dry_page)
    _at_the_plate_question(dry_page)
    view = shown(dry_page)
    assert dry_page.status().z_in_doubt is True
    assert view.state is not None
    assert view.state.screen == "plate"
    assert headline(view) == ASK_PLATE_ON.headline


def test_the_recipe_for_nis_shows_no_turn_advice(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Its Z is the autofocus's: it says nothing of a turn it does not need (``z_first`` None).
    _z_frame_reads(monkeypatch, absolute=False)
    connect(page)
    parts = ASK_PLATE_ON.format(turns=f"turns to {TEN}")
    ask(page, "plate-on", "plate-on", parts.sentence(), ask=parts)
    view = shown(page)

    assert page.status().z_in_doubt is True
    assert headline(view) == parts.headline


def _lapse_ended(page: PlatePage, how: str, text: str) -> ToolView:
    """The time-lapse recipe at its last step, which ended ``how`` with ``text``."""
    for step in PLATE_TO_TIMELAPSE.steps[:-1]:
        stamp_lapse(page, "started", step.key)
        stamp_lapse(page, "ended", step.key, how="done")
    stamp_lapse(page, "started", "timelapse")
    stamp_lapse(page, "ended", "timelapse", how=how, text=text)
    return shown(page)


@pytest.mark.parametrize(
    ("how", "before"), [("failed", ""), ("refused", "Camera calibration: ")]
)
def test_a_timelapse_that_imaged_nothing_is_the_ended_screens_title(
    page: PlatePage, how: str, before: str
) -> None:
    connect(page)
    view = _lapse_ended(page, how, f"{before}{NO_IMAGE_TAKEN}: {Z_NOT_SET}")

    assert view.state is not None
    assert view.state.screen == "ended"
    assert view.ended_title.object == "No image was taken"
    assert view.ended_outcome.object == Z_NOT_SET[:1].upper() + Z_NOT_SET[1:]
    assert view.mode_chip.object == MODE_WORDS["stopped"]
    assert view.button.label == LABEL_TRY_AGAIN


def test_a_timelapse_that_failed_otherwise_keeps_the_steps_title(
    page: PlatePage,
) -> None:
    connect(page)
    view = _lapse_ended(page, "failed", "a stack could not be written (the disk)")

    assert view.ended_title.object != "No image was taken"
    assert view.ended_outcome.object == "a stack could not be written (the disk)"

    # Nor does the next plate's document keep the headline of the last one's.
    view = _lapse_ended(page, "failed", f"{NO_IMAGE_TAKEN}: {Z_NOT_SET}")
    assert view.ended_title.object == "No image was taken"
    page.new_plate()
    view.tick()
    assert view._ended_as is None


def test_the_done_screen_says_failed_visits_without_a_class_or_a_file_name(
    page: PlatePage,
) -> None:
    # The layer's own refusal of a Z in doubt, as the plugin keeps it for the page (D88).
    safety = Safety(
        max_jog_um=1000.0,
        z_frame=lambda: ZFrame(False, 0.0, "Focus reports Frame = 'in doubt'", ""),
    )
    with pytest.raises(SafetyRefusedError) as refused:
        safety.check_z_absolute_target_um(12.0)
    words = str(refused.value)
    connect(page)
    finish_lapse(page)
    a_lapse_record(
        page,
        assumed=(
            f"4 of 6 visits had a problem, the first at t0001 B2_1: SafetyRefusedError: "
            f"{words} (each on its line of visits.jsonl)",
        ),
        visits=6,
        visits_failed=4,
        first_failure=(1, "B2_1", words),
    )
    view = shown(page)

    notes = view.done_notes.object
    assert notes.split("\n")[2].startswith(
        "4 of 6 visits had a problem, the first at time point 2, B2_1: Z move to 12.0 µm "
        "refused: the frame of Z is in doubt"
    )
    assert notes.endswith("Jogs with the Z buttons stay allowed.")
    for foreign in ("Error", "smc z", "[safety]", "max_z_jog_um", "visits.jsonl"):
        assert foreign not in notes, foreign


def test_the_turn_advice_is_the_plate_screens_alone(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The operator may go on without the turn (D83): at a later question the plate is on, and
    # a turn and a new start would lose its place.
    _z_frame_reads(monkeypatch, absolute=False)
    connect(page)
    _at_the_plate_question(page)
    stamp_lapse(page, "answered", "plate-on", "ask plate-on")
    stamp_lapse(page, "ended", "plate-on", how="done")
    for key in LAPSE_KEYS[
        LAPSE_KEYS.index("plate-on") + 1 : LAPSE_KEYS.index("focus-map")
    ]:
        stamp_lapse(page, "started", key)
        stamp_lapse(page, "ended", key, how="done")
    _asks_lapse(page, "focus-map")
    # The question again with its parts, as the recipe asks it: the card is drawn from them.
    parts = ASK_FOCUS_MAP.format(well="B2", map=TEN)
    stamp_lapse(
        page, "asked", "focus-map", "ask focus-map", text=parts.sentence(), ask=parts
    )
    view = shown(page)

    assert page.status().z_in_doubt is True
    assert view.state is not None
    assert view.state.screen == "focus"
    assert headline(view) == parts.headline
    assert TURN_FIRST not in card_lines(view)


def test_no_image_because_of_the_soft_limits_names_no_profile_key(
    page: PlatePage,
) -> None:
    safety = Safety(max_jog_um=1000.0, z_soft_limits_um=(-100.0, 200.0))
    with pytest.raises(SafetyRefusedError) as refused:
        safety.check_z_absolute_target_um(250.0)
    connect(page)
    view = _lapse_ended(
        page, "failed", f"{NO_IMAGE_TAKEN}: B2_1: {refused.value}: nothing moved"
    )

    assert view.ended_title.object == NO_IMAGE_TAKEN
    said = view.ended_outcome.object
    assert said.startswith("B2_1: Z target 250.0 µm is outside the soft limits")
    assert "an expert changes them in the stand's profile" in said
    assert "[safety]" not in said
