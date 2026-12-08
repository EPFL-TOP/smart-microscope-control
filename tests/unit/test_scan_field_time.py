"""Where each field's time goes: the sum per well and the one line that says it (m3 §31).

The frames are built by hand and every part is a different number in every
field, so that a part that is swapped for another, dropped or counted twice
changes a sum (FM-157). The expected sums and the expected line are written out
from those numbers, never read from the code (FM-203).
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smc.plugins.scan.algorithm import sum_timing
from smc.plugins.slots import FieldTiming, ScanFrame, ScanResult, WellTiming

#: (move, focus, snap, write) in seconds: A1's two fields and A2's one.
A1_FIRST = (0.10, 0.02, 0.30, 0.04)
A1_SECOND = (0.20, 0.03, 0.50, 0.06)
A2_FIRST = (0.40, 0.00, 0.70, 0.08)


def _timing(parts: tuple[float, float, float, float]) -> FieldTiming:
    move, focus, snap, write = parts
    return FieldTiming(move_s=move, focus_s=focus, snap_s=snap, write_s=write)


def _frame(
    well: str, index: int, parts: tuple[float, float, float, float] | None
) -> ScanFrame:
    return ScanFrame(
        well=well,
        index=index,
        name=f"{well}_{index:04d}",
        file=f"scan/0123456789ab/{well}_{index:04d}.tif",
        x_um=1000.0 + index,
        y_um=2000.0,
        z_um=1500.0,
        focus="locked",
        pfs_offset=512.0,
        t_s=float(index),
        timing=None if parts is None else _timing(parts),
    )


def _three_frames() -> list[ScanFrame]:
    return [
        _frame("A1", 0, A1_FIRST),
        _frame("A1", 1, A1_SECOND),
        _frame("A2", 0, A2_FIRST),
    ]


def _result(frames: list[ScanFrame]) -> ScanResult:
    """A result whose ``well_timing`` is what the loop would put there."""
    return ScanResult(
        assumed=[],
        folder="scan/0123456789ab",
        objective=None,
        pixel_size_um=0.275,
        matrix_um_per_px=((0.275, 0.0), (0.0, 0.275)),
        image_shape_px=(1200, 1412),
        exposure_ms=10.0,
        frames=tuple(frames),
        failed=(),
        well_timing=sum_timing(frames),
    )


def test_sum_timing_adds_each_part_per_well_in_the_order_of_the_first_frame() -> None:
    a1, a2 = sum_timing(_three_frames())

    assert (a1.well, a1.fields) == ("A1", 2)
    assert a1.move_s == pytest.approx(0.30, abs=1e-9)
    assert a1.focus_s == pytest.approx(0.05, abs=1e-9)
    assert a1.snap_s == pytest.approx(0.80, abs=1e-9)
    assert a1.write_s == pytest.approx(0.10, abs=1e-9)
    assert (a2.well, a2.fields) == ("A2", 1)
    assert a2.move_s == pytest.approx(0.40, abs=1e-9)
    assert a2.focus_s == pytest.approx(0.00, abs=1e-9)
    assert a2.snap_s == pytest.approx(0.70, abs=1e-9)
    assert a2.write_s == pytest.approx(0.08, abs=1e-9)


def test_sum_timing_skips_a_frame_without_timing_and_counts_only_the_others() -> None:
    # A frame written by an smc before §31 and then resumed has no timing: it is
    # not a zero, so it is not summed and it is not in ``fields``.
    frames = [
        _frame("A1", 0, A1_FIRST),
        _frame("A1", 1, None),
        _frame("A1", 2, A1_SECOND),
    ]

    (a1,) = sum_timing(frames)

    assert a1.fields == 2
    assert a1.move_s == pytest.approx(0.30, abs=1e-9)
    assert a1.snap_s == pytest.approx(0.80, abs=1e-9)


def test_a_well_whose_frames_have_no_timing_has_no_row() -> None:
    frames = [_frame("A1", 0, None), _frame("A2", 0, A2_FIRST), _frame("A1", 1, None)]

    rows = sum_timing(frames)

    assert [row.well for row in rows] == ["A2"]


def test_the_rows_follow_the_first_timed_frame_of_each_well_not_the_first_frame() -> (
    None
):
    # A1's first frame is untimed, so B1's first timed frame comes before A1's:
    # neither the order of the first frame (A1, B1) nor the alphabet.
    frames = [
        _frame("A1", 0, None),
        _frame("B1", 0, A2_FIRST),
        _frame("A1", 1, A1_FIRST),
        _frame("A1", 2, A1_SECOND),
    ]

    assert [row.well for row in sum_timing(frames)] == ["B1", "A1"]


def test_sum_timing_of_no_frame_is_empty() -> None:
    assert sum_timing([]) == ()


def test_timing_line_says_the_total_the_means_and_the_shares() -> None:
    result = _result(_three_frames())

    assert result.timing_line() == (
        "the fields' own time: 2.4 s over 3 fields in 2 wells, 810 ms a field: "
        "move 233 ms (29 %), focus 17 ms (2 %), snap 500 ms (62 %), write 60 ms (7 %)"
    )


def test_timing_line_is_in_minutes_from_120_seconds() -> None:
    def line(total_s: float) -> str:
        said = _result([_frame("A1", 0, (0.0, 0.0, total_s, 0.0))]).timing_line()
        assert said is not None
        return said

    assert line(90.0).startswith("the fields' own time: 90.0 s over 1 field ")
    assert line(119.9).startswith("the fields' own time: 119.9 s over ")
    assert line(120.0).startswith("the fields' own time: 2.0 min over ")
    assert line(150.0).startswith("the fields' own time: 2.5 min over ")


def test_timing_line_is_singular_for_one_field_in_one_well() -> None:
    line = _result([_frame("A1", 0, A1_FIRST)]).timing_line()

    assert line is not None
    assert "over 1 field in 1 well, " in line
    assert "1 fields" not in line
    assert "1 wells" not in line


def test_timing_line_is_plural_for_two_fields_in_one_well() -> None:
    line = _result(
        [_frame("A1", 0, A1_FIRST), _frame("A1", 1, A1_SECOND)]
    ).timing_line()

    assert line is not None
    assert "over 2 fields in 1 well, " in line


def test_timing_line_of_a_clock_that_read_zero_everywhere_has_no_share_to_give() -> (
    None
):
    # A clock that ran backwards clamps every part at 0.0: the line says 0 %, and
    # the report that reads it is not ended by a division by zero.
    line = _result([_frame("A1", 0, (0.0, 0.0, 0.0, 0.0))]).timing_line()

    assert line == (
        "the fields' own time: 0.0 s over 1 field in 1 well, 0 ms a field: "
        "move 0 ms (0 %), focus 0 ms (0 %), snap 0 ms (0 %), write 0 ms (0 %)"
    )


def test_timing_line_is_none_without_well_timing() -> None:
    assert _result([]).timing_line() is None
    assert _result([_frame("A1", 0, None)]).timing_line() is None


def test_timing_line_has_one_line_and_no_trailing_stop() -> None:
    line = _result(_three_frames()).timing_line()

    assert line is not None
    assert "\n" not in line
    assert not line.endswith(".")


def test_timing_line_counts_the_fields_of_every_row() -> None:
    # The mean is the grand total over the fields of all rows, not the mean of the
    # rows' means: A1 has two fields and A2 one, so the two differ.
    rows = (
        WellTiming(
            well="A1", fields=2, move_s=1.0, focus_s=0.0, snap_s=0.0, write_s=0.0
        ),
        WellTiming(
            well="A2", fields=1, move_s=4.0, focus_s=0.0, snap_s=0.0, write_s=0.0
        ),
    )
    result = _result([_frame("A1", 0, A1_FIRST)]).model_copy(
        update={"well_timing": rows}
    )

    line = result.timing_line()

    assert line is not None
    assert (
        "5.0 s over 3 fields in 2 wells, 1667 ms a field: move 1667 ms (100 %)" in line
    )


_PART = st.floats(min_value=0.0, max_value=1e4, allow_nan=False, allow_infinity=False)


@given(
    st.lists(
        st.tuples(
            st.sampled_from(["A1", "A2", "B1", "C3"]),
            st.one_of(st.none(), st.tuples(_PART, _PART, _PART, _PART)),
        ),
        max_size=30,
    )
)
def test_the_rows_add_up_to_every_timed_frame_and_to_nothing_else(
    spec: list[tuple[str, tuple[float, float, float, float] | None]],
) -> None:
    frames = [_frame(well, n, parts) for n, (well, parts) in enumerate(spec)]
    timed = [parts for _, parts in spec if parts is not None]

    rows = sum_timing(frames)

    assert sum(row.fields for row in rows) == len(timed)
    for part in range(4):
        got = sum(
            (row.move_s, row.focus_s, row.snap_s, row.write_s)[part] for row in rows
        )
        assert got == pytest.approx(
            sum(parts[part] for parts in timed), rel=1e-9, abs=1e-9
        )
    assert len({row.well for row in rows}) == len(rows)
