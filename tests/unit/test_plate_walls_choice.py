"""The wells ``plate-walls`` chooses when nobody names them, and the texts about the choice (m3 §33.3, #775).

No stand: numbers and names in, a well out. Every expected value is worked out here from the
plate's pitch and the holder, never read from the function under test (FM-124). The holder is
off the origin and the plates are not square, so that a swapped axis or a wrong sign shows
(FM-73). The Ti2-E's soft limits and the 10x's frame are the stand's (``profiles/nikon-ti2.toml``,
``docs/hardware/nikon-ti2.md``).

Worked by hand, from the plates' pitches:

* The Ti2-E's ``greiner-24-well`` has a pitch of 19 450 µm and wells of 15 600 µm
  (radius 7 800 µm); with the holder at (400, -325) its grid's centre is the holder, so
  A1 is at (400 - 2.5 pitch, -325 + 1.5 pitch) = (-48 225, 28 850) and B2 at
  (400 - 1.5 pitch, -325 + 0.5 pitch) = (-28 775, 9 400), C5 at (29 575, -10 050).
  With the default search of 3 900 µm the reach is 11 700 µm: only rows B and C and
  columns 2 to 5 keep their walk inside ((-49 000, 49 000), (-29 000, 29 000)).
* The 96-well's pitch is 9 000 µm and its wells' radius 3 200 µm (reach 4 800 µm with the
  default search of 1 600 µm); with the holder at (400, -325) A1 is at (-49 100, 31 175),
  B2 at (-40 100, 22 175), G11 at (40 900, -22 825).
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, cast

import pytest
import useq
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from smc.hardware.capabilities import Limits
from smc.plugins import PluginRunError
from smc.plugins.plate_walls.choice import (
    LISTED,
    MIN_WELLS,
    asked_line,
    asked_reason,
    candidate_wells,
    chosen_line,
    failure_reason,
    is_size_why,
    next_well,
    orientation_line,
    passed_text,
    size_why,
    wall_reach_um,
)
from smc.plugins.plate_walls.loop import (
    AUTOFOCUS_LEFT_OFF,
    check_soft_limits,
    stage_bounds,
)
from smc.plugins.plate_walls.plugin import PlateWallsParams
from smc.plugins.slots import WellRef, holder_estimate

#: The Ti2-E's soft limits, as ``[safety] xy_soft_limits_um`` has them.
TI2E_LIMITS = ((-49000.0, 49000.0), (-29000.0, 29000.0))
HOLDER = (400.0, -325.0)
#: ``greiner-24-well``: wells of 15.6 mm, so a radius of 7 800 µm and, with half of it as the
#: search, a reach of 11 700 µm.
GREINER_REACH_UM = 7800.0 + 3900.0
#: The 96-well's radius 3 200 µm and its default search 1 600 µm.
WELL96_REACH_UM = 3200.0 + 1600.0
GREINER_NAMES = ["B2", "B3", "B4", "B5", "C2", "C3", "C4", "C5"]


def _greiner(orientation: Any = "not-turned") -> useq.WellPlatePlan:
    return holder_estimate("greiner-24-well", HOLDER, orientation, mirrored=False)


def _well96(centre: tuple[float, float] = HOLDER) -> useq.WellPlatePlan:
    return holder_estimate("96-well", centre, "not-turned", mirrored=False)


def _order(
    candidates: dict[str, tuple[float, float]],
    how_many: int,
    passed: tuple[str, ...] = (),
) -> list[str]:
    """The wells in the order ``next_well`` gives them, none of them ever passed over."""
    measured: list[str] = []
    for _ in range(how_many):
        name = next_well(candidates, measured, passed)
        assert name is not None
        measured.append(name)
    return measured


# ------------------------------------------------------------------ the candidates


def test_the_candidates_of_the_ti2e_24_well_are_the_two_rows_and_four_columns_inside_the_walk() -> (
    None
):
    # By hand: the columns' centres are 400 + (c - 2.5) * 19 450 = -48 225, -28 775, -9 325,
    # 10 125, 29 575, 49 025, and a column keeps its walk when centre ± 11 700 is inside
    # ±49 000: columns 2 to 5. The rows' are -325 + (1.5 - r) * 19 450 = 28 850, 9 400,
    # -10 050, -29 500, and a row keeps it inside ±29 000: B and C.
    for orientation in ("not-turned", "turned-180"):
        found = candidate_wells(_greiner(orientation), TI2E_LIMITS, GREINER_REACH_UM)

        assert list(found) == GREINER_NAMES

    straight = candidate_wells(_greiner(), TI2E_LIMITS, GREINER_REACH_UM)
    assert straight["B2"] == pytest.approx((-28775.0, 9400.0))
    assert straight["C5"] == pytest.approx((29575.0, -10050.0))
    # A turned plate is renamed in place (m3 §24): its B2 is where the other's C5 is.
    turned = candidate_wells(_greiner("turned-180"), TI2E_LIMITS, GREINER_REACH_UM)
    assert turned["B2"] == pytest.approx((29575.0, -10050.0))
    assert turned["C5"] == pytest.approx((-28775.0, 9400.0))


def test_the_candidates_of_the_ti2e_96_well_are_rows_b_to_g_and_columns_2_to_11() -> (
    None
):
    # Columns: -49 100 + c * 9 000 ± 4 800 inside ±49 000 keeps c = 1 .. 10 (A1's column
    # starts at -53 900 and column 12's centre is 49 900); rows: 31 175 - r * 9 000 ± 4 800
    # inside ±29 000 keeps r = 1 .. 6: B to G.
    found = candidate_wells(_well96(), TI2E_LIMITS, WELL96_REACH_UM)

    names = list(found)
    assert len(names) == 60
    assert names[0] == "B2"
    assert names[-1] == "G11"
    assert names[:10] == [f"B{c}" for c in range(2, 12)]
    assert {n[0] for n in names} == set("BCDEFG")
    assert found["B2"] == pytest.approx((-40100.0, 22175.0))
    assert found["G11"] == pytest.approx((40900.0, -22825.0))


def test_a_stage_with_no_limits_keeps_every_well() -> None:
    found = candidate_wells(_well96((0.0, 0.0)), None, WELL96_REACH_UM)

    assert len(found) == 96
    assert list(found)[:2] == ["A1", "A2"]
    assert found["A1"] == pytest.approx((-49500.0, 31500.0))
    assert found["H12"] == pytest.approx((49500.0, -31500.0))


def test_the_12_well_keeps_two_and_the_6_well_none_at_the_ti2e() -> None:
    # 12-well: pitch 26 000, radius 11 000, search 5 500, reach 16 500. Its rows are at
    # -325 + (1 - r) * 26 000 = 25 675, -325, -26 325: only the middle row keeps ±16 500
    # inside ±29 000; its columns 400 + (c - 1.5) * 26 000 = -38 600, -12 600, 13 400, 39 400:
    # the two middle ones keep it inside ±49 000. 6-well: pitch 39 120, radius 17 400, reach
    # 26 100: its rows lie at 19 235 and -19 885, so no walk stays inside ±29 000.
    twelve = holder_estimate("12-well", HOLDER, "not-turned", mirrored=False)
    six = holder_estimate("6-well", HOLDER, "not-turned", mirrored=False)

    assert list(candidate_wells(twelve, TI2E_LIMITS, 11000.0 + 5500.0)) == ["B2", "B3"]
    assert candidate_wells(six, TI2E_LIMITS, 17400.0 + 8700.0) == {}


def test_a_well_exactly_on_a_limit_is_a_candidate_and_a_micrometre_beyond_is_not() -> (
    None
):
    # B2 of the 96-well is at x = -40 100, so its -X walk reaches -40 100 - 4 800 = -44 900.
    # The layer's test is ``low <= v`` and the edge counts (FM-132).
    on_the_edge = ((-44900.0, 49000.0), (-29000.0, 29000.0))
    one_beyond = ((-44899.0, 49000.0), (-29000.0, 29000.0))

    assert "B2" in candidate_wells(_well96(), on_the_edge, WELL96_REACH_UM)
    assert "B2" not in candidate_wells(_well96(), one_beyond, WELL96_REACH_UM)
    # The same at the low edge of Y: G2's -Y walk is at y = -22 825 - 4 800 = -27 625.
    low_y = ((-49000.0, 49000.0), (-27625.0, 29000.0))
    assert "G2" in candidate_wells(_well96(), low_y, WELL96_REACH_UM)
    assert "G2" not in candidate_wells(
        _well96(), ((-49000.0, 49000.0), (-27624.0, 29000.0)), WELL96_REACH_UM
    )
    # ... and at the high edges: G11's +X walk is at x = 40 900 + 4 800 = 45 700, B2's +Y
    # walk at y = 22 175 + 4 800 = 26 975.
    assert "G11" in candidate_wells(
        _well96(), ((-49000.0, 45700.0), (-29000.0, 29000.0)), WELL96_REACH_UM
    )
    assert "G11" not in candidate_wells(
        _well96(), ((-49000.0, 45699.0), (-29000.0, 29000.0)), WELL96_REACH_UM
    )
    assert "B2" in candidate_wells(
        _well96(), ((-49000.0, 49000.0), (-29000.0, 26975.0)), WELL96_REACH_UM
    )
    assert "B2" not in candidate_wells(
        _well96(), ((-49000.0, 49000.0), (-29000.0, 26974.0)), WELL96_REACH_UM
    )


@pytest.mark.parametrize("bad", [0.0, -1.0, math.nan, math.inf])
def test_a_reach_that_is_not_a_size_is_refused(bad: float) -> None:
    with pytest.raises(ValueError, match="reach_um"):
        candidate_wells(_well96(), TI2E_LIMITS, bad)
    with pytest.raises(ValueError, match="radius_um"):
        wall_reach_um(bad, 1600.0)
    with pytest.raises(ValueError, match="search_um"):
        wall_reach_um(3200.0, bad)
    assert wall_reach_um(3200.0, 1600.0) == 4800.0


def test_a_well_whose_centre_is_not_finite_is_refused() -> None:
    plan = SimpleNamespace(
        all_well_positions=[useq.Position(x=math.nan, y=0.0, name="A1")],
        all_well_names=[["A1"]],
    )

    with pytest.raises(ValueError, match="A1"):
        candidate_wells(cast("Any", plan), None, 4800.0)


class _Stage:
    """The stand's soft limits and nothing else: all ``check_soft_limits`` reads."""

    def limits_um(self) -> tuple[Limits, Limits]:
        (x_low, x_high), (y_low, y_high) = TI2E_LIMITS
        return Limits(x_low, x_high), Limits(y_low, y_high)


