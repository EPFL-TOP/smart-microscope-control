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
    MAX_PROBE_UM,
    MAX_SCALE_GAP_PCT,
    PROBE_CAP_LINE,
    WALL_MARGIN_UM,
    WHY_DARK,
    WHY_LEFT,
    WHY_NO_RETURN,
    WHY_NO_SHIFT,
    WHY_SATURATED,
    WHY_SCALES,
    WHY_SPARSE,
    WeakField,
    candidate_fields,
    dark_start_reason,
    failure_reason,
    half_diagonal_um,
    probe_too_long,
    reach_um,
    scale_gap_pct,
    step_in_reach,
    stop_sentence,
    weak_field,
)
from smc.plugins.geometry import Matrix2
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


# ------------------------------------------------- a field read weakly (m3 §32.10)

#: The matrices of the Ti2-E's recorded calibrations (the run documents of 2026-11-17 and
#: of session 8, 2026-12-07), each with the gap worked out by hand from its columns:
#: 100 * |cx - cy| / mean, with cx = hypot(m00, m10) and cy = hypot(m01, m11).
_10X_SESSION_8: Matrix2 = (
    (-1.1239745004099573, 0.04848017141382336),
    (0.04848017141382336, 1.124293448906101),
)
_40X_NOV_17: Matrix2 = (
    (-0.27677543840012847, 0.01399084633670979),
    (0.012089916127917698, 0.27411413610781954),
)
_40X_SESSION_8: Matrix2 = (
    (-0.2795478318165135, 0.01216116527379203),
    (0.01263807371590152, 0.276606896423505),
)
_SQUARE: Matrix2 = ((1.0, 0.0), (0.0, -1.0))
_SPARSE_REASON = (
    "the camera's own pattern won at zero shift on this field, so only the second "
    "look read it: a search passes over a field that sparse"
)
_NO_RETURN_REASON = (
    "the return could not be checked on this field, so where the stage came back to "
    "is unknown: a search passes it over"
)


def test_the_scale_bound_lies_between_the_recorded_40x_results() -> None:
    assert scale_gap_pct(_10X_SESSION_8) == pytest.approx(0.028, abs=0.001)
    assert scale_gap_pct(_40X_NOV_17) == pytest.approx(0.931, abs=0.001)
    assert scale_gap_pct(_40X_SESSION_8) == pytest.approx(1.063, abs=0.001)

    assert 0.931 < MAX_SCALE_GAP_PCT < 1.063
    # The two kept, the sparse one of session 8 passed over, with its own text.
    assert (
        weak_field(
            matrix_um_per_px=_10X_SESSION_8, read_away=False, return_checked=True
        )
        is None
    )
    assert (
        weak_field(matrix_um_per_px=_40X_NOV_17, read_away=False, return_checked=True)
        is None
    )
    assert weak_field(
        matrix_um_per_px=_40X_SESSION_8, read_away=False, return_checked=True
    ) == WeakField(
        WHY_SCALES,
        "the camera's X and Y scales are 1.06 % apart, more than the 1 % a search accepts",
    )


def _turned(matrix: Matrix2, angle_rad: float) -> Matrix2:
    """``matrix`` with every column turned by ``angle_rad``: the camera turned on its mount."""
    cos, sin = math.cos(angle_rad), math.sin(angle_rad)
    (m00, m01), (m10, m11) = matrix
    return (
        (cos * m00 - sin * m10, cos * m01 - sin * m11),
        (sin * m00 + cos * m10, sin * m01 + cos * m11),
    )


@pytest.mark.parametrize(
    "matrix",
    [
        ((1.02, 0.0), (0.0, 1.00)),
        ((1.00, 0.0), (0.0, 1.02)),
        ((0.0, -1.00), (1.02, 0.0)),
        ((-1.02, 0.0), (0.0, 1.00)),
        _turned(((1.02, 0.0), (0.0, 1.00)), 0.5),
        _turned(((-1.02, 0.0), (0.0, 1.00)), 2.0),
    ],
    ids=[
        "x longer",
        "y longer",
        "turned a quarter",
        "mirrored",
        "0.5 rad",
        "mirrored, 2 rad",
    ],
)
def test_the_scale_gap_is_the_length_of_the_columns_at_any_rotation_and_mirror(
    matrix: Matrix2,
) -> None:
    # Worked by hand: 100 * 0.02 / 1.01 = 1.980198, whichever way the camera lies.
    assert scale_gap_pct(matrix) == pytest.approx(1.980198, abs=1e-6)


