"""The operator's tool's condenser row on the focus screen, without a browser (m5 §31 D6, D7, #745).

The page is a real ``PlatePage`` over a fake stand whose condenser is a stub (or the fake's State
device, in a dry run), and the recipe's timeline is written stamp by stamp as ``test_tool_page.py``
writes it, so that a screen is reached without running the 14 steps. The row is driven through the
page and the session, as a click reaches it, never by calling the controller for it (FM-161); the
stub records which label arrives, and every label a test picks differs from the stub's reading and
from the one the select was last put on, so that a label lost on the way shows. What the browser
draws, and whether the row and the maps lie in the stand's 620 px window, is ``/ui-check``'s.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import numpy as np
import pytest
from pymmcore_plus import CMMCorePlus, DeviceType

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from test_tool_page import (
    _scan_status,
    ask,
    connect,
    finish,
    shown,
    stamp,
    update,
)

from smc.hardware import Microscope
from smc.hardware.capabilities import Camera, Condenser
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.run.document import RunDocument
from smc.testing import FakeCore, FakeDevice, FakeProperty
from smc.ui.controller import PlatePage
from smc.ui.plate_page import NO_LABEL
from smc.ui.tool_page import (
    CONDENSER_ROW_PX,
    CONDENSER_SELECT_NAME,
    FILES_LINE_PX,
    LEFT_ABOVE_MAPS_PX,
    LEFT_ABOVE_NO_CARD_PX,
    REQUEST_CARD_PX,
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
TEN_X = "Nikon 10X S Fluor"
FORTY_X = "Nikon 40X Plan Fluor ELWD"
LABELS = ("1-OPEN", "2-Ph1", "3-", "6-Shutter", "7-N2")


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


def _wait_for(predicate: Callable[[], bool], what: str, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        assert time.monotonic() < deadline, f"{what} not seen within {timeout_s} s"
        time.sleep(0.005)


def _stamps(page: PlatePage) -> list[Any]:
    """The recipe's stamps in the page's run document: none before the first."""
    timeline = RunDocument.load(page.run_doc).recipe
    return [] if timeline is None else list(timeline.events)


class FrameCamera:
    """The six methods of ``Camera``, giving one 6 x 10 frame at once."""

    def snap(self) -> np.ndarray:
        return np.arange(60, dtype=np.uint16).reshape(6, 10)

    def exposure_ms(self) -> float:
        return 5.0

    def set_exposure_ms(self, value_ms: float) -> float:
        return value_ms

    def image_shape(self) -> tuple[int, int]:
        return (6, 10)

    def bit_depth(self) -> int:
        return 16

    def pixel_size_um(self) -> float:
        return 0.65


class StubCondenser:
    """A condenser with the labels it is given; ``selected`` are the turns it was asked.

    ``stuck`` is one that did not turn: it reads what it read before whatever it is asked, as a
    read right after a set may (FM-188).
    """

    def __init__(
        self,
        labels: tuple[str, ...] = LABELS,
        *,
        at: str = "1-OPEN",
        stuck: bool = False,
    ) -> None:
        self._labels = labels
        self.at = at
        self.stuck = stuck
        self.selected: list[str] = []

    def labels(self) -> list[str]:
        return list(self._labels)

    def current(self) -> str:
        return self.at

    def select(self, label: str) -> str:
        self.selected.append(label)
        if not self.stuck:
            self.at = label
        return self.at

    def for_objective(self, objective: str) -> str | None:
        return {FORTY_X: "7-N2"}.get(objective)


def _closed_page(
    tmp_path: Path,
    *,
    stub: StubCondenser | None,
    dry_run: bool = False,
    real_condenser: bool = False,
) -> tuple[PlatePage, list[Microscope]]:
    """A closed page whose opener makes a fake stand with ``stub`` as its condenser (or the fake's own State device)."""
    opened: list[Microscope] = []

    def opener() -> Microscope:
        extra = ()
        if real_condenser:
            extra = (
                FakeDevice(
                    "Condenser",
                    DeviceType.State,
                    properties={
                        "State": FakeProperty("0"),
                        "Label": FakeProperty("1-OPEN", allowed=LABELS),
                    },
                    state_labels=LABELS,
                ),
            )
        microscope = Microscope.from_core(
            cast("CMMCorePlus", FakeCore.demo_like(extra_devices=extra)),
            Profile.demo(),
            dry_run=dry_run,
        )
        if stub is not None:
            microscope.override(Condenser, stub)
        microscope.override(Camera, FrameCamera())
        opened.append(microscope)
        return microscope

    page = PlatePage.closed(
        Profile.demo(),
        tmp_path / "run.json",
        dry_run=dry_run,
        opener=opener,
        entry_points=[EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP)],
    )
    return page, opened


