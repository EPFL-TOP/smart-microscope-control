"""The bench's recipe line, without a browser (m5 §28.3, §30 D7, #772, #782).

The button the bench had was the tool's first form; the recipe now runs from the operator's
tool at ``/`` (``test_tool_page.py``) and the bench keeps the line, in its sticky header.
Whether the line fits the header at 1280 x 800 is ``/ui-check``'s (FM-161). The
controller's recipe is ``test_plate_page_recipe.py``'s; here it is the line.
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
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.recipes.needs import (
    LACK_HOLDER_CENTRE,
    LACK_MAP_OBJECTIVE,
    LACK_SCAN_OBJECTIVE,
    lacks_line,
)
from smc.recipes.plate_to_nis import PLATE_TO_NIS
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


def test_the_bench_has_no_recipe_button_and_its_line_draws_the_recipes_status(
    page: PlatePage,
) -> None:
    view = PlatePageView(page)
    # The recipe runs from the operator's tool at ``/`` (m5 §30 D7): the bench keeps the line,
    # in the sticky header whatever the screen, last before the step bar, so that the header
    # is no taller until the recipe has something to say.
    assert not hasattr(view, "recipe_button")
    assert not hasattr(view, "on_run_recipe")
    assert all(
        button.label != RUN_THE_RECIPE
        for button in view.layout.select(pn.widgets.Button)
    )
    strip = view.header[0]
    assert list(strip)[-1] is view.stop_button
    assert list(view.header)[-2] is view.recipe_text
    # Nothing to say before this process's first press: the line takes no height.
    assert view.recipe_text.object == ""
    assert not view.recipe_text.visible

    page.run_recipe()
    assert page.join(WAIT_S), "the recipe did not end"
    view.tick()

    # The demo's profile names no objectives and no holder centre, so the recipe is refused
    # before its first step (m5 §35 D5): the stand is not opened for it, nothing is stamped,
    # the line says what the stand lacks, with no step to name, and the outcome says it as the
    # press's refusal.
    assert not page.connected
    refusal = lacks_line(
        PLATE_TO_NIS.title,
        (LACK_MAP_OBJECTIVE, LACK_SCAN_OBJECTIVE, LACK_HOLDER_CENTRE),
    )
    assert view.recipe_text.object == refusal
    assert view.recipe_text.visible
    assert page.status().outcome == f"Run the recipe: {refusal}"
    assert view.message.object == ""


def test_the_line_follows_a_recipe_another_view_started(page: PlatePage) -> None:
    # The line is the controller's, the same in every tab (FM-151): a press on the tool
    # shows on the bench's header at its next tick.
    view = PlatePageView(page)
    other = PlatePageView(page)
    page.connect()
    assert page.join(WAIT_S)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.tick()
    assert not view.recipe_text.visible

    Slow.release.set()
    assert page.join(WAIT_S)
    page.run_recipe()
    assert page.join(WAIT_S)
    view.tick()
    other.tick()

    assert view.recipe_text.object == other.recipe_text.object != ""
