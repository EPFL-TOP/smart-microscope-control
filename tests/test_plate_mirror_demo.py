"""A stand whose rows run toward +Y, end to end on demo-zeiss: register, drive, plan (#1037, m3 §35).

Session 3 at the Zeiss Observer 7 registered the plate from C4 and C2 and drove to A4: the
objective landed 76 mm from A4, because the plate model laid row B toward -Y of row A and
the Zeiss lays it toward +Y. demo-zeiss takes the Zeiss's [holder] back and right, so its
sample's rows run toward +Y as the Zeiss's do (m3 §35 D11). Each test registers the sample
from session 3's own reference sets and reads every position against the sample under the
stage: a whole row off is 19 mm, so a wrong layout cannot pass a 1 µm bound. The same
references on the demo, whose profile does not say its layout, are fitted with useq's and
say so (text 6).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, cast

import pytest
import useq

from smc.hardware.capabilities import Camera
from smc.hardware.microscope import Microscope
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.slots import PlateResult, ScanPlanResult, WellRef
from smc.plugins.slots.plate import plate_definition
from smc.run import StageStatus
from smc.testing.sample_stand import centred_a1_um, sample_of

pytestmark = pytest.mark.demo

#: demo-zeiss's sample: a 24-well plate, not turned, its grid centred on the stage origin.
PLATE = "24-well"
#: The mirrored plate's A1, written out: the grid's centre minus 2.5 columns of 19 mm toward
#: +X and 1.5 rows toward +Y.
ZEISS_A1_UM = (-47_500.0, -28_500.0)
#: Session 3's four reference sets (m3 §35.1, #1037's table).
REFERENCE_SETS = (("C4", "C2"), ("C4", "B4"), ("C4", "B2"), ("C4", "C2", "B4"))
#: The wells session 3 drove to, or would have, after each registration.
DRIVEN = ("A4", "B4", "D4", "C2", "C6")


def _truth(well: str) -> tuple[float, float]:
    """A well's centre on demo-zeiss's sample: row r is r pitches toward +Y of A1."""
    column, row = int(well[1:]) - 1, ord(well[0]) - ord("A")
    return (ZEISS_A1_UM[0] + column * 19_000.0, ZEISS_A1_UM[1] + row * 19_000.0)


def _refs(wells: tuple[str, ...]) -> str:
    return json.dumps(
        [
            WellRef(well=w, x_um=_truth(w)[0], y_um=_truth(w)[1]).model_dump()
            for w in wells
        ]
    )


def _run(stand: Microscope, run_doc: Path, tool: str, *pairs: str) -> dict[str, object]:
    """``tool`` run with ``pairs`` as the command line gives them; its result, which must be done."""
    entry = load(tool)
    record = run_plugin(
        entry.plugin,
        stand,
        parse_params(entry.plugin.Params, list(pairs)),
        run_doc,
        plugin_version=entry.version,
    )
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return record.result


def test_the_hand_written_a1_is_the_one_the_sample_is_drawn_from() -> None:
    # The constant above against smc's own: a sign lost in either turns this red.
    assert centred_a1_um(PLATE, mirrored=True) == pytest.approx(ZEISS_A1_UM)
    plan = useq.WellPlatePlan(
        plate=plate_definition(PLATE, mirrored=True), a1_center_xy=ZEISS_A1_UM
    )
    for position in plan.image_positions:
        assert position.name is not None
        assert (position.x, position.y) == pytest.approx(_truth(position.name))


@pytest.mark.parametrize("wells", REFERENCE_SETS, ids="-".join)
def test_session_3s_references_register_the_plate_and_every_drive_lands_in_its_well(
    demo_zeiss_microscope: Microscope, tmp_path: Path, wells: tuple[str, ...]
) -> None:
    """Each of session 3's sets registers the plate as it lies, and goto-well lands on the well asked (AC of #1037)."""
    stand = demo_zeiss_microscope
    assert stand.profile.holder.stage_mirrored is True
    assert stand.profile.sample is not None
    sample = sample_of(stand.profile.sample, mirrored=True)
    run_doc = tmp_path / "run.json"

    plate = PlateResult.model_validate(
        _run(
            stand,
            run_doc,
            "plate-registration",
            f"plate={PLATE}",
            f"refs={_refs(wells)}",
        )
    )

    assert plate.mirrored is True
    assert plate.orientation == "not-turned"
    assert plate.rotation_deg == pytest.approx(0.0, abs=1e-6)
    assert plate.a1_center_xy_um == pytest.approx(ZEISS_A1_UM, abs=1e-3)
    # The stand said its layout: nothing about it is assumed.
    assert not [line for line in plate.assumed if line.startswith("rows taken")]
    for well in DRIVEN:
        drive = _run(stand, run_doc, "goto-well", f"well={well}")
        landed = (float(drive["x_um"]), float(drive["y_um"]))  # type: ignore[arg-type]
        assert math.dist(landed, _truth(well)) < 1.0, well
        assert sample.well_at(*landed) == well


