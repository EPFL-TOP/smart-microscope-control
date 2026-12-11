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

import functools
import math
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest

from smc.plugins.camera_calibration.algorithm import Shift, fit
from smc.plugins.geometry import Matrix2, pixel_of_stage, stage_of_pixel
from smc.testing.replay_stand import (
    ReplayFrame,
    ReplayGap,
    ReplayObjective,
    compose,
    survey_matrix,
)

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
        self.reads: list[int] = []
        self.index_of: dict[ReplayFrame, int] = {}
        for index, (x_um, y_um) in enumerate(positions):
            self.images[index] = pattern(10_000 * (index + 1))
            # A frame reads its own pixels, and the test counts which ones are read.
            frame = ReplayFrame(
                "run.json",
                "B5",
                x_um,
                y_um,
                None,
                functools.partial(self._image, index),
            )
            frames.append(frame)
            self.index_of[frame] = index
        self.objective = ReplayObjective(
            objective="10x",
            pixel_size_um=1.0,
            matrix_um_per_px=M,
            image_shape_px=(HEIGHT, WIDTH),
            wells=("B5",),
            frames=tuple(frames),
        )

    def _image(self, index: int) -> npt.NDArray[Any]:
        self.reads.append(index)
        return self.images[index]

    def read(self, frame: ReplayFrame) -> npt.NDArray[Any]:
        return frame.image()

    def compose(
        self, x_um: float, y_um: float, match_um: float = 1.0
    ) -> tuple[Any, int]:
        pixels, nearest = compose(
            self.objective, x_um, y_um, match_um=match_um, read=self.read
        )
        return pixels, self.index_of[nearest]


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


# -- a survey's camera is typed: survey_matrix, and a scene composed back where it was (#865) ----


@pytest.mark.parametrize(
    ("pixel_size_um", "rotation_deg", "mirrored"),
    [
        (2.066, -177.6, True),  # the Zeiss's survey (m1 §8)
        (2.066, 2.4, False),  # the same turn, not mirrored
        (3.7, 33.3, True),
        (0.9, -41.0, False),
    ],
)
def test_survey_matrix_is_read_back_by_camera_calibrations_fit(
    pixel_size_um: float, rotation_deg: float, mirrored: bool
) -> None:
    # The shifts a +X and a +Y probe would show on a camera of this matrix: the content
    # moves against the stage, by `pixel_of_stage`'s offset of the moved position.
    shape = (30, 44)
    matrix = survey_matrix(pixel_size_um, rotation_deg, mirrored)
    step_um = 400.0

    def shift(dx_um: float, dy_um: float) -> Shift:
        here = pixel_of_stage(0.0, 0.0, 0.0, 0.0, matrix=matrix, image_shape_px=shape)
        there = pixel_of_stage(
            0.0, 0.0, dx_um, dy_um, matrix=matrix, image_shape_px=shape
        )
        return Shift(here[0] - there[0], here[1] - there[1], 1.0)

    fitted = fit(
        shift(step_um, 0.0), shift(0.0, step_um), step_um=step_um, image_shape_px=shape
    )

    assert fitted.trustworthy
    assert fitted.pixel_size_um == pytest.approx(pixel_size_um, abs=1e-3)
    assert fitted.rotation_deg == pytest.approx(rotation_deg, abs=1e-3)
    assert fitted.mirrored is mirrored


def scene(x_um: float, y_um: float) -> float:
    """A smooth plate with one landmark that is neither symmetric nor round, in grey levels.

    The background varies slowly (about 25 grey levels per µm at most), so that placing a
    frame to the nearest whole pixel costs little; the landmark is a long blob with a
    smaller one to its lower right, so that a mirror, a turn or a transposition of the
    camera puts it somewhere else.
    """
    background = 20000.0 + 2500.0 * math.sin(x_um / 95.0 + 0.3) * math.cos(
        y_um / 80.0 - 0.2
    )
    main = 3000.0 * math.exp(
        -(((x_um - LANDMARK[0]) / 45.0) ** 2 + ((y_um - LANDMARK[1]) / 28.0) ** 2)
    )
    satellite = 2000.0 * math.exp(
        -(
            ((x_um - LANDMARK[0] - 50.0) / 22.0) ** 2
            + ((y_um - LANDMARK[1] + 30.0) / 22.0) ** 2
        )
    )
    return background + main + satellite


#: Where the grid of the scene test is: B4 of a plate far from the stage origin, not (0, 0).
GRID_CENTRE = (-7080.0, 3336.0)
LANDMARK = (GRID_CENTRE[0] + 31.0, GRID_CENTRE[1] + 22.0)


def render(matrix: Matrix2, x_um: float, y_um: float) -> npt.NDArray[np.uint16]:
    """The scene as a camera of ``matrix`` at ``(x_um, y_um)`` images it, pixel by pixel, through ``stage_of_pixel``."""
    height, width = 30, 44
    frame = np.zeros((height, width), dtype=np.uint16)
    for row in range(height):
        for col in range(width):
            x, y = stage_of_pixel(
                x_um, y_um, col, row, matrix=matrix, image_shape_px=(height, width)
            )
            frame[row, col] = round(scene(x, y))
    return frame


def recorded_grid(typed: Matrix2, truth: Matrix2) -> ReplayObjective:
    """16 frames, 60 µm apart, imaged by a camera of ``truth`` and replayed as a camera of ``typed``."""
    frames = []
    for i in range(4):
        for j in range(4):
            x_um = GRID_CENTRE[0] - 90.0 + 60.0 * i
            y_um = GRID_CENTRE[1] - 90.0 + 60.0 * j
            image = render(truth, x_um, y_um)
            frames.append(
                ReplayFrame(
                    "s", "B4", x_um, y_um, None, functools.partial(np.copy, image)
                )
            )
    return ReplayObjective("5x", 3.7, typed, (30, 44), ("B4",), tuple(frames))


def test_a_mirrored_turned_survey_composes_the_scene_where_it_was() -> None:
    truth = survey_matrix(3.7, 33.3, True)
    # 23.3 µm right and 11.1 µm up of the frame at (1, 1): a shift of -6.91 columns and
    # +0.95 rows of that frame, with a fraction of a pixel on both axes.
    base = recorded_grid(truth, truth)
    near = base.frames[5]
    x_um, y_um = near.x_um + 23.3, near.y_um + 11.1

    composed, nearest = compose(
        base, x_um, y_um, match_um=1.0, read=lambda frame: frame.image()
    )

    wanted = render(truth, x_um, y_um)
    off = np.abs(composed.astype(np.int64) - wanted.astype(np.int64))
    assert nearest is near
    # Whole-pixel placement and the nearest frame's own sampling: within 150 grey levels
    # of the scene rendered there, on a scene that spans 17 500 to 25 500 (measured: 122).
    assert off.max() < 150
    # The landmark's brightest pixel is the same pixel, not a mirrored or turned one.
    assert np.unravel_index(composed.argmax(), composed.shape) == np.unravel_index(
        wanted.argmax(), wanted.shape
    )

    # The same frames served by a camera typed upright (what the profile would say with
    # no angle and no mirror): the content lands elsewhere (measured: 2 420).
    upright = recorded_grid(survey_matrix(3.7, 0.0, False), truth)
    wrong, _ = compose(
        upright, x_um, y_um, match_um=1.0, read=lambda frame: frame.image()
    )
    assert np.abs(wrong.astype(np.int64) - wanted.astype(np.int64)).max() > 400
    assert np.unravel_index(wrong.argmax(), wrong.shape) != np.unravel_index(
        wanted.argmax(), wanted.shape
    )