@pytest.mark.parametrize(
    "matrix",
    [
        ((0.0, 0.0), (0.0, 0.0)),
        ((1.0, 0.0), (0.0, math.nan)),
        ((math.inf, 0.0), (0.0, 1.0)),
    ],
    ids=["zeros", "nan", "inf"],
)
def test_a_matrix_that_is_no_camera_has_an_infinite_gap_and_is_passed_over(
    matrix: Matrix2,
) -> None:
    assert scale_gap_pct(matrix) == math.inf

    weak = weak_field(matrix_um_per_px=matrix, read_away=False, return_checked=True)

    assert weak is not None
    assert weak.why == WHY_SCALES


def test_a_field_read_weakly_is_named_for_the_first_cause() -> None:
    gap: Matrix2 = ((1.05, 0.0), (0.0, 1.0))
    rows = [
        # (matrix, read by the second look, return checked, the word said)
        (_SQUARE, False, True, None),
        (_SQUARE, True, False, WHY_SPARSE),
        (gap, True, False, WHY_SPARSE),
        (gap, False, True, WHY_SCALES),
        (gap, False, False, WHY_SCALES),
        (_SQUARE, False, False, WHY_NO_RETURN),
    ]
    for matrix, read_away, return_checked, expected in rows:
        weak = weak_field(
            matrix_um_per_px=matrix, read_away=read_away, return_checked=return_checked
        )
        assert (None if weak is None else weak.why) == expected, (
            matrix,
            read_away,
            return_checked,
        )


def test_what_a_weak_field_says_is_short_and_has_no_angle_bracket() -> None:
    sparse = weak_field(matrix_um_per_px=_SQUARE, read_away=True, return_checked=False)
    no_return = weak_field(
        matrix_um_per_px=_SQUARE, read_away=False, return_checked=False
    )
    # One column of no length is the widest gap there is: 100 * 2 / 1 = 200.
    widest = weak_field(
        matrix_um_per_px=((2.0, 0.0), (0.0, 0.0)), read_away=False, return_checked=True
    )

    assert sparse == WeakField(WHY_SPARSE, _SPARSE_REASON)
    assert no_return == WeakField(WHY_NO_RETURN, _NO_RETURN_REASON)
    assert widest is not None
    assert (
        "scales are 200.00 % apart, more than the 1 % a search accepts" in widest.reason
    )
    for weak in (sparse, no_return, widest):
        assert weak is not None
        assert len(weak.reason) < 160
        for bad in "<>/\\":
            assert bad not in weak.reason
        assert 0 < len(weak.why) <= 15
        assert weak.why == weak.why.strip()


@pytest.mark.parametrize(
    "why",
    [
        WHY_DARK,
        WHY_SATURATED,
        WHY_LEFT,
        WHY_NO_SHIFT,
        WHY_SPARSE,
        WHY_SCALES,
        WHY_NO_RETURN,
    ],
)
def test_a_failure_with_every_why_stays_under_the_bounds(why: str) -> None:
    # The worst case of §32.2: thirteen fields at the far end of a 24-well, the
    # `exhausted` sentence (the longest), a well name of four characters.
    text = failure_reason(
        "AF48",
        [(6524.0, -6524.0, why)] * 13,
        seconds=59.0,
        sentence=stop_sentence("exhausted", max_fields=13, max_s=60.0),
    )

    first = text.splitlines()[0]
    assert len(first) < 160
    assert len(text) < 600
    assert "<" not in text
    assert ">" not in text


# ------------------------------------------------- a probe in the reach (m3 §32.11 D9)

_TOO_LONG_AT_2000 = (
    "a probe of 2000 µm may cross the wall: a search keeps its probes within 500 µm; "
    "give step_um of at most 500, or leave it out."
)
_CAP_LINE = (
    "step capped at 500 µm for a search: a quarter of the field is further than a "
    "probe may go from a field near the wall"
)


