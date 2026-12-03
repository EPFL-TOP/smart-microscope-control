"""``compose``: the frame a replay camera serves at a position, on frames built in memory (m1 §8, #741).

A frame at ``p`` is a recorded frame at ``q`` translated by whole pixels, so every
expectation here is written from the camera matrix by hand (never read back from
``compose``): a frame of 30 rows and 40 columns, so that a swapped ``(height, width)``
is not hidden by a square, and a matrix that is turned and not symmetric, so that a
sign or a transposition is not hidden by a diagonal one (FM-73). The pattern of a frame
gives each pixel a value of its own, so that a pixel taken from the wrong frame or
the wrong place shows.
"""

from __future__ import annotations

from typing import Any, cast

import numpy as np
import numpy.typing as npt
import pytest

from smc.data import Scan
from smc.plugins.geometry import Matrix2
from smc.plugins.slots import ScanFrame
from smc.testing.replay_stand import ReplayFrame, ReplayGap, ReplayObjective, compose

HEIGHT, WIDTH = 30, 40
#: Pixels to stage µm, ``(dx, dy) = M @ (d_col, d_row)``: turned, mirrored in Y, not symmetric.
M: Matrix2 = ((1.0, 0.5), (0.25, -2.0))


def stage_of(d_col: float, d_row: float) -> tuple[float, float]:
    """The stage offset of a pixel offset, written out from ``M`` (not from the code under test)."""
    return (M[0][0] * d_col + M[0][1] * d_row, M[1][0] * d_col + M[1][1] * d_row)


def pattern(base: int) -> npt.NDArray[np.uint16]:
    """Every pixel of a frame is different: ``base + row * WIDTH + col``."""
    return (
        base + np.arange(HEIGHT * WIDTH, dtype=np.uint16).reshape(HEIGHT, WIDTH)
    ).astype(np.uint16)


class Recording:
    """Frames at stage positions, with the pixels ``read`` gives back, and a count of the reads."""

    def __init__(self, positions: list[tuple[float, float]]) -> None:
        frames = []
        self.images: dict[int, npt.NDArray[np.uint16]] = {}
        for index, (x_um, y_um) in enumerate(positions):
            record = ScanFrame(
                well="B5",
                index=index,
                name=f"B5_{index}",
                file=f"frames/{index}.tif",
                x_um=x_um,
                y_um=y_um,
                z_um=None,
                focus="none",
                pfs_offset=None,
                t_s=0.0,
            )
            # `compose` never touches the scan: `read` below is the test's own.
            frames.append(ReplayFrame("run.json", cast("Scan", None), record))
            self.images[index] = pattern(10_000 * (index + 1))
        self.objective = ReplayObjective(
            objective="10x",
            pixel_size_um=1.0,
            matrix_um_per_px=M,
            image_shape_px=(HEIGHT, WIDTH),
            wells=("B5",),
            frames=tuple(frames),
        )
        self.reads: list[int] = []

    def read(self, frame: ReplayFrame) -> npt.NDArray[Any]:
        self.reads.append(frame.frame.index)
        return self.images[frame.frame.index]

    def compose(
        self, x_um: float, y_um: float, match_um: float = 1.0
    ) -> tuple[Any, int]:
        pixels, nearest = compose(
            self.objective, x_um, y_um, match_um=match_um, read=self.read
        )
        return pixels, nearest.frame.index


def test_a_position_within_match_gets_the_recorded_frame_unchanged() -> None:
    recording = Recording([(100.0, 200.0), (5000.0, 200.0)])

    pixels, nearest = recording.compose(100.9, 200.0, match_um=1.0)

    assert nearest == 0
    assert np.array_equal(pixels, recording.images[0])
    assert pixels.dtype == np.uint16
    # Nothing else is read: the frame comes back whole, as recorded.
    assert recording.reads == [0]


def test_a_position_just_beyond_match_is_composed_and_not_returned_as_recorded() -> (
    None
):
    recording = Recording([(0.0, 0.0), (5000.0, 0.0)])
    # A whole-pixel shift of one column: 1.03 µm from the frame, beyond a match of 1.
    x_um, y_um = stage_of(1, 0)

    # Seen from the frame, the request's centre lies one column to the right: the
    # request's last column was never recorded, and the second frame is 5 mm away.
    with pytest.raises(ReplayGap) as info:
        recording.compose(x_um, y_um, match_um=1.0)
    assert info.value.share == pytest.approx(39 / 40)
    # Counted, so that a corner of a few pixels does not read as "100 % recorded".
    assert "30 of 1200 pixels (2.5 %) were never recorded" in str(info.value)

    # With a match that takes it, the same position is the recorded frame whole.
    pixels, nearest = recording.compose(x_um, y_um, match_um=1.1)
    assert nearest == 0
    assert np.array_equal(pixels, recording.images[0])


