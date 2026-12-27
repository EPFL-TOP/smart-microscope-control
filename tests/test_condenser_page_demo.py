"""The page's condenser row on the demo-sample stand, through the real adapter (m5 §31, #745).

The unit tests drive the row over a stub and a fake core; this is the same row over the demo
stand's real condenser (``DemoCamera``'s state device with the Ti2-E's labels, m2 §14.7), which
takes the labels, turns and reads them back, and over the profile's own map of objective to
position. What it asserts that the stub cannot: that the label the select holds reaches the
device and is the one the strip reads, that a confirmed turn to the 40x leaves the condenser at
the position the confirmation named, and that a dry run sends nothing and says what it would
set. The bench's row and the tool's focus screen are each pressed as the browser presses them
(a click), and what is asserted is what the operator reads: the strip, the confirmation, the
outcome and the select.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.testing.demo_condenser import DEMO_CONDENSER_LABELS
from smc.ui.controller import PlatePage
from smc.ui.guide import SET_CONDENSER
from smc.ui.plate_page import PlatePageView
from smc.ui.tool_page import ToolView
from test_tool_demo import WAIT_S, _keep_calibrations, _open, _press, _tap

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
]

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: The profile's map of objective to position (``[condenser] for_objective``).
TEN_POSITION = "2-Ph1"
FORTY_POSITION = "7-N2"
#: What the strip is made of, up to the condenser part and after it: the demo stand's XY and Z
#: are at zero, and its light and autofocus read as they do on any demo stand.
STRIP_HEAD = "demo-sample | XY (0.0, 0.0) µm | Z 0.00 µm | "
STRIP_TAIL = " | autofocus off | light ?"
#: The sentence the turn's confirmation ends with when the profile names a position (m5 §31 D9).
TURN_CONFIRMATION = (
    "Turn the turret to {label!r}? A turn can drive an objective into a loaded plate: "
    "check that the stage is clear. The autofocus is switched off and not engaged again. "
    "The condenser is then set to {position!r}."
)


@pytest.fixture
def make_page(mm_available: bool, tmp_path: Path) -> Iterator[Callable[..., PlatePage]]:
    """A closed page over ``demo-sample`` whose Connect opens the stand; every page and stand is closed after the test."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    pages: list[PlatePage] = []
    stands: list[Microscope] = []

    def make(*, dry_run: bool = False, recipe: bool = False) -> PlatePage:
        folder = tmp_path / f"run-{len(pages)}"
        folder.mkdir()

        def opener() -> Microscope:
            stand = _open(dry_run=dry_run)
            stands.append(stand)
            return stand

        # The bench's plugins are listed, not read from the checkout's install (FM-112); the
        # recipe the tool runs needs the plugins it names, which are the install's, as in
        # ``test_tool_demo.py``.
        page = PlatePage.closed(
            Profile.load(DEMO_SAMPLE),
            folder / "run.json",
            dry_run=dry_run,
            opener=opener,
            entry_points=None if recipe else [],
        )
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in stands:
            stand.close()


def _connected_bench(page: PlatePage) -> PlatePageView:
    """The bench's view, the stand opened by its *Connect* and one tick drawn."""
    view = PlatePageView(page)
    # A closed stand shows no row: the choices are read when it opens.
    assert not view.condenser_row.visible
    view.connect_button.clicks += 1
    assert page.join(WAIT_S), "the stand did not open"
    view.tick()
    return view


def _strip(condenser: str, objective: str) -> str:
    return f"{STRIP_HEAD}{objective} | condenser {condenser}{STRIP_TAIL}"


def _outcome(page: PlatePage) -> str | None:
    return page.status().outcome


