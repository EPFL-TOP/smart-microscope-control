"""The registration's Z, and a start plane compared with it (m3 §29, #731).

At the Ti2-E the operator focused the 40x by eye 47 µm above the cells on the glass. The
plate carries the Z ``plate-walls`` ran at under the 10x (``focus_z_um``), and ``start_plane``
says whether a start Z lies above it, where the profile puts the 40x's glass plane under the
10x's focus. Every number and every text below is written here, from the plan's worked
example (4195.02 µm by eye at C5, the wrong plane at 4222, the good one at 4172.02), and never
read from the code under test (FM-124). The plates are built by hand with the Ti2-E's labels.
"""

from __future__ import annotations

import json
import math

import pytest

from smc.hardware.capabilities import ObjectiveOffset
from smc.plugins.objectives import (
    StartPlane,
    plate_for_objective,
    start_plane,
    start_plane_on_map,
)
from smc.plugins.slots import PlateResult

FOUR = "1-Plan Fluor 4x"
TEN = "2-Plan Fluor 10x"
FORTY = "3-Plan Apo LmbdD0.25 40x"
#: The Z plate-walls ran at under the 10x at C5, session 7, plate 1 (µm).
REFERENCE_Z_UM = 4195.02
#: The profile's relation for the Ti2-E: the 40x's glass plane under the 10x's focus.
UNDER = {FORTY: TEN}
MEASURED = "2026-12-01, session 7 (#737, F16)"


def _plate(
    *,
    objective: str | None = TEN,
    focus_z_um: float | None = REFERENCE_Z_UM,
    method: str = "wall-images",
) -> PlateResult:
    """A 24-well plate registered by ``method`` under ``objective``, with the Z it ran at."""
    return PlateResult.model_validate(
        {
            "assumed": ["well pitch from the plate definition"],
            "plate": "24-well",
            "a1_center_xy_um": [1234.5, -987.6],
            "rotation_deg": 0.25,
            "method": method,
            "residual_um": None,
            "scale_error": None,
            "n_refs": 0,
            "objective": objective,
            "focus_z_um": focus_z_um,
        }
    )


class _Turret:
    """A turret double that hands out a measured XY offset for the 10x and the 40x, and never turns."""

    def offset(self, label: str) -> ObjectiveOffset:
        xy_um = {TEN: (5.0, -2.5), FORTY: (-32.5, 9.75)}.get(label)
        return ObjectiveOffset(label, TEN, xy_um, None, MEASURED)


# -- the slot: focus_z_um -------------------------------------------------------------


def test_a_plate_without_a_z_is_written_as_before() -> None:
    # The key is left out when None, so an older smc, whose model refuses a key it does
    # not know, still reads the plate (FM-107).
    bare = _plate(focus_z_um=None)

    assert bare.focus_z_um is None
    assert "focus_z_um" not in json.loads(bare.model_dump_json())
    assert "focus_z_um" not in bare.model_dump()
    assert PlateResult.model_validate_json(bare.model_dump_json()) == bare

    recorded = _plate(focus_z_um=REFERENCE_Z_UM)

    assert json.loads(recorded.model_dump_json())["focus_z_um"] == REFERENCE_Z_UM
    assert recorded.model_dump()["focus_z_um"] == REFERENCE_Z_UM
    read_back = PlateResult.model_validate_json(recorded.model_dump_json())
    assert read_back == recorded
    assert read_back.focus_z_um == REFERENCE_Z_UM


def test_a_plate_written_before_the_z_existed_still_loads() -> None:
    dump = _plate(focus_z_um=None).model_dump()
    assert "focus_z_um" not in dump

    assert PlateResult.model_validate(dump).focus_z_um is None


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_a_registration_z_that_is_not_a_number_is_refused(bad: float) -> None:
    with pytest.raises(ValueError, match="focus_z_um"):
        _plate(focus_z_um=bad)


def test_turning_the_plate_keeps_its_registration_z() -> None:
    # Nothing moved and nothing was measured again: the Z was read at the plate's own
    # objective, and the turn only renames the wells.
    turned = _plate(focus_z_um=REFERENCE_Z_UM).turned()

    assert turned.orientation == "turned-180"
    assert turned.focus_z_um == REFERENCE_Z_UM
    assert turned.turned().focus_z_um == REFERENCE_Z_UM