class _NoLimitsStage:
    """A stage that names no soft limits (``None`` is unknown, not unlimited)."""

    def limits_um(self) -> None:
        return None


def test_stage_bounds_turns_the_stages_limits_into_the_shape_of_the_inside_test() -> (
    None
):
    # One conversion for the choice and for the walk's check (m3 §33 D14): x first, y
    # second, low before high, and None kept as None.
    assert stage_bounds(cast("Any", _Stage())) == TI2E_LIMITS
    assert stage_bounds(cast("Any", _NoLimitsStage())) is None


def test_every_candidate_passes_the_soft_limit_check_of_its_own_walk() -> None:
    # The seam (FM-124, FM-240): the candidates are chosen by one function and the walk is
    # checked by another, and a candidate must never be refused by it. The check reads the
    # search's two ends (m3 §17.11 D1) and the choice the far one, the same ``wall_reach_um``.
    stage = cast("Any", _Stage())
    for plan, radius_um, search_um in (
        (_greiner(), 7800.0, 3900.0),
        (_well96(), 3200.0, 1600.0),
    ):
        found = candidate_wells(
            plan, stage_bounds(stage), wall_reach_um(radius_um, search_um)
        )
        assert found
        for name, (x, y) in found.items():
            assert (
                check_soft_limits(
                    "plate-walls",
                    stage,
                    (WellRef(well=name, x_um=x, y_um=y),),
                    radius_um=radius_um,
                    search_um=search_um,
                )
                == []
            )

    # ... and the check does refuse a well that is not one: A1 of the 96-well.
    a1 = _well96().all_well_positions[0]
    assert a1.x is not None
    assert a1.y is not None
    with pytest.raises(PluginRunError, match="outside the stage's soft limits"):
        check_soft_limits(
            "plate-walls",
            stage,
            (WellRef(well="A1", x_um=a1.x, y_um=a1.y),),
            radius_um=3200.0,
            search_um=1600.0,
        )


