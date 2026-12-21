"""The shift's two frames overlaid, through the operator's tool on the demo-sample stand (m5 §37, #1056).

The walk is the choice's (``tests/test_tool_choice_demo.py``) with the 40x shifted by the Ti2-E's
own shift, (+16, -40) um, over the glass ``/ui-check`` draws (``scripts/dev/ui_snap_dark.py``): the
real ``objective-shift`` measures it from the texture on all four edges of the two wells, and the
page draws what the stage kept. What this proves, which the page's tests over a hand-written record
cannot, is that the picture is the *measured* one: its two channels (the 10x's and the 40x's)
agree where the shift is applied and do not where it is taken off, on every edge, and that *Save*
pressed from the shift's view writes the list of the choice shown, with the shift the screen named.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

import test_recipe_ten_x_end_demo as walks
from test_recipe_ten_x_end_demo import (
    DARK_INTENSITY,
    _keep_calibrations,
    _open,
    _save_the_list,
    _to_the_choice,
    _to_the_lock,
)

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.nis_export.format import decode
from smc.plugins.slots import NisExportResult, ObjectiveShiftResult, RouteResult
from smc.run import RunDocument
from smc.testing import sample_stand
from smc.ui.controller import PlatePage
from smc.ui.shift_overlay import NEUTRAL_GREY, SHIFT_APPLIED, SHIFT_SWITCH
from smc.ui.tool_page import ToolView

pytestmark = pytest.mark.demo

ROOT = Path(__file__).resolve().parents[1]
#: The shift the 40x images the plate with: what the Ti2-E measured (m3 §34.8), and what the
#: served ``/ui-check`` profile gives it (m5 §37 D9).
SHIFT_UM = (16.0, -40.0)


@pytest.fixture(scope="module")
def dark() -> ModuleType:
    """``scripts/dev/ui_snap_dark.py``, loaded as ``tests/test_dev_ui_snap_dark.py`` loads it."""
    spec = importlib.util.spec_from_file_location(
        "ui_snap_dark_script", ROOT / "scripts" / "dev" / "ui_snap_dark.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def _the_glass_and_the_shift_of_the_ui_check(
    monkeypatch: pytest.MonkeyPatch, dark: ModuleType
) -> None:
    """The demo's cells dark, the glass ``/ui-check`` draws, and the 40x shifted by the Ti2-E's shift: before any stand opens, undone at the end of the test."""
    monkeypatch.setattr(sample_stand, "CELL_INTENSITY", DARK_INTENSITY)
    monkeypatch.setattr(sample_stand, "PlateSample", sample_stand.PlateSample)
    dark.smooth_glass()
    monkeypatch.setattr(walks, "FORTY_SHIFT_UM", SHIFT_UM)


@pytest.fixture
def make_view(
    mm_available: bool, tmp_path: Path
) -> Iterator[Callable[[Path], ToolView]]:
    """The tool over a new run document on a copy of ``demo-sample``, its calibrations kept first (as the other walks' fixture of the name)."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    opened: list[Microscope] = []
    pages: list[PlatePage] = []

    def make(profile: Path) -> ToolView:
        _keep_calibrations(profile, tmp_path / "scratch.json")
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(profile)
            opened.append(stand)
            return stand

        page = PlatePage.closed(Profile.load(profile), run_doc, opener=opener)
        pages.append(page)
        view = ToolView(page)
        view.tick()
        return view

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in opened:
            stand.close()


def _the_choice_over_a_shifted_plate(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> ToolView:
    """The tool at the question of the fields, the shift measured from the texture."""
    view = make_view(walks._profile(tmp_path, shifted=True))
    _to_the_lock(view)
    _to_the_choice(view)
    return view


def _correlation(view: ToolView) -> float:
    """The correlation of the picture's two channels, the 10x's (red) and the 40x's (green), over the pixels both frames hold.

    A pixel one of the grids does not hold is the neutral grey in all three channels and is
    left out: it would agree by construction.
    """
    (packed,) = view.image_view.colour_source.data["image"]
    red, green, blue = (((np.asarray(packed) >> s) & 255) for s in (0, 8, 16))
    held = ~((red == NEUTRAL_GREY) & (green == NEUTRAL_GREY) & (blue == NEUTRAL_GREY))
    assert held.sum() > 1000, "the two frames hold almost nothing in common"
    return float(
        np.corrcoef(red[held].astype(np.float64), green[held].astype(np.float64))[0, 1]
    )


def test_the_overlay_of_the_demo_walk_coincides_with_the_shift_and_not_without_it(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = _the_choice_over_a_shifted_plate(make_view, tmp_path)
    assert view.shift_switch.visible

    view.shift_switch.value = SHIFT_SWITCH[1]

    edges = list(view.shift_edge.options.values())
    assert len(edges) == 4, edges
    measured: dict[str, tuple[float, float]] = {}
    for edge in edges:
        view.shift_edge.value = edge
        view.shift_applied.value = SHIFT_APPLIED[0]
        coinciding = _correlation(view)
        view.shift_applied.value = SHIFT_APPLIED[1]
        apart = _correlation(view)
        measured[edge] = (coinciding, apart)
    # The shift was measured from the texture: with it the two objectives' texture agrees (0.71 to
    # 0.97 on this glass), without it it does not (-0.11 to 0.00). A picture drawn with the wrong
    # shift, or with the readbacks or the matrices of the wrong frame, would not.
    assert all(with_shift > 0.5 for with_shift, _ in measured.values()), measured
    assert all(abs(without) < 0.25 for _, without in measured.values()), measured


def test_save_pressed_from_the_shift_view_writes_the_list_of_the_choice_shown(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = _the_choice_over_a_shifted_plate(make_view, tmp_path)
    view.shift_switch.value = SHIFT_SWITCH[1]
    assert view._shift_view
    named = view.shift_line.object

    _save_the_list(view)

    doc = RunDocument.load(view.page.run_doc)
    shift = ObjectiveShiftResult.model_validate(doc.stages["objective-shift"].result)
    assert shift.measured_from == "texture"
    assert shift.shift_xy_um is not None, shift.problem
    # The record kept what the picture was drawn from (m3 §34.9 D21).
    assert shift.origin_matrix_um_per_px is not None
    assert shift.target_matrix_um_per_px is not None
    dx, dy = shift.shift_xy_um
    assert f"({dx:+.1f}, {dy:+.1f}) um" in named
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    assert exported.offset_um == shift.shift_xy_um
    routed = RouteResult.model_validate(doc.stages["route"].result)
    stops = sorted(routed.positions, key=lambda stop: stop.order)
    points: Any = decode((view.page.run_doc.parent / exported.file).read_bytes())
    assert len(points) == len(stops)
    for point, stop in zip(points, stops, strict=True):
        assert (point.x_um, point.y_um) == pytest.approx(
            (stop.x_um + dx, stop.y_um + dy), abs=0.01
        )
