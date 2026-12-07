"""The NiceGUI prototype through NiceGUI's ``user`` fixture, a simulated client with no browser (#781).

The file runs under ``runpy`` as the main file for each test (``pytest.ini``'s ``main_file``), so
``SMC_SPIKE_RUN_DOC`` is set by a fixture that the test names before ``user``; the page the app
built is read from ``common.made``. What they assert: the step keys, the screen, the selection,
``asking``, a drawn frame and the pose, never an ask's text. What still needs a browser: the
click's real pixel (``measure.py``), the look, and the frame's transport.
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import common
import pytest
from anyio import to_thread
from common import position_key, screen_now
from nicegui.testing import User
from nicegui_app import BIG_MAP_PX, MapTransform, map_svg, px_to_um, well_under

from smc.ui.controller import PlatePage
from smc.ui.plate_drawing import MapFlips

pytestmark = pytest.mark.anyio

WAIT_S = 120.0


@pytest.fixture
def run_doc(stand_data: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The spike's run document, set before ``user`` runs the app's file."""
    path = tmp_path / "run" / "run.json"
    monkeypatch.setenv("SMC_SPIKE_RUN_DOC", str(path))
    return path


def the_page() -> PlatePage:
    return common.made[-1]


CIRCLE = re.compile(r'<circle data-well="([^"]+)" cx="([^"]+)" cy="([^"]+)"')


def drawn_centres(svg: str) -> dict[str, tuple[float, float]]:
    """The pixel centre of each circle ``map_svg`` drew, by well name."""
    return {name: (float(cx), float(cy)) for name, cx, cy in CIRCLE.findall(svg)}


def pixel_of(page: PlatePage, well: str) -> tuple[float, float]:
    view = page.view()
    transform = MapTransform(view, BIG_MAP_PX)
    centre = next(w.center_um for w in view.wells if w.well == well)
    return transform.to_px(*centre)


async def until(check: Callable[[], bool], what: str, seconds: float = 30.0) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, (
            f"did not happen within {seconds:g} s: {what}"
        )
        await asyncio.sleep(0.1)


async def ended(page: PlatePage) -> None:
    """The activity going has ended, waited for off the event loop that draws the page."""
    assert await to_thread.run_sync(page.join, WAIT_S), "the activity did not end"


def click_map(user: User, page: PlatePage, well: str) -> None:
    x_px, y_px = pixel_of(page, well)
    user.find(marker="map").trigger(
        "mouse", {"mouse_event_type": "click", "image_x": x_px, "image_y": y_px}
    )


async def press_next(user: User, page: PlatePage) -> None:
    user.find(marker="next").click()
    await ended(page)


async def to_the_focus_ask(user: User, page: PlatePage) -> None:
    """Connect, the plate's ask, B5 and C5 clicked on the map, and the next press: the registration screen."""
    await press_next(user, page)
    await user.should_see("The plate is on: next", retries=60)
    click_map(user, page, "B5")
    click_map(user, page, "C5")
    await press_next(user, page)
    await until(lambda: screen_now(page) == "registration", "the registration screen")
    await user.should_see(marker="frame", retries=60)


async def test_a_click_on_b5_selects_b5(run_doc: Path, user: User) -> None:
    await user.open("/")
    page = the_page()
    # The fixture ran before ``user`` made the app's page: its run document is this test's own.
    assert page.session.run_doc.resolve() == run_doc.resolve()

    click_map(user, page, "B5")

    assert page.selection == ("B5",)
    await user.should_see("wells chosen: B5")
    click_map(user, page, "B5")
    assert page.selection == ()
    await user.should_see("no well chosen")


async def test_the_next_button_connects_then_asks_for_the_focus_on_the_registration_screen(
    run_doc: Path, user: User
) -> None:
    await user.open("/")
    page = the_page()
    assert not page.connected
    await user.should_see("Connect the stand")

    await to_the_focus_ask(user, page)

    assert page.connected
    assert page.selection == ("B5", "C5")
    assert position_key(page) == "focus-register"
    status = page.status()
    assert status.recipe is not None
    assert status.recipe.asking
    await user.should_see("In focus: register the plate", retries=60)
    await user.should_see("Lock the autofocus")
    await user.should_not_see(marker="map")