# ----------------------------------------------------------------------- the order


def test_the_first_well_is_the_candidate_farthest_from_the_centroid_and_ties_go_to_the_plates_order() -> (
    None
):
    # The 24-well's candidates are two rows by four columns, centred on the holder: the four
    # corners B2, B5, C2 and C5 are equidistant from the centroid (a float's last bits
    # differ, so the distances are rounded), and B2 comes first in the plate's order.
    found = candidate_wells(_greiner(), TI2E_LIMITS, GREINER_REACH_UM)

    assert next_well(found, [], []) == "B2"
    # The farthest, not the first: with B2 out of the way, the next corner takes it.
    assert next_well(found, [], ["B2"]) == "B5"


def test_the_order_is_farthest_first_on_the_ti2e_plates_and_the_demo() -> None:
    # The first three of each worked by hand (p is the pitch):
    #   24-well, 2 rows x 4 columns: B2 (a corner; ties go to the plate's order); C5, the
    #   opposite corner (3p, p from B2); then the candidate whose nearest measured well is
    #   farthest: B4 and C3 are both sqrt(2) p from their nearest (C5 and B2), so B4, the
    #   first in the plate's order. The fourth and fifth are from §33's prototype.
    #   96-well at the Ti2-E, rows B to G, columns 2 to 11: B2; G11; then B8 and G5 are
    #   both sqrt(34) p = 5.83 p from the nearest of the two (B8: 6p from B2, (3p, 5p) from
    #   G11), no other well is farther, and B8 comes first.
    #   The demo (no limits), 96 wells: A1; H12; then A9 and H4 are both sqrt(63^2 + 27^2)
    #   mm = 68.5 mm from the nearer of the two, and A9 comes first.
    for orientation in ("not-turned", "turned-180"):
        found = candidate_wells(_greiner(orientation), TI2E_LIMITS, GREINER_REACH_UM)
        assert _order(found, 5) == ["B2", "C5", "B4", "C3", "B3"]

    ti2e = candidate_wells(_well96(), TI2E_LIMITS, WELL96_REACH_UM)
    assert _order(ti2e, 5) == ["B2", "G11", "B8", "G5", "C5"]

    demo = candidate_wells(_well96((0.0, 0.0)), None, WELL96_REACH_UM)
    assert _order(demo, 5) == ["A1", "H12", "A9", "H4", "C5"]


