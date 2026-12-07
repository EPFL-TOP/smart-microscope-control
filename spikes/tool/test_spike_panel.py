"""The Panel prototype without a browser: the view's handlers and callbacks called directly, as the bench's tests do (#781).

What they assert: the step keys, the screen, the selection, ``asking``, a drawn frame and the
pose, never an ask's text. What still needs a browser: the Bokeh tap's real pixel and the look
(``measure.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from common import FrameMeter, make_page, position_key, screen_now
from panel_app import ToolView

from smc.ui.controller import PlatePage

WAIT_S = 120.0


@pytest.fixture
def made(stand_data: Path, tmp_path: Path) -> Iterator[Callable[[], PlatePage]]:
    pages: list[PlatePage] = []

    def make() -> PlatePage:
        page = make_page(tmp_path / f"run-{len(pages)}" / "run.json")
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()
            page.release()


def tap(view: ToolView, well: str) -> None:
    """A tap at the well's centre in stage um, which is what the map's tap event carries."""
    assert view.view is not None
    x_um, y_um = next(w.center_um for w in view.view.wells if w.well == well)
    view.big_map.tap(SimpleNamespace(x=x_um, y=y_um))


def press_next(view: ToolView) -> None:
    view.next_button.clicks += 1
    assert view.page.join(WAIT_S), "the activity did not end"
    view.tick()


def to_the_focus_ask(view: ToolView) -> None:
    press_next(view)
    tap(view, "B5")
    tap(view, "C5")
    press_next(view)
    assert screen_now(view.page) == "registration"


def test_a_tap_on_b5_selects_b5(made: Callable[[], PlatePage]) -> None:
    page = made()
    view = ToolView(page, FrameMeter())
    view.tick()

    tap(view, "B5")

    assert page.selection == ("B5",)
    assert view.wells_line.object == "wells chosen: B5"
    drawn = list(view.big_map.wells_source.data["outline_width"])
    names = list(view.big_map.wells_source.data["name"])
    assert drawn[names.index("B5")] == 3
    tap(view, "B5")
    assert page.selection == ()


def test_the_next_button_connects_then_asks_for_the_focus_on_the_registration_screen(
    made: Callable[[], PlatePage],
) -> None:
    page = made()
    view = ToolView(page, FrameMeter())
    view.tick()
    assert not page.connected
    assert view.next_button.label == "Connect the stand"

    to_the_focus_ask(view)

    assert page.connected
    assert page.selection == ("B5", "C5")
    assert position_key(page) == "focus-register"
    status = page.status()
    assert status.recipe is not None
    assert status.recipe.asking
    assert view.screen == "registration"
    assert view.registration_screen.visible
    assert not view.plate_screen.visible
    assert view.next_button.label == "In focus: register the plate"


def test_live_draws_a_frame_and_its_number(made: Callable[[], PlatePage]) -> None:
    page = made()
    meter = FrameMeter(window_s=0.001)  # the first frame drawn closes a window
    view = ToolView(page, meter)
    view.tick()
    to_the_focus_ask(view)

    view.live_button.clicks += 1
    try:
        for _ in range(100):
            view.frame_tick()
            if view.frame_text.object != "frame -":
                break
            page.join(0.1)
        # FM-169: the button is disabled while Live goes, and a press that still comes is
        # refused by the controller, shown as the line, and moves nothing.
        view.tick()
        assert view.next_button.disabled
        before = position_key(page)
        view.next_button.clicks += 1
        assert view.message.object != ""
        assert position_key(page) == before
    finally:
        view.end_live_button.clicks += 1
        assert page.join(WAIT_S)

    frame = page.frame()
    assert frame is not None
    assert view.frame_text.object.startswith("frame ")
    number = int(view.frame_text.object.removeprefix("frame "))
    assert 1 <= number <= frame.number
    assert len(view.image_view.source.data["image"]) == 1
    assert view.image_view.source.data["dw"][0] > 0
    assert view.seen_frame == number
    assert meter.snapshot() is not None, "the frame drawn never reached the meter"
    view.tick()
    assert not view.next_button.disabled


def test_the_z_buttons_move_the_stage_in_z(made: Callable[[], PlatePage]) -> None:
    page = made()
    view = ToolView(page, FrameMeter())
    view.tick()
    to_the_focus_ask(view)
    before = page.status().z_um
    assert before is not None

    view.z_buttons[10].clicks += 1
    assert page.join(WAIT_S)

    after = page.status().z_um
    assert after is not None
    assert after - before == pytest.approx(10.0)
    assert view.message.object == ""


def test_a_handler_that_raises_becomes_the_message_and_the_next_one_clears_it(
    made: Callable[[], PlatePage],
) -> None:
    view = ToolView(made(), FrameMeter())

    def boom(event: object) -> None:
        raise ValueError("no such well")

    view.handler(boom)(None)

    assert "ValueError" in view.message.object
    assert "no such well" in view.message.object
    view.handler(lambda event: None)(None)
    assert view.message.object == ""


def test_the_plate_is_registered_after_the_lock_and_the_next_button(
    made: Callable[[], PlatePage],
) -> None:
    page = made()
    view = ToolView(page, FrameMeter())
    view.tick()
    to_the_focus_ask(view)
    unlocked = page.status().autofocus

    view.lock_button.clicks += 1
    assert page.join(WAIT_S)
    assert page.status().autofocus != unlocked, "the lock did not engage the autofocus"
    assert view.message.object == ""
    press_next(view)

    assert screen_now(page) == "done"
    assert view.screen == "done"
    assert view.done_screen.visible
    pose = page.view().pose
    assert pose.kind == "registered"
    assert page.view().registered is not None
    assert view.done_text.object.startswith("registered by ")


def test_a_second_view_draws_the_first_views_selection(
    made: Callable[[], PlatePage],
) -> None:
    page = made()
    first = ToolView(page, FrameMeter())
    second = ToolView(page, FrameMeter())
    first.tick()
    second.tick()

    tap(first, "B5")
    second.tick()  # the selection is the page's: the second tab sees it at its next tick

    assert second.wells_line.object == "wells chosen: B5"
    names = list(second.big_map.wells_source.data["name"])
    assert second.big_map.wells_source.data["outline_width"][names.index("B5")] == 3