async def test_live_draws_a_frame_and_its_number(run_doc: Path, user: User) -> None:
    await user.open("/")
    page = the_page()
    await to_the_focus_ask(user, page)
    drawn = user.find(marker="frame-number").elements.pop()

    user.find(marker="live").click()
    await until(lambda: page.is_live, "Live to start")
    await until(lambda: drawn.text != "frame -", "a frame drawn")

    frame = page.frame()
    assert frame is not None
    assert drawn.text.startswith("frame ")
    number = int(drawn.text.removeprefix("frame "))
    assert 1 <= number <= frame.number
    image = user.find(marker="frame").elements.pop()
    assert image.source.startswith("data:image/jpeg;base64,")
    user.find(marker="end-live").click()
    await ended(page)


async def test_the_z_buttons_move_the_stage_in_z(run_doc: Path, user: User) -> None:
    await user.open("/")
    page = the_page()
    await to_the_focus_ask(user, page)
    before = page.status().z_um
    assert before is not None

    user.find(marker="z10").click()
    await ended(page)

    after = page.status().z_um
    assert after is not None
    assert after - before == pytest.approx(10.0)


async def test_the_plate_is_registered_after_the_lock_and_the_next_button(
    run_doc: Path, user: User
) -> None:
    await user.open("/")
    page = the_page()
    await to_the_focus_ask(user, page)
    unlocked = page.status().autofocus

    user.find(marker="lock").click()
    await ended(page)
    assert page.status().autofocus != unlocked, "the lock did not engage the autofocus"
    await press_next(user, page)

    await until(lambda: screen_now(page) == "done", "the done screen")
    view = page.view()
    assert view.registered is not None
    assert view.pose.kind == "registered"
    await user.should_see(marker="done-map", retries=60)
    await user.should_not_see(marker="small-map")


async def test_a_click_on_a_map_turned_by_180_deg_selects_the_well_under_it(
    stand_data: Path, tmp_path: Path
) -> None:
    page = common.make_page(tmp_path / "run" / "run.json")
    try:
        view = page.view()
        turned = dataclasses.replace(view, facing=MapFlips(x=True, y=True))
        plain = MapTransform(view, BIG_MAP_PX)
        flipped = MapTransform(turned, BIG_MAP_PX)
        wide, high = BIG_MAP_PX

        for well in view.wells:
            x_px, y_px = flipped.to_px(*well.center_um)
            assert well_under(turned, x_px, y_px, BIG_MAP_PX) == well.well
        # A corner's pixel is the opposite corner's stage um: the map is turned, not mirrored.
        assert px_to_um(turned, 0.0, 0.0, BIG_MAP_PX) == pytest.approx(
            px_to_um(view, float(wide), float(high), BIG_MAP_PX)
        )
        a1 = next(w.center_um for w in view.wells if w.well == "A1")
        plain_px, turned_px = plain.to_px(*a1), flipped.to_px(*a1)
        assert turned_px == pytest.approx((wide - plain_px[0], high - plain_px[1]))
        # What is drawn is where a click is read: each circle's centre is the transform's pixel.
        for shown, transform in ((view, plain), (turned, flipped)):
            drawn = drawn_centres(map_svg(shown, None, BIG_MAP_PX))
            assert set(drawn) == {w.well for w in view.wells}
            for well in view.wells:
                assert drawn[well.well] == pytest.approx(
                    transform.to_px(*well.center_um), abs=0.06
                )
        # A1 is at the back left of the stand: top left for the operator, bottom right when turned.
        a1_plain = drawn_centres(map_svg(view, None, BIG_MAP_PX))["A1"]
        a1_turned = drawn_centres(map_svg(turned, None, BIG_MAP_PX))["A1"]
        assert a1_plain[0] < wide / 2
        assert a1_plain[1] < high / 2
        assert a1_turned[0] > wide / 2
        assert a1_turned[1] > high / 2
        # The well chosen is the one filled.
        page.toggle("B5")
        chosen = map_svg(page.view(), None, BIG_MAP_PX)
        assert 'data-well="B5" ' in chosen
        assert chosen.count("#9ecae1") == 1
    finally:
        page.close()
        page.release()


async def test_the_nicegui_app_imports_no_panel() -> None:
    spike = Path(common.__file__).resolve().parent
    code = (
        "import sys\n"
        "for name in ('panel', 'bokeh'):\n"
        "    sys.modules[name] = None\n"
        f"sys.path.insert(0, {str(spike)!r})\n"
        "import nicegui_app\n"
        "assert nicegui_app.map_svg\n"
        "for name in ('smc.ui.plate_page', 'smc.ui.plate_map', 'smc.ui.image_view'):\n"
        "    assert name not in sys.modules, name\n"
    )
    done = await to_thread.run_sync(
        lambda: subprocess.run(
            [sys.executable, "-I", "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    )

    assert done.returncode == 0, done.stderr
