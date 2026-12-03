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
from smc.plugins.objectives import plate_for_objective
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
