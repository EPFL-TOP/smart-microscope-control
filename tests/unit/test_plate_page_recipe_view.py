"""The bench's *Run the recipe* row, without a browser (m5 §28.3, #772).

``button.clicks += 1`` is what a click raises; a click on a *disabled* Panel button still calls
its handler on the server (measured, m5 §6.4), so the controller's refusal is the guard and a
test clicks a disabled button to prove it (FM-169). Whether the row fits the sticky header at
1280 x 800 is ``/ui-check``'s (FM-161). The controller's recipe is
``test_plate_page_recipe.py``'s; here it is the button, its handler and the line.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.recipes.plate_to_nis import NO_RECIPE_OBJECTIVES
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.guide import RUN_THE_RECIPE
from smc.ui.plate_page import PlatePageView

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    # A failure a handler swallowed fails the test that did not expect it (#277).
    pytest.mark.usefixtures("handler_failures"),
]

WAIT_S = 10.0


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class Slow:
    """Runs until released or stopped: an activity that holds the page."""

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
    """A closed page over a fake stand whose profile (the demo's) names no ``[recipe]``."""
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


def test_the_button_runs_the_recipe_and_the_line_draws_its_status(
    page: PlatePage,
) -> None:
    view = PlatePageView(page)
    assert view.recipe_button.label == RUN_THE_RECIPE
    # In the sticky header whatever the screen (D11): the button in the strip's own row, the
    # line last before the step bar, so that the header is no taller until it has a word.
    strip = view.header[0]
    assert view.recipe_button in list(strip)
    assert list(strip)[-1] is view.stop_button
    assert list(view.header)[-2] is view.recipe_text
    # Nothing to say before this process's first click: the line takes no height.
    assert view.recipe_text.object == ""
    assert not view.recipe_text.visible
    assert not view.recipe_button.disabled

    view.recipe_button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not end"
    view.tick()

    # The recipe connected the stand (its first step), and the demo's profile names no
    # objectives for it: the first step says so, in the line and on the strip.
    assert page.connected
    expected = f"Step 1 of 14, The stand: stopped: {NO_RECIPE_OBJECTIVES}"
    assert view.recipe_text.object == expected
    assert view.recipe_text.visible
    assert page.status().outcome == (
        f"Run the recipe stopped at The stand: {NO_RECIPE_OBJECTIVES}"
    )
    assert view.message.object == ""
    assert not view.recipe_button.disabled


def test_the_button_is_disabled_while_busy_and_its_handler_still_refuses(
    page: PlatePage,
) -> None:
    view = PlatePageView(page)
    page.connect()
    assert page.join(WAIT_S)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.tick()
    assert view.recipe_button.disabled

    # A click that arrives anyway (a stale tab, FM-169) is the controller's to refuse.
    view.recipe_button.clicks += 1
    assert view.message.object == "slow is running"
    assert page.status().recipe is None

    Slow.release.set()
    assert page.join(WAIT_S)
    view.tick()
    assert not view.recipe_button.disabled
