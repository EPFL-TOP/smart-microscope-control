"""The ``objective-shift`` record after #1043: the fields it gained are left out of the dump when ``None``, and a record from before them loads (m3 §34.8 D16, FM-107).

The first run at a stand (the Ti2-E, 2026-12-15) wrote its record with the code of before
#1043: its ``shift_xy_um`` is the walls' fit, (-48.1, +51.2) µm, where the droplets of the
same frames say (+17, -38). That record has to load with this code, with ``measured_from``
``None``, so that ``nis-export`` can say it applies none of it; and a record this code writes
with nothing to say in the new fields is written exactly as before, so that an older smc reads
it.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from smc.plugins.slots import (
    EdgeTexture,
    ObjectiveShiftResult,
    ShiftEdge,
    ShiftWell,
)

#: The ``result`` of the run's ``objective-shift`` stage, as the Ti2-E's run of 2026-12-15
#: wrote it (plate-to-nis v10, well B3), written out: no field of #1043 in it.
RECORD_OF_2026_12_15: dict[str, Any] = {
    "assumed": [
        "only B3 gave a shift: no second well checked it",
        "the profile holds no shift between 2-Plan Fluor 10x and 3-Plan Apo LmbdD0.25 "
        "40x to compare with",
    ],
    "origin": "2-Plan Fluor 10x",
    "target": "3-Plan Apo LmbdD0.25 40x",
    "wells": [
        {
            "well": "B3",
            "edges": [
                {
                    "side": "+Y",
                    "first": "target",
                    "origin": {
                        "side": "+Y",
                        "x_um": 10088.5,
                        "y_um": -2169.8,
                        "n_points": 176,
                        "frames": 1,
                        "file": "B3_+Y.tif",
                        "z_um": 4186.66,
                    },
                    "target": {
                        "side": "+Y",
                        "x_um": 10088.6,
                        "y_um": -2169.7,
                        "n_points": 176,
                        "frames": 2,
                        "file": "B3_+Y.tif",
                        "z_um": 4139.54,
                    },
                    "moved_um": 0.14142135623750243,
                    "problem": None,
                },
                {
                    "side": "-X",
                    "first": "origin",
                    "origin": {
                        "side": "-X",
                        "x_um": 2353.0,
                        "y_um": -9946.8,
                        "n_points": 176,
                        "frames": 2,
                        "file": "B3_-X.tif",
                        "z_um": 4186.78,
                    },
                    "target": {
                        "side": "-X",
                        "x_um": 2353.1,
                        "y_um": -9946.7,
                        "n_points": 176,
                        "frames": 1,
                        "file": "B3_-X.tif",
                        "z_um": 4139.32,
                    },
                    "moved_um": 0.14142135623750243,
                    "problem": None,
                },
            ],
            "origin_centre_xy_um": [10095.70605268157, -9970.289705983436],
            "target_centre_xy_um": [10047.604408470082, -9919.0450747984],
            "radius_um": 7749.842360060672,
            "rms_um": 2.3829221816813826,
            "shift_xy_um": [-48.10164421148693, 51.24463118503627],
            "problem": None,
        }
    ],
    "shift_xy_um": [-48.10164421148693, 51.24463118503627],
    "spread_um": None,
    "max_spread_um": 5.0,
    "problem": None,
    "profile_xy_um": None,
    "calibration_origin": "the run document",
    "calibration_target": "local/scans/2026-12-15-s12/t3/calibrations/position-3.json",
    "frames": 6,
    "folder": "objective-shift/63a13727ffd1",
    "elapsed_s": 20.108785200000057,
}

NEW_KEYS = ("measured_from", "texture", "walls_shift_xy_um")


def _keys(value: Any) -> set[str]:
    """Every key of a dumped record, at any depth."""
    found: set[str] = set()
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            found.update(item)
            stack.extend(item.values())
        elif isinstance(item, list | tuple):
            stack.extend(item)
    return found


def test_a_record_from_before_1043_loads_with_measured_from_none() -> None:
    loaded = ObjectiveShiftResult.model_validate(RECORD_OF_2026_12_15)

    # Its shift is the walls': what `nis-export` must not apply (m3 §34.8 D17).
    assert loaded.measured_from is None
    assert loaded.shift_xy_um == pytest.approx((-48.10164421148693, 51.24463118503627))
    (well,) = loaded.wells
    assert well.walls_shift_xy_um is None
    assert [edge.texture for edge in well.edges] == [None, None]
    # Written back it is the record it was, key for key.
    assert loaded.model_dump(mode="json") == RECORD_OF_2026_12_15


def test_the_new_fields_are_left_out_of_the_dump_when_none() -> None:
    loaded = ObjectiveShiftResult.model_validate(RECORD_OF_2026_12_15)

    for dump in (loaded.model_dump(), loaded.model_dump(mode="json")):
        assert not (_keys(dump) & set(NEW_KEYS))
    assert not (_keys(loaded.model_dump_json()) & set(NEW_KEYS))
    assert "measured_from" not in loaded.model_dump_json()
    assert "walls_shift_xy_um" not in loaded.model_dump_json()
    assert '"texture"' not in loaded.model_dump_json()


def test_the_new_fields_are_kept_in_the_dump_when_they_hold_something() -> None:
    texture = EdgeTexture(
        shift_xy_um=(16.9, -43.0), peak=0.35, ratio=2.76, problem=None
    )
    edge = ShiftEdge.model_validate(
        {**RECORD_OF_2026_12_15["wells"][0]["edges"][0], "texture": texture}
    )
    well = ShiftWell.model_validate(
        {
            **RECORD_OF_2026_12_15["wells"][0],
            "edges": [edge],
            "shift_xy_um": [17.0, -38.0],
            "walls_shift_xy_um": [-48.1, 51.2],
        }
    )
    result = ObjectiveShiftResult.model_validate(
        {
            **RECORD_OF_2026_12_15,
            "wells": [well],
            "shift_xy_um": [17.0, -38.0],
            "measured_from": "texture",
        }
    )

    dump = result.model_dump(mode="json")

    assert dump["measured_from"] == "texture"
    assert dump["wells"][0]["walls_shift_xy_um"] == [-48.1, 51.2]
    assert dump["wells"][0]["edges"][0]["texture"] == {
        "shift_xy_um": [16.9, -43.0],
        "peak": 0.35,
        "ratio": 2.76,
        "problem": None,
    }
    assert ObjectiveShiftResult.model_validate(dump) == result


def test_measured_from_is_texture_or_nothing() -> None:
    # `nis-export` applies a shift only for "texture": another word is refused at load,
    # never carried as if it were one.
    with pytest.raises(ValidationError, match="measured_from"):
        ObjectiveShiftResult.model_validate(
            {**RECORD_OF_2026_12_15, "measured_from": "walls"}
        )


def test_an_edge_that_did_not_tell_keeps_its_reason() -> None:
    reason = (
        "the texture does not tell: the best match is 1.10 times the next, 1.5 asked"
    )
    texture = EdgeTexture(shift_xy_um=None, peak=0.2, ratio=1.1, problem=reason)
    edge = ShiftEdge.model_validate(
        {**RECORD_OF_2026_12_15["wells"][0]["edges"][0], "texture": texture}
    )

    dump = edge.model_dump(mode="json")

    assert dump["texture"] == {
        "shift_xy_um": None,
        "peak": 0.2,
        "ratio": 1.1,
        "problem": reason,
    }
    assert ShiftEdge.model_validate(dump).texture == texture


# The two matrices #1056 added (m3 §34.9 D21): the calibration of each objective as the run
# measured with it, so that the overlay draws the frames with what the measure used.
ORIGIN_MATRIX = ((0.65, 0.01), (-0.01, 0.65))
TARGET_MATRIX = ((0.1625, 0.004), (-0.004, 0.1625))
MATRIX_KEYS = ("origin_matrix_um_per_px", "target_matrix_um_per_px")


def test_a_result_keeps_the_two_matrices_and_leaves_them_out_when_none() -> None:
    old = ObjectiveShiftResult.model_validate(RECORD_OF_2026_12_15)
    kept = ObjectiveShiftResult.model_validate(
        {
            **RECORD_OF_2026_12_15,
            "origin_matrix_um_per_px": ORIGIN_MATRIX,
            "target_matrix_um_per_px": TARGET_MATRIX,
        }
    )

    # None: the dump is key for key what it was, in every dump a document is written with.
    for dump in (old.model_dump(), old.model_dump(mode="json")):
        assert not (_keys(dump) & set(MATRIX_KEYS))
    assert not (_keys(old.model_dump_json()) & set(MATRIX_KEYS))
    assert old.model_dump(mode="json") == RECORD_OF_2026_12_15

    # Set: each objective's own matrix, never swapped, and it round-trips.
    dump = kept.model_dump(mode="json")
    assert dump["origin_matrix_um_per_px"] == [[0.65, 0.01], [-0.01, 0.65]]
    assert dump["target_matrix_um_per_px"] == [[0.1625, 0.004], [-0.004, 0.1625]]
    assert ObjectiveShiftResult.model_validate(dump) == kept
    assert kept.origin_matrix_um_per_px == ORIGIN_MATRIX
    assert kept.target_matrix_um_per_px == TARGET_MATRIX


def test_a_result_with_only_one_matrix_keeps_that_one() -> None:
    # Each is left out for its own `None`, not both for either: the serializer tests two fields.
    only_origin = ObjectiveShiftResult.model_validate(
        {**RECORD_OF_2026_12_15, "origin_matrix_um_per_px": ORIGIN_MATRIX}
    )

    dump = only_origin.model_dump(mode="json")

    assert "origin_matrix_um_per_px" in dump
    assert "target_matrix_um_per_px" not in dump


def test_a_record_written_before_the_matrices_loads_with_none() -> None:
    loaded = ObjectiveShiftResult.model_validate(RECORD_OF_2026_12_15)

    assert loaded.origin_matrix_um_per_px is None
    assert loaded.target_matrix_um_per_px is None
    # A record of #1043 (a texture record, no matrices) loads the same way.
    texture_record = ObjectiveShiftResult.model_validate(
        {**RECORD_OF_2026_12_15, "measured_from": "texture"}
    )
    assert texture_record.origin_matrix_um_per_px is None
    assert texture_record.target_matrix_um_per_px is None