def test_the_order_is_not_the_plates_order() -> None:
    # FM-248: a result sorted into the plate's order (B2, B4, C5) would read as a choice and
    # pin the rotation down no better than the well next to the first.
    found = candidate_wells(_greiner(), TI2E_LIMITS, GREINER_REACH_UM)

    first_three = _order(found, 3)

    assert first_three == ["B2", "C5", "B4"]
    assert first_three != sorted(first_three, key=GREINER_NAMES.index)


def test_a_well_passed_over_is_replaced_by_the_one_the_rule_would_have_chosen_without_it() -> (
    None
):
    demo = candidate_wells(_well96((0.0, 0.0)), None, WELL96_REACH_UM)
    greiner = candidate_wells(_greiner(), TI2E_LIMITS, GREINER_REACH_UM)

    # The demo with A1 passed over: A12 (the corner next in the plate's order), H1 (its
    # opposite), then A4: sqrt(63^2 + 27^2) mm = 68.5 mm from H1, 72 mm from A12.
    assert _order(demo, 3, passed=("A1",)) == ["A12", "H1", "A4"]
    # The 24-well with B2 passed over: B5, C2 (3p, p from B5), then B3, the first of the
    # wells sqrt(2) p from both.
    assert _order(greiner, 3, passed=("B2",)) == ["B5", "C2", "B3"]
    # With C5 measured and B2 passed over: C2, 3p from C5, since B2 is not offered again.
    assert next_well(greiner, ["C5"], ["B2"]) == "C2"
    # The centroid is the candidates' and does not move when a well is passed over: with
    # A1 out, H12 is no nearer the centroid than A12 and H1 are (they tie, the plate's
    # order decides).
    assert next_well(demo, [], ["A1"]) == "A12"


def test_no_candidate_left_gives_none() -> None:
    found = {"A1": (0.0, 0.0), "A2": (9000.0, 0.0), "A3": (18000.0, 0.0)}

    assert next_well(found, ["A1", "A3"], ["A2"]) is None
    assert next_well({}, [], []) is None
    with pytest.raises(ValueError, match="Z9"):
        next_well(found, ["Z9"], [])