@pytest.fixture
def stub() -> StubCondenser:
    return StubCondenser()


@pytest.fixture
def page(tmp_path: Path, stub: StubCondenser) -> Iterator[PlatePage]:
    controller, opened = _closed_page(tmp_path, stub=stub)
    try:
        yield controller
    finally:
        controller.close()
        controller.release()
        for microscope in opened:
            microscope.close()


@pytest.fixture
def bare_page(tmp_path: Path) -> Iterator[PlatePage]:
    """A page over a stand with no condenser (the demo's has none), with a run document of its own."""
    folder = tmp_path / "bare"
    folder.mkdir()
    controller, opened = _closed_page(folder, stub=None)
    try:
        yield controller
    finally:
        controller.close()
        controller.release()
        for microscope in opened:
            microscope.close()


def at_focus(page: PlatePage) -> ToolView:
    """The stand held, the focus question asked, and a view that has drawn it."""
    connect(page)
    ask(page, "focus-map", "focus-map", "Focus on the cells in B2.")
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "focus"
    return view


def press(view: ToolView) -> None:
    """*Set condenser* as a browser presses it: a click, which reaches a disabled button's handler too (FM-169)."""
    view.condenser_button.clicks += 1


def pressed(page: PlatePage, view: ToolView) -> None:
    """A press, the activity it makes ended, and the tick that draws its outcome."""
    press(view)
    assert page.join(WAIT_S), "the press did not end"
    view.tick()


# --- the row: where it is drawn ------------------------------------------------------------


