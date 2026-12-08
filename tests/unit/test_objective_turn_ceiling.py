"""The ceiling a turn leaves the new objective under (m2 §15.6, #776).

``turn_ceiling`` is ``start_plane``'s relation read before a turn: the 40x's glass
plane lies under the 10x's focus on the Ti2-E (``[focus_plane]``), so a turn to
the 40x after a plate registered under the 10x is capped at the Z plate-walls ran
at. The plates are built by hand with the Ti2-E's labels, and every number is
written here (FM-124).
"""

from __future__ import annotations

import pytest

from smc.plugins.objectives import TurnCeiling, turn_ceiling
from smc.plugins.slots import PlateResult

FOUR = "1-Plan Fluor 4x"
TEN = "2-Plan Fluor 10x"
FORTY = "3-Plan Apo LmbdD0.25 40x"
#: The Z plate-walls ran at under the 10x at C5, session 7, plate 1 (µm).
FOCUS_Z_UM = 4195.02
UNDER = {FORTY: TEN}


def _plate(
    *, objective: str | None = TEN, focus_z_um: float | None = FOCUS_Z_UM
) -> PlateResult:
    return PlateResult.model_validate(
        {
            "assumed": [],
            "plate": "24-well",
            "a1_center_xy_um": [1234.5, -987.6],
            "rotation_deg": 0.25,
            "method": "wall-images",
            "residual_um": None,
            "scale_error": None,
            "n_refs": 0,
            "objective": objective,
            "focus_z_um": focus_z_um,
        }
    )


def test_the_40x_after_a_10x_plate_with_a_focus_is_capped_at_that_focus() -> None:
    assert turn_ceiling(UNDER, _plate(), FORTY) == TurnCeiling(FOCUS_Z_UM, TEN)


@pytest.mark.parametrize(
    ("under_focus_of", "plate", "objective"),
    [
        (UNDER, _plate(), TEN),  # the plate's own objective: a turn back, not capped
        (UNDER, _plate(objective=FOUR), FORTY),  # a plate under another objective
        (UNDER, _plate(objective=None), FORTY),  # a plate under no named objective
        (UNDER, _plate(focus_z_um=None), FORTY),  # a registration with no focus
        (UNDER, None, FORTY),  # no plate
        ({}, _plate(), FORTY),  # an empty map: the stand is not asked
        (UNDER, _plate(), FOUR),  # an objective the map does not name
    ],
    ids=[
        "own-objective",
        "other-objective",
        "no-objective",
        "no-focus",
        "no-plate",
        "empty-map",
        "unnamed",
    ],
)
def test_no_ceiling_where_the_relation_does_not_hold(
    under_focus_of: dict[str, str], plate: PlateResult | None, objective: str
) -> None:
    assert turn_ceiling(under_focus_of, plate, objective) is None


@pytest.mark.parametrize("z_um", [float("nan"), float("inf")])
def test_a_focus_that_is_not_finite_gives_no_ceiling(z_um: float) -> None:
    # Built past validation: the function never raises, whatever a record holds.
    plate = _plate().model_copy(update={"focus_z_um": z_um})
    assert turn_ceiling(UNDER, plate, FORTY) is None
