"""The operator's tool at ``/``, without a browser: what each screen draws and what the one button does (m5 §30, #782).

The state behind the screens is ``test_tool_state.py``'s (pure). Here the page is a real
``PlatePage`` over a fake stand, and the recipe's timeline is written into its run document
stamp by stamp as the worker writes it, so that a screen is reached without running the 14 steps
(``tests/test_tool_demo.py`` runs them on the demo stand). What the browser draws, the size of
the map at 1280 x 800 and the look of a line is ``/ui-check``'s (FM-161).
"""

from __future__ import annotations

import dataclasses
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import numpy as np
import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.recipes import PLATE_TO_NIS
from smc.recipes.plate_to_nis import NO_RECIPE_OBJECTIVES
from smc.recipes.shape import action_name
from smc.run.document import RecipeEvent, RunDocument, append_recipe_event
from smc.testing import FakeCore
from smc.ui import tool_page
from smc.ui.controller import PlatePage
from smc.ui.frames import Frame
from smc.ui.guide import RUN_THE_RECIPE
from smc.ui.plate_page import PlatePageView, plate_drawing
from smc.ui.tool import (
    BENCH_LINK,
    CONNECT_FIRST,
    ENDING_LIVE,
    LABEL_CONNECT,
    LABEL_FOCUSED,
    LABEL_PLATE_ON,
    LABEL_TRY_AGAIN,
)
from smc.ui.tool_page import (
    BENCH_URL,
    DONE_DRY_RUN,
    DONE_FALLBACK,
    NO_FRAME_YET,
    NO_WELLS_YET,
    ToolView,
)

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    # A failure a handler swallowed fails the test that did not expect it (#277).
    pytest.mark.usefixtures("handler_failures"),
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


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    try:
        yield
    finally:
        Slow.release.set()


@pytest.fixture
def page(tmp_path: Path) -> Iterator[PlatePage]:
    """A closed page over a fake stand whose profile (the demo's) names no ``[recipe]`` objectives."""
    opened: list[Microscope] = []

    def opener() -> Microscope:
        microscope = Microscope.from_core(
            cast("Any", FakeCore.demo_like()), Profile.demo(), dry_run=False
        )
        opened.append(microscope)
        return microscope

    controller = PlatePage.closed(
        Profile.demo(),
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


def connect(page: PlatePage) -> None:
    page.connect()
    assert page.join(WAIT_S), "the stand did not open"
    assert page.connected


def stamp(
    page: PlatePage, kind: str, step: str, action: str | None = None, **fields: Any
) -> None:
    """One event of the recipe's timeline, written as the worker writes it."""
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


def _asks_at(page: PlatePage, step: str, key: str, text: str) -> None:
    """``step`` started, its actions before the question done, and the question asked (what ``Ask`` writes)."""
    stamp(page, "started", step)
    (recipe_step,) = [s for s in PLATE_TO_NIS.steps if s.key == step]
    for action in recipe_step.actions:
        name = action_name(action)
        if name.startswith("ask "):
            break
        stamp(page, "started", step, name)
        stamp(page, "ended", step, name, how="done")
    stamp(page, "asked", step, f"ask {key}", text=text)


def ask(page: PlatePage, step: str, key: str, text: str = "Do it.") -> None:
    """``step`` is reached and asks ``key``."""
    reach(page, step)
    _asks_at(page, step, key, text)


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
    timeline = RunDocument.load(page.run_doc).recipe
    return [] if timeline is None else list(timeline.events)


def shown(page: PlatePage) -> ToolView:
    """A view over ``page`` that has read the document and ticked once."""
    view = ToolView(page)
    view.tick()
    return view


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
    return [
        name
        for name in ("plate", "focus", "ended", "done")
        if getattr(view, f"{name}_screen").visible
    ]


# --- the screens ------------------------------------------------------------------------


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
    assert view.lead.object == CONNECT_FIRST
    assert not view.side.visible
    assert not view.resume_button.visible
    assert view.strip.object.endswith("not connected")
    # The way to the expert's page is always there, in a new tab (D3).
    assert BENCH_URL in view.bench_link.object
    assert BENCH_LINK in view.bench_link.object


def test_the_first_press_connects_and_a_step_that_stopped_says_why_on_the_ended_screen(
    page: PlatePage,
) -> None:
    view = shown(page)

    view.on_button()
    assert page.join(WAIT_S), "the recipe did not end"
    view.tick()

    # The recipe's own first step connected the stand and, the demo's profile naming no
    # objectives, stopped there: the tool says which step and the words it ended with.
    assert page.connected
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "stand")
    assert visible_screens(view) == ["ended"]
    assert view.button.label == LABEL_TRY_AGAIN
    assert view.button.visible
    assert view.ended_title.object == "The stand"
    assert NO_RECIPE_OBJECTIVES in view.ended_outcome.object
    assert BENCH_URL in view.ended_link.object
    assert view.lead.object == "This step did not finish."


