"""The mean of the last frames of one series, for the screen only (m5 §24.4, #679).

Every frame is non-square (3 x 5 or 6 x 10), so that a transposed axis cannot pass
(FM-73), and the expected values are worked out here, not read from the code.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

import numpy as np
import numpy.typing as npt
import pytest

from smc.ui.frames import MAX_MEAN_FRAMES, SMOOTHING_FRAMES, Frame, FrameMean


def _ramp(rows: int = 6, columns: int = 10) -> npt.NDArray[np.uint16]:
    """Pixel ``i`` is ``i * 100``: every pixel differs, so a mean cannot hide in a level."""
    return (np.arange(rows * columns, dtype=np.uint16) * 100).reshape(rows, columns)


def _frame(
    image: npt.NDArray[np.uint8] | npt.NDArray[np.uint16],
    series: int | None,
    number: int = 1,
) -> Frame:
    """A frame as the controller keeps it: its array is read-only."""
    kept = np.array(image)
    kept.flags.writeable = False
    return Frame(
        number=number,
        image=kept,
        bit_depth=16,
        exposure_ms=10.0,
        pixel_size_um=0.65,
        xy_um=None,
        taken_utc=datetime(2026, 11, 30, tzinfo=timezone.utc),
        summary="a frame",
        series=series,
    )


def test_a_frame_has_no_series_unless_it_is_given_one() -> None:
    frame = Frame(
        number=1,
        image=np.zeros((3, 5), dtype=np.uint16),
        bit_depth=16,
        exposure_ms=None,
        pixel_size_um=0.0,
        xy_um=None,
        taken_utc=datetime(2026, 11, 30, tzinfo=timezone.utc),
        summary="",
    )
    assert frame.series is None


def test_the_smoothing_choices_are_two_four_and_eight_frames() -> None:
    assert SMOOTHING_FRAMES == (2, 4, 8)


def test_the_mean_is_of_the_last_frames_of_one_series() -> None:
    ramp = _ramp()
    mean = FrameMean(4)
    counts: list[int] = []
    shown: list[npt.NDArray[np.uint8] | npt.NDArray[np.uint16]] = []
    # The levels 10..50 give means of 10, 15, 20, 25 and then the last four, 35: all
    # exact, so no rounding is in the way of the expectation.
    for level in (10, 20, 30, 40, 50):
        shown.append(mean.add(_frame(ramp + level, series=1)))
        counts.append(mean.count)
    assert counts == [1, 2, 3, 4, 4]
    for image, offset in zip(shown, (10, 15, 20, 25, 35), strict=True):
        assert np.array_equal(image, ramp + offset)


def test_a_new_series_starts_the_mean_again() -> None:
    ramp = _ramp()
    mean = FrameMean(4)
    mean.add(_frame(ramp + 10, series=1))
    mean.add(_frame(ramp + 20, series=1))
    shown = mean.add(_frame(ramp + 100, series=2))
    assert mean.count == 1
    assert np.array_equal(shown, ramp + 100)
    shown = mean.add(_frame(ramp + 200, series=2))
    assert mean.count == 2
    assert np.array_equal(shown, ramp + 150)


def test_a_frame_with_no_series_is_shown_alone_and_two_in_a_row_are_not_averaged() -> (
    None
):
    ramp = _ramp()
    mean = FrameMean(4)
    first = mean.add(_frame(ramp + 10, series=None))
    second = mean.add(_frame(ramp + 30, series=None))
    assert mean.count == 1
    assert np.array_equal(first, ramp + 10)
    # ``None == None`` read as one series would give ramp + 20.
    assert np.array_equal(second, ramp + 30)
    # And a frame with a series after one with none starts from itself.
    third = mean.add(_frame(ramp + 50, series=1))
    assert mean.count == 1
    assert np.array_equal(third, ramp + 50)


def test_a_snap_between_two_lives_frames_splits_their_mean() -> None:
    ramp = _ramp()
    mean = FrameMean(4)
    mean.add(_frame(ramp + 10, series=1))
    mean.add(_frame(ramp + 20, series=1))
    mean.add(_frame(ramp + 90, series=None))
    shown = mean.add(_frame(ramp + 30, series=1))
    assert mean.count == 1
    assert np.array_equal(shown, ramp + 30)


@pytest.mark.parametrize(
    ("other", "what"),
    [
        (np.full((6, 12), 3000, dtype=np.uint16), "shape"),
        (np.full((10, 6), 3000, dtype=np.uint16), "transposed shape"),
        (np.full((6, 10), 200, dtype=np.uint8), "dtype"),
    ],
)
def test_a_change_of_shape_or_of_dtype_starts_the_mean_again(
    other: npt.NDArray[np.uint8] | npt.NDArray[np.uint16], what: str
) -> None:
    ramp = _ramp()
    mean = FrameMean(4)
    mean.add(_frame(ramp + 10, series=1))
    mean.add(_frame(ramp + 20, series=1))
    shown = mean.add(_frame(other, series=1))
    assert mean.count == 1, what
    assert shown.shape == other.shape
    assert shown.dtype == other.dtype
    # The old frames are gone: the next one is averaged with the new one only.
    again = mean.add(_frame(other + 2, series=1))
    assert mean.count == 2, what
    assert np.array_equal(again, other + 1)


@pytest.mark.parametrize("dtype", [np.uint16, np.uint8])
def test_the_mean_keeps_the_frames_dtype_and_shape_and_never_writes_the_frames(
    dtype: type[np.unsignedinteger],
) -> None:
    base = (np.arange(30, dtype=dtype) * 2).reshape(3, 10).astype(dtype)
    frames = [_frame((base + step).astype(dtype), series=1) for step in (0, 4, 8)]
    copies = [frame.image.copy() for frame in frames]
    mean = FrameMean(8)
    shown = frames[0].image
    for frame in frames:
        shown = mean.add(frame)
    assert shown.dtype == dtype
    assert shown.shape == (3, 10)
    assert np.array_equal(shown, base + 4)
    # Never written: the frames are read-only (a write would raise) and unchanged,
    # and the mean is a new array, not one of them.
    for frame, copy in zip(frames, copies, strict=True):
        assert not frame.image.flags.writeable
        assert np.array_equal(frame.image, copy)
        assert shown is not frame.image
    assert shown.flags.writeable


def test_a_mean_of_one_frame_is_the_frames_own_array() -> None:
    frame = _frame(_ramp(), series=1)
    mean = FrameMean(4)
    assert mean.add(frame) is frame.image
    assert mean.count == 1


def test_the_frames_are_kept_by_reference_and_not_copied() -> None:
    frames = [_frame(_ramp() + step, series=1) for step in (0, 2)]
    mean = FrameMean(4)
    for frame in frames:
        mean.add(frame)
    # What the mean holds are the frames' own arrays: 67 MB for eight frames of
    # 2048 x 2048 is the references, not copies (the plan's measure).
    held = list(mean._images)
    assert len(held) == 2
    assert held[0] is frames[0].image
    assert held[1] is frames[1].image


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [(1, 2, 2), (2, 3, 2), (0, 1, 0), (3, 4, 4)],
)
def test_the_mean_is_rounded_half_to_even_as_numpy_rint_does(
    low: int, high: int, expected: int
) -> None:
    mean = FrameMean(2)
    mean.add(_frame(np.full((3, 5), low, dtype=np.uint16), series=1))
    shown = mean.add(_frame(np.full((3, 5), high, dtype=np.uint16), series=1))
    # 1.5 is 2 and 2.5 is 2: not a floor (1 and 2) and not half up (2 and 3).
    assert (shown == expected).all()


@pytest.mark.parametrize(("dtype", "top"), [(np.uint16, 65535), (np.uint8, 255)])
def test_the_sum_of_full_scale_frames_does_not_wrap(
    dtype: type[np.unsignedinteger], top: int
) -> None:
    mean = FrameMean(8)
    shown = None
    for _ in range(8):
        shown = mean.add(_frame(np.full((3, 5), top, dtype=dtype), series=1))
    assert shown is not None
    assert mean.count == 8
    # A sum kept in the frames' own dtype wraps long before eight of them.
    assert (shown == top).all()
    assert shown.dtype == dtype


def test_the_mean_of_more_frames_than_it_holds_forgets_the_oldest() -> None:
    ramp = _ramp()
    mean = FrameMean(2)
    mean.add(_frame(ramp + 1000, series=1))
    mean.add(_frame(ramp + 10, series=1))
    shown = mean.add(_frame(ramp + 20, series=1))
    assert mean.count == 2
    assert np.array_equal(shown, ramp + 15)


@pytest.mark.parametrize("frames", [0, -3, MAX_MEAN_FRAMES + 1, 100000])
def test_a_mean_of_no_frames_or_of_more_than_the_bound_is_refused(
    frames: int,
) -> None:
    # The whole message (FM-45): a bare number would be found in the bound's own text.
    text = f"a mean of {frames} frames is refused: it takes 1 to 1024 frames"
    with pytest.raises(ValueError, match=f"^{re.escape(text)}$"):
        FrameMean(frames)


def test_the_bound_itself_is_accepted() -> None:
    # 1024 is the documented bound (the sum is exact up to 65 537 frames of 16 bits).
    assert MAX_MEAN_FRAMES == 1024
    assert FrameMean(MAX_MEAN_FRAMES).count == 0
    assert FrameMean(1).count == 0
