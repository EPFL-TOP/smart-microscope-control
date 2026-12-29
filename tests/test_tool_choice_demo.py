"""The survey's choice on the well, through the operator's tool on the demo-sample stand (m5 §34, #947).

Version 8 of ``plate-to-nis`` stops after the fields with the choice of them on the screen: the
well's mosaic with the candidate objects, the 40x fields, the route and the band left out along the
wall, and the band's number the operator may change, to choose again. What these walks prove, which
the unit tests over a hand-written run document cannot, is that the real algorithms at their
defaults (``dark-objects`` and ``low-mag-survey`` on cells the 10x sees dark, as in
``tests/test_recipe_ten_x_end_demo.py``) answer a wider band with fewer fields, none of them with a
corner in the band, that the scan and the cells are not made again, and that what the list holds is
the choice the screen showed.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from test_recipe_ten_x_end_demo import (
    WAIT_S,
    _a_sample_the_survey_reads,
    _keep_calibrations,
    _open,
    _profile,
    _save_the_list,
    _to_the_choice,
    _to_the_lock,
)

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.data import load_scan
from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.geometry import footprint
from smc.plugins.nis_export.format import decode
from smc.plugins.route import plugin as route_plugin
from smc.plugins.slots import NisExportResult, RouteResult
from smc.recipes.plate_to_nis import WALL_MARGIN_UM
from smc.run import RunDocument, StageRecord, StageStatus
from smc.ui.controller import PlatePage
from smc.ui.tool import LABEL_CONNECT, LABEL_SAVE_LIST
from smc.ui.tool_page import (
    BAND_IN_USE_CHANGED,
    BAND_IN_USE_MEASURED,
    BAND_SAME,
    BAND_SAVED,
    BAND_SAVED_CHANGED,
    SCAN_HALTED,
    ToolView,
)
from smc.ui.well_choice import CHOICE_LAYERS

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
    # The detector's repeated detections are read from the process's memo (#1206).
    pytest.mark.usefixtures("contrast_memo"),
]

#: The walks' autouse fixture, the dark cells and the glass: imported above, so that it applies
#: here too, and the walks of the editor and of the cells import it from this module.
__all__ = ["_a_sample_the_survey_reads"]


@pytest.fixture
def make_view(
    mm_available: bool, tmp_path: Path
) -> Iterator[Callable[[Path], ToolView]]:
    """The tool over a new run document on a copy of ``demo-sample``, its calibrations kept first."""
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


#: A band that leaves a disc of 1400 um in a 6.4 mm well: the demo's cells are spread over the
#: well. Over 48 offsets of the sample's noise (#1119, the cells at ``DARK_RADIUS_UM``) it keeps 3
#: to 8 fields, at least 5 fewer than the 800 um choice, and 6 to 10 of the 800 um choice's stops
#: have a corner in it; 2500 um, which this was, kept no field at all on 5 of those 48 draws.
WIDER_UM = 1800.0
#: The band the STOP walk types: it asks only that the route it runs again ends done.
SAME_FIELDS_UM = 1500.0


def _the_choice(make_view: Callable[[Path], ToolView], tmp_path: Path) -> ToolView:
    """The tool at the question of the fields, over the real algorithms at their defaults."""
    view = make_view(_profile(tmp_path, shifted=False))
    _to_the_lock(view)
    _to_the_choice(view)
    return view


def _stage(view: ToolView, name: str) -> StageRecord:
    return RunDocument.load(view.page.run_doc).stages[name]


def _route(view: ToolView) -> RouteResult:
    return RouteResult.model_validate(_stage(view, "route").result)


def _fields(routed: RouteResult) -> dict[str, int]:
    """The fields the route holds, per well."""
    counts: dict[str, int] = {}
    for stop in routed.positions:
        counts[stop.well] = counts.get(stop.well, 0) + 1
    return counts


def _stops_with_a_corner_out(
    view: ToolView, routed: RouteResult, band_um: float
) -> list[str]:
    """The stops one of whose footprint's four corners is not inside its well shrunk by ``band_um``: the band's own rule, read from the scan's geometry and not from the selector."""
    geometry = load_scan(view.page.run_doc).geometry
    out: list[str] = []
    for stop in routed.positions:
        corners = footprint(
            stop.x_um,
            stop.y_um,
            matrix=routed.matrix_um_per_px,
            image_shape_px=routed.image_shape_px,
        )
        if not all(
            geometry[stop.well].contains(x, y, margin_um=band_um) for x, y in corners
        ):
            out.append(stop.name)
    return out


