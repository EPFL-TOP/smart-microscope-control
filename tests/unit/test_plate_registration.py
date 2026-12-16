"""The pure part of plate registration: the fit, the wall arithmetic, the nearest well (m3 §5, #19).

Ported from ``nikon-control``'s ``tests/test_plate.py``. The ground truth is
always ``useq``'s own forward model (``WellPlatePlan.all_well_positions``),
never ``smc`` code: a test that used ``well_geometry`` as its oracle could not
catch a convention error that the fit and the geometry share (FM-124). The one
test plate that is not square, in wells or in pitch, is the only FM-73 check
there is: every registered plate has equal X and Y pitches and sizes.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Literal

import pytest
import useq
from hypothesis import given, settings
from hypothesis import strategies as st
from useq import _plate_registry

from smc.plugins.geometry import wrap_deg
from smc.plugins.plate_registration import algorithm
from smc.plugins.plate_registration.algorithm import (
    DIAMETER_TOLERANCE,
    GOOD_RESIDUAL_UM,
    REACH_MARGIN_UM,
    SCALE_TOLERANCE,
    calibrate,
    centre_from_walls,
    nearest_well,
    nominal_offsets,
    reachable_refs,
    suggested_refs,
    wall_position,
)
from smc.plugins.slots import PlateResult, WallTouch, WellRef, holder_estimate
from smc.plugins.slots.plate import plate_definition

ANISOTROPIC = "test-anisotropic-15"
PLATES = ("6-well", "12-well", "24-well", "48-well", "96-well", "384-well", "1536-well")


@pytest.fixture
def anisotropic(monkeypatch: pytest.MonkeyPatch) -> str:
    """A 3 x 5 plate with 12 mm by 7 mm pitches and 10 mm by 5 mm wells (FM-73)."""
    monkeypatch.setitem(
        _plate_registry._PLATE_REGISTRY,
        ANISOTROPIC,
        {
            "rows": 3,
            "columns": 5,
            "well_spacing": (12.0, 7.0),
            "well_size": (10.0, 5.0),
            "circular_wells": False,
            "name": ANISOTROPIC,
        },
    )
    return ANISOTROPIC


def _measure(
    plate: str,
    a1: tuple[float, float],
    rotation: float,
    well_names: Sequence[str],
) -> list[WellRef]:
    """Ground-truth stage positions from ``useq`` for a known plate placement."""
    plan = useq.WellPlatePlan(
        plate=useq.WellPlate.from_str(plate), a1_center_xy=a1, rotation=rotation
    )
    lookup = {str(p.name): p for p in plan.all_well_positions}
    return [
        WellRef(well=n, x_um=float(lookup[n].x), y_um=float(lookup[n].y))
        for n in well_names
    ]


def _result(
    plate: str, a1: tuple[float, float], rotation: float, *, method: str = "references"
) -> PlateResult:
    return PlateResult.model_validate(
        {
            "plate": plate,
            "a1_center_xy_um": a1,
            "rotation_deg": rotation,
            "method": method,
            "residual_um": None,
            "scale_error": None,
            "n_refs": 0,
        }
    )


def _touch(well: str, side: str, x: float, y: float) -> WallTouch:
    return WallTouch.model_validate({"well": well, "side": side, "x_um": x, "y_um": y})


# ---- nominal geometry ----------------------------------------------------


def test_nominal_offsets_match_the_plate_definition() -> None:
    off = nominal_offsets("96-well")
    assert off["A1"] == (0.0, 0.0)
    # 96-well spacing is 9 mm; stage units are µm
    assert off["A2"][0] == pytest.approx(9000.0)
    assert abs(off["B1"][1]) == pytest.approx(9000.0)
    assert len(off) == 96


def test_the_schema_exists_before_the_plate_is_located() -> None:
    """You have to point at A1 before you know where A1 is."""
    off = nominal_offsets("96-well")
    assert len(off) == 96
    assert off["A1"] == (0.0, 0.0)
    assert off["H12"] == pytest.approx((99000.0, -63000.0))


def test_nominal_offsets_use_each_axis_s_pitch(anisotropic: str) -> None:
    """B3 is two columns of 12 mm along, one row of 7 mm down: FM-73."""
    off = nominal_offsets(anisotropic)
    assert off["B3"] == pytest.approx((24000.0, -7000.0))
    assert len(off) == 15


def test_an_unknown_plate_is_useq_s_error_unchanged() -> None:
    with pytest.raises(ValueError, match="Unknown plate name 'nope'"):
        nominal_offsets("nope")


def test_suggested_refs_are_the_far_corners() -> None:
    assert suggested_refs("96-well") == ("A1", "A12", "H1")
    assert suggested_refs("384-well") == ("A1", "A24", "P1")


def test_a_single_well_plate_suggests_its_one_well_once() -> None:
    assert suggested_refs("coverslip-18mm-square") == ("A1",)


# ---- the corners of what the stage can reach (m5 §19, #512) ---------------

#: The Ti2-E's ``[safety] xy_soft_limits_um`` and ``[holder] plate_centre_xy_um``
#: (profiles/nikon-ti2.toml): a Greiner 24-well in its holder has A6 25 µm and D1
#: 500 µm outside this travel (measured 2026-11-16, m5 §19.1).
TI2E_LIMITS = ((-49000.0, 49000.0), (-29000.0, 29000.0))
TI2E_HOLDER_CENTRE = (400.0, -325.0)


def _in_the_holder(
    plate: str, orientation: Literal["not-turned", "turned-180"]
) -> useq.WellPlatePlan:
    return holder_estimate(plate, TI2E_HOLDER_CENTRE, orientation, mirrored=False)


def _pinned_at_the_origin(plate: str) -> useq.WellPlatePlan:
    """A1 at (0, 0), not turned: a plate whose every well is where the plate says."""
    return useq.WellPlatePlan(
        plate=useq.WellPlate.from_str(plate), a1_center_xy=(0.0, 0.0), rotation=0.0
    )


@pytest.mark.parametrize("orientation", ["not-turned", "turned-180"])
def test_reachable_refs_on_the_ti2e_are_the_corners_of_the_wells_inside_the_travel(
    orientation: Literal["not-turned", "turned-180"],
) -> None:
    """A turn renames the wells in place and keeps the block, so the rows are the same names."""
    assert reachable_refs(
        _in_the_holder("greiner-24-well", orientation), TI2E_LIMITS
    ) == (
        "B2",
        "B5",
        "C2",
    )
    assert reachable_refs(_in_the_holder("96-well", orientation), TI2E_LIMITS) == (
        "B2",
        "B11",
        "G2",
    )
    assert reachable_refs(_in_the_holder("384-well", orientation), TI2E_LIMITS) == (
        "C2",
        "C23",
        "N2",
    )


def test_the_margin_decides_which_wells_are_inside() -> None:
    """A1 of the Greiner is 775 µm inside in X and 150 µm in Y: 700 and 1 000 sit either side of it."""
    plan = _in_the_holder("greiner-24-well", "not-turned")
    assert reachable_refs(plan, TI2E_LIMITS, margin_um=700.0) == ("B1", "B5", "C1")
    assert reachable_refs(plan, TI2E_LIMITS) == ("B2", "B5", "C2")
    assert reachable_refs(plan, TI2E_LIMITS, margin_um=0.0) == ("A1", "A5", "C1")


def test_the_default_margin_is_a_thousand_micrometres() -> None:
    assert REACH_MARGIN_UM == 1000.0


def test_the_default_margin_is_the_one_that_ships() -> None:
    """A1 sits at (0, 0): 1 000 µm inside the first travel (reachable), 999 µm inside the second (not).

    A default that drifts to another margin between 0 and 5 000 µm would change one of the two.
    """
    plan = _pinned_at_the_origin("96-well")
    exactly = ((-1000.0, 1e6), (-1e6, 1000.0))
    one_short = ((-999.0, 1e6), (-1e6, 999.0))
    assert reachable_refs(plan, exactly) == ("A1", "A12", "H1")
    assert reachable_refs(plan, one_short) == ("B2", "B12", "H2")


@pytest.mark.parametrize(
    ("plate", "corners"),
    [
        ("96-well", ("A1", "A12", "H1")),
        ("384-well", ("A1", "A24", "P1")),
        ("1536-well", ("A1", "A48", "AF1")),
        ("6-well", ("A1", "A3", "B1")),
        ("greiner-24-well", ("A1", "A6", "D1")),
        ("coverslip-18mm-square", ("A1",)),
    ],
)
def test_a_travel_that_holds_the_plate_gives_the_plates_corners(
    plate: str, corners: tuple[str, ...]
) -> None:
    """A stand whose travel holds every well sees the list it had before (D1)."""
    huge = ((-1e6, 1e6), (-1e6, 1e6))
    assert reachable_refs(_pinned_at_the_origin(plate), huge) == corners
    assert reachable_refs(_pinned_at_the_origin(plate), huge) == suggested_refs(plate)


def test_the_edge_of_the_travel_counts_as_inside() -> None:
    """A1 sits at (0, 0), on the corner of the travel: a mutant that excludes the edge loses it."""
    limits = ((0.0, 1e6), (-1e6, 0.0))
    plan = _pinned_at_the_origin("96-well")
    assert reachable_refs(plan, limits, margin_um=0.0) == ("A1", "A12", "H1")
    # With the default margin A1's row and column leave: the travel's far sides are 1e6 away.
    assert reachable_refs(plan, limits) == ("B2", "B12", "H2")


def test_a_travel_that_holds_no_well_gives_nothing() -> None:
    assert (
        reachable_refs(_pinned_at_the_origin("96-well"), ((1e6, 2e6), (-1e6, 0.0)))
        == ()
    )


@pytest.mark.parametrize("margin_um", [-1.0, math.nan, math.inf, -math.inf])
def test_a_margin_that_is_not_a_distance_is_refused(margin_um: float) -> None:
    with pytest.raises(ValueError, match="margin_um must be finite and not negative"):
        reachable_refs(
            _pinned_at_the_origin("96-well"), TI2E_LIMITS, margin_um=margin_um
        )


@settings(max_examples=60, deadline=None)
@given(
    plate=st.sampled_from(
        ["6-well", "greiner-24-well", "96-well", "coverslip-18mm-square"]
    ),
    a1=st.tuples(
        st.floats(min_value=-60000.0, max_value=60000.0),
        st.floats(min_value=-60000.0, max_value=60000.0),
    ),
    x_low=st.floats(min_value=-120000.0, max_value=0.0),
    x_span=st.floats(min_value=0.0, max_value=240000.0),
    y_low=st.floats(min_value=-120000.0, max_value=0.0),
    y_span=st.floats(min_value=0.0, max_value=240000.0),
    margin_um=st.floats(min_value=0.0, max_value=5000.0),
)
def test_reachable_refs_lie_inside_the_limits(
    plate: str,
    a1: tuple[float, float],
    x_low: float,
    x_span: float,
    y_low: float,
    y_span: float,
    margin_um: float,
) -> None:
    limits = ((x_low, x_low + x_span), (y_low, y_low + y_span))
    plan = useq.WellPlatePlan(
        plate=useq.WellPlate.from_str(plate), a1_center_xy=a1, rotation=0.0
    )
    centres = {str(p.name): (float(p.x), float(p.y)) for p in plan.all_well_positions}  # type: ignore[arg-type]

    def inside(x: float, y: float) -> bool:
        return (
            limits[0][0] + margin_um <= x <= limits[0][1] - margin_um
            and limits[1][0] + margin_um <= y <= limits[1][1] - margin_um
        )

    refs = reachable_refs(plan, limits, margin_um=margin_um)
    assert 0 <= len(refs) <= 3
    assert len(set(refs)) == len(refs)
    for name in refs:
        assert name in centres
        assert inside(*centres[name])
    assert bool(refs) == any(inside(x, y) for x, y in centres.values())


# ---- round trips ---------------------------------------------------------


@pytest.mark.parametrize(
    ("a1", "rot"),
    [
        ((0.0, 0.0), 0.0),
        ((1234.5, -6789.0), 0.0),
        ((1000.0, 2000.0), 2.0),
        ((-500.0, 400.0), -3.75),
        ((10.0, 20.0), 9.5),
    ],
)
def test_recovers_a_known_placement(a1: tuple[float, float], rot: float) -> None:
    refs = _measure("96-well", a1, rot, ["A1", "A12", "H1"])
    cal = calibrate("96-well", refs)
    assert cal.a1_center_xy_um[0] == pytest.approx(a1[0], abs=1e-6)
    assert cal.a1_center_xy_um[1] == pytest.approx(a1[1], abs=1e-6)
    assert cal.rotation_deg == pytest.approx(rot, abs=1e-9)
    assert cal.residual_um is not None
    assert cal.residual_um < 1e-6


def test_two_wells_are_enough_for_rotation() -> None:
    refs = _measure("96-well", (300.0, -200.0), 1.5, ["A1", "H12"])
    cal = calibrate("96-well", refs)
    assert cal.rotation_deg == pytest.approx(1.5, abs=1e-9)
    assert cal.method == "references"


def test_one_well_fixes_position_and_assumes_no_rotation() -> None:
    refs = _measure("96-well", (777.0, 888.0), 0.0, ["A1"])
    cal = calibrate("96-well", refs)
    assert cal.a1_center_xy_um == pytest.approx((777.0, 888.0))
    assert cal.rotation_deg == 0.0
    assert cal.method == "seed"
    assert cal.residual_um is None
    assert cal.scale_error is None
    assert cal.assumed == (
        "one reference well (A1): rotation 0° assumed from the declared orientation (not-turned), not measured",
    )


def test_one_well_that_is_not_a1_still_locates_the_plate() -> None:
    refs = _measure("96-well", (1000.0, 2000.0), 0.0, ["D6"])
    cal = calibrate("96-well", refs)
    assert cal.a1_center_xy_um[0] == pytest.approx(1000.0, abs=1e-6)
    assert cal.a1_center_xy_um[1] == pytest.approx(2000.0, abs=1e-6)


def test_calibration_feeds_straight_into_a_plan() -> None:
    refs = _measure("96-well", (1500.0, -900.0), 3.0, ["A1", "A12", "H1"])
    plan = calibrate("96-well", refs).to_plan(selected_wells=((0, 7), (0, 11)))
    got = {
        str(n): (p.x, p.y)
        for n, p in zip(
            plan.selected_well_names, plan.selected_well_positions, strict=True
        )
    }
    want = {
        r.well: (r.x_um, r.y_um)
        for r in _measure("96-well", (1500.0, -900.0), 3.0, ["A1", "H12"])
    }
    assert set(got) == set(want)
    for name, (x, y) in want.items():
        assert got[name][0] == pytest.approx(x, abs=1e-6)
        assert got[name][1] == pytest.approx(y, abs=1e-6)


@pytest.mark.parametrize("plate", ["6-well", "24-well", "96-well", "384-well"])
def test_works_across_plate_formats(plate: str) -> None:
    corners = suggested_refs(plate)
    refs = _measure(plate, (250.0, 125.0), -1.25, corners)
    cal = calibrate(plate, refs)
    assert cal.a1_center_xy_um[0] == pytest.approx(250.0, abs=1e-6)
    assert cal.rotation_deg == pytest.approx(-1.25, abs=1e-9)


# ---- noise and guards ----------------------------------------------------


def test_averages_out_centring_error() -> None:
    """Hand-centring is imprecise; extra wells should reduce the error, and
    the residual should report roughly how bad the centring was."""
    refs = _measure("96-well", (0.0, 0.0), 0.0, ["A1", "A12", "H1", "H12"])
    jitter = [(12.0, -9.0), (-11.0, 8.0), (9.0, 10.0), (-10.0, -9.0)]
    noisy = [
        WellRef(well=r.well, x_um=r.x_um + dx, y_um=r.y_um + dy)
        for r, (dx, dy) in zip(refs, jitter, strict=True)
    ]
    cal = calibrate("96-well", noisy)
    assert abs(cal.a1_center_xy_um[0]) < 15
    assert abs(cal.a1_center_xy_um[1]) < 15
    assert abs(cal.rotation_deg) < 0.05
    assert cal.residual_um is not None
    assert 0 < cal.residual_um < 40  # reports the centring error honestly


@pytest.mark.parametrize(
    ("misplaced", "expected_um"),
    [("A1", 436.14), ("A12", 445.88), ("H1", 348.10)],
)
def test_the_residual_is_the_worst_reference_whichever_it_is(
    misplaced: str, expected_um: float
) -> None:
    """700 µm off in X on one of three references: the first, a middle one or the last.

    The expected values are what the fit measured when this was written (the
    last is the plan's 348.1); the other check reads the result only, and
    holds for any reference being the worst (FM-43).
    """
    truth = {"A1": (0.0, 0.0), "A12": (99000.0, 0.0), "H1": (0.0, -63000.0)}
    refs = [
        WellRef(
            well=name,
            x_um=x + (700.0 if name == misplaced else 0.0),
            y_um=y,
        )
        for name, (x, y) in truth.items()
    ]
    cal = calibrate("96-well", refs)
    assert cal.residual_um == pytest.approx(expected_um, abs=0.01)
    assert cal.residual_um == max(
        math.dist(cal.well_center_um(r.well), (r.x_um, r.y_um)) for r in cal.refs
    )


def test_a_seed_keeps_its_reference_as_a_normalised_well() -> None:
    cal = calibrate("96-well", [WellRef(well="d 06", x_um=5.0, y_um=6.0)])
    assert cal.refs == (WellRef(well="D6", x_um=5.0, y_um=6.0),)
    assert cal.n_refs == 1


def test_every_well_is_checked_to_be_on_the_plate_before_a_repeat() -> None:
    refs = [
        WellRef(well="A1", x_um=0.0, y_um=0.0),
        WellRef(well="a1", x_um=1.0, y_um=1.0),
        WellRef(well="Z99", x_um=2.0, y_um=2.0),
    ]
    with pytest.raises(ValueError, match=re.escape("well 'Z99' is not on the 96-well")):
        calibrate("96-well", refs)


def test_wrong_plate_type_is_refused_not_silently_fitted() -> None:
    """Measuring a 96-well plate but saying 384-well doubles every spacing:
    the fit would 'succeed' and put every position badly off."""
    refs = _measure("96-well", (0.0, 0.0), 0.0, ["A1", "A12", "H1"])
    with pytest.raises(
        ValueError, match=re.escape("off the 384-well definition by +100.0%")
    ):
        calibrate("384-well", refs)


def test_misidentified_well_is_refused() -> None:
    refs = _measure("96-well", (0.0, 0.0), 0.0, ["A1", "A12"])
    # user thought the second well was A6 when it was really A12
    bad = [refs[0], WellRef(well="A6", x_um=refs[1].x_um, y_um=refs[1].y_um)]
    with pytest.raises(
        ValueError, match=re.escape("off the 96-well definition by +120.0%")
    ):
        calibrate("96-well", bad)


def test_small_scale_error_is_tolerated_and_reported() -> None:
    refs = _measure("96-well", (0.0, 0.0), 0.0, ["A1", "A12"])
    stretched = [
        refs[0],
        WellRef(well=refs[1].well, x_um=refs[1].x_um * 1.005, y_um=refs[1].y_um),
    ]
    cal = calibrate("96-well", stretched)
    assert cal.scale_error is not None
    assert cal.scale_error == pytest.approx(0.005)
    assert 0 < cal.scale_error < SCALE_TOLERANCE


def test_the_scale_is_signed_and_read_on_the_longest_baseline() -> None:
    """A12 is 99 mm from A1, A2 is 9 mm: only the long pair says -1 %."""
    refs = _measure("96-well", (0.0, 0.0), 0.0, ["A1", "A2", "A12"])
    shrunk = [
        refs[0],
        refs[1],
        WellRef(well="A12", x_um=refs[2].x_um * 0.99, y_um=refs[2].y_um),
    ]
    cal = calibrate("96-well", shrunk)
    assert cal.scale_error == pytest.approx(-0.01)


@pytest.mark.parametrize(
    ("factor", "accepted"),
    [(1.015, True), (0.985, True), (1.025, False), (0.975, False)],
)
def test_the_scale_tolerance_is_two_percent(factor: float, accepted: bool) -> None:
    refs = _measure("96-well", (0.0, 0.0), 0.0, ["A1", "A12"])
    stretched = [
        refs[0],
        WellRef(well="A12", x_um=refs[1].x_um * factor, y_um=refs[1].y_um),
    ]
    if accepted:
        assert calibrate("96-well", stretched).scale_error == pytest.approx(factor - 1)
    else:
        with pytest.raises(ValueError, match="off the 96-well definition by"):
            calibrate("96-well", stretched)


def test_the_first_of_two_equally_long_baselines_sets_the_scale() -> None:
    """A1-B2 and A2-B1 are both the 12.7 mm diagonal; B2 is 1 % long, so only the first pair says so."""
    refs = [
        WellRef(well="A1", x_um=0.0, y_um=0.0),
        WellRef(well="A2", x_um=9000.0, y_um=0.0),
        WellRef(well="B1", x_um=0.0, y_um=-9000.0),
        WellRef(well="B2", x_um=9090.0, y_um=-9090.0),
    ]
    assert calibrate("96-well", refs).scale_error == pytest.approx(0.01, abs=1e-9)


def test_the_scale_is_checked_before_the_rotation() -> None:
    """A1 and a well at twice B1's distance, along X: 90° and +100 %: the scale is the cause named."""
    refs = [
        WellRef(well="A1", x_um=0.0, y_um=0.0),
        WellRef(well="B1", x_um=18000.0, y_um=0.0),
    ]
    with pytest.raises(
        ValueError, match=re.escape("off the 96-well definition by +100.0%")
    ):
        calibrate("96-well", refs)


def test_unknown_well_name_is_rejected() -> None:
    with pytest.raises(
        ValueError, match=re.escape("well 'Z99' is not on the 96-well plate")
    ):
        calibrate("96-well", [WellRef(well="Z99", x_um=0.0, y_um=0.0)])


def test_an_unknown_well_is_named_as_typed() -> None:
    refs = [
        WellRef(well="A1", x_um=0.0, y_um=0.0),
        WellRef(well="z 99", x_um=1.0, y_um=1.0),
    ]
    with pytest.raises(
        ValueError, match=re.escape("well 'z 99' is not on the 96-well plate")
    ):
        calibrate("96-well", refs)


@pytest.mark.parametrize("again", ["a1", "A01", " A1 "])
def test_duplicate_reference_is_rejected(again: str) -> None:
    refs = [
        WellRef(well="A1", x_um=0.0, y_um=0.0),
        WellRef(well=again, x_um=5.0, y_um=5.0),
    ]
    with pytest.raises(ValueError, match="well A1 given twice"):
        calibrate("96-well", refs)


def test_empty_refs_rejected() -> None:
    with pytest.raises(ValueError, match="need at least one reference well"):
        calibrate("96-well", [])


def test_well_names_are_case_insensitive() -> None:
    cal = calibrate("96-well", [WellRef(well="a1", x_um=100.0, y_um=200.0)])
    assert cal.a1_center_xy_um == pytest.approx((100.0, 200.0))


def test_the_result_names_its_method_and_references() -> None:
    truth = _measure("96-well", (1000.0, 2000.0), 2.0, ["A1", "A12", "H1"])
    typed = ["a1", "A 12", "h01"]
    refs = [
        WellRef(well=name, x_um=t.x_um, y_um=t.y_um)
        for name, t in zip(typed, truth, strict=True)
    ]
    cal = calibrate("96-well", refs)
    assert cal.plate == "96-well"
    assert cal.method == "references"
    assert cal.n_refs == 3
    assert [r.well for r in cal.refs] == ["A1", "A12", "H1"]
    assert [(r.x_um, r.y_um) for r in cal.refs] == [(r.x_um, r.y_um) for r in refs]
    assert cal.assumed == ()


# ---- the rotation bound --------------------------------------------------


def test_two_references_the_same_distance_apart_cannot_turn_the_plate() -> None:
    """A1 and A2 typed as B1: a rigid fit turns 90° with no residual (FM-121).

    Neither the scale check nor the residual can see it, so the rotation has
    its own bound; with the bound lifted the fit is exact, which says why.
    """
    refs = [
        WellRef(well="A1", x_um=0.0, y_um=0.0),
        WellRef(well="B1", x_um=9000.0, y_um=0.0),
    ]
    with pytest.raises(ValueError, match="beyond ±10°"):
        calibrate("96-well", refs)
    cal = calibrate("96-well", refs, max_rotation_deg=180.0)
    assert cal.rotation_deg == pytest.approx(90.0, abs=1e-9)
    assert cal.residual_um is not None
    assert cal.residual_um < 1e-6
    assert cal.scale_error == pytest.approx(0.0, abs=1e-12)


def test_a_rotation_beyond_the_bound_is_refused_unless_allowed() -> None:
    refs = _measure("96-well", (10.0, 20.0), 17.5, ["A1", "A12", "H1"])
    with pytest.raises(
        ValueError, match=re.escape("the fit turns the plate by 17.5°, beyond ±10°")
    ):
        calibrate("96-well", refs)
    cal = calibrate("96-well", refs, max_rotation_deg=20.0)
    assert cal.rotation_deg == pytest.approx(17.5, abs=1e-9)
    assert cal.a1_center_xy_um == pytest.approx((10.0, 20.0), abs=1e-6)


def test_the_bound_is_on_the_size_of_the_rotation_not_its_sign() -> None:
    refs = _measure("96-well", (0.0, 0.0), -17.5, ["A1", "A12", "H1"])
    with pytest.raises(ValueError, match=re.escape("turns the plate by -17.5°")):
        calibrate("96-well", refs)
    cal = calibrate("96-well", refs, max_rotation_deg=20.0)
    assert cal.rotation_deg == pytest.approx(-17.5, abs=1e-9)


def test_a_rotation_just_inside_the_bound_is_accepted() -> None:
    refs = _measure("96-well", (0.0, 0.0), 9.9, ["A1", "A12", "H1"])
    assert calibrate("96-well", refs).rotation_deg == pytest.approx(9.9, abs=1e-9)


# ---- the lab's Greiner 24-well plate (m3 §22, #400) -------------------------

#: Session 3's hand centres of the Ti2-E's Greiner plate (2026-11-10, #405), µm.
SESSION_3_CENTRES = (
    ("B3", 10003.0, -10051.0),
    ("B5", -28982.0, -9919.0),
    ("C3", 10031.0, 9375.0),
)


def test_centres_at_the_greiner_pitch_fit_its_plate_and_not_24_well() -> None:
    """19.45 mm against useq's 19.0: the scale check refuses ``24-well`` and the lab plate fits."""
    refs = _measure("greiner-24-well", (5000.0, -3000.0), 0.3, ["A1", "A6", "D1"])

    cal = calibrate("greiner-24-well", refs)

    assert cal.rotation_deg == pytest.approx(0.3, abs=1e-6)
    assert cal.residual_um is not None
    assert cal.residual_um < 1.0
    with pytest.raises(
        ValueError,
        match=re.escape(
            "the measured well spacing is off the 24-well definition by +2.4%"
        ),
    ):
        calibrate("24-well", refs)


def test_session_3s_hand_centres_fit_the_greiner_plate_once_turned_180_degrees() -> (
    None
):
    """The plate lay turned 180° in its holder (#414): negated, its centres fit the lab plate."""
    refs = [WellRef(well=w, x_um=-x, y_um=-y) for w, x, y in SESSION_3_CENTRES]

    cal = calibrate("greiner-24-well", refs)

    assert abs(cal.rotation_deg) < 1.0  # measured -0.21°
    assert cal.residual_um is not None
    assert cal.residual_um < 100.0  # plate-walls' max_residual_um; measured 44.5
    assert cal.scale_error is not None
    assert abs(cal.scale_error) < 0.02  # measured +0.0007


#: ``plate-walls``' centres at the 10x on B2, B5 and C3 of the Ti2-E's Greiner SensoPlate
#: (session 5, 2026-11-17, #198; #541): the registration came within 10 µm of its bound.
SESSION_5_CENTRES = (
    ("B2", 29601.8, -9936.3),
    ("B5", -28924.5, -9968.3),
    ("C3", 10056.7, 9544.1),
)


def test_session_5s_centres_fit_the_makers_pitch_at_under_a_quarter_of_the_residual() -> (
    None
):
    """19.5 mm (the maker's) leaves 19.6 µm where 19.45 mm left 90.7 of the 100 µm bound (#541).

    The plate lay turned 180° in its holder (A1 at the back left, #540), so the
    centres are registered as ``turned-180``: the fit then reads -179.96° either way.
    """
    refs = [WellRef(well=w, x_um=x, y_um=y) for w, x, y in SESSION_5_CENTRES]

    maker = calibrate("greiner-662892-24-well", refs, orientation="turned-180")
    measured = calibrate("greiner-24-well", refs, orientation="turned-180")

    assert maker.residual_um == pytest.approx(19.55, abs=0.1)
    assert maker.scale_error is not None
    assert abs(maker.scale_error) < 0.001  # measured +0.00045
    assert abs(wrap_deg(maker.rotation_deg - 180.0)) < 0.1  # measured 0.04
    # The stand's own number: close to the bound, which is what #541 fixes.
    assert measured.residual_um == pytest.approx(90.67, abs=0.1)
    assert measured.residual_um is not None
    assert maker.residual_um is not None
    assert measured.residual_um > 4 * maker.residual_um


def test_session_3s_hand_centres_as_measured_are_refused_as_turned_180_degrees() -> (
    None
):
    """As read at the stand the fit turns the plate 179.8°; #414 changes this refusal."""
    refs = [WellRef(well=w, x_um=x, y_um=y) for w, x, y in SESSION_3_CENTRES]

    with pytest.raises(ValueError, match=re.escape("turns the plate by 179.8°")):
        calibrate("greiner-24-well", refs)


def test_session_3_centres_register_when_declared_turned() -> None:
    """As read at the stand, declared turned 180° (m3 §24.1: 179.789°, 44.53 µm)."""
    refs = [WellRef(well=w, x_um=x, y_um=y) for w, x, y in SESSION_3_CENTRES]

    cal = calibrate("greiner-24-well", refs, orientation="turned-180")

    assert cal.orientation == "turned-180"
    assert abs(wrap_deg(cal.rotation_deg - 179.79)) < 0.5
    assert cal.residual_um is not None
    assert cal.residual_um < 100.0
    assert cal.residual_um == pytest.approx(44.53, abs=0.01)
    assert [r.well for r in cal.refs] == ["B3", "B5", "C3"]
    # The printed B3 is where the operator centred it, within the residual.
    assert math.dist(cal.well_center_um("B3"), (10003.0, -10051.0)) < 100.0


def test_session_3_centres_declared_not_turned_are_refused_as_turned() -> None:
    refs = [WellRef(well=w, x_um=x, y_um=y) for w, x, y in SESSION_3_CENTRES]

    with pytest.raises(ValueError, match="the fit turns the plate") as raised:
        calibrate("greiner-24-well", refs)

    assert str(raised.value) == (
        "the fit turns the plate by 179.8°: it lies turned 180° from the declared "
        "orientation (not-turned), or two reference wells are swapped; if A1 is at "
        "the other corner, declare orientation=turned-180, else check the well names"
    )


@pytest.mark.parametrize("tilt", [0.3, -0.3])
def test_a_turned_plate_registers_where_useq_puts_it(tilt: float) -> None:
    """24-well (4 x 6, not square) turned 180° and tilted: A1, rotation and names (FM-73)."""
    a1 = (48000.0, -29000.0)
    refs = _measure("24-well", a1, 180.0 + tilt, ["A1", "A6", "D1"])

    cal = calibrate("24-well", refs, orientation="turned-180")

    assert cal.a1_center_xy_um == pytest.approx(a1, abs=1e-6)
    assert wrap_deg(cal.rotation_deg - (180.0 + tilt)) == pytest.approx(0.0, abs=1e-9)
    for ref in _measure("24-well", a1, 180.0 + tilt, ["B3", "D6"]):
        assert cal.well_center_um(ref.well) == pytest.approx(
            (ref.x_um, ref.y_um), abs=1e-6
        )


@pytest.mark.parametrize("tilt", [17.5, -17.5])
def test_a_turned_fit_beyond_the_tilt_bound_keeps_the_misnamed_well_refusal(
    tilt: float,
) -> None:
    refs = _measure("96-well", (10.0, 20.0), 180.0 + tilt, ["A1", "A12", "H1"])

    with pytest.raises(ValueError, match="the fit turns the plate") as raised:
        calibrate("96-well", refs, orientation="turned-180")

    assert str(raised.value) == (
        f"the fit turns the plate by {tilt:.1f}° from turned-180, beyond ±10°: a "
        "reference well is misidentified (two references the same distance apart "
        "fit either way)"
    )
    cal = calibrate("96-well", refs, orientation="turned-180", max_rotation_deg=20.0)
    assert wrap_deg(cal.rotation_deg - 180.0) == pytest.approx(tilt, abs=1e-9)


@pytest.mark.parametrize(
    ("orientation", "rotation", "other"),
    [("not-turned", 0.0, "turned-180"), ("turned-180", 180.0, "not-turned")],
)
def test_two_swapped_references_are_refused_with_the_turned_text(
    orientation: Literal["not-turned", "turned-180"], rotation: float, other: str
) -> None:
    """Two references exchanged fit at 180° exactly: the refusal names the swap too."""
    b3, b5 = _measure("24-well", (1000.0, -2000.0), rotation, ["B3", "B5"])
    swapped = [
        WellRef(well="B3", x_um=b5.x_um, y_um=b5.y_um),
        WellRef(well="B5", x_um=b3.x_um, y_um=b3.y_um),
    ]

    with pytest.raises(ValueError, match="the fit turns the plate by") as raised:
        calibrate("24-well", swapped, orientation=orientation)

    text = str(raised.value)
    assert f"from the declared orientation ({orientation})" in text
    assert "or two reference wells are swapped" in text
    assert f"declare orientation={other}, else check the well names" in text


@pytest.mark.parametrize(("tilt", "shown"), [(0.2, "-179.8"), (-0.2, "179.8")])
def test_a_turned_plate_tilted_either_way_is_refused_as_turned(
    tilt: float, shown: str
) -> None:
    """``atan2`` reads a turned plate as -179.8° as often as 179.8°: both are turned (m3 §24)."""
    refs = _measure("24-well", (48000.0, -29000.0), 180.0 + tilt, ["A1", "A6", "D1"])

    with pytest.raises(ValueError, match="the fit turns the plate") as raised:
        calibrate("24-well", refs)

    assert str(raised.value) == (
        f"the fit turns the plate by {shown}°: it lies turned 180° from the declared "
        "orientation (not-turned), or two reference wells are swapped; if A1 is at "
        "the other corner, declare orientation=turned-180, else check the well names"
    )


def test_a_fit_beyond_the_bound_of_both_orientations_is_a_misnamed_well() -> None:
    """17.5° from turned, 162.5° from not turned: neither, so a well is misnamed."""
    refs = _measure("96-well", (10.0, 20.0), 197.5, ["A1", "A12", "H1"])

    with pytest.raises(ValueError, match="the fit turns the plate") as raised:
        calibrate("96-well", refs)

    assert str(raised.value) == (
        "the fit turns the plate by -162.5°, beyond ±10°: a reference well is "
        "misidentified (two references the same distance apart fit either way)"
    )


@pytest.mark.parametrize("orientation", ["not-turned", "turned-180"])
def test_a_tilt_on_the_bound_is_accepted(
    orientation: Literal["not-turned", "turned-180"],
) -> None:
    turn = 180.0 if orientation == "turned-180" else 0.0
    refs = _measure("96-well", (10.0, 20.0), turn + 7.5, ["A1", "A12", "H1"])
    tilt = abs(
        wrap_deg(
            calibrate(
                "96-well", refs, orientation=orientation, max_rotation_deg=20.0
            ).rotation_deg
            - turn
        )
    )

    cal = calibrate("96-well", refs, orientation=orientation, max_rotation_deg=tilt)

    assert cal.orientation == orientation


def test_a_seed_on_a_turned_plate_places_a1_at_the_far_corner() -> None:
    """One well, declared turned: A1 lies on the stage's +X -Y side of B3, as in useq's plan."""
    b3 = (10003.0, -10051.0)

    seed = calibrate(
        "24-well",
        [WellRef(well="b3", x_um=b3[0], y_um=b3[1])],
        orientation="turned-180",
    )

    # B3 is 2 columns and 1 row from A1: turned, A1 is 2 pitches towards +X and one
    # towards -Y of it (19 mm), where a plate not turned has it towards -X +Y.
    assert seed.a1_center_xy_um == pytest.approx((b3[0] + 38000.0, b3[1] - 19000.0))
    assert seed.rotation_deg == 180.0
    assert seed.orientation == "turned-180"
    assert seed.method == "seed"
    truth = useq.WellPlatePlan(
        plate="24-well", a1_center_xy=seed.a1_center_xy_um, rotation=180.0
    )
    lookup = {str(p.name): (p.x, p.y) for p in truth.all_well_positions}
    assert lookup["B3"] == pytest.approx(b3, abs=1e-6)
    assert seed.assumed == (
        "one reference well (B3): rotation 180° assumed from the declared "
        "orientation (turned-180), not measured",
    )


def test_three_hand_centred_wells_of_the_lab_plate_fit_it() -> None:
    """One centre by eye in each of three wells fits the plate and checks itself (m5 §15 D7, #410).

    The plate lies where the Ti2-E's ``[holder]`` puts it (A1 at (-48 225, 28 850) µm) and
    each centre is off by what an operator's eye gives, a hundred µm or so, which a well
    15.6 mm wide at the 10x does not let one judge. The three fit each other: the worst
    residual is the 121.6 µm measured at the design, a rotation of 0.10° the plate does not
    have, and A1 within 55 µm of where it is, all below the 300 µm that refuses a fit.
    """
    a1 = (-48225.0, 28850.0)
    truth = _measure("greiner-24-well", a1, 0.0, ["B3", "B5", "C3"])
    errors = {"B3": (100.0, -60.0), "B5": (-80.0, 90.0), "C3": (50.0, 110.0)}
    refs = [
        WellRef(
            well=r.well,
            x_um=r.x_um + errors[r.well][0],
            y_um=r.y_um + errors[r.well][1],
        )
        for r in truth
    ]

    cal = calibrate("greiner-24-well", refs)

    assert cal.residual_um == pytest.approx(121.6, abs=0.5)
    assert cal.residual_um is not None
    assert cal.residual_um < GOOD_RESIDUAL_UM
    assert cal.rotation_deg == pytest.approx(0.10, abs=0.02)
    assert math.dist(cal.a1_center_xy_um, a1) < 55.0


# ---- the round trip against useq's forward model -------------------------

_NAMES = {plate: tuple(nominal_offsets(plate)) for plate in PLATES}


@st.composite
def _placements(
    draw: st.DrawFn,
) -> tuple[str, tuple[float, float], float, list[str], list[tuple[float, float]]]:
    plate = draw(st.sampled_from(PLATES))
    names = draw(
        st.lists(st.sampled_from(_NAMES[plate]), min_size=1, max_size=4, unique=True)
    )
    a1 = (
        draw(st.floats(-50_000.0, 50_000.0)),
        draw(st.floats(-50_000.0, 50_000.0)),
    )
    # Within ±8°, not ±10°: a fit of a draw near 10° with jitter on a short baseline
    # lands beyond the bound and is (rightly) refused.
    rotation = draw(st.floats(-8.0, 8.0))
    jitter = draw(
        st.lists(
            st.tuples(st.floats(-12.0, 12.0), st.floats(-12.0, 12.0)),
            min_size=len(names),
            max_size=len(names),
        )
    )
    return plate, a1, rotation, names, jitter


@settings(max_examples=200, deadline=None)
@given(_placements())
def test_calibration_round_trips_through_useqs_forward_model(
    placement: tuple[
        str, tuple[float, float], float, list[str], list[tuple[float, float]]
    ],
) -> None:
    plate, a1, rotation, names, jitter = placement
    truth = _measure(plate, a1, rotation, names)
    refs = [
        WellRef(well=t.well, x_um=t.x_um + dx, y_um=t.y_um + dy)
        for t, (dx, dy) in zip(truth, jitter, strict=True)
    ]
    cal = calibrate(plate, refs)
    count = len(refs)
    worst = max(math.hypot(dx, dy) for dx, dy in jitter)
    if count == 1:
        assert cal.method == "seed"
        x, y = cal.well_center_um(refs[0].well)
        assert math.dist((x, y), (refs[0].x_um, refs[0].y_um)) < 1e-6
        return
    assert cal.residual_um is not None
    assert cal.residual_um <= math.sqrt(count) * worst + 1e-6
    for t in truth:
        fitted = cal.well_center_um(t.well)
        assert (
            math.dist(fitted, (t.x_um, t.y_um)) <= (math.sqrt(count) + 1) * worst + 1e-6
        )


# ------------------------------------------ finding a centre you cannot see


def test_opposite_walls_give_the_centre_with_no_diameter_assumed() -> None:
    """At 40x a well is not visible: the field is ~333 µm, the well 6400.

    So the centre is never eyeballed: touch one wall, touch the opposite
    one, take the midpoint.
    """
    e = centre_from_walls(
        "96-well",
        "A1",
        [
            _touch("A1", "-X", 1000 - 3200, 0),
            _touch("A1", "+X", 1000 + 3200, 0),
            _touch("A1", "-Y", 0, 2000 - 3200),
            _touch("A1", "+Y", 0, 2000 + 3200),
        ],
    )
    assert (e.x_um, e.y_um) == pytest.approx((1000.0, 2000.0))
    assert e.measured_width_um == pytest.approx(6400.0)
    assert e.measured_height_um == pytest.approx(6400.0)
    assert e.assumed_axes == ()
    assert e.well == "A1"


def test_a_single_wall_per_axis_uses_the_nominal_half_size() -> None:
    e = centre_from_walls(
        "96-well",
        "a1",
        [_touch("A1", "-X", -2200, 0), _touch("a1", "-Y", 0, -1200)],
    )
    assert (e.x_um, e.y_um) == pytest.approx((1000.0, 2000.0))
    assert e.assumed_axes == ("x", "y")
    assert e.measured_width_um is None
    assert e.measured_height_um is None
    assert e.well == "A1"


@pytest.mark.parametrize(
    ("side", "x", "y", "expected"),
    [
        ("-X", 100.0, 0.0, (3300.0, 0.0)),
        ("+X", 100.0, 0.0, (-3100.0, 0.0)),
    ],
)
def test_one_x_wall_is_a_half_size_from_the_centre(
    side: str, x: float, y: float, expected: tuple[float, float]
) -> None:
    e = centre_from_walls(
        "96-well", "A1", [_touch("A1", side, x, y), _touch("A1", "+Y", 0.0, 0.0)]
    )
    assert e.x_um == pytest.approx(expected[0])
    assert e.y_um == pytest.approx(-3200.0)  # the +Y wall: the centre is below it
    assert e.assumed_axes == ("x", "y")


def test_a_single_wall_is_in_stage_units() -> None:
    """useq holds sizes in mm: a 384-well well is 3400 µm, so half is 1700."""
    e = centre_from_walls(
        "384-well",
        "A1",
        [_touch("A1", "-X", 0.0, 0.0), _touch("A1", "-Y", 0.0, 0.0)],
    )
    assert (e.x_um, e.y_um) == pytest.approx((1700.0, 1700.0))


def test_wall_touches_read_each_axis_from_its_own_coordinate(anisotropic: str) -> None:
    """A touch's other coordinate is never read, and each axis has its own size (FM-73)."""
    cx, cy = 24000.0 + 500.0, -7000.0 + 300.0  # B3, a little off the nominal
    far = 1e6
    pair = centre_from_walls(
        anisotropic,
        "B3",
        [
            _touch("B3", "-X", cx - 5000.0, far),
            _touch("B3", "+X", cx + 5000.0, -far),
            _touch("B3", "-Y", far, cy - 2500.0),
            _touch("B3", "+Y", -far, cy + 2500.0),
        ],
    )
    assert (pair.x_um, pair.y_um) == pytest.approx((cx, cy))
    assert pair.measured_width_um == pytest.approx(10000.0)
    assert pair.measured_height_um == pytest.approx(5000.0)

    one_wall = {
        "-X": centre_from_walls(
            anisotropic,
            "B3",
            [
                _touch("B3", "-X", cx - 5000.0, far),
                _touch("B3", "-Y", far, cy - 2500.0),
            ],
        ),
        "+X": centre_from_walls(
            anisotropic,
            "B3",
            [
                _touch("B3", "+X", cx + 5000.0, far),
                _touch("B3", "+Y", far, cy + 2500.0),
            ],
        ),
    }
    for e in one_wall.values():
        assert (e.x_um, e.y_um) == pytest.approx((cx, cy))
        assert e.assumed_axes == ("x", "y")


def test_touching_the_wrong_well_is_caught_by_the_implied_size() -> None:
    """The free sanity check: two walls imply a size, and a size off by more than 10 % is refused."""
    touches = [
        _touch("A1", "-X", -2200, 0),
        _touch("A1", "+X", 7000, 0),
        _touch("A1", "-Y", 0, -1200),
        _touch("A1", "+Y", 0, 5200),
    ]
    with pytest.raises(
        ValueError,
        match=re.escape(
            "A1's -X and +X walls are 9200 µm apart, a 96-well well is 6400 µm "
            "(+43.8%): a touch of another well, or off the wall; touch them again"
        ),
    ):
        centre_from_walls("96-well", "A1", touches)


def test_a_wrong_y_pair_is_refused_in_its_own_words() -> None:
    touches = [
        _touch("A1", "-X", -3200, 0),
        _touch("A1", "+X", 3200, 0),
        _touch("A1", "-Y", 0, 0),
        _touch("A1", "+Y", 0, 9000),
    ]
    with pytest.raises(
        ValueError,
        match=re.escape("A1's -Y and +Y walls are 9000 µm apart, a 96-well well"),
    ):
        centre_from_walls("96-well", "A1", touches)


def test_the_size_tolerance_is_ten_percent() -> None:
    assert DIAMETER_TOLERANCE == 0.10
    inside = centre_from_walls(
        "96-well",
        "A1",
        [
            _touch("A1", "-X", 0, 0),
            _touch("A1", "+X", 6400 * 1.09, 0),
            _touch("A1", "-Y", 0, 0),
            _touch("A1", "+Y", 0, 6400 * 0.91),
        ],
    )
    assert inside.measured_width_um == pytest.approx(6400 * 1.09)
    with pytest.raises(ValueError, match=r"-X and \+X walls are 7104 µm apart"):
        centre_from_walls(
            "96-well",
            "A1",
            [
                _touch("A1", "-X", 0, 0),
                _touch("A1", "+X", 6400 * 1.11, 0),
                _touch("A1", "-Y", 0, 0),
                _touch("A1", "+Y", 0, 6400),
            ],
        )


def test_swapped_opposite_walls_are_refused() -> None:
    """+X is left of -X by 6400 µm: a size, signed, that no well has, and a well's width."""
    touches = [
        _touch("A1", "-X", 3200, 0),
        _touch("A1", "+X", -3200, 0),
        _touch("A1", "-Y", 0, -3200),
        _touch("A1", "+Y", 0, 3200),
    ]
    with pytest.raises(
        ValueError,
        match=re.escape(
            "A1's -X and +X walls are swapped: the +X wall is 6400 µm on the -X "
            "side of the -X wall, a 96-well well's width; touch them again, each "
            "named by its direction from the well's centre"
        ),
    ):
        centre_from_walls("96-well", "A1", touches)


# Ti2-E session 2 (#334, #327): B3 of a 24-well plate, touched by hand at 10x. The
# walls are in stage directions, as the layer takes them. The well is 15 600 µm
# across (half 7 800), and B3's centre was measured at (10182.0, -10087.9).
_B3_MINUS_X = (2468.0, -9737.3)
_B3_PLUS_X = (18067.4, -9737.3)
_B3_MINUS_Y = (10226.7, -17738.5)
_B3_PLUS_Y = (10226.7, -2337.6)


def test_one_wall_per_axis_gives_the_centre_the_stage_directions_say() -> None:
    """The incident's two touches, named in the stage frame, land on the well.

    On the Ti2-E the operator saw them at the image's left and bottom, which are the
    stage's +X and +Y there. Read in the stage frame as `left` and `bottom` they gave
    (25767.9, 5465.9): 15.5 mm from B3. As `+X` and `+Y` they give the centre of the
    well, 14 and 46 µm from the measured (10182.0, -10087.9).
    """
    e = centre_from_walls(
        "24-well",
        "B3",
        [
            _touch("B3", "+X", 17967.9, -10237.1),
            _touch("B3", "+Y", 10368.3, -2334.1),
        ],
    )
    assert (e.x_um, e.y_um) == pytest.approx((10167.9, -10134.1), abs=1e-6)
    assert e.assumed_axes == ("x", "y")
    assert abs(e.x_um - 25767.9) > 15000.0
    assert abs(e.y_um - 5465.9) > 15000.0


def test_the_four_touches_of_session_2_give_the_centre_and_the_well_size() -> None:
    e = centre_from_walls(
        "24-well",
        "B3",
        [
            _touch("B3", "-X", *_B3_MINUS_X),
            _touch("B3", "+X", *_B3_PLUS_X),
            _touch("B3", "-Y", *_B3_MINUS_Y),
            _touch("B3", "+Y", *_B3_PLUS_Y),
        ],
    )
    assert (e.x_um, e.y_um) == pytest.approx((10267.7, -10038.05), abs=1e-6)
    assert e.measured_width_um == pytest.approx(15599.4, abs=1e-6)
    assert e.measured_height_um == pytest.approx(15400.9, abs=1e-6)
    assert e.assumed_axes == ()


def test_a_swapped_pair_is_refused_as_swapped() -> None:
    """The same touches with -X and +X exchanged: the signed size says so."""
    touches = [
        _touch("B3", "-X", *_B3_PLUS_X),
        _touch("B3", "+X", *_B3_MINUS_X),
        _touch("B3", "-Y", *_B3_MINUS_Y),
        _touch("B3", "+Y", *_B3_PLUS_Y),
    ]
    with pytest.raises(ValueError, match="walls are swapped") as raised:
        centre_from_walls("24-well", "B3", touches)
    text = str(raised.value)
    assert text == (
        "B3's -X and +X walls are swapped: the +X wall is 15599 µm on the -X side "
        "of the -X wall, a 24-well well's width; touch them again, each named by "
        "its direction from the well's centre"
    )
    assert "another well" not in text


def test_a_swapped_y_pair_is_refused_as_swapped_with_the_height() -> None:
    touches = [
        _touch("B3", "-X", *_B3_MINUS_X),
        _touch("B3", "+X", *_B3_PLUS_X),
        _touch("B3", "-Y", *_B3_PLUS_Y),
        _touch("B3", "+Y", *_B3_MINUS_Y),
    ]
    with pytest.raises(
        ValueError,
        match=re.escape(
            "B3's -Y and +Y walls are swapped: the +Y wall is 15401 µm on the -Y "
            "side of the -Y wall, a 24-well well's height; touch them again"
        ),
    ):
        centre_from_walls("24-well", "B3", touches)


@pytest.mark.parametrize(("factor", "swapped"), [(1.09, True), (1.11, False)])
def test_a_reversed_pair_is_swapped_only_within_the_size_tolerance(
    factor: float, swapped: bool
) -> None:
    # A reversed pair of the wrong size is a touch of another well as well, and says
    # the size it measured, signed: "swapped" is for a pair that has the right size.
    touches = [
        _touch("A1", "-X", 6400 * factor, 0),
        _touch("A1", "+X", 0, 0),
        _touch("A1", "-Y", 0, 0),
        _touch("A1", "+Y", 0, 6400),
    ]
    with pytest.raises(ValueError, match=r"-X and \+X walls are") as raised:
        centre_from_walls("96-well", "A1", touches)
    text = str(raised.value)
    assert ("are swapped" in text) is swapped
    if not swapped:
        assert "-7104 µm apart" in text
        assert "a touch of another well" in text


def test_a_pair_off_the_size_keeps_the_size_refusal() -> None:
    touches = [
        _touch("B3", "-X", 5000.0, -9737.3),
        _touch("B3", "+X", 5000.0 + 9200.0, -9737.3),
        _touch("B3", "-Y", 10226.7, -17738.5),
        _touch("B3", "+Y", 10226.7, -2337.6),
    ]
    with pytest.raises(
        ValueError,
        match=re.escape(
            "B3's -X and +X walls are 9200 µm apart, a 24-well well is 15600 µm "
            "(-41.0%): a touch of another well, or off the wall; touch them again"
        ),
    ):
        centre_from_walls("24-well", "B3", touches)


def test_an_axis_with_no_wall_at_all_is_refused() -> None:
    with pytest.raises(ValueError, match=r"no Y wall for A1: give -Y and/or \+Y"):
        centre_from_walls(
            "96-well",
            "A1",
            [_touch("A1", "-X", 0, 0), _touch("A1", "+X", 6400, 0)],
        )
    with pytest.raises(ValueError, match=r"no X wall for A1: give -X and/or \+X"):
        centre_from_walls(
            "96-well",
            "A1",
            [_touch("A1", "-Y", 0, 0), _touch("A1", "+Y", 0, 6400)],
        )
    with pytest.raises(ValueError, match="give at least one wall touch for A1"):
        centre_from_walls("96-well", "A1", [])


def test_a_side_touched_twice_is_refused() -> None:
    touches = [
        _touch("A1", "-X", 0, 0),
        _touch("a1", "-X", 10, 0),
        _touch("A1", "-Y", 0, 0),
    ]
    with pytest.raises(ValueError, match="A1: the -X wall is given twice"):
        centre_from_walls("96-well", "A1", touches)


def test_a_touch_of_another_well_is_refused() -> None:
    touches = [_touch("A1", "-X", 0, 0), _touch("B2", "-Y", 0, 0)]
    with pytest.raises(ValueError, match="a touch of B2 was given for A1"):
        centre_from_walls("96-well", "A1", touches)


def test_a_well_that_is_not_on_the_plate_is_refused_first() -> None:
    with pytest.raises(
        ValueError, match=re.escape("well 'Z99' is not on the 96-well plate")
    ):
        centre_from_walls("96-well", "Z99", [])


def test_an_edge_centre_feeds_the_calibration_directly() -> None:
    refs = []
    for name, cx, cy in [
        ("A1", 1000, 2000),
        ("A12", 100000, 2000),
        ("H1", 1000, -61000),
    ]:
        e = centre_from_walls(
            "96-well",
            name,
            [
                _touch(name, "-X", cx - 3200, 0),
                _touch(name, "+X", cx + 3200, 0),
                _touch(name, "-Y", 0, cy - 3200),
                _touch(name, "+Y", 0, cy + 3200),
            ],
        )
        refs.append(WellRef(well=e.well, x_um=e.x_um, y_um=e.y_um))
    cal = calibrate("96-well", refs)
    assert cal.residual_um is not None
    assert cal.residual_um < 1.0
    assert cal.a1_center_xy_um == pytest.approx((1000.0, 2000.0))


def test_the_residual_threshold_matches_what_a_scan_can_absorb() -> None:
    """A registration error shifts the scan grid; it does not compound.

    50 µm was the old threshold and would have flagged a perfectly usable
    registration as suspect.
    """
    assert GOOD_RESIDUAL_UM >= 100.0
    # a few hundred µm of error is well inside a well's spare margin
    assert GOOD_RESIDUAL_UM < 6400.0 / 10


def test_the_constants_are_the_designs() -> None:
    assert SCALE_TOLERANCE == 0.02
    assert GOOD_RESIDUAL_UM == 300.0
    assert algorithm.MAX_ROTATION_DEG == 10.0


# ---------------------------------------------- the guided procedure


def test_one_rough_well_predicts_every_other_well() -> None:
    """A seed turns 'hunt for an invisible well' into 'press go, then nudge'."""
    seeded = calibrate("96-well", [WellRef(well="A1", x_um=12345, y_um=-6789)])
    assert seeded.well_center_um("A2") == pytest.approx((12345 + 9000, -6789))
    assert seeded.well_center_um("B1") == pytest.approx((12345, -6789 - 9000))


def test_a_seed_on_any_well_works_not_just_a1() -> None:
    seeded = calibrate("96-well", [WellRef(well="D6", x_um=50000, y_um=-20000)])
    assert seeded.well_center_um("D6") == pytest.approx((50000, -20000))
    # and A1 is placed consistently
    assert seeded.well_center_um("A1") == pytest.approx(
        (50000 - 5 * 9000, -20000 + 3 * 9000)
    )


def test_wall_targets_are_a_half_size_from_the_centre() -> None:
    cal = calibrate("96-well", [WellRef(well="A1", x_um=1000, y_um=2000)])
    cx, cy = cal.well_center_um("A1")
    for side, expect in (
        ("+X", (cx + 3200, cy)),
        ("-X", (cx - 3200, cy)),
        ("+Y", (cx, cy + 3200)),
        ("-Y", (cx, cy - 3200)),
    ):
        assert wall_position(cal, "A1", side) == pytest.approx(expect)


def test_wall_targets_follow_the_fitted_rotation() -> None:
    """A rotated plate's walls are not on the stage axes."""
    rotated = calibrate(
        "96-well",
        [
            WellRef(well="A1", x_um=0, y_um=0),
            WellRef(
                well="A12",
                x_um=99000 * math.cos(math.radians(5)),
                y_um=99000 * math.sin(math.radians(5)),
            ),
        ],
    )
    assert rotated.rotation_deg == pytest.approx(5.0, abs=0.01)
    x, y = wall_position(rotated, "A1", "+X")
    assert y > 100, "the wall target ignored the plate rotation"
    assert (x, y) == pytest.approx(
        (3200 * math.cos(math.radians(5)), 3200 * math.sin(math.radians(5))), abs=0.1
    )


def test_wall_position_on_an_anisotropic_plate_uses_each_axis_s_size(
    anisotropic: str,
) -> None:
    """B3 of a plate turned by 3°: 12 mm and 7 mm pitches, half-sizes 5000 and 2500 µm."""
    theta = math.radians(3.0)
    cos, sin = math.cos(theta), math.sin(theta)
    a1 = (1000.0, 2000.0)
    result = _result(anisotropic, a1, 3.0)
    # B3 is two columns of 12 000 µm along and one row of 7 000 µm down the plate's axes.
    centre = (
        a1[0] + cos * 24000.0 - sin * -7000.0,
        a1[1] + sin * 24000.0 + cos * -7000.0,
    )
    for side, (ox, oy) in {
        "-X": (-5000.0, 0.0),
        "+X": (5000.0, 0.0),
        "+Y": (0.0, 2500.0),
        "-Y": (0.0, -2500.0),
    }.items():
        expected = (centre[0] + cos * ox - sin * oy, centre[1] + sin * ox + cos * oy)
        assert wall_position(result, "B3", side) == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize("orientation", ["not-turned", "turned-180"])
def test_wall_position_plus_x_is_the_stage_plus_x_on_a_turned_plate(
    orientation: str,
) -> None:
    """A side is a stage direction on either orientation (m3 §24 D9, FM-189).

    A 24-well tilted 0.3° in its holder: each side's point lies a half-size from
    the centre along the stage's own direction, turned by the tilt only, never by
    the 180° of the turn.
    """
    tilt = 0.3
    rotation = wrap_deg(tilt + (180.0 if orientation == "turned-180" else 0.0))
    result = PlateResult.model_validate(
        {
            "plate": "24-well",
            "a1_center_xy_um": (48000.0, -29000.0),
            "rotation_deg": rotation,
            "method": "references",
            "residual_um": None,
            "scale_error": None,
            "n_refs": 0,
            "orientation": orientation,
        }
    )
    cx, cy = result.well_center_um("B3")
    half = 15600.0 / 2.0
    cos, sin = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
    for side, (ux, uy) in {
        "+X": (1.0, 0.0),
        "-X": (-1.0, 0.0),
        "+Y": (0.0, 1.0),
        "-Y": (0.0, -1.0),
    }.items():
        expected = (
            cx + half * (cos * ux - sin * uy),
            cy + half * (sin * ux + cos * uy),
        )
        assert wall_position(result, "B3", side) == pytest.approx(expected, abs=1e-6), (
            side
        )


def test_an_unknown_well_is_refused_rather_than_placed() -> None:
    cal = calibrate("96-well", [WellRef(well="A1", x_um=0, y_um=0)])
    with pytest.raises(
        ValueError, match=re.escape("well 'Z99' is not on the 96-well plate")
    ):
        wall_position(cal, "Z99", "-X")


def test_an_unknown_side_is_refused() -> None:
    cal = calibrate("96-well", [WellRef(well="A1", x_um=0, y_um=0)])
    with pytest.raises(
        ValueError,
        match=re.escape("side 'middle' is not one of -X, +X, -Y, +Y"),
    ):
        wall_position(cal, "A1", "middle")


@pytest.mark.parametrize("word", ["left", "right", "top", "bottom"])
def test_wall_position_refuses_an_image_side_with_the_reason(word: str) -> None:
    # A direction read in the other frame is the defect itself (FM-189): the word is
    # refused and says that it is a side on the image, not "not one of ...".
    cal = calibrate("96-well", [WellRef(well="A1", x_um=0, y_um=0)])
    with pytest.raises(ValueError, match="is a side on the image"):
        wall_position(cal, "A1", word)


def test_capturing_references_replaces_the_seed_with_a_real_fit() -> None:
    """Each capture makes the next well easier to find than the last."""
    seeded = calibrate(
        "96-well", [WellRef(well="A1", x_um=1200, y_um=1800)]
    )  # 200 µm out
    rough = seeded.well_center_um("H12")

    fitted = calibrate(
        "96-well",
        [
            WellRef(well="A1", x_um=1000, y_um=2000),
            WellRef(well="A12", x_um=100000, y_um=2000),
            WellRef(well="H1", x_um=1000, y_um=-61000),
        ],
    )
    good = fitted.well_center_um("H12")
    truth = (100000, -61000)

    assert math.dist(good, truth) < math.dist(rough, truth)
    assert math.dist(good, truth) < 1.0


# ------------------------------------------------------------- nearest well


def test_nearest_well_names_the_well_and_its_distance() -> None:
    """A point 1000 µm from C5's centre along the plate's diagonal, on a plate turned by 2°."""
    theta = math.radians(2.0)
    cos, sin = math.cos(theta), math.sin(theta)
    a1 = (1000.0, -500.0)
    result = _result("96-well", a1, 2.0)
    # C5 is four columns of 9 mm along and two rows of 9 mm down the plate's axes.
    centre = (
        a1[0] + cos * 36000.0 - sin * -18000.0,
        a1[1] + sin * 36000.0 + cos * -18000.0,
    )
    step = 1000.0 / math.sqrt(2.0)
    point = (
        centre[0] + cos * step - sin * step,
        centre[1] + sin * step + cos * step,
    )
    name, distance = nearest_well(result, *point)
    assert name == "C5"
    assert distance == pytest.approx(1000.0, abs=1e-6)


def test_nearest_well_reads_the_y_pitch_for_y(anisotropic: str) -> None:
    """4000 µm below B3 is nearer C3 (7000 µm below) than B3: with the X pitch read for Y it would be B3 (FM-73)."""
    result = _result(anisotropic, (0.0, 0.0), 0.0)
    name, distance = nearest_well(result, 24000.0, -7000.0 - 4000.0)
    assert name == "C3"
    assert distance == pytest.approx(3000.0, abs=1e-6)


def test_nearest_well_has_no_cut_off() -> None:
    result = _result("96-well", (0.0, 0.0), 0.0)
    name, distance = nearest_well(result, -1e6, 0.0)
    assert name == "A1"
    assert distance == pytest.approx(1e6)


def test_nearest_well_on_a_tie_is_the_first_in_useq_s_order() -> None:
    """Half way between A1 and A2: A1 comes first."""
    result = _result("96-well", (0.0, 0.0), 0.0)
    name, distance = nearest_well(result, 4500.0, 0.0)
    assert name == "A1"
    assert distance == pytest.approx(4500.0)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_nearest_well_refuses_a_point_that_is_not_finite(bad: float) -> None:
    result = _result("96-well", (0.0, 0.0), 0.0)
    with pytest.raises(ValueError, match="the point must be finite"):
        nearest_well(result, bad, 0.0)
    with pytest.raises(ValueError, match="the point must be finite"):
        nearest_well(result, 0.0, bad)


# --- a stand whose rows run toward +Y (m3 §35, #1037) ------------------------------------

#: The Zeiss-like truth of m3 §35.6: a mirrored 24-well, A1 at (-50 000, -30 000) µm, a
#: tilt of 0.4°. Its positions come from useq's own model of the plate (FM-124).
ZEISS_TRUTH = useq.WellPlatePlan(
    plate=plate_definition("24-well", mirrored=True),
    a1_center_xy=(-50000.0, -30000.0),
    rotation=0.4,
)
LAYOUT_LINE_START = "rows taken to run toward -Y from A1 on a plate that is not turned"


def _zeiss_refs(*wells: str, truth: useq.WellPlatePlan = ZEISS_TRUTH) -> list[WellRef]:
    positions = {str(p.name): (p.x, p.y) for p in truth.all_well_positions}
    return [
        WellRef(well=w, x_um=positions[w][0], y_um=positions[w][1])  # type: ignore[arg-type]
        for w in wells
    ]


def _truth_of(well: str) -> tuple[float, float]:
    position = next(p for p in ZEISS_TRUTH.all_well_positions if p.name == well)
    return (position.x, position.y)  # type: ignore[return-value]


def _layout_lines(result: PlateResult) -> list[str]:
    return [line for line in result.assumed if line.startswith(LAYOUT_LINE_START)]


@pytest.mark.parametrize(
    "wells",
    [("C4", "C2"), ("C4", "B4"), ("C4", "B2"), ("C4", "C2", "B4")],
    ids=["C4,C2", "C4,B4", "C4,B2", "C4,C2,B4"],
)
def test_the_zeiss_reference_sets_register_on_a_mirrored_stand(
    wells: tuple[str, ...],
) -> None:
    # Session 3's four sets (#1036): with the stand's layout every one registers.
    result = calibrate("24-well", _zeiss_refs(*wells), mirrored=True)
    assert result.mirrored is True
    assert result.orientation == "not-turned"
    assert result.rotation_deg == pytest.approx(0.4, abs=1e-6)
    assert result.residual_um is not None
    assert result.residual_um < 1.0
    for well in ("A4", "B4", "D4", "C2", "C6"):
        assert math.dist(result.well_center_um(well), _truth_of(well)) < 1.0, well
    # The stand said it: nothing assumed about the layout.
    assert _layout_lines(result) == []


def test_a_seed_on_a_mirrored_stand_puts_a1_at_minus_y_of_c4() -> None:
    result = calibrate("24-well", _zeiss_refs("C4"), mirrored=True)
    unmirrored = calibrate("24-well", _zeiss_refs("C4"), mirrored=False)
    assert result.method == "seed"
    assert result.mirrored is True
    # The tilt over 68 mm puts a seed 478 µm off, on any stand (m3 §35.1).
    assert math.dist(result.a1_center_xy_um, _truth_of("A1")) < 1000.0
    assert math.dist(unmirrored.a1_center_xy_um, result.a1_center_xy_um) > 30000.0


def test_a_stand_that_does_not_say_with_one_row_of_references_says_the_layout_was_assumed() -> (
    None
):
    refs = _zeiss_refs("C4", "C2")
    unsaid = calibrate("24-well", refs, mirrored=None)
    assert unsaid.mirrored is False
    assert _layout_lines(unsaid) == [
        "rows taken to run toward -Y from A1 on a plate that is not turned (the "
        "references lie on one line of the plate): this stand's profile sets no "
        "[holder] back and right, and a mirrored stand's rows run toward +Y"
    ]
    assert _layout_lines(calibrate("24-well", refs, mirrored=False)) == []
    assert _layout_lines(calibrate("24-well", refs, mirrored=True)) == []
    # One reference: the seed says so, with its own reason.
    seed = calibrate("24-well", _zeiss_refs("C4"), mirrored=None)
    assert len(_layout_lines(seed)) == 1
    assert "(one reference well)" in _layout_lines(seed)[0]


def test_references_on_a_diagonal_cannot_tell_the_layout() -> None:
    plain = _in_the_holder("24-well", "not-turned")
    result = calibrate(
        "24-well", _zeiss_refs("A1", "B2", "C3", truth=plain), mirrored=None
    )
    assert len(_layout_lines(result)) == 1
    assert "lie on one line" in _layout_lines(result)[0]


def test_references_off_one_line_tell_the_layout_and_add_no_line() -> None:
    plain = _in_the_holder("24-well", "not-turned")
    result = calibrate(
        "24-well", _zeiss_refs("C4", "C2", "B4", truth=plain), mirrored=None
    )
    assert result.method == "references"
    assert _layout_lines(result) == []


def test_a_mirrored_plate_on_a_stand_that_does_not_say_is_not_advised_turned_180_alone() -> (
    None
):
    # C4 and B4 of a mirrored plate fit at 180° as a plate that is not mirrored.
    refs = _zeiss_refs("C4", "B4")
    clause = (
        "; or this stand's rows run toward +Y, which its profile's [holder] back and "
        "right would say"
    )
    with pytest.raises(ValueError, match="declare orientation=turned-180") as unsaid:
        calibrate("24-well", refs, mirrored=None)
    assert str(unsaid.value).endswith(clause)
    with pytest.raises(ValueError, match="declare orientation=turned-180") as said:
        calibrate("24-well", refs, mirrored=False)
    assert clause not in str(said.value)
    # The other refusal, a rotation far from both orientations (C4, B2 at 53.5°).
    with pytest.raises(ValueError, match="misidentified") as far:
        calibrate("24-well", _zeiss_refs("C4", "B2"), mirrored=None)
    assert str(far.value).endswith(clause)


def test_a_mirrored_stand_registers_one_column_without_the_turned_advice() -> None:
    result = calibrate("24-well", _zeiss_refs("C4", "B4"), mirrored=True)
    assert result.method == "references"
    assert result.orientation == "not-turned"
    assert result.mirrored is True


def test_nominal_offsets_of_a_mirrored_plate_put_row_b_toward_plus_y() -> None:
    plain = nominal_offsets("24-well")
    mirrored = nominal_offsets("24-well", mirrored=True)
    assert plain["B1"] == pytest.approx((0.0, -19000.0))
    assert mirrored["B1"] == pytest.approx((0.0, 19000.0))
    assert mirrored["A2"] == plain["A2"]