def test_a_plate_moved_into_another_objectives_frame_carries_no_registration_z() -> (
    None
):
    # `_translated` labels the plate with the 40x: a Z read under the 10x would then read as
    # the 40x's, which it never was (FM-216).
    plate = _plate(objective=TEN, focus_z_um=REFERENCE_Z_UM)

    moved = plate_for_objective(plate, FORTY, _Turret())

    assert moved.shift_um == (-37.5, 12.25)
    assert moved.plate.objective == FORTY
    assert moved.plate.focus_z_um is None
    assert "focus_z_um" not in moved.plate.model_dump()
    # The registration itself is untouched.
    assert plate.focus_z_um == REFERENCE_Z_UM

    # To the plate's own objective the plate itself comes back, Z kept.
    same = plate_for_objective(plate, TEN, _Turret())

    assert same.plate is plate
    assert same.plate.focus_z_um == REFERENCE_Z_UM


# -- the comparison: start_plane ------------------------------------------------------


def test_a_start_above_the_registrations_focus_is_above() -> None:
    # The wrong plane of session 7, plate 1: 4222 µm, 27.0 µm above the 10x's focus.
    plane = start_plane(UNDER, _plate(), FORTY, 4222.0)

    assert plane is not None
    assert plane.above is True
    assert plane.why_not is None
    assert (plane.objective, plane.z_um) == (FORTY, 4222.0)
    assert (plane.reference, plane.reference_z_um) == (TEN, REFERENCE_Z_UM)
    assert plane.text() == (
        "the start Z 4222.00 µm lies 27.0 µm above the Z plate-walls ran at under "
        f"{TEN} (4195.02 µm), and the profile's [focus_plane] puts the glass plane "
        f"under {FORTY} under that focus: this is probably a plane above the glass "
        "(#731)"
    )


def test_the_glass_plane_under_the_registrations_focus_passes_and_says_it_is_not_proven() -> (
    None
):
    # The first sharp plane met from below at C5: 4172.02 µm, 23.0 µm under.
    plane = start_plane(UNDER, _plate(), FORTY, 4172.02)

    assert plane is not None
    assert plane.above is False
    assert plane.why_not is None
    assert plane.text() == (
        "the start Z 4172.02 µm lies 23.0 µm under the Z plate-walls ran at under "
        f"{TEN} (4195.02 µm), as the profile's [focus_plane] has the glass plane "
        f"under {FORTY}; whether it is the glass's first sharp plane was not "
        "measured"
    )


def test_a_start_at_the_registrations_focus_is_not_above() -> None:
    # The margin is 0 and `z > reference` refuses: an equal Z passes, and reads `0.0`,
    # never `-0.0`.
    plane = start_plane(UNDER, _plate(), FORTY, REFERENCE_Z_UM)

    assert plane is not None
    assert plane.above is False
    assert "lies 0.0 µm under the Z plate-walls ran at" in plane.text()
    assert "-0.0" not in plane.text()


def test_a_start_a_hair_above_the_registrations_focus_is_above() -> None:
    # No rounding before the comparison: 4195.02 and 4195.03 are two floats, and the
    # second is above, however the text rounds it.
    plane = start_plane(UNDER, _plate(), FORTY, 4195.03)

    assert plane is not None
    assert plane.above is True
    assert "lies 0.0 µm above the Z plate-walls ran at" in plane.text()


def test_one_objective_or_a_stand_that_names_no_relation_is_not_asked() -> None:
    # The scan at the registration's own objective has nothing to compare, and a stand
    # whose profile names no relation is not asked at all (no line, no refusal).
    assert start_plane(UNDER, _plate(objective=FORTY), FORTY, 4222.0) is None
    assert start_plane({}, _plate(), FORTY, 4222.0) is None
    assert start_plane({}, _plate(objective=None), FORTY, 4222.0) is None