def test_the_bench_sets_the_condenser_and_a_confirmed_turn_to_the_40x_leaves_it_at_7_n2_with_the_turns_text(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    view = _connected_bench(page)

    # Connect: the row offers the device's seven positions, the select shows where it is, and the
    # strip names the condenser right after the objective. The demo's condenser opens at
    # position 0, not at the 10x's (nothing turned it yet).
    assert view.condenser_row.visible
    assert list(view.condenser_select.options.values()) == list(DEMO_CONDENSER_LABELS)
    assert view.condenser_select.value == "1-OPEN"
    assert view.condenser_button.label == SET_CONDENSER
    assert view.status_text.object == _strip("1-OPEN", TEN)

    # Pick, then press: the device turns to the pick, the strip reads it, the select keeps it.
    view.condenser_select.value = TEN_POSITION
    view.condenser_button.clicks += 1
    assert page.join(WAIT_S), "the press did not end"
    view.tick()
    assert _outcome(page) == f"condenser set: condenser {TEN_POSITION!r}"
    assert view.status_text.object == _strip(TEN_POSITION, TEN)
    assert view.condenser_select.value == TEN_POSITION

    # A turn to the 40x: the confirmation names where the condenser goes, before the click.
    view.objective_select.value = FORTY
    view.objective_button.clicks += 1
    assert view.objective_confirm.visible
    assert view.objective_confirm_text.object == TURN_CONFIRMATION.format(
        label=FORTY, position=FORTY_POSITION
    )
    assert view.status_text.object == _strip(TEN_POSITION, TEN)

    # Confirmed: the turret turns and the layer sets the condenser it named; the strip and the
    # select follow the reading.
    view.objective_confirm_button.clicks += 1
    assert page.join(WAIT_S), "the turn did not end"
    view.tick()
    assert view.status_text.object == _strip(FORTY_POSITION, FORTY)
    assert _outcome(page) == (
        f"objective set: objective {FORTY!r}; the condenser is at {FORTY_POSITION!r}"
    )
    assert view.condenser_select.value == FORTY_POSITION
    assert not view.objective_confirm.visible


def test_a_dry_run_page_sets_nothing_and_says_what_it_would_set(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page(dry_run=True)
    view = _connected_bench(page)
    assert view.condenser_row.visible
    assert view.status_text.object == _strip("1-OPEN", TEN) + " | DRY RUN"

    # The press: the layer's own words say what it would do and where the condenser is, and the
    # profile's position for the objective is named because the pick is not it.
    view.condenser_select.value = FORTY_POSITION
    view.condenser_button.clicks += 1
    assert page.join(WAIT_S), "the press did not end"
    view.tick()
    assert _outcome(page) == (
        f"condenser set: [dry-run] would set the condenser to {FORTY_POSITION!r}; "
        f"it is at '1-OPEN'; the profile's position for objective {TEN!r} is "
        f"{TEN_POSITION!r}"
    )
    assert view.status_text.object == _strip("1-OPEN", TEN) + " | DRY RUN"
    # The pick stays on the select: the reading did not change, so nothing follows it.
    assert view.condenser_select.value == FORTY_POSITION

    # The turn: the confirmation names the position, and the confirmed turn turns nothing.
    view.objective_select.value = FORTY
    view.objective_button.clicks += 1
    assert view.objective_confirm_text.object == TURN_CONFIRMATION.format(
        label=FORTY, position=FORTY_POSITION
    )
    view.objective_confirm_button.clicks += 1
    assert page.join(WAIT_S), "the turn did not end"
    view.tick()
    assert _outcome(page) == (
        f"objective set: [dry-run] would turn to {FORTY!r} and set the condenser to "
        f"{FORTY_POSITION!r}; the turret is at {TEN!r}, the condenser at '1-OPEN'"
    )
    assert view.status_text.object == _strip("1-OPEN", TEN) + " | DRY RUN"


def test_the_tool_sets_the_condenser_on_its_focus_screen(
    make_page: Callable[..., PlatePage], tmp_path: Path
) -> None:
    # The kept calibrations the recipe uses are measured first, as the tool's own walk does.
    _keep_calibrations(tmp_path / "scratch.json")
    page = make_page(recipe=True)
    view = ToolView(page)
    view.tick()
    # The page is only drawn on the focus screen, once the stand is open and the focus question asked.
    assert not view.condenser_row.visible
    assert _press(view) == ["going", "plate"]
    assert not view.condenser_row.visible
    _tap(view, "B2")
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("focus", "focus-map")

    # The demo stand opens at the 10x, so the recipe's turn to it turned nothing and the condenser
    # is where it opened (``1-OPEN``, not the 10x's position): the row is drawn with the select
    # on that reading, and the line is empty.
    assert view.condenser_row.visible
    assert list(view.condenser_select.options.values()) == list(DEMO_CONDENSER_LABELS)
    assert view.condenser_select.value == "1-OPEN"
    assert f" | {TEN} | condenser 1-OPEN | " in view.strip.object
    assert view.condenser_button.label == SET_CONDENSER
    assert not view.condenser_line.visible

    # Pick another position and press: the device turns, the line is the outcome whole, the
    # strip reads it, and the recipe's question is still the one asked.
    view.condenser_select.value = "6-Shutter"
    view.condenser_button.clicks += 1
    assert page.join(WAIT_S), "the press did not end"
    view.tick()
    assert view.condenser_line.visible
    assert view.condenser_line.object == (
        f"condenser set: condenser '6-Shutter'; the profile's position for objective "
        f"{TEN!r} is {TEN_POSITION!r}"
    )
    assert f" | {TEN} | condenser 6-Shutter | " in view.strip.object
    assert view.condenser_select.value == "6-Shutter"
    assert (view.state.screen, view.state.ask) == ("focus", "focus-map")
