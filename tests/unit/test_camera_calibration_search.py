"""The camera calibration's search for a field, with no stand: the fields, the reach, the failure's text, the result (m3 §32.2, §32.4).

Every expected value is written here, worked out by hand from the design's table,
and never taken from the function under test: a search whose rings were laid out
by the same wrong arithmetic as its test would pass either.
"""

from __future__ import annotations

import json
import math
from typing import Any

import pytest
from pydantic import ValidationError

from smc.plugins.camera_calibration.search import (
    MAX_FIELDS,
    WHY_DARK,
    WHY_LEFT,
    WHY_NO_SHIFT,
    WHY_SATURATED,
    candidate_fields,
    failure_reason,
    half_diagonal_um,
    reach_um,
    stop_sentence,
)
from smc.plugins.slots import CameraCalibration
from smc.plugins.slots.camera_calibration import FieldTried

# ------------------------------------------------------------------ the fields


def _angle_deg(start: tuple[float, float], field: tuple[float, float]) -> float:
    """The direction of ``field`` from ``start`` in degrees in [0, 360), 0 being +X."""
    return math.degrees(math.atan2(field[1] - start[1], field[0] - start[0])) % 360.0


def test_the_start_is_the_first_field_and_the_rings_follow_nearest_first() -> None:
    start = (100.0, -50.0)

    fields = candidate_fields(start, 1880.0)

    assert len(fields) == 13 == MAX_FIELDS
    assert fields[0] == start
    inner, outer = fields[1:7], fields[7:13]
    for field in inner:
        assert math.hypot(field[0] - start[0], field[1] - start[1]) == pytest.approx(
            940.0
        )
    for field in outer:
        assert math.hypot(field[0] - start[0], field[1] - start[1]) == pytest.approx(
            1880.0
        )
    # Opposite sides alternate: 0 and 180, then 60 and 240, then 120 and 300.
    inner_deg = (0.0, 180.0, 60.0, 240.0, 120.0, 300.0)
    for field, expected_deg in zip(inner, inner_deg, strict=True):
        assert _angle_deg(start, field) == pytest.approx(expected_deg, abs=1e-6)
    # The outer ring is turned by 30 degrees, so no point lies on another's ray.
    outer_deg = (30.0, 210.0, 90.0, 270.0, 150.0, 330.0)
    for field, expected_deg in zip(outer, outer_deg, strict=True):
        assert _angle_deg(start, field) == pytest.approx(expected_deg, abs=1e-6)
    # Worked by hand: 100 + 940 and -50 + 0; 100 + 940 cos 60 and -50 + 940 sin 60.
    assert fields[1] == pytest.approx((1040.0, -50.0), abs=0.01)
    assert fields[3] == pytest.approx((570.0, 764.06), abs=0.01)


def test_the_same_call_gives_the_same_fields() -> None:
    assert candidate_fields((12.5, -3.0), 700.0) == candidate_fields(
        (12.5, -3.0), 700.0
    )


@pytest.mark.parametrize("reach", [0.0, -10.0, float("nan")])
def test_a_reach_that_is_not_positive_leaves_the_start_alone(reach: float) -> None:
    assert candidate_fields((7.0, -9.0), reach) == ((7.0, -9.0),)


@pytest.mark.parametrize(
    "start",
    [(float("nan"), 0.0), (0.0, float("inf")), (float("-inf"), 1.0)],
)
def test_a_start_that_is_not_finite_is_refused(start: tuple[float, float]) -> None:
    with pytest.raises(ValueError, match="finite"):
        candidate_fields(start, 1000.0)


def test_a_reach_that_is_infinite_is_refused_and_no_field_is_made_of_it() -> None:
    with pytest.raises(ValueError, match="reach"):
        candidate_fields((0.0, 0.0), float("inf"))


def test_every_field_lies_within_the_reach_of_the_start() -> None:
    reach = 1234.5
    distances = [
        math.hypot(x - 10.0, y + 20.0)
        for x, y in candidate_fields((10.0, -20.0), reach)
    ]

    assert max(distances) == pytest.approx(reach, abs=1e-9)
    assert all(distance <= reach + 1e-9 for distance in distances)
    assert distances[0] == 0.0
    # The outer ring is exactly at the reach: six points, no fewer.
    assert sum(math.isclose(d, reach, abs_tol=1e-9) for d in distances) == 6


# ------------------------------------------------------------------- the reach


def test_the_reach_is_the_smaller_side_minus_the_half_diagonal_minus_the_margin() -> (
    None
):
    # 3200 - 320 - 1000; 1700 - 320 - 1000; and 3000 / 2 - 320 - 1000 on a well that
    # is not square, so that a swapped size would give 1880 and fail (FM-124).
    assert reach_um((6400.0, 6400.0), 320.0) == pytest.approx(1880.0)
    assert reach_um((3400.0, 3400.0), 320.0) == pytest.approx(380.0)
    assert reach_um((6000.0, 3000.0), 320.0) == pytest.approx(180.0)
    assert reach_um((3000.0, 6000.0), 320.0) == pytest.approx(180.0)


