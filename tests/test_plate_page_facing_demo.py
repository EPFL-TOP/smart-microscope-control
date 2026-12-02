"""A drive click on the map drawn as the operator faces the plate (m5 §26, #547), on the demo devices.

The map's ranges run backwards on a stand whose ``[holder]`` says its back is ``-Y`` and its
operator's right ``-X`` (the Ti2-E's), and the page starts on the pose with A1 at the back
left, which there is the plate turned 180 degrees. A click carries the stage's micrometres
whatever the ranges do, so a drive click on the map's ``B2`` must land on the stage's ``B2``
of that turned plate. This is the check that moves a stage: the demo stage, through the
layer, read back after the facade's wait (FM-85).

Every expected position is ``useq``'s own (the 24-well's 4 x 6 grid: not square, FM-73), never
``smc``'s ``holder_estimate``: the holder's centre minus the grid's centre offset, turned
180 degrees about the centre.
"""

from __future__ import annotations

import os
import statistics
from collections.abc import Iterator
from datetime import datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
import useq

import smc.ui.controller  # noqa: F401  (registers the lab's plates with useq)
from smc.hardware import Microscope
from smc.hardware.capabilities import XYStage
from smc.hardware.profile import HolderSection, Profile
from smc.plugins.registry import GROUP
from smc.plugins.slots import PlateResult
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.ui.controller import PlatePage

pytestmark = [
    pytest.mark.demo,
    # A failure a handler swallowed fails the test that did not expect it (#277).
    pytest.mark.usefixtures("handler_failures"),
]

GOTO_WELL = EntryPoint(
    name="goto-well", value="smc.plugins.goto_well:GotoWellPlugin", group=GROUP
)
PLATE = "greiner-24-well"
HOLDER_CENTRE_UM = (400.0, -325.0)


def _useq_wells() -> dict[str, tuple[float, float]]:
    """The plate's wells with A1 at the origin, as ``useq`` lays them (not turned)."""
    plan = useq.WellPlatePlan(
        plate=useq.WellPlate.from_str(PLATE), a1_center_xy=(0.0, 0.0)
    )
    return {str(p.name): (float(p.x), float(p.y)) for p in plan.all_well_positions}


def _turned_about_the_holder(well: str) -> tuple[float, float]:
    """Where the stage has ``well`` when the plate lies with A1 at the back left of the Ti2-E.

    The grid's centre is the holder's, and the plate is turned 180 degrees about it: a
    well sits at the holder's centre minus its offset from the grid's centre.
    """
    wells = _useq_wells()
    grid_x = statistics.fmean(x for x, _ in wells.values())
    grid_y = statistics.fmean(y for _, y in wells.values())
    x, y = wells[well]
    return (
        HOLDER_CENTRE_UM[0] - (x - grid_x),
        HOLDER_CENTRE_UM[1] - (y - grid_y),
    )


@pytest.fixture
def facing_microscope(mm_available: bool) -> Iterator[Microscope]:
    """The demo stand whose ``[holder]`` has the Ti2-E's pair: back ``-Y``, operator's right ``-X``."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    profile = Profile.demo().model_copy(
        update={
            "holder": HolderSection(
                plate_centre_xy_um=HOLDER_CENTRE_UM,
                measured="2026-11-10, sessions 2 and 3 (#334, #405)",
                back="-Y",
                right="-X",
                directions_measured="2026-11-11, a test",
            )
        }
    )
    microscope = Microscope.open(profile, dry_run=False)
    try:
        yield microscope
    finally:
        microscope.close()


def test_a_drive_click_on_the_estimated_b2_lands_on_the_stages_b2(
    facing_microscope: Microscope, tmp_path: Path
) -> None:
    # The page is not told its orientation: it starts on the usual pose (#613, m5 §26 D4),
    # so the first Go to on an estimate is for the plate the operator laid with A1 at the
    # back left. Session 5 clicked C5 on the other pose and was driven to B2.
    if os.environ.get("SMC_REQUIRE_UI"):
        import panel  # noqa: F401  (CI must fail, not skip, when the extra is missing)
    else:
        pytest.importorskip("panel")
    from smc.ui.plate_page import PlatePageView

    page = PlatePage(facing_microscope, tmp_path / "run.json", entry_points=[GOTO_WELL])
    try:
        page.choose_plate(PLATE)
        assert page.orientation == "turned-180"
        view = page.view()
        assert view.pose.kind == "estimated"
        assert view.pose.orientation == "turned-180"
        # The map the operator sees is drawn with both ranges backwards.
        tab = PlatePageView(page)
        tab.refresh()
        assert tab.figure.x_range.flipped is True
        assert tab.figure.y_range.flipped is True
        # What the map holds for B2 is the stage's: no coordinate was converted.
        b2_um = next(w.center_um for w in view.wells if w.well == "B2")
        expected = _turned_about_the_holder("B2")
        assert b2_um == pytest.approx(expected, abs=1e-6)

        assert page.click(*b2_um, drive=True) == "B2"
        assert page.join(30.0)

        stage = facing_microscope.require(XYStage)
        stage.wait(10.0)
        after = stage.position_um()
        assert (after.x_um, after.y_um) == pytest.approx(expected, abs=1.0)
        # Not the other pose's B2, which is on the other side of the holder.
        not_turned_b2 = (
            2 * HOLDER_CENTRE_UM[0] - expected[0],
            2 * HOLDER_CENTRE_UM[1] - expected[1],
        )
        assert abs(after.x_um - not_turned_b2[0]) > 1000.0
        record = RunDocument.load(tmp_path / "run.json").stages["goto-well"]
        assert record.status is StageStatus.done
        assert record.result is not None
        assert record.result["from_holder"] is True
    finally:
        page.close()


def test_the_same_click_after_a_registration(
    facing_microscope: Microscope, tmp_path: Path
) -> None:
    # A registered plate lying the same way: the map is flipped the same, a click on its B2
    # carries the stage's µm, and the drive is to the registered plate's B2 (not an estimate).
    run_doc = tmp_path / "run.json"
    a1 = _turned_about_the_holder("A1")
    then = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
    plate = PlateResult(
        plate=PLATE,
        a1_center_xy_um=a1,
        rotation_deg=180.0,
        method="references",
        residual_um=2.0,
        scale_error=0.001,
        n_refs=2,
        orientation="turned-180",
    )
    write_stage(
        run_doc,
        StageRecord(
            plugin="plate-registration",
            provides="plate",
            attempt="a1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=plate.model_dump(mode="json"),
        ),
    )
    page = PlatePage(facing_microscope, run_doc, entry_points=[GOTO_WELL])
    try:
        view = page.view()
        assert view.pose.kind == "registered"
        assert view.facing is not None
        assert (view.facing.x, view.facing.y) == (True, True)
        b2_um = next(w.center_um for w in view.wells if w.well == "B2")
        expected = _turned_about_the_holder("B2")
        assert b2_um == pytest.approx(expected, abs=1e-6)

        assert page.click(*b2_um, drive=True) == "B2"
        assert page.join(30.0)

        stage = facing_microscope.require(XYStage)
        stage.wait(10.0)
        after = stage.position_um()
        assert (after.x_um, after.y_um) == pytest.approx(expected, abs=1.0)
        record = RunDocument.load(run_doc).stages["goto-well"]
        assert record.status is StageStatus.done
        assert record.result is not None
        assert record.result["from_holder"] is False
    finally:
        page.close()
