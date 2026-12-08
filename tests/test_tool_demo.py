"""The operator's tool walked from the closed stand to the NIS list on the demo-sample stand (m5 §30, #782).

``tests/test_recipe_demo.py`` is the recipe's walk with the controller's own calls; this is the
same recipe with the tool's page in front of it: the operator's four presses of the one button,
the wells tapped on the map, the lock pressed on the focus screen, and what each screen draws
between them. What it asserts that no unit test can is that the screen does not flicker while the
worker runs (the worker's activity is named for each action, not for the recipe: ``going`` is
inferred from the timeline, ``smc.ui.tool``), and that the list for NIS is offered as a link at the
end. The stand is ``demo-sample`` with the demo stage's ``Velocity`` raised, as the recipe's walk
has it; the kept calibrations are measured first (a measurement that succeeds is kept, m3 §30.5).
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.kept import kept_path, stand_data_root
from smc.recipes.plate_to_nis import ASK_FOCUS_REGISTER, ASK_FOCUS_SCAN, ASK_PLATE_ON
from smc.run import RunDocument, StageStatus
from smc.ui.controller import PlatePage
from smc.ui.plate_page import plate_drawing
from smc.ui.tool import LABEL_CONNECT, LABEL_FOCUSED, LABEL_PLATE_ON
from smc.ui.tool_page import NO_WELLS_YET, ToolView

pytestmark = pytest.mark.demo

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: Bounded waits (FM-44): a 40x scan of two wells at the profile's coverage is about a minute.
WAIT_S = 600.0


def _open(*, dry_run: bool = False) -> Microscope:
    stand = Microscope.open(Profile.load(DEMO_SAMPLE), dry_run=dry_run)
    # The demo moves at 10 mm/s, and a registration from the walls would take minutes.
    stand.core.setProperty("XY", "Velocity", "100000")
    return stand


def _keep_calibrations(scratch: Path) -> None:
    """A camera calibration measured at each objective, which the stand keeps (m3 §30.5)."""
    entry = load("camera-calibration")
    stand = _open()
    try:
        turret = stand.require(ObjectiveTurret)
        for label in (FORTY, TEN):
            turret.select(label, confirm=True)
            record = run_plugin(
                entry.plugin,
                stand,
                parse_params(entry.plugin.Params, []),
                scratch,
                plugin_version=entry.version,
            )
            assert record.status is StageStatus.done, record.error
            assert kept_path(
                stand_data_root(), "camera-calibration", "demo-sample", label
            ).is_file()
    finally:
        stand.close()


@pytest.fixture
def opened(mm_available: bool, tmp_path: Path) -> Iterator[list[Microscope]]:
    """The stands the page's Connect opened; each closed after the test. The calibrations are kept first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json")
    found: list[Microscope] = []
    try:
        yield found
    finally:
        for stand in found:
            stand.close()


@pytest.fixture
def make_page(
    opened: list[Microscope], tmp_path: Path
) -> Iterator[Callable[..., PlatePage]]:
    pages: list[PlatePage] = []

    def make(*, dry_run: bool = False) -> PlatePage:
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(dry_run=dry_run)
            opened.append(stand)
            return stand

        page = PlatePage.closed(
            Profile.load(DEMO_SAMPLE), run_doc, dry_run=dry_run, opener=opener
        )
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()


def _press(view: ToolView) -> list[str]:
    """Press the one button and tick while the worker runs; the screens drawn, in order, with no repeat.

    A screen other than the going one that shows between two actions of the recipe is a
    flicker the operator would see: a button to press while the recipe still runs.
    """
    view.on_button()
    assert view.state is not None
    seen = [view.state.screen]
    deadline = time.monotonic() + WAIT_S
    while not view.page.join(0.05):
        view.tick()
        assert view.state is not None
        if view.state.screen != seen[-1]:
            seen.append(view.state.screen)
        assert time.monotonic() < deadline, "the recipe did not end"
    view.tick()
    assert view.state is not None
    if view.state.screen != seen[-1]:
        seen.append(view.state.screen)
    return seen


def _tap(view: ToolView, well: str) -> None:
    drawing = plate_drawing(view.page.view(), label=None, frame_wells=())
    x_um, y_um = next(w for w in drawing.wells if w.name == well).center_um
    view.on_tap(SimpleNamespace(x=x_um, y=y_um))


def test_the_tool_walks_the_recipe_with_four_presses_and_a_link_to_the_nis_list(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    view = ToolView(page)
    view.tick()
    assert view.button.label == LABEL_CONNECT
    assert view.state is not None
    assert view.state.screen == "plate"

    # 1. The stand is closed: the first press runs the recipe's own first step, which opens
    # it, and the recipe asks for the plate.
    assert _press(view) == ["going", "plate"]
    assert page.connected
    assert view.button.label == LABEL_PLATE_ON
    assert view.lead.object == ASK_PLATE_ON.format(register=TEN, scan=FORTY)
    # No well is chosen: the press says so and runs nothing.
    assert view.button.disabled
    view.on_button()
    assert view.message.object == NO_WELLS_YET
    assert not page.status().running

    # 2. The wells are tapped on the map; the placeholder plate is confirmed by the press.
    _tap(view, "B2")
    _tap(view, "B3")
    assert page.selection == ("B2", "B3")
    assert not view.button.disabled
    assert _press(view) == ["going", "focus"]
    assert page.plate_chosen
    assert view.state is not None
    assert view.state.ask == "focus-register"
    assert view.lead.object == ASK_FOCUS_REGISTER.format(well="B2", register=TEN)
    assert view.button.label == LABEL_FOCUSED
    assert view.lock_button.visible
    assert view.side.visible
    assert view.layout.visible

    # 3. The operator locks the autofocus by hand (the screen's button) and goes on.
    view.lock_button.clicks += 1
    assert page.join(WAIT_S), "the engage did not end"
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "focus-scan"
    assert view.lead.object == ASK_FOCUS_SCAN.format(well="B2", scan=FORTY)
    assert not view.lock_button.visible

    # 4. The last answer: the scan, the cells, the route and the list, and the screen is done.
    assert _press(view) == ["going", "done"]
    doc = RunDocument.load(page.run_doc)
    exported: Any = doc.stages["nis-export"].result
    assert exported is not None
    assert not view.button.visible
    assert view.done_line.object.startswith("Done in ")
    assert view.done_line.object.endswith(" min, 3 operator actions.")
    assert 'href="/run-files/' in view.done_link.object
    assert str(exported["file"]) in view.done_link.object
    assert view.message.object == ""