def test_a_position_between_two_frames_takes_each_side_from_its_frame() -> None:
    # The request is 10 columns to the right of frame 0 and 10 to the left of
    # frame 1, in pixels, the stage offsets of M written out by hand.
    shift_x, shift_y = stage_of(10, 0)
    request = (500.0, -300.0)
    recording = Recording(
        [
            (request[0] - shift_x, request[1] - shift_y),  # frame 0 is left of it
            (request[0] + shift_x, request[1] + shift_y),  # frame 1 is right of it
        ]
    )

    pixels, nearest = recording.compose(*request)

    # Both are as near as each other, so the earlier (frame 0) is the nearest and
    # paints first. Frame 0 sees the request's centre 10 columns to its right: it
    # has the request's columns 0..29, as its own columns 10..39 at the same rows.
    assert nearest == 0
    assert np.array_equal(pixels[:, :30], recording.images[0][:, 10:])
    # Frame 1 sees it 10 columns to its left: the request's columns 10..39 are its
    # columns 0..29, and it paints the 30..39 that frame 0 did not have.
    assert np.array_equal(pixels[:, 30:], recording.images[1][:, 20:30])
    assert recording.reads == [0, 1]
    assert pixels.shape == (HEIGHT, WIDTH)


def test_a_position_between_two_frames_along_the_rows_takes_each_side_from_its_frame() -> (
    None
):
    shift_x, shift_y = stage_of(0, 8)
    request = (-1200.0, 40.0)
    recording = Recording(
        [
            (request[0] - shift_x, request[1] - shift_y),
            (request[0] + shift_x, request[1] + shift_y),
        ]
    )

    pixels, nearest = recording.compose(*request)

    # Frame 0 sees the request 8 rows down from its centre: the request's rows
    # 0..21 are its rows 8..29. Frame 1 sees it 8 rows up: the request's rows
    # 22..29 are its rows 14..21.
    assert nearest == 0
    assert np.array_equal(pixels[:22], recording.images[0][8:])
    assert np.array_equal(pixels[22:], recording.images[1][14:22])


def test_the_nearest_frame_paints_the_overlap() -> None:
    shift_x, shift_y = stage_of(10, 0)
    request = (0.0, 0.0)
    # Frame 0 is the farther one (12 columns of M away instead of 10), and it is
    # listed first: only the distance decides, not the order, unless they tie.
    far = stage_of(12, 0)
    recording = Recording(
        [
            (request[0] - far[0], request[1] - far[1]),
            (request[0] + shift_x, request[1] + shift_y),
        ]
    )

    pixels, nearest = recording.compose(*request)

    assert nearest == 1
    # Frame 1 sees the request 10 columns to its left: request columns 10..39 are
    # its columns 0..29, and it paints all of them, though frame 0 has them too.
    assert np.array_equal(pixels[:, 10:], recording.images[1][:, :30])
    # Frame 0 sees it 12 columns to its right: it supplies what frame 1 lacks, the
    # request's columns 0..9, as its own columns 12..21.
    assert np.array_equal(pixels[:, :10], recording.images[0][:, 12:22])


def test_a_tie_goes_to_the_earlier_frame() -> None:
    shift_x, shift_y = stage_of(10, 0)
    request = (0.0, 0.0)
    positions = [
        (request[0] + shift_x, request[1] + shift_y),
        (request[0] - shift_x, request[1] - shift_y),
    ]

    first, _ = Recording(positions).compose(*request)
    swapped, _ = Recording(positions[::-1]).compose(*request)

    # Same two places, the order of the list swapped: the earlier one wins the
    # overlap, so the two results are not the same frame.
    assert not np.array_equal(first, swapped)