def test_two_calls_give_the_same_wells() -> None:
    found = candidate_wells(_well96(), TI2E_LIMITS, WELL96_REACH_UM)

    assert _order(found, 6) == _order(found, 6)
    # Ties go to the order the candidates are given in, which is the plate's: the same
    # corners given the other way round start at G11, not at B2.
    assert _order(dict(reversed(list(found.items()))), 1) == ["G11"]


@given(
    st.sets(st.sampled_from(GREINER_NAMES), max_size=8),
    st.integers(min_value=1, max_value=8),
)
def test_a_well_is_never_offered_twice_nor_after_it_was_passed_over(
    passed: set[str], how_many: int
) -> None:
    found = candidate_wells(_greiner(), TI2E_LIMITS, GREINER_REACH_UM)
    measured: list[str] = []
    for _ in range(how_many):
        name = next_well(found, measured, passed)
        if name is None:
            break
        assert name not in passed
        assert name not in measured
        measured.append(name)

    assert len(measured) == min(how_many, len(found) - len(passed))


# ------------------------------------------------------------------------- the texts


def test_the_chosen_line_names_the_wells_in_the_order_measured() -> None:
    assert chosen_line(["B2", "C5", "B4"]) == (
        "wells chosen by smc from the holder's estimate, not centred by eye: B2, C5, B4"
    )


def test_passed_text_lists_four_wells_and_counts_the_rest() -> None:
    two = [("B3", "no wall on the +X side"), ("C2", "wall lost on the -Y side")]
    assert passed_text(two) == (
        "passed over: B3 (no wall on the +X side); C2 (wall lost on the -Y side)"
    )
    assert LISTED == 4
    six = [(f"A{k}", "walls do not make a circle") for k in range(1, 7)]
    assert passed_text(six) == (
        "passed over: A1 (walls do not make a circle); A2 (walls do not make a circle); "
        "A3 (walls do not make a circle); A4 (walls do not make a circle); and 2 more"
    )
    assert passed_text(six[:4]).endswith("A4 (walls do not make a circle)")
    assert passed_text([]) == ""


@pytest.mark.parametrize("orientation", ["not-turned", "turned-180"])
def test_the_orientation_line_names_the_orientation_and_the_half_turn(
    orientation: str,
) -> None:
    line = orientation_line(orientation)

    assert line == (
        f"the plate is taken to lie {orientation}, and nothing checked it: a plate "
        "lying the other way round registers as well, each well named for its opposite"
    )
    # §33 D10 measured 147 characters for either value: one line of the strip.
    assert len(line) == 147
    for ch in "<>/\\":
        assert ch not in line


def test_size_why_is_read_back_and_no_other_why_is() -> None:
    assert size_why(6900.0) == "measures 6900 µm across"
    assert size_why(12345.6) == "measures 12346 µm across"
    assert is_size_why(size_why(6900.0))
    assert is_size_why(size_why(12345.6))
    # The four other whys of §33.4's table.
    for other in (
        "no wall on the +X side",
        "wall lost on the -Y side",
        "walls do not make a circle",
        "wall points off a circle",
    ):
        assert not is_size_why(other)
    # Both ends are needed: a text that only starts or only ends like one is not one.
    assert not is_size_why("measures a lot")
    assert not is_size_why("it is 6900 µm across")
    assert not is_size_why("")


def test_asked_line_says_which_bound_ended_it() -> None:
    assert asked_line(2, 3, reason="bound", tried=5) == (
        "2 of the 3 wells asked were measured: the bound of 5 wells tried was reached"
    )
    assert asked_line(2, 3, reason="no-room", tried=4) == (
        "2 of the 3 wells asked were measured: no other well keeps its walls inside the "
        "stage's soft limits"
    )


def test_asked_line_with_no_soft_limits_blames_the_plate_not_the_limits() -> None:
    # A stage that names no limits has none to blame: the plate had too few wells (§33 D14).
    line = asked_line(5, 6, reason="no-well", tried=5)

    assert (
        line
        == "5 of the 6 wells asked were measured: the plate has no other well to try"
    )
    assert "soft limits" not in line