def test_the_plate_ask_waits_for_wells_and_a_press_with_none_runs_nothing(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on", "Put the plate on the stage.")
    view = shown(page)
    before = events(page)

    assert view.lead.object == "Put the plate on the stage."
    assert view.button.label == LABEL_PLATE_ON
    # A button Panel draws disabled still calls its handler (FM-169): the press is refused
    # on the server, with the line that the disabled button carries.
    assert view.button.disabled
    assert view.button.description == NO_WELLS_YET
    view.on_button()

    assert view.message.object == NO_WELLS_YET
    assert view.message.visible
    assert events(page) == before
    assert page.status().running is None
    assert not page.plate_chosen


def test_a_press_with_wells_confirms_the_plate_and_answers_the_plate_question(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
    page.select_text("B2,B3")
    view = shown(page)
    assert not page.plate_chosen
    assert not view.button.disabled
    assert view.wells_line.object == "Wells chosen: B2, B3"

    view.on_button()
    assert page.join(WAIT_S), "the recipe did not end"

    # The placeholder plate was confirmed by the press (the recipe refuses a plate nothing
    # named), and the recipe's own *Run* answered the question that waited.
    assert page.plate_chosen
    kinds = [(e.kind, e.step) for e in events(page)]
    assert ("answered", "plate-on") in kinds
    assert view.message.object == ""


def test_a_tap_on_the_large_map_chooses_a_well_and_a_second_tap_clears_it(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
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
    advance(page, "plate-on", "focus-register", "focus-register")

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
    assert view.plate_select.value == page.plate

    view.plate_select.value = "384-well"
    assert page.plate == "384-well"
    assert page.selection == ()
    assert page.plate_chosen

    # A recipe past the plate question has registered the plate: a Select moved by hand
    # does not change it, and goes back to the page's.
    advance(page, "plate-on", "focus-register", "focus-register")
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
    ask(page, "focus-register", "focus-register", "Focus on the cells in B2.")
    view = shown(page)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-register")
    assert visible_screens(view) == ["focus"]
    assert view.side.visible
    assert view.lead.object == "Focus on the cells in B2."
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
    advance(page, "focus-register", "focus-scan", "focus-scan", "Focus at the 40x.")
    update(view)

    assert view.state.ask == "focus-scan"
    assert view.lead.object == "Focus at the 40x."
    assert not view.lock_button.visible


def test_a_press_at_the_focus_question_with_live_going_ends_live_and_goes_on_at_the_tick_that_finds_nothing(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-register", "focus-register")
    view = shown(page)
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
    assert view.lead.object == ENDING_LIVE
    assert [e.kind for e in events(page)] == [e.kind for e in before]
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline and not [
        e for e in events(page) if e.kind == "answered"
    ]:
        view.tick()
        time.sleep(0.05)
    assert page.join(WAIT_S), "the recipe did not end"
    assert ("answered", "focus-register") in [(e.kind, e.step) for e in events(page)]
    assert not page.is_live


def test_a_press_while_another_activity_goes_names_it_and_runs_nothing(
    page: PlatePage,
) -> None:
    connect(page)
    ask(page, "focus-register", "focus-register")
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
    ask(page, "focus-register", "focus-register")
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
    assert view.side.visible
    assert view.lead.object == "Going on\N{HORIZONTAL ELLIPSIS}"


def test_a_stop_shows_resume_in_the_tool_and_resume_clears_it(page: PlatePage) -> None:
    connect(page)
    ask(page, "focus-register", "focus-register")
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
    ask(page, "focus-register", "focus-register", hostile)
    view = shown(page)

    assert browser_text(view.lead) == hostile
    # The two panes that hold the failure's words are the same kind of pane.
    view.message.object = hostile
    assert browser_text(view.message) == hostile
    assert browser_text(view.strip) == view.strip.object


def test_a_refusal_of_the_page_is_the_line_and_a_defect_is_a_line_and_a_log(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    handler_failures: list[logging.LogRecord],
) -> None:
    connect(page)
    ask(page, "focus-register", "focus-register")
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
    one, other, bench = shown(page), shown(page), PlatePageView(page)
    bench.tick()

    one.on_tap(tap(one, "C4"))
    other.tick()
    bench.tick()

    assert page.selection == ("C4",)
    assert other.wells_line.object == "Wells chosen: C4"
    assert not other.button.disabled
    assert bench.select_input.value == "C4"


def test_a_frame_taken_before_the_focus_screen_appeared_is_not_drawn(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The frame the page holds when the screen appears is the last field's, not the cells.
    connect(page)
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
    ask(page, "focus-register", "focus-register")
    view = shown(page)

    view.frame_tick()
    assert view.image_view.figure.title.text == NO_FRAME_YET

    number[0] = 8
    view.frame_tick()
    assert view.image_view.figure.title.text.startswith("frame 8")
    drawn = view.image_view.source.data["image"][0]
    assert drawn.shape == (8, 8)
    # The same frame is not drawn again.
    view.image_view.clear("cleared")
    view.frame_tick()
    assert view.image_view.figure.title.text == "cleared"


def test_no_frame_is_drawn_while_another_screen_is_shown(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    ask(page, "plate-on", "plate-on")
    view = shown(page)
    monkeypatch.setattr(
        page,
        "frame",
        lambda: pytest.fail("the plate screen reads no frame"),  # type: ignore[arg-type,return-value]
    )

    view.frame_tick()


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

        def join(self, timeout: float | None = None) -> None:
            if not self.interrupted and timeout == 0.1:
                self.interrupted = True
                raise KeyboardInterrupt  # raised from the stub, never a signal (FM-44)

        def stop(self) -> None:
            self.alive = False

    built: dict[str, Any] = {}

    def fake_serve(apps: dict[str, Any], **kwargs: Any) -> Thread:
        # What a browser's request for each route does: calls its factory, over the page.
        built.update({route: factory() for route, factory in apps.items()})
        return Thread()

    monkeypatch.setattr(pn, "serve", fake_serve)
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
