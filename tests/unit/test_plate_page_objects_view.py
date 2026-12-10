"""The Results screen tells the operator which detector a selector reads, and fills the labels it needs, without a browser (m5 §21, #931).

``low-mag-survey`` reads the objects the cells stage's ``dark-objects`` detector wrote, with
the class ``dark-object``. The page keeps the two choices that depend on it apart on purpose
(the detector is the cells row's, the selector and the labels the route row's), so it says
so: a hint under the cells row while the route's selector reads a detector that is not the
one typed, and the route's ``labels`` filled when that selector is chosen. The widgets are
driven as ``test_plate_page_algorithms_view.py`` drives them (a value is ``widget.value =
...``); ``route``, ``scan``, ``scan-plan`` and ``cells`` are the real plugins, the three
other tools of the screen stubs. What this cannot show is a browser: how the hint reads at
1280 px is for ``/ui-check``, which does not photograph it (no state of ``ui_snap.py`` sets
the route's selector), so here the text and the visibility of every pane are asserted.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Callable, Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, cast

import pytest
from pymmcore_plus import CMMCorePlus

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.selection import registry
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.guide import objects_hint, objects_labels
from smc.ui.plate_page import PlatePageView

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    pytest.mark.usefixtures("handler_failures"),
]

BOUND_S = 10.0
LABELS = '["dark-object"]'
HINT = (
    "The route selects with low-mag-survey, which reads the objects that the "
    "detector dark-objects finds: set detector to dark-objects here before "
    "counting the cells."
)

#: The real tools the page loads from their own entry values; the three others of the screen are stubs.
REAL = {
    "route": "smc.plugins.route.plugin:RoutePlugin",
    "scan": "smc.plugins.scan.plugin:ScanPlugin",
    "scan-plan": "smc.plugins.scan_plan.plugin:ScanPlanPlugin",
    "cells": "smc.plugins.cells.plugin:CellsPlugin",
}


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class _Stub:
    """A tool of the Results screen that does nothing: this module reads widgets, it runs no tool."""

    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads_optional: tuple[str, ...] = ()
    summary = "A test stand-in for a Results tool."
    name: str
    provides: str
    reads: tuple[str, ...]

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        return NoResult()


class Density(_Stub):
    name = provides = "density"
    reads = ("scan-plan", "scan", "cells")


class Report(_Stub):
    name = provides = "report"
    reads = ("scan-plan", "scan", "cells", "density")


class NisExport(_Stub):
    name = provides = "nis-export"
    reads = ("route",)


STUBS = (Density, Report, NisExport)


def _entry_points() -> list[EntryPoint]:
    found = [EntryPoint(name=n, value=v, group=GROUP) for n, v in REAL.items()]
    for cls in STUBS:
        found.append(
            EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
        )
    return found


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    """The built-in selector and ``low-mag-survey`` as installed, and the built-in orderers."""
    groups = {
        registry.SELECTOR_GROUP: [
            EntryPoint(
                "most-cells", "smc.selection.builtin:MostCells", registry.SELECTOR_GROUP
            ),
            EntryPoint(
                "low-mag-survey",
                "smc.selection.low_mag_survey:LowMagSurvey",
                registry.SELECTOR_GROUP,
            ),
        ],
        registry.ORDERER_GROUP: [
            EntryPoint(
                "nearest", "smc.selection.builtin:Nearest", registry.ORDERER_GROUP
            ),
            EntryPoint(
                "as-chosen", "smc.selection.builtin:AsChosen", registry.ORDERER_GROUP
            ),
        ],
    }
    monkeypatch.setattr(registry, "entry_points", lambda *, group: list(groups[group]))


@pytest.fixture(autouse=True)
def _in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Presets are read from, and written to, the working directory's `profiles/presets`.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SMC_PROFILES", raising=False)


@pytest.fixture
def make_page(tmp_path: Path) -> Iterator[Callable[..., PlatePage]]:
    """A page over a fake stand that is not connected; every page and stand is closed afterwards."""
    pages: list[PlatePage] = []
    stands: list[Microscope] = []

    def make(*, profile: Profile | None = None) -> PlatePage:
        chosen = profile or Profile.demo()

        def open_stand() -> Microscope:
            stand = Microscope.from_core(
                cast("CMMCorePlus", FakeCore.demo_like()), chosen, dry_run=False
            )
            stands.append(stand)
            return stand

        page = PlatePage.closed(
            chosen,
            tmp_path / "run.json",
            dry_run=False,
            opener=open_stand,
            entry_points=_entry_points(),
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


# --- helpers -------------------------------------------------------------------------------


def _selector(view: PlatePageView) -> Any:
    return view.tool_fields["route"]["selector"]


def _labels(view: PlatePageView) -> Any:
    return view.tool_fields["route"]["labels"]


def _detector(view: PlatePageView) -> Any:
    return view.tool_fields["cells"]["detector"]


def _hint(view: PlatePageView) -> Any:
    return view.result_rows["cells"].hint


def _words(command: str) -> list[str]:
    """A command as a POSIX shell splits it, never compared as the string the code builds (FM-45)."""
    return shlex.split(command)


def _load(view: PlatePageView, name: str) -> None:
    view.preset_select.value = name
    view.preset_load_button.clicks += 1


# --- the labels the selector fills --------------------------------------------------------


def test_choosing_low_mag_survey_fills_the_routes_labels_and_the_row_command_carries_them(
    make_page: Callable[..., PlatePage],
) -> None:
    view = PlatePageView(make_page())
    route = view.result_rows["route"]
    assert _labels(view).value == ""

    _selector(view).value = "low-mag-survey"

    assert _labels(view).value == LABELS == objects_labels("low-mag-survey")
    # The row's call holds the pair, and the operator can read where it comes from.
    assert f"labels={LABELS}" in _words(route.command.object)
    assert "selector=low-mag-survey" in _words(route.command.object)
    assert route.from_lines["labels"].object == "typed on this page"


def test_choosing_another_selector_takes_back_the_labels_the_page_filled_and_keeps_typed_ones(
    make_page: Callable[..., PlatePage],
) -> None:
    view = PlatePageView(make_page())
    selector, labels = _selector(view), _labels(view)
    selector.value = "low-mag-survey"
    assert labels.value == LABELS
    # What the page filled goes with the choice that filled it.
    selector.value = ""
    assert labels.value == ""
    selector.value = "low-mag-survey"
    selector.value = "most-cells"
    assert labels.value == ""

    # What the operator typed is theirs: neither a choice nor its undoing touches it.
    labels.value = '["single"]'
    selector.value = "low-mag-survey"
    assert labels.value == '["single"]'
    selector.value = ""
    assert labels.value == '["single"]'
    # Typed to the same text as the page's fill, it is the fill: the page cannot tell them apart.
    labels.value = LABELS
    selector.value = "low-mag-survey"
    selector.value = ""
    assert labels.value == ""
    # An empty field and the default selector is a choice that fills nothing.
    selector.value = ""
    assert labels.value == ""


def test_choosing_an_orderer_leaves_the_labels_the_selector_filled(
    make_page: Callable[..., PlatePage],
) -> None:
    """The orderer's choice goes through the same handler: it is not the selector's, so it fills and takes back nothing."""
    view = PlatePageView(make_page())
    orderer = view.tool_fields["route"]["orderer"]
    _selector(view).value = "low-mag-survey"
    assert _labels(view).value == LABELS

    orderer.value = "as-chosen"
    assert _labels(view).value == LABELS
    orderer.value = "nearest"
    assert _labels(view).value == LABELS
    orderer.value = ""
    assert _labels(view).value == LABELS


def test_loading_a_preset_is_not_a_choice_and_leaves_the_labels_as_it_holds_them(
    make_page: Callable[..., PlatePage], tmp_path: Path
) -> None:
    folder = tmp_path / "profiles" / "presets"
    folder.mkdir(parents=True)
    (folder / "survey.toml").write_text(
        '[params]\nroute = ["selector=low-mag-survey"]\n', encoding="utf-8"
    )
    view = PlatePageView(make_page())

    _load(view, "survey")

    assert _selector(view).value == "low-mag-survey"
    # The preset holds no labels, and a load assigns what the preset holds: nothing is filled,
    # so a run is refused with the record's class named, and the hint says which detector.
    assert _labels(view).value == ""
    assert _hint(view).object == HINT
    assert _hint(view).visible is True


def test_a_selector_the_profile_suggests_fills_nothing_and_the_hint_says_what_to_do(
    make_page: Callable[..., PlatePage],
) -> None:
    profile = Profile.model_validate(
        {
            "microscope": {"name": "demo"},
            "suggest": {
                "route": {
                    "params": ["selector=low-mag-survey"],
                    "why": "the stand's 10x survey",
                }
            },
        }
    )
    view = PlatePageView(make_page(profile=profile))
    assert _selector(view).value == "low-mag-survey"
    assert _labels(view).value == ""
    assert _hint(view).object == HINT


# --- the hint under the cells row ---------------------------------------------------------


def test_the_cells_row_hint_follows_the_route_selector_and_the_detector_field(
    make_page: Callable[..., PlatePage],
) -> None:
    view = PlatePageView(make_page())
    row = view.result_rows["cells"]
    # The default selector reads no detector's objects: nothing to say, and no height taken.
    assert _hint(view).object == ""
    assert _hint(view).visible is False

    _selector(view).value = "low-mag-survey"
    assert _hint(view).object == HINT
    assert _hint(view).visible is True
    # Outside the closed card, under the button and what the row waits for, where it is read.
    box = list(row.box.objects)
    assert row.hint in box
    assert row.hint not in list(row.card.objects)
    assert box.index(row.wait) < box.index(row.hint) < box.index(row.card)

    # Typed as the operator types it, and as a preset or a suggestion holds it.
    _detector(view).value = "blobs"
    assert _hint(view).object == HINT
    _detector(view).value = " dark-objects "
    assert _hint(view).object == ""
    assert _hint(view).visible is False
    _detector(view).value = ""
    assert _hint(view).object == HINT
    _detector(view).value = "dark-objects"
    _selector(view).value = ""
    assert _hint(view).object == ""
    assert _hint(view).visible is False
    # The text is the guide's, not a second copy.
    assert objects_hint("low-mag-survey", "") == HINT


def test_the_hint_is_a_plain_text_pane(make_page: Callable[..., PlatePage]) -> None:
    view = PlatePageView(make_page())
    _selector(view).value = "low-mag-survey"
    # Plain text (FM-139): the names in it are the table's, never markup from outside.
    assert not isinstance(_hint(view), pn.pane.HTML)
    assert not isinstance(_hint(view), pn.pane.Markdown)


def test_the_detector_field_describes_dark_objects(
    make_page: Callable[..., PlatePage],
) -> None:
    view = PlatePageView(make_page())
    description = str(_detector(view).description)
    assert "dark-objects" in description
    assert "not classified cells" in description
    # The detector's own parameters are a field of the cells tool, in the expert view.
    assert "detector_params" in view.tool_fields["cells"]