@pytest.mark.parametrize(
    ("candidates", "plate_wells", "n_wells", "reason"),
    [
        # The candidates reach the tries: the bound ended it, whatever the plate has.
        (5, 96, 5, "bound"),
        (6, 96, 5, "bound"),
        (5, 5, 5, "bound"),
        # Fewer candidates than tries, and the plate has the wells: the limits cut them.
        (4, 5, 5, "no-room"),
        (2, 96, 5, "no-room"),
        # The plate itself has fewer wells than tries (with or without limits to cut one).
        (4, 4, 5, "no-well"),
        (3, 4, 5, "no-well"),
        (0, 0, 5, "no-well"),
    ],
)
def test_asked_reason_names_the_plates_wells_before_the_limits(
    candidates: int, plate_wells: int, n_wells: int, reason: str
) -> None:
    # `no-room` blames the soft limits, so it needs the plate to have had the wells they
    # cut; a 6-well plate has six wells for seven tries whatever the limits (m3 §33.12 D15).
    assert (
        asked_reason(candidates=candidates, plate_wells=plate_wells, n_wells=n_wells)
        == reason
    )


def test_the_one_minimum_is_two_wells_and_the_plugin_reads_it() -> None:
    from smc.plugins.plate_walls import plugin

    assert MIN_WELLS == 2
    assert plugin._MIN_WELLS == MIN_WELLS
    # `wells_to_measure` accepts the minimum and refuses one below it, by the same name.
    assert PlateWallsParams(wells_to_measure=MIN_WELLS).wells_to_measure == MIN_WELLS
    with pytest.raises(ValidationError, match="wells_to_measure"):
        PlateWallsParams(wells_to_measure=MIN_WELLS - 1)
    # ... and the failure counts against it.
    assert f"of {MIN_WELLS} wells measured" in failure_reason(
        0, [], search_um=1.0, plate="96-well", diameter_um=6400.0
    )


def test_a_failure_whose_wells_were_all_passed_over_for_their_size_names_the_plate_type() -> (
    None
):
    passed = [(f"A{k}", size_why(6900.0)) for k in range(1, 6)]

    reason = failure_reason(
        0, passed, search_um=1600.0, plate="96-well", diameter_um=6400.0
    )

    first, second = reason.split("\n")
    assert first == (
        "no registration: 0 of 2 wells measured, 5 passed over for a size off the "
        "96-well plate's 6400 µm: check the plate type, then run again."
    )
    assert "light" not in first
    assert first.endswith(".")
    # Line 2 is as it was: where the wells started, the search, the wells and why.
    assert second.startswith(
        "Started where the holder puts each well and searched within 1600 µm of "
        "that; passed over: A1 (measures 6900 µm across); "
    )
    assert second[0].isupper()


def test_a_failure_with_one_well_measured_keeps_the_light_and_the_holder_when_the_rest_were_off_in_size() -> (
    None
):
    # A well that was measured has the plate's size (a size off is what is passed over):
    # one measured says the type is right, and "check the plate type" would send the
    # operator to the wrong place (m3 §33.12 D16).
    passed = [(f"A{k}", size_why(6900.0)) for k in range(1, 3)]

    first, second = failure_reason(
        1, passed, search_um=1600.0, plate="96-well", diameter_um=6400.0
    ).split("\n")

    assert first == (
        "no registration: 1 of 2 wells measured, 2 passed over: check that the light is "
        "on and the plate lies in its holder, then run again."
    )
    assert "plate type" not in first
    # Line 2 is as it was.
    assert second.startswith(
        "Started where the holder puts each well and searched within 1600 µm of that; "
        "passed over: A1 (measures 6900 µm across); "
    )


def test_the_size_line_names_the_plate_and_the_diameter_it_is_given() -> None:
    # A second plate, so that neither the name nor the diameter can be the 96-well's by
    # accident: the 24-well's nominal well is 15.6 mm (twice a radius of 7 800 µm).
    passed = [(f"B{k}", size_why(12000.0)) for k in range(2, 5)]

    first, _ = failure_reason(
        0, passed, search_um=3900.0, plate="24-well", diameter_um=15600.0
    ).split("\n")

    assert first == (
        "no registration: 0 of 2 wells measured, 3 passed over for a size off the "
        "24-well plate's 15600 µm: check the plate type, then run again."
    )