def _choose_again(view: ToolView, band_um: float) -> None:
    """Type the band, press *Choose again* and tick when the route ends."""
    view.band_input.value = band_um
    assert not view.choose_again_button.disabled
    view.choose_again_button.clicks += 1
    assert view.page.join(WAIT_S), "the choice did not end"
    view.tick()


def test_the_tool_reaches_the_choice_with_the_wells_the_layers_and_the_stands_band(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = _the_choice(make_view, tmp_path)

    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("choice", "choice")
    assert view.choice_button.label == LABEL_SAVE_LIST
    assert not view.choice_button.disabled
    assert view.choice_column.visible
    assert view.right.visible
    # The band is the stand's, measured, and it is the number typed. *Choose again* is open (a
    # button drawn disabled when the typed number is committed swallows the click, FM-345): a
    # press with the band in use says so and chooses nothing.
    assert view.band_input.value == WALL_MARGIN_UM
    assert view.band_line.object == BAND_IN_USE_MEASURED.format(band=WALL_MARGIN_UM)
    assert not view.choose_again_button.disabled
    routed_before = _stage(view, "route").finished_utc
    view.choose_again_button.clicks += 1
    assert view.message.object == BAND_SAME
    assert _stage(view, "route").finished_utc == routed_before
    # Each well of the plan is in the select with its own count, from the record.
    routed = _route(view)
    fields = _fields(routed)
    assert sum(fields.values()) > 1
    assert set(fields) == {"B2", "B3"}
    assert set(view.choice_well.options.values()) == {"B2", "B3"}
    for label, well in view.choice_well.options.items():
        assert label.startswith(f"{well}: {fields[well]} field"), label
    # The layers are all on, and the picture holds them over the well the select names.
    assert view.choice_layers.value == list(CHOICE_LAYERS)
    assert view.image_view.overlay_names == frozenset(CHOICE_LAYERS)
    assert view.choice_well.value in fields
    # The choice is the stand's own band: every field's corners are inside it.
    assert _stops_with_a_corner_out(view, routed, WALL_MARGIN_UM) == []


def test_a_wider_band_keeps_no_field_with_a_corner_in_it_and_the_list_is_the_choice_shown(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = _the_choice(make_view, tmp_path)
    before = _route(view)
    scan_before, cells_before = _stage(view, "scan"), _stage(view, "cells")
    fields_before = sum(_fields(before).values())
    # The test can fail: the stand's choice has fields that the wider band does not allow, so a
    # band that kept them all would show here and not only in the count below.
    assert _stops_with_a_corner_out(view, before, WIDER_UM) != []

    _choose_again(view, WIDER_UM)

    after = _route(view)
    record = _stage(view, "route")
    assert record.status is StageStatus.done
    assert record.params["wall_margin_um"] == WIDER_UM
    assert 0 < sum(_fields(after).values()) < fields_before
    assert _stops_with_a_corner_out(view, after, WIDER_UM) == []
    # Nothing is scanned and no object is detected again: the two records are the same ones.
    scan_after, cells_after = _stage(view, "scan"), _stage(view, "cells")
    assert (scan_after.started_utc, scan_after.finished_utc) == (
        scan_before.started_utc,
        scan_before.finished_utc,
    )
    assert (cells_after.started_utc, cells_after.finished_utc) == (
        cells_before.started_utc,
        cells_before.finished_utc,
    )
    # The screen says the band in use is another than the stand's, and still waits to be saved.
    assert view.band_line.object == BAND_IN_USE_CHANGED.format(
        band=WIDER_UM, stand=WALL_MARGIN_UM
    )
    assert view.state is not None
    assert view.state.screen == "choice"
    assert view.choice_button.label == LABEL_SAVE_LIST
    assert not view.choice_button.disabled
    assert not view.choose_again_button.disabled
    assert view.image_view.overlay_names == frozenset(CHOICE_LAYERS)

    _save_the_list(view)

    # The list is written from the latest record: its points are the new stops, one each, and
    # the screen says the band the list was saved with.
    doc = RunDocument.load(view.page.run_doc)
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    assert exported.positions == len(after.positions)
    points: Any = decode((view.page.run_doc.parent / exported.file).read_bytes())
    offset_x, offset_y = exported.offset_um or (0.0, 0.0)
    assert sorted((round(p.x_um, 1), round(p.y_um, 1)) for p in points) == sorted(
        (round(stop.x_um + offset_x, 1), round(stop.y_um + offset_y, 1))
        for stop in after.positions
    )
    assert view.state.screen == "done"
    assert view.band_saved_line.object == BAND_SAVED.format(
        band=WIDER_UM, changed=BAND_SAVED_CHANGED.format(stand=WALL_MARGIN_UM)
    )
    # The same picture stays, read only: the layers are there and the choice's own column is not.
    assert view.right.visible
    assert view.left.visible
    assert not view.choice_column.visible
    assert view.image_view.overlay_names == frozenset(CHOICE_LAYERS)


def test_a_stop_during_choose_again_leaves_save_blocked_and_the_next_choice_unblocks_it(
    make_view: Callable[[Path], ToolView],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = _the_choice(make_view, tmp_path)
    page = view.page
    real = route_plugin.stop_focus
    armed: dict[str, PlatePage] = {"page": page}

    def stop_once(*args: Any, **kwargs: Any) -> Any:
        """STOP at the first stop of the first well: the route sees it before the next well."""
        taken = armed.pop("page", None)
        if taken is not None:
            taken.stop()
        return real(*args, **kwargs)

    monkeypatch.setattr(route_plugin, "stop_focus", stop_once)

    view.band_input.value = SAME_FIELDS_UM
    view.choose_again_button.clicks += 1
    assert page.join(WAIT_S), "the choice did not end"
    view.tick()

    assert "page" not in armed  # the STOP was pressed, once
    assert _stage(view, "route").status is StageStatus.stopped
    assert view.state is not None
    assert view.state.screen == "choice"
    assert view.state.blocked.startswith("The fields could not be chosen: ")
    assert view.choice_button.disabled
    # The stand is halted until Resume; the press says so, and then says why it writes nothing.
    view.choice_button.clicks += 1
    assert view.message.object == SCAN_HALTED
    view.resume_button.clicks += 1
    assert not page.status().halted
    view.choice_button.clicks += 1
    assert view.message.object.startswith("The fields could not be chosen: ")
    assert "nis-export" not in RunDocument.load(page.run_doc).stages

    # The next choice, with the band that was stopped (the screen holds it typed): the list is
    # saved again, from it.
    view.tick()
    assert view.band_input.value == SAME_FIELDS_UM
    assert not view.choose_again_button.disabled
    view.choose_again_button.clicks += 1
    assert page.join(WAIT_S), "the choice did not end"
    view.tick()

    assert _stage(view, "route").status is StageStatus.done
    assert view.state.blocked == ""
    assert not view.choice_button.disabled
    _save_the_list(view)
    assert _stage(view, "nis-export").status is StageStatus.done


def test_a_restart_at_the_question_shows_the_choice_again_and_save_writes_its_list(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = _the_choice(make_view, tmp_path)
    _choose_again(view, WIDER_UM)
    chosen = _route(view)
    run_doc = view.page.run_doc

    # The process ends and a new one starts over the same run document: a page, a session and
    # a stand that is closed until the operator presses (as ``test_tool_demo``'s restart).
    view.page.close()
    profile = tmp_path / "demo-sample-dark.toml"
    opened: list[Microscope] = []

    def opener() -> Microscope:
        stand = _open(profile)
        opened.append(stand)
        return stand

    again = PlatePage.closed(Profile.load(profile), run_doc, opener=opener)
    try:
        reopened = ToolView(again)
        reopened.tick()

        assert reopened.state is not None
        assert (reopened.state.screen, reopened.state.ask) == ("choice", "choice")
        assert reopened.button.label == LABEL_CONNECT
        # The band in use is the record's, not the stand's: nothing is kept in the page's memory.
        assert reopened.band_input.value == WIDER_UM
        assert reopened.band_line.object == BAND_IN_USE_CHANGED.format(
            band=WIDER_UM, stand=WALL_MARGIN_UM
        )
        assert reopened.image_view.overlay_names == frozenset(CHOICE_LAYERS)

        # Connect, then Save: the list is the record's, which the restart did not touch.
        reopened.on_button()
        assert again.join(WAIT_S), "the stand did not open"
        reopened.tick()
        assert reopened.choice_button.label == LABEL_SAVE_LIST
        reopened.on_button()
        assert again.join(WAIT_S), "the list was not written"
        reopened.tick()
        assert reopened.state.screen == "done"
        exported = NisExportResult.model_validate(
            RunDocument.load(run_doc).stages["nis-export"].result
        )
        assert exported.positions == len(chosen.positions)
        assert reopened.band_saved_line.object == BAND_SAVED.format(
            band=WIDER_UM, changed=BAND_SAVED_CHANGED.format(stand=WALL_MARGIN_UM)
        )
    finally:
        again.close()
        for stand in opened:
            stand.close()