def test_the_same_references_on_a_stand_that_does_not_say_assume_useqs_layout(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    """The demo sets no [holder] back and right: C4 and C2 fit either layout, so the result says which was taken (text 6)."""
    assert demo_microscope.profile.holder.stage_mirrored is None

    plate = PlateResult.model_validate(
        _run(
            demo_microscope,
            tmp_path / "run.json",
            "plate-registration",
            f"plate={PLATE}",
            f"refs={_refs(('C4', 'C2'))}",
        )
    )

    assert plate.mirrored is False
    assert plate.assumed == (
        "rows taken to run toward -Y from A1 on a plate that is not turned (the "
        "references lie on one line of the plate): this stand's profile sets no "
        "[holder] back and right, and a mirrored stand's rows run toward +Y",
    )


def test_a_scan_plan_after_a_mirrored_registration_lays_row_b_toward_plus_y(
    demo_zeiss_microscope: Microscope, tmp_path: Path
) -> None:
    """scan-plan reads the plate's own layout (m3 §35 D13): B2's fields lie 19 mm toward +Y of A2's."""
    stand = demo_zeiss_microscope
    run_doc = tmp_path / "run.json"
    _run(stand, run_doc, "camera-calibration")
    _run(
        stand,
        run_doc,
        "plate-registration",
        f"plate={PLATE}",
        f"refs={_refs(('C4', 'C2', 'B4'))}",
    )

    planned = ScanPlanResult.model_validate(
        _run(stand, run_doc, "scan-plan", "wells=A2,B2", "rows=1", "columns=1")
    )

    centres = {field.well: (field.x_um, field.y_um) for field in planned.fields}
    assert set(centres) == {"A2", "B2"}
    assert centres["A2"] == pytest.approx(_truth("A2"), abs=1.0)
    assert centres["B2"] == pytest.approx(_truth("B2"), abs=1.0)
    assert centres["B2"][1] - centres["A2"][1] == pytest.approx(19_000.0, abs=1.0)
    # The plan written keeps the signed pitch, so a reader of the scan's plan follows it.
    assert planned.plate_plan.plate.well_spacing[1] == pytest.approx(-19.0)


@pytest.mark.parametrize("orientation", ["not-turned", "turned-180"])
def test_goto_well_before_any_registration_drives_to_the_estimate_with_the_stands_layout(
    demo_zeiss_microscope: Microscope, tmp_path: Path, orientation: str
) -> None:
    """The holder's estimate is laid with the stand's rows (m3 §35 D8; adversarial review of #1037).

    demo-zeiss's holder centres the grid on the origin, so the estimate of a plate not
    turned is the sample itself, and turned 180° each well lies at minus its place. A
    row laid toward -Y puts B1 38 mm and A2 57 mm from where they are: the grid lands on
    itself, so only the names move, and only a test of the names can see it.
    """
    stand = demo_zeiss_microscope
    run_doc = tmp_path / "run.json"
    for well in ("B1", "D6", "A2"):
        drive = _run(
            stand,
            run_doc,
            "goto-well",
            f"well={well}",
            f"plate={PLATE}",
            f"orientation={orientation}",
        )
        assert drive["from_holder"] is True
        x_um, y_um = _truth(well)
        target = (x_um, y_um) if orientation == "not-turned" else (-x_um, -y_um)
        landed = (float(drive["x_um"]), float(drive["y_um"]))  # type: ignore[arg-type]
        assert math.dist(landed, target) < 1.0, well
        # The stand said its layout: the drive assumes none.
        assumed = cast("list[str]", drive["assumed"])
        assert not [line for line in assumed if line.startswith("rows taken")]


def test_the_demo_zeiss_camera_draws_the_plate_with_the_stands_layout(
    demo_zeiss_microscope: Microscope,
) -> None:
    """The sample under the camera is the one the tools fit (m3 §35 D10): a mirrored image of it would image the same, and only its names tell."""
    camera = cast("Any", demo_zeiss_microscope.require(Camera))
    drawn = camera._sample  # what the camera renders, not a sample built here
    for well in ("A1", "B1", "D6"):
        assert drawn.well_at(*_truth(well)) == well