def test_the_row_is_drawn_on_the_focus_screen_only_and_only_with_choices(
    page: PlatePage, bare_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A stand with no condenser: never, even on the focus screen.
    connect(bare_page)
    ask(bare_page, "focus-map", "focus-map")
    plain = shown(bare_page)
    assert plain.state is not None
    assert plain.state.screen == "focus"
    assert not plain.condenser_row.visible
    assert not plain.condenser_line.visible
    assert plain.condenser_select.options == {}

    # A stand with one: the plate screen has no row either, the row is the focus screen's.
    connect(page)
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "plate"
    assert not view.condenser_row.visible
    assert not view.condenser_line.visible

    # The focus screen: the row, with the labels, an empty one as (no label).
    ask(page, "focus-map", "focus-map", "Focus on the cells in B2.")
    update(view)
    assert view.state.screen == "focus"
    assert view.condenser_row.visible
    assert list(view.condenser_select.options.values()) == list(LABELS)
    assert view.condenser_select.value == "1-OPEN"
    assert "3-" in view.condenser_select.options
    assert view.condenser_button.label == "Set condenser"
    assert view.condenser_label.object == "Condenser"

    # The going screen: the stand moves and the layer refuses, so there is no row.
    say = _scan_status(page, monkeypatch)
    say(done=1)
    update(view)
    assert view.state.screen == "going"
    assert not view.condenser_row.visible
    assert not view.condenser_line.visible


def test_the_row_is_not_on_the_ended_and_done_screens(page: PlatePage) -> None:
    view = at_focus(page)
    assert view.condenser_row.visible
    stamp(page, "ended", "focus-map", how="stopped")
    update(view)
    assert view.state is not None
    assert view.state.screen == "ended"
    assert not view.condenser_row.visible
    assert not view.condenser_line.visible

    finish(page)
    update(view)
    assert view.state.screen == "done"
    assert not view.condenser_row.visible
    assert not view.condenser_line.visible


def test_the_row_is_built_as_the_design_says(page: PlatePage) -> None:
    view = ToolView(page)
    # The text has a width of its own, or the select sits at the far end of the row.
    assert view.condenser_label.width == 90
    assert view.condenser_select.width == 150
    assert view.condenser_select.css_classes == [CONDENSER_SELECT_NAME]
    assert CONDENSER_SELECT_NAME == "smc-tool-condenser"
    assert view.condenser_row.objects == [
        view.condenser_label,
        view.condenser_select,
        view.condenser_button,
    ]
    # Under the focus hint and above *Whole plate*, before the note and the screens.
    left = view.left.objects
    assert left.index(view.focus_line) + 1 == left.index(view.condenser_row)
    assert left.index(view.condenser_row) + 1 == left.index(view.condenser_line)
    assert left.index(view.condenser_line) < left.index(view.maps)
    assert CONDENSER_ROW_PX == 85
    # The row is part of what the focus screen's left column holds above the maps (the
    # header row, the button, the focus line and the button under the maps, the request card
    # in place of the one-line question, §30.15 D107): a constant that leaves it out still
    # passes the window's upper bound in `test_tool_page.py`, so the maps would be given the
    # 85 px the row takes (#745). The Files line (#950) is one more line above them, which
    # `ui-check` measured at 16 px.
    assert (
        LEFT_ABOVE_MAPS_PX
        == LEFT_ABOVE_NO_CARD_PX + REQUEST_CARD_PX + CONDENSER_ROW_PX + FILES_LINE_PX
    )
    assert (LEFT_ABOVE_NO_CARD_PX, REQUEST_CARD_PX) == (196, 118)


def test_an_empty_position_is_offered_as_no_label_and_sent_as_it_is(
    tmp_path: Path,
) -> None:
    # A position of the turret without a name is a choice like another (FM-125): the
    # select would show a blank option, and the operator could not tell it from none.
    # The order is the condenser's own, not sorted.
    stub = StubCondenser(("2-Ph1", "", "1-OPEN"), at="2-Ph1")
    controller, opened = _closed_page(tmp_path, stub=stub)
    try:
        view = at_focus(controller)
        assert view.condenser_select.options == {
            "2-Ph1": "2-Ph1",
            NO_LABEL: "",
            "1-OPEN": "1-OPEN",
        }
        view.condenser_select.value = ""
        pressed(controller, view)
        assert stub.selected == [""]
    finally:
        controller.close()
        controller.release()
        for microscope in opened:
            microscope.close()


# --- the press ---------------------------------------------------------------------------------


def test_the_press_sends_the_picked_label_through_the_page_to_the_stub_condenser(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = at_focus(page)
    assert view.condenser_select.value == "1-OPEN"
    # A label that is neither the stub's reading nor the first option the select was put on.
    view.condenser_select.value = "6-Shutter"

    pressed(page, view)

    assert stub.selected == ["6-Shutter"]
    assert view.condenser_line.visible
    assert view.condenser_line.object == "condenser set: condenser '6-Shutter'"
    # The strip says where the condenser is, and the select shows the pick.
    assert "| condenser 6-Shutter |" in view.strip.object
    assert view.condenser_select.value == "6-Shutter"
    assert view.message.object == ""


def test_a_pick_stays_until_the_reading_changes(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = at_focus(page)
    view.condenser_select.value = "2-Ph1"
    for _ in range(3):
        view.tick()
    assert view.condenser_select.value == "2-Ph1"
    assert stub.selected == []
    # A hand turn at the stand changes the reading: the select follows it.
    stub.at = "7-N2"
    view.tick()
    assert view.condenser_select.value == "7-N2"
    assert "| condenser 7-N2 |" in view.strip.object


def test_a_pick_the_stand_did_not_honour_stays_and_the_line_says_why(
    tmp_path: Path,
) -> None:
    # A read right after a set that still shows the old label (FM-188): the select does not
    # snap back, the strip says where the condenser is, and the line says it was not reached.
    stuck = StubCondenser(stuck=True)
    page, opened = _closed_page(tmp_path, stub=stuck)
    try:
        view = at_focus(page)
        view.condenser_select.value = "7-N2"
        pressed(page, view)
        for _ in range(3):
            view.tick()
        assert stuck.selected == ["7-N2"]
        assert view.condenser_select.value == "7-N2"
        assert "| condenser 1-OPEN |" in view.strip.object
        assert view.condenser_line.object.startswith(
            "condenser set: condenser '1-OPEN', although '7-N2' was asked"
        )
    finally:
        page.close()
        page.release()
        for microscope in opened:
            microscope.close()


def test_a_press_with_nothing_chosen_is_a_line_and_sends_nothing(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = at_focus(page)
    view.condenser_select.value = None

    press(view)

    assert view.message.object == "choose a condenser position first"
    assert stub.selected == []
    assert page.status().running is None


def test_a_press_on_another_screen_does_nothing(
    page: PlatePage, stub: StubCondenser
) -> None:
    # FM-169: a tab that fell behind still draws the row of the screen it drew, and the click
    # reaches the handler of a page that has moved on. The state is read again on the server.
    view = at_focus(page)
    view.condenser_select.value = "7-N2"
    stamp(page, "ended", "focus-map", how="stopped")
    outcome = page.status().outcome

    press(view)

    assert stub.selected == []
    assert page.status().running is None
    # No action was made: the outcome is the one it was (the connect's), and the line is empty.
    assert page.status().outcome == outcome
    assert view.message.object == ""


def test_a_press_with_live_going_does_not_end_live(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = at_focus(page)
    page.live(True)
    try:
        view.tick()
        assert page.is_live
        # Live goes: the control stays usable, as the Z buttons do.
        assert not view.condenser_button.disabled
        assert not view.condenser_select.disabled
        view.condenser_select.value = "7-N2"
        timeline_before = len(_stamps(page))

        press(view)
        _wait_for(lambda: bool(stub.selected), "the press run between two frames")

        assert stub.selected == ["7-N2"]
        assert page.is_live
        # The press waited for nothing and answered nothing: the recipe is where it was.
        assert not view._go_on_after_live
        assert len(_stamps(page)) == timeline_before
    finally:
        page.live(False)
    assert page.join(WAIT_S)


def test_the_controls_are_disabled_while_another_activity_goes_and_the_page_refuses_the_press(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = at_focus(page)
    assert not view.condenser_button.disabled
    assert not view.condenser_select.disabled
    # Another activity than Live: a tool of the bench that holds the page.
    page.run("slow", [])
    try:
        assert Slow.started.wait(WAIT_S)
        view.tick()
        assert view.condenser_button.disabled
        assert view.condenser_select.disabled

        # A click on a disabled button still calls its handler: the session refuses with the
        # activity's name, and the stub is asked nothing.
        view.condenser_select.value = "7-N2"
        press(view)
        assert view.message.object == "slow is running"
        assert stub.selected == []
    finally:
        Slow.release.set()
    assert page.join(WAIT_S)
    view.tick()
    assert not view.condenser_button.disabled
    assert stub.selected == []


def test_the_controls_are_disabled_while_the_stand_is_closed(
    page: PlatePage,
) -> None:
    view = at_focus(page)
    page.disconnect()
    assert page.join(WAIT_S)
    view.tick()
    assert view.condenser_button.disabled
    assert view.condenser_select.disabled


# --- the line --------------------------------------------------------------------------------


def test_the_line_says_the_condenser_outcome_and_only_that(
    page: PlatePage, stub: StubCondenser, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = at_focus(page)
    assert not view.condenser_line.visible
    view.condenser_select.value = "7-N2"
    pressed(page, view)
    assert view.condenser_line.object == "condenser set: condenser '7-N2'"
    assert view.condenser_line.visible

    # Another action's outcome replaces it: a Z jog's is not the condenser's.
    page.jog_z(1.0)
    assert page.join(WAIT_S)
    view.tick()
    assert page.status().outcome is not None
    assert page.status().outcome.startswith("z jog: ")  # type: ignore[union-attr]
    assert view.condenser_line.object == ""
    assert not view.condenser_line.visible

    # The condenser's again, then a screen that is not the focus one: no line there.
    pressed_again(page, view)
    assert view.condenser_line.visible
    say = _scan_status(page, monkeypatch)
    say(done=1)
    update(view)
    assert view.state is not None
    assert view.state.screen == "going"
    assert view.condenser_line.object == ""
    assert not view.condenser_line.visible


def pressed_again(page: PlatePage, view: ToolView) -> None:
    view.condenser_select.value = "2-Ph1"
    pressed(page, view)
    assert view.condenser_line.object == "condenser set: condenser '2-Ph1'"


def test_the_line_is_plain_text_whatever_the_stand_called_its_position(
    tmp_path: Path,
) -> None:
    # FM-139: a label comes from the stand. It is words, never markup, on the strip and the line.
    odd = StubCondenser(("1-OPEN", "<b>Ph&1</b>"))
    page, opened = _closed_page(tmp_path, stub=odd)
    try:
        view = at_focus(page)
        view.condenser_select.value = "<b>Ph&1</b>"
        pressed(page, view)
        assert view.condenser_line.object == "condenser set: condenser '<b>Ph&1</b>'"
        # A TextPane keeps the raw text and escapes it where Panel builds its element.
        assert type(view.condenser_line).__name__ == "TextPane"
        assert "| condenser <b>Ph&1</b> |" in view.strip.object
    finally:
        page.close()
        page.release()
        for microscope in opened:
            microscope.close()


def test_a_dry_run_press_says_what_it_would_set_and_the_select_keeps_the_pick(
    tmp_path: Path,
) -> None:
    page, opened = _closed_page(tmp_path, stub=None, dry_run=True, real_condenser=True)
    try:
        view = at_focus(page)
        # The fake's State device reads its first position, and the select starts on it.
        assert view.condenser_select.value == "1-OPEN"
        view.condenser_select.value = "7-N2"

        pressed(page, view)

        assert view.condenser_line.object == (
            "condenser set: [dry-run] would set the condenser to '7-N2'; it is at '1-OPEN'"
        )
        # Nothing moved: the strip keeps the reading and the select keeps the pick.
        assert "| condenser 1-OPEN |" in view.strip.object
        assert view.condenser_select.value == "7-N2"
        assert opened[0].require(Condenser).current() == "1-OPEN"
    finally:
        page.close()
        page.release()
        for microscope in opened:
            microscope.close()


# --- every tab, and the closed stand ---------------------------------------------------------


def test_a_second_view_follows_the_reading_the_first_changed(
    page: PlatePage, stub: StubCondenser
) -> None:
    # FM-151: the page is the server's, and each tab follows the readings itself.
    first = at_focus(page)
    second = ToolView(page)
    second.tick()
    assert second.condenser_select.value == "1-OPEN"
    first.condenser_select.value = "2-Ph1"
    pressed(page, first)

    second.tick()

    assert second.condenser_select.value == "2-Ph1"
    # The second tab's own pick is its own: later ticks of the first leave it alone.
    second.condenser_select.value = "7-N2"
    first.tick()
    second.tick()
    assert second.condenser_select.value == "7-N2"
    assert first.condenser_select.value == "2-Ph1"
    # The line is the page's outcome, drawn by every tab that is at the focus screen.
    assert second.condenser_line.object == "condenser set: condenser '2-Ph1'"


def test_the_strip_of_the_tool_names_the_condenser_after_the_objective(
    page: PlatePage,
) -> None:
    view = at_focus(page)
    assert f"| {TEN_X} | condenser 1-OPEN | autofocus" in view.strip.object


def test_a_stand_that_is_let_go_shows_no_row_and_the_next_one_follows_the_reading_again(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = at_focus(page)
    stub.at = "2-Ph1"
    view.tick()
    assert view.condenser_select.value == "2-Ph1"
    # The operator picks another position and the stand is released without a press.
    view.condenser_select.value = "7-N2"
    page.disconnect()
    assert page.join(WAIT_S)
    view.tick()
    assert not view.condenser_row.visible
    assert view.condenser_select.options == {}

    # The same reading on the next stand: the select is put on it, not left on the old pick.
    connect(page)
    update(view)
    assert view.condenser_row.visible
    assert view.condenser_select.value == "2-Ph1"


def test_the_choices_are_read_again_on_a_focus_tick_while_there_are_none(
    tmp_path: Path,
) -> None:
    class Late(StubCondenser):
        failures = 2

        def labels(self) -> list[str]:
            if self.failures > 0:
                self.failures -= 1
                raise RuntimeError("the condenser did not answer")
            return super().labels()

    late = Late(at="2-Ph1")
    page, opened = _closed_page(tmp_path, stub=late)
    try:
        view = at_focus(page)
        # The first reads failed: no row, and the tick reads again while there are none.
        for _ in range(3):
            if view.condenser_row.visible:
                break
            view.tick()
        assert view.condenser_row.visible
        assert view.condenser_select.value == "2-Ph1"
        assert NO_LABEL not in view.condenser_select.options
    finally:
        page.close()
        page.release()
        for microscope in opened:
            microscope.close()


def test_the_tool_is_one_layout_with_the_row_in_it_once(page: PlatePage) -> None:
    # FM-174: each Panel object in one place only.
    view = ToolView(page)
    assert view.layout.select(pn.widgets.Button).count(view.condenser_button) == 1
    selects = [
        s
        for s in view.layout.select(pn.widgets.Select)
        if CONDENSER_SELECT_NAME in s.css_classes
    ]
    assert selects == [view.condenser_select]