def test_a_failure_with_one_other_reason_keeps_the_light_and_the_holder() -> None:
    # Four wells passed over for their size and one for no wall: a mix is not the plate's
    # type alone, and "check the plate type" would hide the light (§33 D11).
    passed = [(f"A{k}", size_why(6900.0)) for k in range(1, 5)]
    passed.append(("A5", "no wall on the +X side"))

    first, _ = failure_reason(
        0, passed, search_um=1600.0, plate="96-well", diameter_um=6400.0
    ).split("\n")

    assert first == (
        "no registration: 0 of 2 wells measured, 5 passed over: check that the light is "
        "on and the plate lies in its holder, then run again."
    )
    # `all` of an empty list is true, so no well passed over must not read as a size.
    nothing, _ = failure_reason(
        0, [], search_um=1600.0, plate="96-well", diameter_um=6400.0
    ).split("\n")
    assert "check that the light is on" in nothing


def test_a_failure_is_two_lines_and_one_next_action() -> None:
    passed = [("B3", "no wall on the +X side"), ("C2", "wall lost on the -Y side")]

    reason = failure_reason(
        1, passed, search_um=3915.0, plate="96-well", diameter_um=6400.0
    )

    first, second = reason.split("\n")
    assert first == (
        "no registration: 1 of 2 wells measured, 2 passed over: check that the light is "
        "on and the plate lies in its holder, then run again."
    )
    assert second == (
        "Started where the holder puts each well and searched within 3915 µm of that; "
        "passed over: B3 (no wall on the +X side); C2 (wall lost on the -Y side). If it "
        "fails again, an expert registers the plate on the bench."
    )
    # The page shows a failure on one line: line 1 ends with a stop, line 2 opens with a capital.
    assert first.endswith(".")
    assert second[0].isupper()


def test_a_failure_stays_under_the_bounds_in_the_worst_case() -> None:
    # Nine wells passed over (6 asked and 3 spare), each for the longest reason, and the
    # sentence a refusal gets after the autofocus was switched off (FM-205, FM-288).
    passed = [(f"A{k}", "walls do not make a circle") for k in range(1, 10)]

    reason = failure_reason(
        0, passed, search_um=3915.0, plate="96-well", diameter_um=6400.0
    )

    first, second = reason.split("\n")
    assert len(first) == 131
    assert len(first) < 160
    assert second.count("; and 5 more") == 1
    assert len(reason + AUTOFOCUS_LEFT_OFF) < 600
    for ch in "<>/\\":
        assert ch not in reason + AUTOFOCUS_LEFT_OFF

    # The same nine wells passed over for their size, with a well of five digits (§33 D11
    # measured 135 characters at line 1 and 541 for the whole at the worst).
    sized = [(f"A{k}", size_why(12345.0)) for k in range(1, 10)]
    size_reason = failure_reason(
        0, sized, search_um=3915.0, plate="96-well", diameter_um=6400.0
    )

    size_first, size_second = size_reason.split("\n")
    assert len(size_first) == 135
    assert len(size_first) < 160
    assert size_second.count("; and 5 more") == 1
    assert len(size_reason + AUTOFOCUS_LEFT_OFF) < 600
    for ch in "<>/\\":
        assert ch not in size_reason + AUTOFOCUS_LEFT_OFF


@pytest.mark.parametrize(
    ("name", "refused", "accepted"),
    [
        ("wells_to_measure", (1, 7), (2, 6)),
        ("spare_wells", (-1, 4), (0, 3)),
    ],
)
def test_the_bounds_of_the_wells_to_measure_and_the_spare_wells(
    name: str, refused: tuple[int, int], accepted: tuple[int, int]
) -> None:
    # Two wells fix the rotation and six is the most `refs` takes; two spares cover the two
    # wells session 7 lost and three is the most a run may try (m3 §33 D5); the walk's frame
    # bound refuses the largest pair at some geometries, and the plugin checks that.
    for value in refused:
        with pytest.raises(ValidationError, match=name):
            PlateWallsParams(**{name: value})
    for value in accepted:
        assert getattr(PlateWallsParams(**{name: value}), name) == value
    assert PlateWallsParams().wells_to_measure == 3
    assert PlateWallsParams().spare_wells == 2
