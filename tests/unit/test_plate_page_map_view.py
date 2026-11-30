"""The plate page on the map component: a click on a field, the double-click, *Whole plate* (m5 §24.5, #680).

The Panel layer without a browser, as ``test_plate_page.py`` drives it: a tap is
``figure._trigger_event(Tap(...))``, and a double-click is a ``Tap`` **then** a
``DoubleTap`` at the same point, as Bokeh delivers one (measured in Chromium, §24.5).
The stage never moves here: ``goto`` is replaced by a spy that counts its calls, so
that a double-click with *Drive* armed is seen to drive once and only once.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from bokeh.events import DoubleTap, Tap

from smc.hardware import Microscope
from smc.plugins.api import PluginResult
from smc.plugins.scan_plan.algorithm import plan_fields
from smc.plugins.slots import (
    Cell,
    CellsFile,
    CellsResult,
    PlateResult,
    ScanFrame,
    ScanPlanResult,
    ScanResult,
)
from smc.run import ReadRecord, RunDocument, StageRecord, StageStatus, write_stage
from smc.ui.controller import FIELD_SCAN_CHANGED, PlatePage
from smc.ui.plate_drawing import FieldShape, plate_frame, well_frame
from smc.ui.plate_page import NO_FRAME_TEXT, PlatePageView, plate_drawing

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    # A failure a handler swallowed fails the test that did not expect it (#277).
    pytest.mark.usefixtures("handler_failures"),
]

T0 = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)
FOV_UM = (512.0, 512.0)
PITCH_UM = 9000.0
#: D5's centre on a registered plate with A1 at the origin and no turn: no field of the plan.
D5 = (4 * PITCH_UM, -3 * PITCH_UM)


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


@pytest.fixture
def page(fake_microscope: Microscope, run_doc: Path) -> Iterator[PlatePage]:
    controller = PlatePage(fake_microscope, run_doc, entry_points=[])
    try:
        yield controller
    finally:
        controller.close()


def _seed(
    run_doc: Path,
    plugin: str,
    provides: str,
    result: PluginResult,
    *,
    minute: int,
    reads: dict[str, ReadRecord | None] | None = None,
) -> None:
    then = T0 + timedelta(minutes=minute)
    write_stage(
        run_doc,
        StageRecord(
            plugin=plugin,
            provides=provides,
            attempt=f"a{minute}",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={"plate": result.plate} if isinstance(result, PlateResult) else {},
            result=result.model_dump(mode="json"),
            reads=reads or {},
        ),
    )


def _plate() -> PlateResult:
    return PlateResult(
        plate="96-well",
        a1_center_xy_um=(0.0, 0.0),
        rotation_deg=0.0,
        method="seed",
        residual_um=None,
        scale_error=None,
        n_refs=0,
    )


def _seed_scan(run_doc: Path) -> ScanResult:
    """A registered plate, a plan of 2 x 2 fields in A1, its scan with every frame on disk."""
    _seed(run_doc, "plate-registration", "plate", _plate(), minute=0)
    half = FOV_UM[0] / 2
    plate_plan, fields = plan_fields(
        _plate(),
        ["A1"],
        fov_um=FOV_UM,
        footprint_of=lambda x, y: [
            (x - half, y - half),
            (x + half, y - half),
            (x + half, y + half),
            (x - half, y + half),
        ],
        rows=2,
        columns=2,
        overlap=0.1,
        clip_to_well=True,
    )
    plan = ScanPlanResult(
        plate_plan=plate_plan,
        wells=("A1",),
        objective="Nikon 10X S Fluor",
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        matrix_source="parameter",
        image_shape_px=(512, 512),
        fov_um=FOV_UM,
        overlap=0.1,
        rows=2,
        columns=2,
        fields=fields,
        estimate_s=None,
    )
    _seed(
        run_doc,
        "scan-plan",
        "scan-plan",
        plan,
        minute=1,
        reads={"plate": ReadRecord(plugin="plate-registration", attempt="a0")},
    )
    frames = tuple(
        ScanFrame(
            well=field.well,
            index=field.index,
            name=field.name,
            file=f"scan/{field.name}.tif",
            x_um=field.x_um + 0.3,
            y_um=field.y_um - 0.2,
            z_um=None,
            focus="none",
            pfs_offset=None,
            t_s=0.0,
        )
        for field in fields
    )
    scan = ScanResult(
        folder="scan",
        objective=plan.objective,
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        image_shape_px=(512, 512),
        exposure_ms=10.0,
        frames=frames,
        failed=(),
    )
    _seed(
        run_doc,
        "scan",
        "scan",
        scan,
        minute=2,
        reads={"scan-plan": ReadRecord(plugin="scan-plan", attempt="a1")},
    )
    (run_doc.parent / "scan").mkdir(exist_ok=True)
    for k, frame in enumerate(frames):
        pixels = np.full((24, 32), 1000, dtype=np.uint16)
        pixels[0, 0] = 2000 + k
        tifffile.imwrite(run_doc.parent / frame.file, pixels)
    return scan


def _tap(view: PlatePageView, x: float, y: float) -> None:
    view.figure._trigger_event(Tap(view.figure, x=x, y=y, sx=0, sy=0))


def _double(view: PlatePageView, x: float, y: float) -> None:
    """A double-click as Bokeh delivers it: a ``Tap``, then a ``DoubleTap`` at the same point."""
    _tap(view, x, y)
    view.figure._trigger_event(DoubleTap(view.figure, x=x, y=y, sx=0, sy=0))


def _frame(view: PlatePageView) -> tuple[tuple[float, float], tuple[float, float]]:
    data = view.frame_source.data
    return ((data["x"][0], data["x"][1]), (data["y"][0], data["y"][1]))


class _Goto:
    """``PlatePage.goto`` replaced: it records the call and moves nothing."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, well: str, side: str = "centre") -> None:
        self.calls.append((well, side))


