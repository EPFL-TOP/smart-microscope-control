"""The check of a kept camera calibration, on synthetic frames (m3 §30.4).

The check knows where a kept calibration puts the content after a probe, looks for
the correlation's peak in a window around that place, and compares the matrix the
two probes give with the kept one. The sparse field here is two cells over a still
background (a gradient and a fixed pixel pattern that do not move with the stage),
on which the plain correlation reads zero: the premise is asserted in the test.
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt
import pytest

from smc.plugins.camera_calibration.algorithm import (
    CHECK_WINDOW_SHARE,
    PEAK_SEPARATION_PX,
    Fit,
    Shift,
    check_window_px,
    drift,
    expected_shift_px,
    fit,
    measure_shift,
    measure_shift_away_from_zero,
    measure_shift_near,
)

HEIGHT, WIDTH = 384, 512
Frame = npt.NDArray[np.float64]
#: An upright camera of 1 µm a pixel that is not mirrored (m3 §3.1: ps * R(0) * diag(1, -1)).
UPRIGHT = ((1.0, 0.0), (0.0, -1.0))


def _cells(
    shift: tuple[float, float],
    centres: tuple[tuple[float, float], ...],
    amplitude: float,
) -> Frame:
    """Round cells of ``amplitude`` counts (sigma 2.5 px) at ``centres`` (row, col), moved by ``shift`` (d_col, d_row)."""
    rows, cols = np.mgrid[0:HEIGHT, 0:WIDTH].astype(float)
    d_col, d_row = shift
    out = np.zeros((HEIGHT, WIDTH))
    for row, col in centres:
        out += amplitude * np.exp(
            -((rows - row - d_row) ** 2 + (cols - col - d_col) ** 2) / (2 * 2.5**2)
        )
    return out


def _sparse_pair(
    seed: int,
    shift: tuple[float, float],
    *,
    centres: tuple[tuple[float, float], ...] = ((150.0, 200.0), (250.0, 330.0)),
    amplitude: float = 3000.0,
) -> tuple[Frame, Frame]:
    """Two cells over a still background (a gradient of 600 and a pixel pattern of 30), before and after a move."""
    rng = np.random.default_rng(seed)
    cols = np.arange(WIDTH, dtype=float)[None, :]
    still = 1000.0 + 600.0 * cols / WIDTH + rng.normal(0.0, 30.0, (HEIGHT, WIDTH))
    reference = still + _cells((0.0, 0.0), centres, amplitude)
    moved = still + _cells(shift, centres, amplitude)
    return (
        reference + rng.normal(0.0, 5.0, reference.shape),
        moved + rng.normal(0.0, 5.0, moved.shape),
    )


def _fit_of(
    rotation_deg: float, pixel_size_um: float = 1.0, *, mirrored: bool = False
) -> Fit:
    return Fit(((0.0, 0.0), (0.0, 0.0)), pixel_size_um, rotation_deg, mirrored, 0.0, ())


def test_the_expected_shift_of_an_upright_camera_is_against_the_stage() -> None:
    assert expected_shift_px(UPRIGHT, 96.0, 0.0) == (-96.0, 0.0)
    assert expected_shift_px(UPRIGHT, 0.0, 96.0) == (0.0, 96.0)
    # The convention is `fit`'s: the shifts a matrix predicts fit back to it, for a
    # turned, scaled and mirrored camera as well.
    angle = math.radians(178.3)
    size = 1.1
    for flip in (1.0, -1.0):
        matrix = (
            (flip * size * math.cos(angle), size * math.sin(angle)),
            (flip * size * math.sin(angle), -size * math.cos(angle)),
        )
        along_x = expected_shift_px(matrix, 96.0, 0.0)
        along_y = expected_shift_px(matrix, 0.0, 96.0)
        fitted = fit(
            Shift(*along_x, 1.0),
            Shift(*along_y, 1.0),
            step_um=96.0,
            image_shape_px=(HEIGHT, WIDTH),
        )
        assert fitted.trustworthy
        assert np.allclose(fitted.matrix_um_per_px, matrix, atol=1e-12)
        assert fitted.mirrored is (flip < 0)


def test_a_singular_matrix_has_no_expected_shift() -> None:
    with pytest.raises(ValueError, match="singular"):
        expected_shift_px(((1.0, 2.0), (2.0, 4.0)), 96.0, 0.0)
    with pytest.raises(ValueError, match="singular"):
        expected_shift_px(((0.0, 0.0), (0.0, 0.0)), 96.0, 0.0)


def test_the_window_is_twenty_pixels_or_five_percent() -> None:
    assert check_window_px((-96.0, 0.0)) == 2 * PEAK_SEPARATION_PX == 20
    assert check_window_px((300.0, 0.0)) == 20
    assert check_window_px((0.0, 1000.0)) == 50
    assert check_window_px((300.0, 400.0)) == math.ceil(CHECK_WINDOW_SHARE * 500.0)
    assert check_window_px((401.0, 0.0)) == 21


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
@pytest.mark.parametrize(
    "shift", [(-96.0, 0.0), (0.0, 96.0), (-95.4, 1.6)], ids=["x", "y", "turned"]
)
def test_a_peak_near_the_prediction_is_found_over_the_cameras_own_pattern(
    seed: int, shift: tuple[float, float]
) -> None:
    reference, moved = _sparse_pair(seed, shift)
    # The premise: the camera's own pattern wins the plain correlation at zero.
    plain = measure_shift(reference, moved)
    assert (plain.d_col_px, plain.d_row_px) == (0.0, 0.0)
    near = measure_shift_near(reference, moved, shift, radius_px=check_window_px(shift))
    assert abs(near.shift.d_col_px - shift[0]) <= 0.5
    assert abs(near.shift.d_row_px - shift[1]) <= 0.5
    assert near.peak_ratio > 3.0


def test_the_ratio_is_against_the_best_peak_outside_the_window() -> None:
    # Two things move differently: faint cells by (-96, 0), bright ones by (0, 96).
    faint = ((150.0, 300.0),)
    bright = ((200.0, 150.0), (250.0, 380.0))
    rng = np.random.default_rng(3)
    still = rng.normal(1000.0, 30.0, (HEIGHT, WIDTH))
    reference = still + _cells((0.0, 0.0), faint, 1500.0) + _cells((0, 0), bright, 6000)
    moved = (
        still + _cells((-96.0, 0.0), faint, 1500.0) + _cells((0.0, 96.0), bright, 6000)
    )
    # The best peak away from zero is the bright cells'.
    away = measure_shift_away_from_zero(reference, moved)
    assert abs(away.shift.d_row_px - 96.0) <= 0.5
    # Near (-96, 0) the faint cells' peak is found, and it is weaker than the bright
    # one outside the window: a ratio under 1, not over it.
    near_faint = measure_shift_near(reference, moved, (-96.0, 0.0), radius_px=20)
    assert abs(near_faint.shift.d_col_px + 96.0) <= 0.5
    assert near_faint.peak_ratio < 1.0
    near_bright = measure_shift_near(reference, moved, (0.0, 96.0), radius_px=20)
    assert abs(near_bright.shift.d_row_px - 96.0) <= 0.5
    assert near_bright.peak_ratio > 1.0


@pytest.mark.parametrize(
    ("expected", "radius"),
    [((-30.0, 0.0), 20), ((-32.0, 0.0), 20), ((0.0, 50.0), 40), ((-96.0, 0.0), -1)],
    ids=["inside", "at-the-edge", "wide", "negative-radius"],
)
def test_a_window_that_reaches_zero_shift_is_refused(
    expected: tuple[float, float], radius: int
) -> None:
    reference, moved = _sparse_pair(0, (-96.0, 0.0))
    with pytest.raises(ValueError, match="reaches the 12 px around zero shift"):
        measure_shift_near(reference, moved, expected, radius_px=radius)


def test_a_window_just_off_zero_shift_is_accepted() -> None:
    reference, moved = _sparse_pair(0, (-96.0, 0.0))
    measure_shift_near(reference, moved, (-33.0, 0.0), radius_px=20)


def test_a_flat_frame_gives_no_shift_at_a_ratio_of_one() -> None:
    flat = np.full((HEIGHT, WIDTH), 1234.5)
    _reference, moved = _sparse_pair(0, (-96.0, 0.0))
    for pair in ((flat, moved), (moved, flat)):
        near = measure_shift_near(*pair, (-96.0, 0.0), radius_px=20)
        assert near.shift == Shift(0.0, 0.0, 0.0)
        assert near.peak_ratio == 1.0


def test_a_field_with_no_cell_reads_near_one() -> None:
    reference, moved = _sparse_pair(0, (-96.0, 0.0), centres=())
    near = measure_shift_near(reference, moved, (-96.0, 0.0), radius_px=20)
    assert near.peak_ratio < 1.5


def test_frames_of_two_shapes_are_refused() -> None:
    reference, moved = _sparse_pair(0, (-96.0, 0.0))
    with pytest.raises(ValueError, match="same shape"):
        measure_shift_near(reference, moved[:-1], (-96.0, 0.0), radius_px=20)


def test_a_turn_across_180_degrees_is_a_small_one() -> None:
    measured = drift(179.9, 1.0, False, _fit_of(-179.8))
    assert measured.turn_deg == pytest.approx(0.3, abs=1e-9)
    back = drift(-179.8, 1.0, False, _fit_of(179.9))
    assert back.turn_deg == pytest.approx(-0.3, abs=1e-9)
    assert drift(10.0, 1.0, False, _fit_of(-170.0)).turn_deg == 180.0
    assert drift(0.0, 1.0, False, _fit_of(0.9)).turn_deg == pytest.approx(0.9)


def test_the_scale_is_in_percent_of_the_kept_pixel_size() -> None:
    assert drift(0.0, 1.1, False, _fit_of(0.0, 1.1165)).scale_pct == pytest.approx(1.5)
    assert drift(0.0, 2.0, False, _fit_of(0.0, 1.98)).scale_pct == pytest.approx(-1.0)


def test_a_mirror_change_is_named() -> None:
    assert drift(0.0, 1.0, False, _fit_of(0.0, mirrored=True)).mirrored_changed
    assert drift(0.0, 1.0, True, _fit_of(0.0, mirrored=False)).mirrored_changed
    assert not drift(0.0, 1.0, True, _fit_of(0.0, mirrored=True)).mirrored_changed
