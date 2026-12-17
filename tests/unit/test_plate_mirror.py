"""A plate whose rows run toward +Y: the slot, the holder's estimate and the demo sample (m3 §35, #1037).

The Zeiss Observer 7's stage axes are mirrored against ``useq``'s layout: with A1 at the
back left its rows run toward +Y. The truth here is written by hand from the model of
m3 §35 D2, ``A1 + R(theta) (col * px, +row * py)``, never read from ``well_geometry``
(FM-124). A 24-well plate (4 x 6) and a tilt of 0.4 degrees: a mirror in place of a
turn, or swapped axes, misplaces a well (FM-73).
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
import useq

from smc.hardware.profile import SampleSection
from smc.plugins.slots import PlateResult, WallFrame, WallImages, WellFit, WellRef
from smc.plugins.slots.plate import (
    WellPassedOver,
    holder_estimate,
    plate_definition,
    reversed_row_well,
    turned_well,
    well_geometry,
)
from smc.testing.sample_stand import centred_a1_um, sample_of, sample_refs
from smc.testing.synthetic import PlateSample

PITCH_UM = 19_000.0
TILT_DEG = 0.4
A1_UM = (-50_000.0, -30_000.0)
ROWS, COLUMNS = 4, 6


def _by_hand(
    row: int, col: int, *, a1: tuple[float, float] = A1_UM, rotation: float = TILT_DEG
) -> tuple[float, float]:
    """A mirrored well's centre, from m3 §35 D2 written out: rows toward +Y."""
    angle = math.radians(rotation)
    dx, dy = col * PITCH_UM, row * PITCH_UM
    return (
        a1[0] + math.cos(angle) * dx - math.sin(angle) * dy,
        a1[1] + math.sin(angle) * dx + math.cos(angle) * dy,
    )


def _mirrored(**update: object) -> PlateResult:
    fields: dict[str, object] = {
        "plate": "24-well",
        "a1_center_xy_um": A1_UM,
        "rotation_deg": TILT_DEG,
        "method": "references",
        "residual_um": 0.5,
        "scale_error": 0.0,
        "n_refs": 2,
        "refs": (
            WellRef(well="C4", x_um=1.0, y_um=2.0),
            WellRef(well="C2", x_um=3.0, y_um=4.0),
        ),
        "mirrored": True,
    }
    fields.update(update)
    return PlateResult.model_validate(fields)


def _names() -> list[str]:
    return [
        str(n)
        for n in np.asarray(useq.WellPlate.from_str("24-well").all_well_names).ravel()
    ]


def test_a_mirrored_plate_puts_row_b_toward_plus_y_and_column_2_toward_plus_x() -> None:
    result = _mirrored()
    assert result.well_center_um("B1") == pytest.approx(_by_hand(1, 0), abs=1e-6)
    assert result.well_center_um("A2") == pytest.approx(_by_hand(0, 1), abs=1e-6)
    assert result.well_center_um("D6") == pytest.approx(_by_hand(3, 5), abs=1e-6)
    # The same plate not mirrored has row B on the other side of A1.
    plain = result.model_copy(update={"mirrored": False})
    assert plain.well_center_um("B1")[1] < A1_UM[1] < result.well_center_um("B1")[1]
    # The definition keeps its name and its X pitch; only Y's sign differs.
    definition = plate_definition("24-well", mirrored=True)
    assert definition.name == "24-well"
    assert definition.well_spacing == (19.0, -19.0)
    assert plate_definition("24-well", mirrored=False).well_spacing == (19.0, 19.0)


def test_a_mirrored_result_is_written_with_mirrored_and_one_that_is_not_without_the_key() -> (
    None
):
    # FM-107: an older smc refuses a key it does not know, so `False` is left out.
    assert "mirrored" not in _mirrored(mirrored=False).model_dump(mode="json")
    assert "mirrored" not in _mirrored(mirrored=False).model_dump()
    assert _mirrored().model_dump(mode="json")["mirrored"] is True
    # And it reads back as it was written.
    again = PlateResult.model_validate_json(_mirrored().model_dump_json())
    assert again.mirrored is True


def test_a_document_without_mirrored_reads_rows_toward_minus_y() -> None:
    written = _mirrored(mirrored=False).model_dump(mode="json")
    assert "mirrored" not in written
    read = PlateResult.model_validate(written)
    assert read.mirrored is False
    assert read.well_center_um("B1")[1] < A1_UM[1]


def test_a_mirrored_plan_round_trips_through_a_scan_plan_result() -> None:
    plan = _mirrored().to_plan(selected_wells=([1], [1]))
    text = plan.model_dump_json()
    assert '"well_spacing":[19.0,-19.0]' in text.replace(" ", "")
    back = useq.WellPlatePlan.model_validate(json.loads(text))
    assert well_geometry(back, "B2").center_um == pytest.approx(
        _by_hand(1, 1), abs=1e-6
    )


def test_turning_a_mirrored_plate_keeps_every_well_position_and_mirrored() -> None:
    result = _mirrored()
    turned = result.turned()
    assert turned.mirrored is True
    assert turned.orientation == "turned-180"
    for name in _names():
        assert turned.well_center_um(turned_well("24-well", name)) == pytest.approx(
            result.well_center_um(name), abs=1e-6
        ), name
    # Turned back, the fit's own numbers.
    back = turned.with_orientation("not-turned")
    assert back.a1_center_xy_um == pytest.approx(A1_UM, abs=1e-6)