@pytest.mark.parametrize(
    "size", [(0.0, 6400.0), (6400.0, -1.0), (float("nan"), 6400.0), (6400.0, math.inf)]
)
def test_a_well_that_has_no_size_is_refused(size: tuple[float, float]) -> None:
    with pytest.raises(ValueError, match="size"):
        reach_um(size, 320.0)


@pytest.mark.parametrize("half_diagonal", [-1.0, float("nan"), float("inf")])
def test_a_half_diagonal_that_is_no_length_is_refused(half_diagonal: float) -> None:
    with pytest.raises(ValueError, match="half diagonal"):
        reach_um((6400.0, 6400.0), half_diagonal)


def test_the_half_diagonal_uses_both_sides_of_the_frame() -> None:
    # 0.5 * hypot(384, 512) = 0.5 * 640.
    assert half_diagonal_um(1.0, (384, 512)) == pytest.approx(320.0)
    assert half_diagonal_um(1.0, (512, 384)) == pytest.approx(320.0)
    assert half_diagonal_um(2.0, (384, 512)) == pytest.approx(640.0)


@pytest.mark.parametrize("pixel_size", [0.0, float("nan"), float("inf"), -1.0])
def test_a_pixel_size_that_is_not_a_size_is_refused(pixel_size: float) -> None:
    with pytest.raises(ValueError, match="pixel size"):
        half_diagonal_um(pixel_size, (384, 512))


@pytest.mark.parametrize(
    "shape", [(0, 512), (384, 0), (-1, 512), (384,), (384, 512, 3)]
)
def test_a_shape_that_is_not_two_positive_sides_is_refused(shape: Any) -> None:
    with pytest.raises(ValueError, match="shape"):
        half_diagonal_um(1.0, shape)


@pytest.mark.parametrize(
    ("pixel_size_um", "expected_um"),
    [(1.12447, 1077.3), (0.276136, 1924.3), (2.73909, -534.8)],
    ids=["10x", "40x", "4x"],
)
def test_the_reach_at_the_ti2_objectives_in_a_96_well(
    pixel_size_um: float, expected_um: float
) -> None:
    # The Ti2-E's 1412 x 1412 frame and the profile's pixel sizes, in a 6.4 mm well:
    # at the 4x no frame keeps clear of the wall, and the search says so.
    half = half_diagonal_um(pixel_size_um, (1412, 1412))

    assert reach_um((6400.0, 6400.0), half) == pytest.approx(expected_um, abs=0.1)


# ------------------------------------------------------------ the failure's text


def test_line_one_of_a_failure_names_the_well_the_count_and_the_expert() -> None:
    text = failure_reason(
        "C5",
        [(0.0, 0.0, WHY_NO_SHIFT), (940.0, 0.0, WHY_DARK), (-940.0, 0.0, WHY_LEFT)],
        seconds=31.4,
        sentence=stop_sentence("exhausted", max_fields=13, max_s=60.0),
    )

    assert text.splitlines()[0] == (
        "no field of C5 calibrates (3 tried in 31 s): an expert redoes the "
        "calibration on the bench."
    )


def test_line_two_lists_the_fields_in_the_order_tried() -> None:
    text = failure_reason(
        "A1",
        [(-0.0, 0.0, WHY_NO_SHIFT), (940.2, 0.4, WHY_DARK), (-940.0, -0.0, WHY_LEFT)],
        seconds=3.0,
        sentence=stop_sentence("exhausted", max_fields=13, max_s=60.0),
    )

    assert text.splitlines()[1] == (
        "Every field the search keeps in the well was tried; from the start, in µm: "
        "+0,+0 no usable shift; +940,+0 dark or flat; -940,+0 left the sample"
    )
    assert "-0" not in text


@pytest.mark.parametrize(
    ("stop", "expected"),
    [
        ("exhausted", "Every field the search keeps in the well was tried"),
        ("time", "The time bound of 25 s was reached"),
        ("fields", "The bound of 3 fields was reached"),
        ("no-room", "No other field keeps clear of the wall at this objective"),
    ],
)
def test_each_stop_has_its_sentence(stop: Any, expected: str) -> None:
    assert stop_sentence(stop, max_fields=3, max_s=25.0) == expected


def test_a_time_bound_is_written_without_a_trailing_zero() -> None:
    assert stop_sentence("time", max_fields=13, max_s=60.0).endswith(
        "of 60 s was reached"
    )
    assert "2.5 s" in stop_sentence("time", max_fields=13, max_s=2.5)


def test_a_failure_stays_under_the_bounds_in_the_worst_case() -> None:
    # Thirteen fields at the far end of a 24-well, the longest why, a time sentence
    # at the longest bound the parameter allows, and a well name of four characters.
    tried = [(6524.0, -6524.0, WHY_NO_SHIFT)] * 13
    text = failure_reason(
        "AF48",
        tried,
        seconds=612.0,
        sentence=stop_sentence("time", max_fields=13, max_s=600.0),
    )

    first, second = text.splitlines()
    assert len(first) < 160
    assert len(text) < 600
    assert second.startswith("The time bound of 600 s was reached; ")
    assert "<" not in text
    assert ">" not in text
    # The longest sentence is the exhausted one, with the same thirteen fields.
    longest = failure_reason(
        "AF48",
        tried,
        seconds=612.0,
        sentence=stop_sentence("exhausted", max_fields=13, max_s=600.0),
    )
    assert len(longest) < 600


