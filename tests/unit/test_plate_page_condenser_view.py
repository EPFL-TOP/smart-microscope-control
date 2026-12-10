"""The bench's condenser row, without a browser: a select, a button and the objective turn's words (m5 §31, #745).

``button.clicks += 1`` is what a click raises, as in ``test_plate_page_drive_view.py``: a click on
a *disabled* button still calls its handler on the server, so the session's refusal is the guard
and a test clicks a disabled button to prove it (FM-169). The view is driven through the page
and the session, never by calling the controller for it (FM-161). The stub condenser records
which label arrives, and every label a test picks differs from the stub's reading and from the
one the select was last put on, so that a label lost on the way shows. Panel's deprecation
warnings are errors here (FM-147).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

import numpy as np
import panel as pn
from pymmcore_plus import CMMCorePlus

from smc.hardware import Microscope
from smc.hardware.capabilities import Camera, Condenser
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.plate_page import NO_LABEL, PlatePageView

pytestmark = pytest.mark.filterwarnings(
    "error::DeprecationWarning", "error::PendingDeprecationWarning"
)

TEN_X = "Nikon 10X S Fluor"
TWENTY_X = "Nikon 20X Plan Fluor ELWD"
FORTY_X = "Nikon 40X Plan Fluor ELWD"
LABELS = ("1-OPEN", "2-Ph1", "3-", "6-Shutter", "7-N2")
CONFIRM_TEXT = (
    "Turn the turret to '{}'? A turn can drive an objective into a loaded plate: "
    "check that the stage is clear. The autofocus is switched off and not engaged "
    "again."
)


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class Slow:
    """Registered as ``slow``: runs until released or stopped."""

    name = provides = "slow"
    summary = "A test tool that waits."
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

    ``stuck`` is one that did not turn: it reads what it read before whatever it is asked, as
    a read right after a set may (FM-188). ``labels_fail`` is how many ``labels()`` calls raise.
    """

    def __init__(
        self,
        labels: tuple[str, ...] = LABELS,
        *,
        at: str = "1-OPEN",
        stuck: bool = False,
        labels_fail: int = 0,
        mapped: dict[str, str] | None = None,
    ) -> None:
        self._labels = labels
        self.at = at
        self.stuck = stuck
        self.labels_fail = labels_fail
        self.labels_calls = 0
        self.mapped = {FORTY_X: "7-N2"} if mapped is None else mapped
        self.selected: list[str] = []

    def labels(self) -> list[str]:
        self.labels_calls += 1
        if self.labels_fail > 0:
            self.labels_fail -= 1
            raise RuntimeError("the condenser did not answer")
        return list(self._labels)

    def current(self) -> str:
        return self.at

    def select(self, label: str) -> str:
        self.selected.append(label)
        if not self.stuck:
            self.at = label
        return self.at

    def for_objective(self, objective: str) -> str | None:
        return self.mapped.get(objective)


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    try:
        yield
    finally:
        Slow.release.set()


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


def _stand(stub: StubCondenser | None = None) -> Microscope:
    """The fake demo stand, with ``stub`` as its condenser when given (the demo has none)."""
    microscope = Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like()), Profile.demo()
    )
    if stub is not None:
        microscope.override(Condenser, stub)
    return microscope


def _controller(microscope: Microscope, run_doc: Path) -> PlatePage:
    slow = EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP)
    return PlatePage(microscope, run_doc, entry_points=[slow])


@pytest.fixture
def stub() -> StubCondenser:
    return StubCondenser()


@pytest.fixture
def stand(stub: StubCondenser) -> Iterator[Microscope]:
    microscope = _stand(stub)
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def page(stand: Microscope, run_doc: Path) -> Iterator[PlatePage]:
    controller = _controller(stand, run_doc)
    try:
        yield controller
    finally:
        controller.close()


def _click(button: Any) -> None:
    button.clicks += 1