def test_rows_reversed_keeps_every_position_and_renames_row_r_to_r_minus_1_minus_r() -> (
    None
):
    plain = _mirrored(mirrored=False)
    reversed_ = plain.rows_reversed()
    assert reversed_.mirrored is True
    assert reversed_.rotation_deg == plain.rotation_deg
    for name in _names():
        assert reversed_.well_center_um(reversed_row_well("24-well", name)) == (
            pytest.approx(plain.well_center_um(name), abs=1e-6)
        ), name
    # A1 is the old D1's place, and the result's well names are renamed.
    assert reversed_.a1_center_xy_um == pytest.approx(
        plain.well_center_um("D1"), abs=1e-6
    )
    assert [r.well for r in reversed_.refs] == ["B4", "B2"]
    assert reversed_.assumed[-1] == (
        "rows renamed after the survey (row r to R-1-r), as this stand's [holder] back "
        "and right say its rows run toward +Y; nothing measured again"
    )
    # Twice is the result back, the lines aside.
    twice = reversed_.rows_reversed()
    assert twice.mirrored is False
    assert twice.a1_center_xy_um == pytest.approx(plain.a1_center_xy_um, abs=1e-6)
    assert [r.well for r in twice.refs] == ["C4", "C2"]


def test_rows_reversed_renames_the_wells_of_the_walls() -> None:
    frame = WallFrame(side="+X", x_um=0.0, y_um=0.0, n_points=10, frames=1)
    walls = WallImages(
        objective=None,
        pixel_size_um=1.0,
        image_shape_px=(100, 100),
        search_um=100.0,
        wells=(
            WellFit(
                well="A3",
                recorded_xy_um=(0.0, 0.0),
                center_xy_um=(0.0, 0.0),
                diameter_um=15_600.0,
                size_error=0.0,
                rms_um=1.0,
                n_points=40,
                walls=(frame,),
            ),
        ),
        frames=4,
        folder=None,
        elapsed_s=1.0,
        chosen=True,
        passed_over=(WellPassedOver(well="B5", recorded_xy_um=(0.0, 0.0), why="x"),),
    )
    reversed_ = _mirrored(mirrored=False, walls=walls).rows_reversed()
    assert reversed_.walls is not None
    assert [f.well for f in reversed_.walls.wells] == ["D3"]
    assert [p.well for p in reversed_.walls.passed_over] == ["C5"]


def test_reversed_row_well_on_the_24_and_96_well() -> None:
    assert reversed_row_well("24-well", "b3") == "C3"
    assert reversed_row_well("24-well", "A1") == "D1"
    assert reversed_row_well("96-well", "A12") == "H12"
    with pytest.raises(ValueError, match="not on the 24-well plate"):
        reversed_row_well("24-well", "E1")


@pytest.mark.parametrize("orientation", ["not-turned", "turned-180"])
def test_holder_estimate_on_a_mirrored_stand_keeps_the_grid_centre_on_the_holder(
    orientation: str,
) -> None:
    centre = (400.0, -325.0)
    plan = holder_estimate("96-well", centre, orientation, mirrored=True)  # type: ignore[arg-type]
    xs = [p.x for p in plan.all_well_positions]
    ys = [p.y for p in plan.all_well_positions]
    assert sum(xs) / len(xs) == pytest.approx(centre[0], abs=1e-6)  # type: ignore[arg-type]
    assert sum(ys) / len(ys) == pytest.approx(centre[1], abs=1e-6)  # type: ignore[arg-type]
    sign = 1.0 if orientation == "not-turned" else -1.0
    # A1 at the centre minus (49 500, +31 500) not turned, plus it turned.
    assert plan.a1_center_xy == pytest.approx(
        (centre[0] - sign * 49_500.0, centre[1] - sign * 31_500.0), abs=1e-6
    )
    # Row B lies toward +Y of row A on a plate that is not turned.
    b1 = well_geometry(plan, "B1").center_um
    a1 = well_geometry(plan, "A1").center_um
    assert sign * (b1[1] - a1[1]) == pytest.approx(9000.0, abs=1e-6)


def test_a_plate_sample_draws_a_mirrored_plate() -> None:
    sample = PlateSample(
        plate_definition("24-well", mirrored=True),
        A1_UM,
        0.0,
        noise_std=0.0,
        texture_std=0.0,
    )
    b1_mirrored = (A1_UM[0], A1_UM[1] + PITCH_UM)
    b1_plain = (A1_UM[0], A1_UM[1] - PITCH_UM)
    assert sample.well_at(*b1_mirrored) == "B1"
    assert sample.well_at(*b1_plain) is None
    # The pixels agree with the names: a well's level at B1, plastic off the plate.
    frame = sample.render(*b1_mirrored, 0.0, shape=(8, 8), pixel_size_um=1.0)
    assert int(frame[4, 4]) == int(sample.well_level)
    frame = sample.render(*b1_plain, 0.0, shape=(8, 8), pixel_size_um=1.0)
    assert int(frame[4, 4]) == int(sample.plastic_level)


def test_centred_a1_on_a_mirrored_sample_is_toward_minus_y() -> None:
    assert centred_a1_um("24-well") == pytest.approx((-47_500.0, 28_500.0))
    assert centred_a1_um("24-well", mirrored=True) == pytest.approx(
        (-47_500.0, -28_500.0)
    )


def test_the_sample_refs_and_pixels_share_the_mirrored_plan() -> None:
    section = SampleSection(plate="24-well")
    refs = {r.well: (r.x_um, r.y_um) for r in sample_refs(section, mirrored=True)}
    sample = sample_of(section, mirrored=True)
    a1 = centred_a1_um("24-well", mirrored=True)
    assert refs["A1"] == pytest.approx(a1)
    assert refs["D1"] == pytest.approx((a1[0], a1[1] + 3 * PITCH_UM))
    for well, (x_um, y_um) in refs.items():
        assert sample.well_at(x_um, y_um) == well