@pytest.mark.parametrize("why", [WHY_DARK, WHY_SATURATED, WHY_LEFT, WHY_NO_SHIFT])
def test_no_reason_for_passing_a_field_over_has_an_angle_bracket(why: str) -> None:
    # The plate page puts the text in a pane a browser parses as HTML (#625).
    assert "<" not in why
    assert ">" not in why
    assert why == why.strip()
    assert why != ""


# ------------------------------------------------------------------- the result

_MEASURED: dict[str, Any] = {
    "objective": "Nikon 10X Plan Fluor",
    "image_shape_px": (384, 512),
    "matrix_um_per_px": ((1.0, 0.0), (0.0, -1.0)),
    "pixel_size_um": 1.0,
    "rotation_deg": 0.0,
    "mirrored": False,
    "residual_um": 0.01,
    "response": 0.9,
    "return_error_um": 0.3,
    "step_um": 96.0,
}
#: The twelve keys a calibration has always been written with.
_KEYS_OF_ALWAYS = {
    "objective",
    "image_shape_px",
    "matrix_um_per_px",
    "pixel_size_um",
    "rotation_deg",
    "mirrored",
    "residual_um",
    "response",
    "return_error_um",
    "step_um",
    "reused_from",
    "assumed",
}


def _searched(*fields: tuple[float, float, str | None]) -> CameraCalibration:
    return CameraCalibration(
        **_MEASURED,
        well="A1",
        fields_tried=tuple(FieldTried(x_um=x, y_um=y, why=why) for x, y, why in fields),
    )


def test_a_calibration_without_a_search_is_dumped_with_the_keys_it_always_had() -> None:
    calibration = CameraCalibration(**_MEASURED)

    assert set(calibration.model_dump()) == _KEYS_OF_ALWAYS
    assert set(calibration.model_dump(mode="json")) == _KEYS_OF_ALWAYS
    assert set(json.loads(calibration.model_dump_json())) == _KEYS_OF_ALWAYS


def test_a_record_written_before_the_search_loads_with_no_well() -> None:
    older = {**_MEASURED, "reused_from": None, "assumed": []}

    loaded = CameraCalibration.model_validate(older)

    assert loaded.well is None
    assert loaded.fields_tried == ()


def test_a_search_result_round_trips_in_json() -> None:
    calibration = _searched((0.0, 0.0, WHY_NO_SHIFT), (940.0, 12.5, None))

    dumped = json.loads(calibration.model_dump_json())

    assert dumped["well"] == "A1"
    assert dumped["fields_tried"] == [
        {"x_um": 0.0, "y_um": 0.0, "why": "no usable shift"},
        {"x_um": 940.0, "y_um": 12.5, "why": None},
    ]
    assert CameraCalibration.model_validate_json(calibration.model_dump_json()) == (
        calibration
    )
    assert CameraCalibration.model_validate(calibration.model_dump(mode="json")) == (
        calibration
    )


def test_a_start_that_calibrates_is_a_search_of_one_field() -> None:
    calibration = _searched((0.0, 0.0, None))

    assert calibration.fields_tried == (FieldTried(x_um=0.0, y_um=0.0),)


@pytest.mark.parametrize(
    ("well", "fields", "why"),
    [
        ("A1", ((0.0, 0.0, WHY_NO_SHIFT),), "no why"),
        ("A1", ((0.0, 0.0, None), (940.0, 0.0, None)), "has a why"),
        ("A1", ((0.0, 0.0, None), (940.0, 0.0, WHY_DARK)), "no why"),
        ("A1", (), "go together"),
        (None, ((0.0, 0.0, None),), "go together"),
    ],
    ids=[
        "the last was passed over",
        "an earlier one has no why",
        "the last was passed over after one that calibrated",
        "a well with no field",
        "a field with no well",
    ],
)
def test_the_last_field_is_where_it_calibrated(
    well: str | None, fields: tuple[tuple[float, float, str | None], ...], why: str
) -> None:
    with pytest.raises(ValidationError, match=why):
        CameraCalibration(
            **_MEASURED,
            well=well,
            fields_tried=tuple(
                FieldTried(x_um=x, y_um=y, why=reason) for x, y, reason in fields
            ),
        )


def test_a_field_tried_refuses_a_key_it_does_not_know_and_a_position_that_is_not_one() -> (
    None
):
    with pytest.raises(ValidationError):
        FieldTried.model_validate({"x_um": 0.0, "y_um": 0.0, "colour": "red"})
    with pytest.raises(ValidationError):
        FieldTried(x_um=float("nan"), y_um=0.0)