def test_an_objective_the_profile_does_not_name_is_not_compared() -> None:
    # The 4x is not named: nothing is known about its glass plane.
    plane = start_plane(UNDER, _plate(), FOUR, 4222.0)

    assert plane is not None
    assert plane.above is False
    assert plane.reference is None
    assert plane.reference_z_um is None
    assert plane.why_not == (
        "the profile's [focus_plane] does not say under which objective's focus "
        f"the glass plane under {FOUR} lies"
    )
    assert plane.text() == (
        "the start plane was not checked against the registration's focus: "
        f"{plane.why_not}"
    )


@pytest.mark.parametrize(
    ("registered", "named"),
    [(FOUR, FOUR), (None, "no named objective")],
    ids=["the-4x", "no-named-objective"],
)
def test_a_plate_registered_under_another_objective_is_not_compared(
    registered: str | None, named: str
) -> None:
    plane = start_plane(UNDER, _plate(objective=registered), FORTY, 4222.0)

    assert plane is not None
    assert plane.above is False
    assert plane.reference == TEN
    assert plane.reference_z_um is None
    assert plane.why_not == (
        f"the plate was registered under {named}, and the profile's [focus_plane] "
        f"puts the glass plane under {FORTY} under {TEN}'s focus"
    )


@pytest.mark.parametrize(
    ("method", "why"),
    [
        (
            "wall-images",
            "plate-walls recorded no Z for it (an smc before #731, a Z it could not "
            "read, or an autofocus it switched off)",
        ),
        ("seed", "a registration by seed records no Z"),
        ("references", "a registration by references records no Z"),
    ],
)
def test_a_registration_without_a_z_is_not_compared(method: str, why: str) -> None:
    plane = start_plane(UNDER, _plate(focus_z_um=None, method=method), FORTY, 4222.0)

    assert plane is not None
    assert plane.above is False
    assert plane.why_not == why
    assert plane.text() == (
        f"the start plane was not checked against the registration's focus: {why}"
    )


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_a_z_that_is_not_a_number_is_refused(bad: float) -> None:
    with pytest.raises(ValueError, match=r"Z .* µm is not a number"):
        start_plane(UNDER, _plate(), FORTY, bad)


def test_the_order_of_the_reasons_is_the_designs() -> None:
    # An objective the profile does not name is the first reason, whatever else is
    # missing; a plate under another objective comes before a plate without a Z.
    first = start_plane(UNDER, _plate(objective=FOUR, focus_z_um=None), TEN, 4222.0)
    second = start_plane(UNDER, _plate(objective=FOUR, focus_z_um=None), FORTY, 4222.0)

    assert first is not None
    assert first.why_not is not None
    assert first.why_not.startswith("the profile's [focus_plane] does not say")
    assert second is not None
    assert second.why_not is not None
    assert second.why_not.startswith("the plate was registered under")


def test_a_start_plane_that_was_compared_says_so_exactly_when_it_has_no_reason() -> (
    None
):
    compared = start_plane(UNDER, _plate(), FORTY, 4172.02)
    skipped = start_plane(UNDER, _plate(focus_z_um=None), FORTY, 4172.02)

    assert isinstance(compared, StartPlane)
    assert isinstance(skipped, StartPlane)
    assert compared.why_not is None
    assert compared.reference_z_um is not None
    assert skipped.why_not is not None
    assert skipped.reference_z_um is None


# -- against the focus map: start_plane_on_map (m3 §29.11, #777) -----------------------


def test_a_start_above_the_maps_z_is_above_and_names_the_well() -> None:
    # The wrong plane of session 7, plate 1, against a map whose locked 10x frames read
    # 4195.02 µm in C5: the start anchor is +27.0 µm.
    plane = start_plane_on_map(UNDER, TEN, FORTY, 4222.0, REFERENCE_Z_UM, "C5")

    assert plane is not None
    assert plane.above is True
    assert plane.why_not is None
    assert (plane.reference, plane.reference_z_um) == (TEN, REFERENCE_Z_UM)
    assert plane.against == "the focus map's Z here in C5"
    assert plane.text() == (
        "the start Z 4222.00 µm lies 27.0 µm above the focus map's Z here in C5 under "
        f"{TEN} (4195.02 µm), and the profile's [focus_plane] puts the glass plane "
        f"under {FORTY} under that focus: this is probably a plane above the glass "
        "(#731)"
    )