def test_a_frame_partly_off_the_recording_is_a_gap_naming_the_share() -> None:
    recording = Recording([(0.0, 0.0)])
    x_um, y_um = stage_of(10, 0)

    with pytest.raises(ReplayGap) as info:
        recording.compose(x_um, y_um)

    # 10 of 40 columns were never recorded: 75 % of the frame was.
    message = str(info.value)
    assert info.value.share == pytest.approx(0.75)
    assert "300 of 1200 pixels (25 %) were never recorded" in message
    assert "'10x'" in message
    assert "B5" in message
    assert f"({x_um:.1f}, {y_um:.1f})" in message


def test_a_frame_wholly_off_the_recording_is_a_gap_with_a_share_of_zero() -> None:
    recording = Recording([(0.0, 0.0)])
    x_um, y_um = stage_of(WIDTH, 0)

    with pytest.raises(ReplayGap) as info:
        recording.compose(x_um, y_um)

    assert info.value.share == 0.0
    assert "1200 of 1200 pixels (100 %) were never recorded" in str(info.value)
    # A frame that cannot contribute a pixel is never read.
    assert recording.reads == []


def test_the_frame_is_30_rows_of_40_columns_not_the_other_way_round() -> None:
    recording = Recording([(0.0, 0.0)])

    # 35 columns away leaves 5 columns of a 40-wide frame ...
    x_um, y_um = stage_of(35, 0)
    with pytest.raises(ReplayGap) as columns:
        recording.compose(x_um, y_um)
    # ... and 35 rows away is more than a 30-high frame has: nothing is shared.
    x_um, y_um = stage_of(0, 35)
    with pytest.raises(ReplayGap) as rows:
        recording.compose(x_um, y_um)

    assert columns.value.share == pytest.approx(5 / 40)
    assert rows.value.share == 0.0
    assert recording.reads == [0]


def test_a_set_with_no_frame_is_a_gap_and_not_an_index_error() -> None:
    recording = Recording([])

    with pytest.raises(ReplayGap):
        recording.compose(0.0, 0.0)


def test_a_shift_that_is_not_a_whole_pixel_is_rounded_to_the_nearest() -> None:
    # 10.6 columns is 11, and 10.4 is 10: the placement is wrong by half a pixel
    # at most, in either direction, and never truncated. A second frame, 25 columns
    # to the right of the request, supplies what the first one does not hold.
    for columns, shift in ((10.6, 11), (10.4, 10)):
        request = (700.0, 90.0)
        first_x, first_y = (
            request[0] - stage_of(columns, 0)[0],
            request[1] - stage_of(columns, 0)[1],
        )
        second_x, second_y = (
            request[0] + stage_of(25, 0)[0],
            request[1] + stage_of(25, 0)[1],
        )
        recording = Recording([(first_x, first_y), (second_x, second_y)])

        pixels, nearest = recording.compose(*request)

        assert nearest == 0, columns
        assert np.array_equal(
            pixels[:, : WIDTH - shift], recording.images[0][:, shift:]
        ), columns
        # The recorded dtype, not the float64 of the arithmetic.
        assert pixels.dtype == np.uint16


@pytest.mark.parametrize(
    ("d_col", "d_row", "missing"),
    [
        # Rounded to (4, 3): 4 columns of 30 rows and 3 rows of 40 columns, less the corner they share.
        (3.6, 2.6, 4 * 30 + 3 * 40 - 4 * 3),
        (-3.6, -2.6, 4 * 30 + 3 * 40 - 4 * 3),
        # Rounded to (3, 2).
        (3.4, 2.4, 3 * 30 + 2 * 40 - 3 * 2),
        (-3.4, -2.4, 3 * 30 + 2 * 40 - 3 * 2),
        # Mixed signs: (4, -3) and (-4, 3).
        (3.6, -2.6, 4 * 30 + 3 * 40 - 4 * 3),
        (-3.6, 2.6, 4 * 30 + 3 * 40 - 4 * 3),
    ],
)
def test_a_diagonal_shift_with_fractions_on_both_axes_is_rounded_on_each(
    d_col: float, d_row: float, missing: int
) -> None:
    # One frame only, so what it does not hold is counted: the pixels never recorded
    # name the shift that was applied, off the axes (FM-73).
    recording = Recording([(0.0, 0.0)])
    x_um, y_um = stage_of(d_col, d_row)

    with pytest.raises(ReplayGap) as info:
        recording.compose(x_um, y_um)

    assert f"{missing} of {HEIGHT * WIDTH} pixels" in str(info.value)
