"""What ``plate-walls`` records when smc chose the wells: ``chosen`` and ``passed_over`` (m3 §33.5, #775).

A registration with ``refs`` is written as it always was, key for key, so that an older smc
still reads it (FM-107); one whose wells were chosen carries two more keys, which an older smc
refuses, as intended. The wells and the numbers are written here by hand, never read from the
code under test (FM-124).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from smc.plugins.slots import PlateResult
from smc.plugins.slots.plate import WallImages, WellPassedOver

#: The keys a ``WallImages`` was written with before the choice existed (m3 §17.2).
KEYS_BEFORE_THE_CHOICE = {
    "objective",
    "pixel_size_um",
    "image_shape_px",
    "search_um",
    "wells",
    "frames",
    "folder",
    "elapsed_s",
}


def _fit(well: str, x_um: float, y_um: float, *, recorded: tuple[float, float]) -> Any:
    """One measured well of the Ti2-E's 24-well, as ``plate-walls`` writes it (JSON-shaped)."""
    return {
        "well": well,
        "recorded_xy_um": list(recorded),
        "center_xy_um": [x_um, y_um],
        "diameter_um": 15600.0,
        "size_error": 0.0,
        "rms_um": 3.0,
        "n_points": 800,
        "walls": [
            {"side": side, "x_um": x_um, "y_um": y_um, "n_points": 200, "frames": 4}
            for side in ("+X", "+Y", "-X", "-Y")
        ],
    }


def _plate(
    *,
    chosen: bool | None = None,
    passed_over: list[dict[str, Any]] | None = None,
    wells: tuple[str, str] = ("B2", "C5"),
) -> dict[str, Any]:
    """A 24-well registered by two wells, as a dump; ``chosen`` and ``passed_over`` are left out when ``None``."""
    walls: dict[str, Any] = {
        "objective": "2-Plan Fluor 10x",
        "pixel_size_um": 1.412,
        "image_shape_px": [2048, 2048],
        "search_um": 3900.0,
        "wells": [
            _fit(wells[0], -28775.0, 9400.0, recorded=(-28900.0, 9500.0)),
            _fit(wells[1], 29575.0, -10050.0, recorded=(29500.0, -10000.0)),
        ],
        "frames": 56,
        "folder": "plate-walls/abc123",
        "elapsed_s": 17.2,
    }
    if chosen is not None:
        walls["chosen"] = chosen
    if passed_over is not None:
        walls["passed_over"] = passed_over
    return {
        "assumed": [],
        "plate": "24-well",
        "a1_center_xy_um": [-28775.0, 9400.0],
        "rotation_deg": 0.0,
        "method": "wall-images",
        "residual_um": 4.0,
        "scale_error": 0.0001,
        "n_refs": 2,
        "refs": [
            {"well": wells[0], "x_um": -28775.0, "y_um": 9400.0},
            {"well": wells[1], "x_um": 29575.0, "y_um": -10050.0},
        ],
        "walls": walls,
    }


def _passed(well: str = "B3", why: str = "no wall on the +X side") -> dict[str, Any]:
    return {"well": well, "recorded_xy_um": [-8650.0, 9400.0], "why": why}


def test_a_registration_with_refs_is_dumped_with_the_keys_it_always_had() -> None:
    # FM-107: an older smc refuses a key it does not know, so a registration that was not
    # chosen is written without the two new ones, in Python and in JSON.
    plate = PlateResult.model_validate(_plate())

    assert plate.walls is not None
    assert plate.walls.chosen is False
    assert plate.walls.passed_over == ()
    assert set(plate.model_dump()["walls"]) == KEYS_BEFORE_THE_CHOICE
    assert set(json.loads(plate.model_dump_json())["walls"]) == KEYS_BEFORE_THE_CHOICE
    assert set(plate.walls.model_dump()) == KEYS_BEFORE_THE_CHOICE


def test_a_record_written_before_the_choice_loads_with_no_choice() -> None:
    dump = json.loads(PlateResult.model_validate(_plate()).model_dump_json())
    assert "chosen" not in dump["walls"]

    loaded = PlateResult.model_validate(dump)

    assert loaded.walls is not None
    assert loaded.walls.chosen is False
    assert loaded.walls.passed_over == ()
    assert [fit.well for fit in loaded.walls.wells] == ["B2", "C5"]


def test_a_chosen_registration_round_trips_in_json() -> None:
    passed = [
        _passed("B3", "no wall on the +X side"),
        _passed("C2", "wall lost on the -Y side"),
    ]
    plate = PlateResult.model_validate(_plate(chosen=True, passed_over=passed))

    written = json.loads(plate.model_dump_json())

    assert written["walls"]["chosen"] is True
    assert written["walls"]["passed_over"] == passed
    read_back = PlateResult.model_validate_json(plate.model_dump_json())
    assert read_back == plate
    assert read_back.walls is not None
    assert read_back.walls.passed_over == (
        WellPassedOver(
            well="B3", recorded_xy_um=(-8650.0, 9400.0), why="no wall on the +X side"
        ),
        WellPassedOver(
            well="C2", recorded_xy_um=(-8650.0, 9400.0), why="wall lost on the -Y side"
        ),
    )
    # A chosen registration that lost no well says it was chosen and omits the empty list.
    clean = PlateResult.model_validate(_plate(chosen=True))
    assert json.loads(clean.model_dump_json())["walls"]["chosen"] is True
    assert "passed_over" not in json.loads(clean.model_dump_json())["walls"]
    assert PlateResult.model_validate_json(clean.model_dump_json()) == clean


def test_wells_passed_over_without_chosen_are_refused() -> None:
    # `passed_over` is smc's own account of the wells it chose: with `refs` there is none.
    with pytest.raises(ValidationError, match="passed_over"):
        PlateResult.model_validate(_plate(chosen=False, passed_over=[_passed()]))
    with pytest.raises(ValidationError, match="passed_over"):
        PlateResult.model_validate(_plate(passed_over=[_passed()]))
    with pytest.raises(ValidationError, match="chosen"):
        WallImages.model_validate(
            {**_plate()["walls"], "chosen": False, "passed_over": [_passed()]}
        )


def test_turning_the_plate_renames_the_wells_passed_over() -> None:
    # B2 on a 24-well (4 rows, 6 columns) is C5 once the plate is turned 180°: row 1 -> 2,
    # column index 1 -> 4 (m3 §24 D6). The wells measured are renamed with them.
    plate = PlateResult.model_validate(
        _plate(
            chosen=True,
            passed_over=[_passed("B2"), _passed("A1", "wall lost on the -X side")],
        )
    )

    turned = plate.turned()

    assert turned.walls is not None
    assert [passed.well for passed in turned.walls.passed_over] == ["C5", "D6"]
    assert [passed.why for passed in turned.walls.passed_over] == [
        "no wall on the +X side",
        "wall lost on the -X side",
    ]
    assert turned.walls.chosen is True
    assert [fit.well for fit in turned.walls.wells] == ["C5", "B2"]
    # The positions the stage was sent to are where it went: nothing moved, so nothing changes.
    assert [passed.recorded_xy_um for passed in turned.walls.passed_over] == [
        (-8650.0, 9400.0),
        (-8650.0, 9400.0),
    ]