def test_the_probe_bound_is_half_the_margin_a_search_keeps_from_the_wall() -> None:
    # Half, so that the glue and the holder's estimate keep the other half (D9).
    assert MAX_PROBE_UM == WALL_MARGIN_UM / 2.0
    assert MAX_PROBE_UM == 500.0


def test_step_in_reach_refuses_an_explicit_step_over_the_bound_and_caps_a_derived_one() -> (
    None
):
    # An explicit step over the bound is refused with its own number in the text.
    with pytest.raises(
        ValueError, match="a probe of 600 µm may cross the wall"
    ) as refused:
        step_in_reach(396.8, 600.0)
    assert str(refused.value) == probe_too_long(600.0)
    # At the bound and under it, the step typed is the step sent, and no line.
    assert step_in_reach(396.8, 500.0) == (500.0, None)
    assert step_in_reach(396.8, 499.0) == (499.0, None)
    # A derived step over the bound is capped and says so; at or under it, it stays.
    assert step_in_reach(966.9, None) == (500.0, PROBE_CAP_LINE)
    assert step_in_reach(396.8, None) == (396.8, None)
    assert step_in_reach(97.4, None) == (97.4, None)
    assert step_in_reach(500.0, None) == (500.0, None)
    # What is typed wins over what is derived: the derived one is not looked at.
    assert step_in_reach(966.9, 100.0) == (100.0, None)


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_a_probe_that_is_not_a_distance_is_refused_typed_or_derived(
    bad: float,
) -> None:
    with pytest.raises(ValueError, match="may cross the wall"):
        step_in_reach(396.8, bad)
    with pytest.raises(ValueError, match="may cross the wall"):
        step_in_reach(bad, None)


def test_the_probe_texts_stay_under_the_strip_and_have_no_angle_bracket() -> None:
    # The whole texts, as the design writes them (FM-45), at the worst case: the
    # largest step a profile's `le` lets through.
    assert probe_too_long(2000.0) == _TOO_LONG_AT_2000
    assert PROBE_CAP_LINE == _CAP_LINE
    for text in (probe_too_long(2000.0), PROBE_CAP_LINE):
        assert len(text) < 160
        assert "\n" not in text
        for bad in "<>/\\":
            assert bad not in text


def test_the_dark_start_text_is_two_lines_inside_the_bounds() -> None:
    text = dark_start_reason("AF12")

    first, second = text.split("\n")
    assert first == (
        "the first field of AF12 reads no light: check that the light is on and the "
        "light path is on the camera, then run again."
    )
    assert second == (
        "Nothing was moved and no other field was tried: a start with no light is the "
        "light or a stage that is not at the well's centre, and another field cures "
        "neither."
    )
    assert len(first) < 160
    assert first.endswith(".")
    assert second[0].isupper()
    assert len(text) < 600
    for bad in "<>/\\":
        assert bad not in text


@pytest.mark.parametrize(
    ("gap_pct", "printed"),
    [
        # Two decimals read back are the bound, or under it: more digits, until they
        # are above (the 1.00 of a refusal that says "more than 1" read as no reason).
        (1.0049, "1.0049"),
        (1.00001, "1.000010"),
        (1.0000001, "1.000000100"),
        # Two decimals are already above the bound: as they were.
        (1.063, "1.06"),
        (3.2, "3.20"),
        (200.0, "200.00"),
        (math.inf, "inf"),
    ],
)
def test_the_scale_gap_is_printed_above_the_bound_it_was_refused_for(
    gap_pct: float, printed: str
) -> None:
    # A matrix whose columns have the mean 1 and the gap asked for: 1 +- gap / 200.
    if math.isinf(gap_pct):
        matrix: Matrix2 = ((1.0, 0.0), (0.0, math.nan))
    else:
        matrix = ((1.0 + gap_pct / 200.0, 0.0), (0.0, 1.0 - gap_pct / 200.0))

    weak = weak_field(matrix_um_per_px=matrix, read_away=False, return_checked=True)

    assert weak is not None
    assert weak.why == WHY_SCALES
    assert weak.reason == (
        f"the camera's X and Y scales are {printed} % apart, more than the "
        f"{MAX_SCALE_GAP_PCT:g} % a search accepts"
    )