def _wait_for(predicate: Callable[[], bool], what: str, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        assert time.monotonic() < deadline, f"{what} not seen within {timeout_s} s"
        time.sleep(0.005)


# --- a stand without a condenser shows nothing -------------------------------------------


def test_a_stand_without_a_condenser_draws_no_row_and_no_drive_note_line(
    run_doc: Path,
) -> None:
    microscope = _stand()
    page = _controller(microscope, run_doc)
    try:
        view = PlatePageView(page)
        assert not view.condenser_row.visible
        assert view.condenser_select.options == {}
        # A missing condenser is no fault, unlike a missing turret: the note says nothing.
        assert "condenser" not in view.drive_note.object
        assert "condenser" not in view.status_text.object
        for _ in range(3):
            view.tick()
        assert not view.condenser_row.visible
        # Pressed anyway (a stale tab): nothing to send, the select holds no label.
        _click(view.condenser_button)
        assert view.message.object == "choose a condenser position first"
        assert page.status().outcome is None
    finally:
        page.close()
        microscope.close()


def test_the_row_is_on_the_page_in_the_drive_bar_right_after_the_objectives_confirmation(
    page: PlatePage,
) -> None:
    # Every other test of the row reads a widget through its attribute (`.visible`,
    # `.options`, `clicks += 1`), which a layout that does not hold the row answers all
    # the same: the operator would see no condenser control at all (FM-161, #332).
    view = PlatePageView(page)
    bars = [
        column
        for column in view.layout.select(pn.Column)
        if any(item is view.objective_confirm for item in column.objects)
    ]
    assert len(bars) == 1
    objects = list(bars[0].objects)
    at = next(i for i, item in enumerate(objects) if item is view.objective_confirm)
    assert objects[at + 1] is view.condenser_row
    assert [item for item in objects if item is view.condenser_row] == [
        view.condenser_row
    ]
    row = list(view.condenser_row.objects)
    assert row[0] is view.condenser_select
    assert row[1] is view.condenser_button


# --- the row and the strip -----------------------------------------------------------------


def test_the_row_offers_the_labels_and_follows_the_reading_once_and_again_when_it_changes(
    run_doc: Path,
) -> None:
    stub = StubCondenser(("", "1-OPEN", "2-Ph1", "7-N2"), at="2-Ph1")
    microscope = _stand(stub)
    page = _controller(microscope, run_doc)
    try:
        view = PlatePageView(page)
        assert view.condenser_row.visible
        # An empty label is offered as ``(no label)`` and sent as it is (FM-125).
        assert view.condenser_select.options == {
            NO_LABEL: "",
            "1-OPEN": "1-OPEN",
            "2-Ph1": "2-Ph1",
            "7-N2": "7-N2",
        }
        assert view.condenser_select.label == "Condenser"
        assert view.condenser_button.label == "Set condenser"
        # The select starts where the condenser is, not on its first option.
        assert view.condenser_select.value == "2-Ph1"
        assert "| Nikon 10X S Fluor | condenser 2-Ph1 | autofocus" in (
            view.status_text.object
        )
        # A hand turn at the stand: the reading changed, and the select follows it.
        stub.at = "7-N2"
        view.tick()
        assert view.condenser_select.value == "7-N2"
        assert "condenser 7-N2" in view.status_text.object
        # An empty position is a reading like another.
        stub.at = ""
        view.tick()
        assert view.condenser_select.value == ""
    finally:
        page.close()
        microscope.close()


def test_a_pick_stays_until_the_reading_changes_and_a_press_sends_the_pick(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = PlatePageView(page)
    assert view.condenser_select.value == "1-OPEN"
    # A pick other than the reading, and other than the first option the select was put on.
    view.condenser_select.value = "6-Shutter"
    for _ in range(3):
        view.tick()
    assert view.condenser_select.value == "6-Shutter"
    assert stub.selected == []

    _click(view.condenser_button)
    assert page.join(10.0)
    # The click's own tick may have drawn the strip before the press ran (the press is an
    # activity on its own thread): the next tick is the one that reads where it ended.
    view.tick()

    # Exactly the label picked reached the condenser, once.
    assert stub.selected == ["6-Shutter"]
    assert page.status().outcome == "condenser set: condenser '6-Shutter'"
    assert view.condenser_select.value == "6-Shutter"
    assert "condenser 6-Shutter" in view.status_text.object


def test_a_pick_the_stand_did_not_honour_stays_while_the_strip_says_where_it_is(
    run_doc: Path,
) -> None:
    # A read right after a set that still shows the old label (FM-188): the select must not
    # snap back to it, for the pick is not a reading and the reading has not changed.
    stub = StubCondenser(stuck=True)
    microscope = _stand(stub)
    page = _controller(microscope, run_doc)
    try:
        view = PlatePageView(page)
        view.condenser_select.value = "7-N2"
        _click(view.condenser_button)
        assert page.join(10.0)
        for _ in range(3):
            view.tick()
        assert stub.selected == ["7-N2"]
        outcome = page.status().outcome
        assert outcome is not None
        assert outcome.startswith("condenser set: condenser '1-OPEN', although '7-N2' ")
        assert view.condenser_select.value == "7-N2"
        assert "condenser 1-OPEN" in view.status_text.object
    finally:
        page.close()
        microscope.close()


def test_a_press_with_nothing_chosen_is_a_message_and_sends_nothing(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = PlatePageView(page)
    view.condenser_select.value = None
    _click(view.condenser_button)
    assert view.message.object == "choose a condenser position first"
    assert page.status().running is None
    assert stub.selected == []


def test_a_second_view_follows_the_reading_the_first_changed(
    page: PlatePage, stub: StubCondenser
) -> None:
    # FM-151: the page is the server's, and each tab follows the readings itself.
    first, second = PlatePageView(page), PlatePageView(page)
    assert second.condenser_select.value == "1-OPEN"
    first.condenser_select.value = "2-Ph1"
    _click(first.condenser_button)
    assert page.join(10.0)
    second.tick()
    assert second.condenser_select.value == "2-Ph1"
    # The second tab's own pick is its own: the first's later ticks leave it alone.
    second.condenser_select.value = "7-N2"
    first.tick()
    second.tick()
    assert second.condenser_select.value == "7-N2"
    assert first.condenser_select.value == "2-Ph1"


# --- disabled, and refused --------------------------------------------------------------------


def test_the_press_is_refused_while_a_run_goes_though_the_button_is_disabled(
    page: PlatePage, stub: StubCondenser
) -> None:
    view = PlatePageView(page)
    assert not view.condenser_button.disabled
    page.run("slow", [])
    try:
        assert Slow.started.wait(5)
        view.tick()
        assert view.condenser_button.disabled
        assert view.condenser_select.disabled
        # A click on a disabled button still calls its handler (measured): the session refuses.
        view.condenser_select.value = "7-N2"
        _click(view.condenser_button)
        assert view.message.object == "slow is running"
        assert stub.selected == []
    finally:
        Slow.release.set()
    assert page.join(10.0)
    view.tick()
    assert not view.condenser_button.disabled
    assert not view.condenser_select.disabled
    assert stub.selected == []


def test_the_press_is_enabled_and_works_while_live_goes(
    page: PlatePage, stand: Microscope, stub: StubCondenser
) -> None:
    stand.override(Camera, FrameCamera())
    view = PlatePageView(page)
    view.on_live()
    try:
        assert page.is_live
        view.tick()
        # Live goes: the drive is what live is for, so the control stays usable.
        assert not view.condenser_button.disabled
        assert not view.condenser_select.disabled
        view.condenser_select.value = "7-N2"
        _click(view.condenser_button)
        _wait_for(
            lambda: page.status().outcome == "condenser set: condenser '7-N2'",
            "the press's outcome",
        )
        assert stub.selected == ["7-N2"]
        assert page.is_live
    finally:
        page.live(False)
    assert page.join(10.0)


# --- the choices are read again --------------------------------------------------------------


def test_the_choices_are_read_again_while_there_are_none_on_a_connected_stand(
    run_doc: Path,
) -> None:
    # One ``labels()`` that raised left the row hidden for the life of the tab (#295, as the
    # turret's). The build reads once and its own tick reads again, so two failures are
    # still empty after it; the next tick offers the choices and puts the select on the
    # reading, and a tick after that reads nothing more.
    stub = StubCondenser(at="2-Ph1", labels_fail=2)
    microscope = _stand(stub)
    page = _controller(microscope, run_doc)
    try:
        view = PlatePageView(page)
        assert view.condenser_select.options == {}
        assert not view.condenser_row.visible

        view.tick()

        assert list(view.condenser_select.options.values()) == list(LABELS)
        assert view.condenser_row.visible
        assert view.condenser_select.value == "2-Ph1"
        reads = stub.labels_calls
        view.tick()
        assert stub.labels_calls == reads
    finally:
        page.close()
        microscope.close()


def test_the_row_follows_the_connection_of_a_page_that_opened_closed(
    run_doc: Path,
) -> None:
    # The condenser is at a position that is not the first option, so that a select that
    # was rebuilt (Panel puts it on the first option) and not put back shows.
    stub = StubCondenser(at="2-Ph1")
    opened: list[Microscope] = []

    def opener() -> Microscope:
        microscope = _stand(stub)
        opened.append(microscope)
        return microscope

    page = PlatePage.closed(Profile.demo(), run_doc, opener=opener, entry_points=[])
    try:
        view = PlatePageView(page)
        # Closed: no choices, no row, a disabled button, and no condenser in the strip.
        assert not view.condenser_row.visible
        assert view.condenser_button.disabled
        assert "condenser" not in view.status_text.object

        page.connect()
        assert page.join(10.0)
        view.tick()
        assert view.condenser_row.visible
        assert list(view.condenser_select.options.values()) == list(LABELS)
        assert view.condenser_select.value == "2-Ph1"
        assert not view.condenser_button.disabled
        assert "condenser 2-Ph1" in view.status_text.object
        # The operator picks another position and lets the stand go without pressing.
        view.condenser_select.value = "7-N2"

        page.disconnect()
        assert page.join(10.0)
        view.tick()
        assert not view.condenser_row.visible
        assert view.condenser_select.options == {}
        assert view.condenser_button.disabled

        # Connected again, to the same reading: a new list of choices follows it again, and
        # the pick of the stand that was let go is not the new stand's.
        page.connect()
        assert page.join(10.0)
        view.tick()
        assert view.condenser_row.visible
        assert view.condenser_select.value == "2-Ph1"
    finally:
        page.close()


# --- the objective turn's words --------------------------------------------------------------


def test_the_turn_confirmation_names_the_position_that_follows_and_says_nothing_when_none_does(
    page: PlatePage,
) -> None:
    view = PlatePageView(page)
    # The profile (here the stub's map) names a position for the 40x ...
    view.objective_select.value = FORTY_X
    _click(view.objective_button)
    assert view.objective_confirm.visible
    assert view.objective_confirm_text.object == (
        CONFIRM_TEXT.format(FORTY_X) + " The condenser is then set to '7-N2'."
    )
    # ... and none for the 20x: today's text, byte for byte.
    view.objective_select.value = TWENTY_X
    _click(view.objective_button)
    assert view.objective_confirm_text.object == CONFIRM_TEXT.format(TWENTY_X)


def test_the_turn_confirmation_is_todays_text_on_a_stand_without_a_condenser(
    run_doc: Path,
) -> None:
    microscope = _stand()
    page = _controller(microscope, run_doc)
    try:
        view = PlatePageView(page)
        view.objective_select.value = FORTY_X
        _click(view.objective_button)
        assert view.objective_confirm_text.object == CONFIRM_TEXT.format(FORTY_X)
    finally:
        page.close()
        microscope.close()