def test_a_start_under_or_at_the_maps_z_passes() -> None:
    under = start_plane_on_map(UNDER, TEN, FORTY, 4172.02, REFERENCE_Z_UM, "C5")
    equal = start_plane_on_map(UNDER, TEN, FORTY, REFERENCE_Z_UM, REFERENCE_Z_UM, "C5")

    assert under is not None
    assert under.above is False
    assert under.text() == (
        "the start Z 4172.02 µm lies 23.0 µm under the focus map's Z here in C5 under "
        f"{TEN} (4195.02 µm), as the profile's [focus_plane] has the glass plane "
        f"under {FORTY}; whether it is the glass's first sharp plane was not "
        "measured"
    )
    assert equal is not None
    assert equal.above is False
    assert "lies 0.0 µm under the focus map's Z here in C5" in equal.text()
    assert "-0.0" not in equal.text()


@pytest.mark.parametrize(
    ("under_focus_of", "map_objective", "why"),
    [
        ({}, TEN, None),
        (UNDER, FORTY, None),
        (
            {FOUR: TEN},
            TEN,
            "the profile's [focus_plane] does not say under which objective's focus "
            f"the glass plane under {FORTY} lies",
        ),
        (
            UNDER,
            FOUR,
            f"the focus map was scanned under {FOUR}, and the profile's [focus_plane] "
            f"puts the glass plane under {FORTY} under {TEN}'s focus",
        ),
        (
            UNDER,
            None,
            "the focus map was scanned under no named objective, and the profile's "
            f"[focus_plane] puts the glass plane under {FORTY} under {TEN}'s focus",
        ),
    ],
    ids=[
        "no-relation",
        "map-at-the-scans-objective",
        "objective-not-named",
        "map-under-another-objective",
        "map-under-no-named-objective",
    ],
)
def test_start_plane_on_map_says_why_it_did_not_compare(
    under_focus_of: dict[str, str], map_objective: str | None, why: str | None
) -> None:
    plane = start_plane_on_map(
        under_focus_of, map_objective, FORTY, 4222.0, REFERENCE_Z_UM, "C5"
    )

    if why is None:
        assert plane is None
        return
    assert plane is not None
    assert plane.above is False
    assert plane.reference_z_um is None
    assert plane.why_not == why
    assert plane.text() == (
        f"the start plane was not checked against the registration's focus: {why}"
    )


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("which", ["start", "map"])
def test_start_plane_on_map_refuses_a_z_that_is_not_a_number(
    bad: float, which: str
) -> None:
    z_um, map_z_um = (bad, REFERENCE_Z_UM) if which == "start" else (4172.02, bad)

    with pytest.raises(ValueError, match=r"Z .* µm is not a number"):
        start_plane_on_map(UNDER, TEN, FORTY, z_um, map_z_um, "C5")


def test_the_plate_walls_texts_are_unchanged_by_against() -> None:
    # `against` defaults to §29.5's words, so a plate's comparison reads as it did before
    # #777, byte for byte.
    above = StartPlane(FORTY, 4222.0, TEN, REFERENCE_Z_UM, None)
    under = StartPlane(FORTY, 4172.02, TEN, REFERENCE_Z_UM, None)

    assert above.against == "the Z plate-walls ran at"
    assert above.text() == (
        "the start Z 4222.00 µm lies 27.0 µm above the Z plate-walls ran at under "
        f"{TEN} (4195.02 µm), and the profile's [focus_plane] puts the glass plane "
        f"under {FORTY} under that focus: this is probably a plane above the glass "
        "(#731)"
    )
    assert under.text() == (
        "the start Z 4172.02 µm lies 23.0 µm under the Z plate-walls ran at under "
        f"{TEN} (4195.02 µm), as the profile's [focus_plane] has the glass plane "
        f"under {FORTY}; whether it is the glass's first sharp plane was not "
        "measured"
    )