def _spy_goto(page: PlatePage, monkeypatch: pytest.MonkeyPatch) -> _Goto:
    spy = _Goto()
    monkeypatch.setattr(page, "goto", spy)
    return spy


def test_a_tap_on_a_scanned_field_shows_its_frame_and_selects_nothing(
    page: PlatePage, run_doc: Path
) -> None:
    scan = _seed_scan(run_doc)
    view = PlatePageView(page)
    assert view.image_figure.title.text == NO_FRAME_TEXT
    frame = scan.frames[2]
    _tap(view, frame.x_um, frame.y_um)
    # The file's frame, its own size in µm, and a title that names the field.
    assert view.image_figure.title.text == f"{frame.well} {frame.name}; no cells record"
    assert list(view.image_source.data["dw"]) == [32.0]
    assert list(view.image_source.data["dh"]) == [24.0]
    assert page.selection == ()
    assert page.current is None
    assert view._tap_undo is None
    # A tap on the well outside its fields selects as before.
    _tap(view, 0.0, 3000.0)
    assert page.selection == ("A1",)


def test_a_tap_on_a_field_with_drive_armed_drives_and_shows_nothing(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan = _seed_scan(run_doc)
    view = PlatePageView(page)
    goto = _spy_goto(page, monkeypatch)
    view.drive_toggle.value = True
    frame = scan.frames[0]
    _tap(view, frame.x_um, frame.y_um)
    # The drive's path is the one it was: the well under the click, once, then Drive is off.
    assert goto.calls == [("A1", "centre")]
    assert view.drive_toggle.value is False
    assert view.image_figure.title.text == NO_FRAME_TEXT
    assert page.selection == ()


def test_a_double_click_frames_the_well_and_leaves_the_selection_as_it_was(
    page: PlatePage, run_doc: Path
) -> None:
    _seed_scan(run_doc)
    view = PlatePageView(page)
    page.select_text("A1")
    page.current = "A1"
    view.refresh()
    _double(view, *D5)
    # The first click toggled D5 and made it current; the second gave both back.
    assert page.selection == ("A1",)
    assert page.current == "A1"
    assert view.plate_map.framed_well == "D5"
    well = view.plate_map.well_at(*D5)
    assert well is not None
    assert _frame(view) == well_frame(well)
    assert view.frame_source.data["ask"][0] > 0
    # The wells drawn say the selection as it was: D5 is not outlined as selected.
    names = list(view.wells_source.data["name"])
    widths = view.wells_source.data["outline_width"]
    assert widths[names.index("D5")] == 1
    assert widths[names.index("A1")] == 3
    assert view._tap_undo is None
    # A double-click on a selected well leaves it selected.
    _double(view, 0.0, 3000.0)
    assert page.selection == ("A1",)
    assert view.plate_map.framed_well == "A1"


def test_a_double_click_with_drive_armed_drives_once_and_frames_the_well(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_scan(run_doc)
    view = PlatePageView(page)
    goto = _spy_goto(page, monkeypatch)
    restored: list[Any] = []
    monkeypatch.setattr(page, "restore_selection", lambda *args: restored.append(args))
    view.drive_toggle.value = True
    _double(view, *D5)
    # The first click drove as one click does and disarmed; the second never drives again.
    assert goto.calls == [("D5", "centre")]
    assert view.drive_toggle.value is False
    assert view.plate_map.framed_well == "D5"
    assert restored == []
    assert page.selection == ()


def test_a_double_click_after_a_tap_on_a_field_restores_nothing(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan = _seed_scan(run_doc)
    view = PlatePageView(page)
    page.select_text("B2")
    view.refresh()
    restored: list[Any] = []
    monkeypatch.setattr(page, "restore_selection", lambda *args: restored.append(args))
    frame = scan.frames[1]
    _double(view, frame.x_um, frame.y_um)
    # The first click showed the field and selected nothing: there is nothing to undo.
    assert restored == []
    assert page.selection == ("B2",)
    assert view.plate_map.framed_well == "A1"
    assert view.image_figure.title.text.startswith(f"{frame.well} {frame.name}")


def test_a_click_then_a_double_click_elsewhere_undoes_only_its_own_first_click(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-282: `_tap_undo` is the last tap's, and any tap that changed no selection empties it.
    # A click on D5 leaves an undo; a later double-click on a field, or a drive double-click,
    # must not give back the selection from before D5.
    scan = _seed_scan(run_doc)
    view = PlatePageView(page)
    _tap(view, *D5)
    assert page.selection == ("D5",)
    assert view._tap_undo is not None
    frame = scan.frames[0]
    _double(view, frame.x_um, frame.y_um)
    assert page.selection == ("D5",)
    assert view._tap_undo is None
    goto = _spy_goto(page, monkeypatch)
    _tap(view, 0.0, 3000.0)  # A1, outside its fields: selected, an undo kept
    assert page.selection == ("D5", "A1")
    view.drive_toggle.value = True
    _double(view, *D5)
    assert goto.calls == [("D5", "centre")]
    assert page.selection == ("D5", "A1")
    # A tap on no well leaves no undo either.
    _tap(view, 0.0, 3000.0)
    assert view._tap_undo is not None
    _tap(view, 4.5 * 9000.0, -9.0 * 9000.0)  # past the plate's last row
    assert view._tap_undo is None


def test_a_click_on_a_field_hands_its_cells_boxes_to_the_image(
    page: PlatePage, run_doc: Path
) -> None:
    scan = _seed_scan(run_doc)
    frame = scan.frames[2]
    cells = (
        Cell(
            well="A1",
            x_um=frame.x_um,
            y_um=frame.y_um,
            label="doublet",
            score=0.75,
            frame=2,
            box_px=(1, 2, 3, 4),
        ),
    )
    (run_doc.parent / "cells").mkdir()
    (run_doc.parent / "cells" / "t.json").write_text(
        CellsFile(cells=cells).model_dump_json(), encoding="utf-8"
    )
    result = CellsResult(
        file="cells/t.json",
        model="m.pth",
        model_sha256="0" * 64,
        classes=("single", "doublet"),
        device="cpu",
        score_threshold=0.5,
        merge_radius_um=5.0,
        frames=4,
        counts={"A1": {"single": 0, "doublet": 1}},
        merged=0,
        seconds_per_frame=None,
    )
    _seed(
        run_doc,
        "cells",
        "cells",
        result,
        minute=3,
        reads={"scan": ReadRecord(plugin="scan", attempt="a2")},
    )
    view = PlatePageView(page)
    _tap(view, frame.x_um, frame.y_um)
    assert view.image_figure.title.text == f"{frame.well} {frame.name}; 1 cell"
    boxes = view.image_view.boxes_source.data
    assert list(boxes["text"]) == ["doublet 0.75"]
    assert list(boxes["colour"]) == ["#00c8ff"]
    # The frame's pixel size is 1 µm: the box is drawn at its pixels' edges.
    assert list(boxes["left"]) == [2.0]
    assert list(boxes["bottom"]) == [3.0]


def test_whole_plate_drops_the_framed_well(page: PlatePage, run_doc: Path) -> None:
    _seed_scan(run_doc)
    view = PlatePageView(page)
    view.show_step("stand")
    plate = _frame(view)
    _double(view, *D5)
    assert _frame(view) != plate
    asked = view.frame_source.data["ask"][0]
    view.plate_map.whole_plate_button.clicks += 1
    assert view.plate_map.framed_well is None
    assert _frame(view) == plate
    # A reset is asked, so that the browser undoes the operator's wheel zoom too.
    assert view.frame_source.data["ask"][0] > asked
    # The button is on the map's bar, beside *Refresh*.
    assert view.plate_map.whole_plate_button in list(
        view.plate_map.panel().objects[0].objects
    )
    assert view.refresh_button in list(view.plate_map.panel().objects[0].objects)


def test_the_framed_well_survives_a_refresh_and_a_change_of_screen(
    page: PlatePage, run_doc: Path
) -> None:
    _seed_scan(run_doc)
    view = PlatePageView(page)
    view.show_step("stand")
    _double(view, *D5)
    framed = dict(view.frame_source.data)
    view.refresh()
    view.tick()
    view.show_step("scan")
    view.show_step("results")
    view.on_refresh()
    assert view.plate_map.framed_well == "D5"
    assert dict(view.frame_source.data) == framed
    # *Whole plate* on the Scan screen frames the plan's wells (D16's frame for that screen).
    view.show_step("scan")
    view.plate_map.whole_plate_button.clicks += 1
    drawing = view.plate_map._drawing
    assert drawing is not None
    assert _frame(view) == plate_frame(drawing)
    assert view.plate_map._frame_wells == ("A1",)


def test_a_field_frame_with_a_problem_clears_the_image_with_it(
    page: PlatePage, run_doc: Path
) -> None:
    scan = _seed_scan(run_doc)
    view = PlatePageView(page)
    first = scan.frames[0]
    _tap(view, first.x_um, first.y_um)
    assert len(view.image_source.data["image"]) == 1
    # The file of another field is gone: the view is cleared, and its title says why.
    other = scan.frames[3]
    (run_doc.parent / other.file).unlink()
    _tap(view, other.x_um, other.y_um)
    assert len(view.image_source.data["image"]) == 0
    title = view.image_figure.title.text
    assert title.startswith(
        f"{other.well} {other.name}: its frame file could not be read: "
    )
    assert other.file in title
    # The fields laid out again since the map was drawn (the same plan, a later attempt): the
    # scan read the earlier one and is stale, so the field the map drew is no record's now.
    record = RunDocument.load(run_doc).stages["scan-plan"]
    assert record.result is not None
    _seed(
        run_doc,
        "scan-plan",
        "scan-plan",
        ScanPlanResult.model_validate(record.result),
        minute=3,
        reads={"plate": ReadRecord(plugin="plate-registration", attempt="a0")},
    )
    _tap(view, first.x_um, first.y_um)
    assert view.image_figure.title.text == (
        f"{first.well} {first.name}: {FIELD_SCAN_CHANGED}"
    )


def test_a_layer_whose_camera_gives_no_shape_draws_the_plans_fov_unturned(
    page: PlatePage, run_doc: Path
) -> None:
    # D13: a matrix that gives no rectangle (a hand-edited record) falls back to what the map
    # drew before, the plan's fov_um with no turn; the scan's frames too.
    _seed_scan(run_doc)
    view = PlatePageView(page)
    assert view._view is not None
    assert view._view.plan is not None
    plan = replace(
        view._view.plan,
        fov_um=(600.0, 400.0),
        field_shape=None,
        frame_shape=None,
    )
    drawing = plate_drawing(replace(view._view, plan=plan), label=None, frame_wells=())
    unturned = FieldShape(width_um=600.0, height_um=400.0, angle_deg=0.0)
    assert {f.shape for f in drawing.fields} == {unturned}
    assert {f.shape for f in drawing.imaged} == {unturned}
    assert len(drawing.imaged) == 4
