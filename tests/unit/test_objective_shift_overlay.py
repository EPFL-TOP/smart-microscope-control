"""``edge_overlay``: the measure's grid with the target moved by the shift, for the operator to look at (m3 §34.9 D22, #1056).

The picture the operator's tool draws must be what ``texture_shift`` saw, so the grid is
tested against what the measure uses (its step, its size, its centre), the shift against
frames whose content is moved by a shift written out here (FM-124, FM-203), and the real
frames of session 10 (the Ti2-E, 2026-12-15) against the number a person reads off them: the
two grids' correlation with the edge's own shift and without it.

The module runs under ``error::RuntimeWarning`` as ``test_objective_shift_texture`` does: a
``NaN`` compared is a warning (FM-131), and a warning here is a failure.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from test_objective_shift_texture import (
    SHAPE,
    _load,
    _matrix_of,
    _scene,
    _session10,
    _texture,
)

from smc.plugins.geometry import Matrix2
from smc.plugins.objective_shift.texture import (
    HALF_SHARE,
    EdgeOverlay,
    edge_overlay,
    texture_shift,
)
from smc.plugins.plate_walls.algorithm import OUTWARD, find_wall, wall_points_um
from smc.plugins.slots import WallSide

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

IDENTITY: Matrix2 = ((1.0, 0.0), (0.0, 1.0))
QUARTER: Matrix2 = ((0.25, 0.0), (0.0, 0.25))


def _grid_xy(overlay: EdgeOverlay) -> tuple[npt.NDArray[Any], npt.NDArray[Any]]:
    """The stage x of each column and the stage y of each row of the overlay's grid."""
    size = overlay.origin.shape[0]
    steps = (np.arange(size, dtype=np.float64) - (size - 1) / 2.0) * overlay.step_um
    return overlay.centre_xy_um[0] + steps, overlay.centre_xy_um[1] + steps


def _correlation(overlay: EdgeOverlay, keep: npt.NDArray[np.bool_]) -> float:
    """The zero-lag correlation of the two grids over the pixels both hold and ``keep`` selects."""
    both = np.isfinite(overlay.origin) & np.isfinite(overlay.target) & keep
    assert int(np.count_nonzero(both)) > 1000, "too few common pixels to correlate"
    a = overlay.origin[both] - overlay.origin[both].mean()
    b = overlay.target[both] - overlay.target[both].mean()
    return float(np.sum(a * b) / math.sqrt(float(np.sum(a * a) * np.sum(b * b))))


def _blob(
    shape: tuple[int, int], row: int, col: int, sigma_px: float
) -> npt.NDArray[np.float64]:
    """A Gaussian spot of 1000 counts on a flat 100, centred on a pixel."""
    rows, cols = np.mgrid[0 : shape[0], 0 : shape[1]]
    d2 = (rows - row) ** 2 + (cols - col) ** 2
    return 100.0 + 1000.0 * np.exp(-d2 / (2.0 * sigma_px**2))


def _peak(grid: npt.NDArray[np.float64]) -> tuple[int, int]:
    """``(row, col)`` of the grid's largest finite value."""
    row, col = np.unravel_index(int(np.nanargmax(grid)), grid.shape)
    return int(row), int(col)


# ---------------------------------------------------------- the shift coincides the grids


def test_with_the_measured_shift_the_two_grids_coincide_and_without_it_they_do_not() -> (
    None
):
    # The scene of `texture_shift`'s tests: the target's content moved by (+13.7, -21.3) µm.
    scene = _scene()
    measured = _texture(scene).shift_xy_um
    assert measured is not None
    inside_the_well = None

    def correlation(shift: tuple[float, float]) -> float:
        nonlocal inside_the_well
        overlay = edge_overlay(*scene, shift_xy_um=shift)
        xs, _ys = _grid_xy(overlay)
        # `-X` side: the plastic lies at x < -20 (the 10x) and x < -50 (the 40x), the wall
        # that the two objectives see apart. 5 µm inside the well is the part both agree on.
        inside_the_well = np.broadcast_to(xs > 5.0, overlay.origin.shape)
        return _correlation(overlay, inside_the_well)

    with_it = correlation(measured)
    without_it = correlation((0.0, 0.0))
    opposite = correlation((-measured[0], -measured[1]))

    # Measured for the plan: 0.992, 0.008 and 0.024.
    assert with_it > 0.9
    assert abs(without_it) < 0.2
    assert abs(opposite) < 0.2


def test_the_target_is_sampled_at_the_grid_moved_by_the_shift() -> None:
    # A spot the origin sees at stage (1030, 2010) the target sees at (1035, 2007): shift
    # (+5, -3), target minus origin. Written out in pixels of each frame, so that neither the
    # sign of the shift nor its being applied can be read from the code (FM-124).
    origin_at = (1000.0, 2000.0)
    target_at = (1040.0, 2000.0)
    shape = (511, 511)  # odd: the frame's centre is a pixel
    origin = _blob(shape, row=255 + 10, col=255 + 30, sigma_px=2.0)  # 1 µm a pixel
    target = _blob(
        shape, row=255 + round((2007.0 - 2000.0) / 0.25), col=255 - 20, sigma_px=8.0
    )  # (1035 - 1040) / 0.25 = -20 px, 0.25 µm a pixel

    moved = edge_overlay(
        origin, IDENTITY, origin_at, target, QUARTER, target_at, shift_xy_um=(5.0, -3.0)
    )
    unmoved = edge_overlay(origin, IDENTITY, origin_at, target, QUARTER, target_at)

    # The grid is centred on the target's readback (1040, 2000), 1 µm a step, 57 steps each
    # way; the spot at (1030, 2010) is 10 columns left and 10 rows up (+Y) of the centre.
    assert _peak(moved.origin) == (57 + 10, 57 - 10)
    assert _peak(moved.target) == (57 + 10, 57 - 10)
    # Without the shift the target's spot lies where the target saw it: (+5, -3) µm from
    # the origin's, 5 columns right and 3 rows down.
    assert _peak(unmoved.origin) == (57 + 10, 57 - 10)
    assert _peak(unmoved.target) == (57 + 10 - 3, 57 - 10 + 5)
    assert moved.shift_xy_um == (5.0, -3.0)
    assert unmoved.shift_xy_um == (0.0, 0.0)


def test_session_10s_edges_coincide_with_their_own_shift() -> None:
    # The committed crops, B3's `+Y` and `-X`: the droplets of water on an old plate's
    # glass. Measured for the plan, inside the wall by 25 µm as `texture_shift` cuts it:
    # 0.285 and 0.405 with the edge's own shift, -0.025 and 0.016 as the stage read them.
    for edge in _session10():
        origin, target = edge["origin"], edge["target"]
        side: WallSide = edge["side"]
        target_frame = _load(target["file"])
        origin_frame = _load(origin["file"])
        found = find_wall(
            target_frame, outward_xy=OUTWARD[side], matrix=_matrix_of(target)
        )
        assert found is not None, f"no wall in the {side} target frame"
        wall = wall_points_um(
            found.points_px,
            *target["readback_xy_um"],
            matrix=_matrix_of(target),
            image_shape_px=target_frame.shape,
        )
        args: tuple[Any, ...] = (
            origin_frame,
            _matrix_of(origin),
            tuple(origin["readback_xy_um"]),
            target_frame,
            _matrix_of(target),
            tuple(target["readback_xy_um"]),
        )
        own = texture_shift(
            *args, side=side, target_wall_um=wall, search_um=60.0
        ).shift_xy_um
        assert own is not None, side

        with_it = edge_overlay(*args, shift_xy_um=own)
        without_it = edge_overlay(*args)

        outward = OUTWARD[side]
        xs, ys = _grid_xy(with_it)
        along = outward[0] * xs[np.newaxis, :] + outward[1] * ys[:, np.newaxis]
        wall_um = float(np.median(wall[:, 0] * outward[0] + wall[:, 1] * outward[1]))
        inside = along <= wall_um - 25.0
        assert _correlation(with_it, inside) > 0.2, side
        assert abs(_correlation(without_it, inside)) < 0.1, side


# ---------------------------------------------------------------- the grid is the measure's


def test_the_grid_is_the_one_texture_shift_uses() -> None:
    scene = _scene()
    target_at = (0.0, 0.0)

    overlay = edge_overlay(*scene)

    # The coarser pixel of the two matrices (1.0 and 0.25 µm), written out: the target's
    # grid has `2 * floor(HALF_SHARE * 512 * 0.25 / 1.0) + 1` points a side.
    assert overlay.step_um == pytest.approx(1.0)
    expected_size = 2 * math.floor(HALF_SHARE * SHAPE[0] * 0.25 / 1.0) + 1
    assert expected_size == 115
    assert overlay.origin.shape == (expected_size, expected_size)
    assert overlay.target.shape == (expected_size, expected_size)
    assert overlay.centre_xy_um == target_at
    assert overlay.origin.dtype == np.float64
    assert overlay.target.dtype == np.float64


def test_the_grid_is_centred_on_the_targets_readback_with_rows_along_plus_y() -> None:
    # A spot of the origin's at the target's readback + (12, -7) µm lands 12 columns right
    # and 7 rows up (rows run along +Y: row index falls as y falls) of the grid's centre.
    origin_at = (1000.0, 2000.0)
    target_at = (1010.0, 2005.0)
    # 1 µm a pixel, 511 pixels (the centre pixel is (255, 255), at the readback): the stage
    # (1022, 1998) is 22 columns right and 2 rows up (+Y) of it, pixel (253, 277).
    origin = _blob((511, 511), row=255 - 2, col=255 + 22, sigma_px=2.0)
    flat = np.zeros((511, 511))

    overlay = edge_overlay(origin, IDENTITY, origin_at, flat, QUARTER, target_at)

    assert overlay.centre_xy_um == target_at
    assert _peak(overlay.origin) == (57 - 7, 57 + 12)


def test_each_frame_is_sampled_at_its_own_readback() -> None:
    # The two readbacks 40 µm apart. The same spot at stage (1030, 2010) in both frames:
    # each frame is read at its own readback, so with no shift the two spots coincide on
    # the grid; a measure that read both at one readback would put them 40 µm apart.
    origin_at = (1000.0, 2000.0)
    target_at = (1040.0, 2000.0)
    shape = (511, 511)
    origin = _blob(shape, row=255 + 10, col=255 + 30, sigma_px=2.0)
    target = _blob(shape, row=255 + 40, col=255 - 40, sigma_px=8.0)

    overlay = edge_overlay(origin, IDENTITY, origin_at, target, QUARTER, target_at)

    # Grid centre (1040, 2000): the spot is 10 columns left and 10 rows up.
    assert _peak(overlay.origin) == (57 + 10, 57 - 10)
    assert _peak(overlay.target) == (57 + 10, 57 - 10)


def test_a_pixel_either_frame_does_not_reach_is_nan_in_both_grids() -> None:
    scene = _scene()

    # A shift that takes the target's sampling past its own frame on one side (the grid
    # spans +-57 µm, the frame +-64 µm): the columns the target does not reach are NaN in
    # the origin's grid too, and the rest are numbers in both.
    shifted = edge_overlay(*scene, shift_xy_um=(20.0, 0.0))
    assert np.array_equal(np.isnan(shifted.origin), np.isnan(shifted.target))
    xs, _ys = _grid_xy(shifted)
    # (The target's camera is turned 2 degrees, so its frame's edge is within 2.2 µm of
    # x = 64: the columns well inside and well outside are asserted, not the one between.)
    reached = (xs + 20.0) <= 60.0
    beyond = (xs + 20.0) > 68.0
    assert bool(reached.any())
    assert bool(beyond.any())
    assert not bool(np.isnan(shifted.target[:, reached]).any())
    assert not bool(np.isnan(shifted.origin[:, reached]).any())
    assert bool(np.isnan(shifted.target[:, beyond]).all())
    assert bool(np.isnan(shifted.origin[:, beyond]).all())

    # The origin's frame does not reach either: its readback 220 µm to the right puts its
    # left edge (220 - 256 = -36 µm) inside the grid.
    scene_far = (scene[0], scene[1], (220.0, 0.0), *scene[3:])
    far = edge_overlay(*scene_far)
    assert np.array_equal(np.isnan(far.origin), np.isnan(far.target))
    left = xs < -38.0
    inside = xs > -34.0
    assert bool(left.any())
    assert bool(inside.any())
    assert bool(np.isnan(far.target[:, left]).all())
    assert bool(np.isnan(far.origin[:, left]).all())
    assert not bool(np.isnan(far.origin[:, inside]).any())
    assert not bool(np.isnan(far.target[:, inside]).any())

    # A shift that takes the target wholly out of its frame: all NaN, no exception.
    gone = edge_overlay(*scene, shift_xy_um=(500.0, -500.0))
    assert bool(np.isnan(gone.origin).all())
    assert bool(np.isnan(gone.target).all())


def test_the_band_pass_does_not_fill_a_hole_into_the_overlay() -> None:
    # The mask is taken from the sampled grids: the band-passed grid is a full array (the
    # holes are filled with the median first) and the pixels that were holes are NaN again.
    scene = _scene()

    overlay = edge_overlay(*scene, shift_xy_um=(20.0, 0.0))

    holes = np.isnan(overlay.origin)
    assert bool(holes.any())
    assert bool(np.isfinite(overlay.origin[~holes]).all())
    assert bool(np.isfinite(overlay.target[~holes]).all())


def test_the_frames_are_not_changed_and_integer_frames_are_read_as_floats() -> None:
    scene = _scene()
    origin_before = np.array(scene[0], copy=True)
    as_uint16 = (np.clip(scene[0], 0, 65535)).astype(np.uint16)
    target_uint16 = (np.clip(scene[3], 0, 65535)).astype(np.uint16)

    edge_overlay(*scene, shift_xy_um=(1.0, 1.0))
    overlay = edge_overlay(
        as_uint16, scene[1], scene[2], target_uint16, scene[4], scene[5]
    )

    assert np.array_equal(scene[0], origin_before)
    assert overlay.origin.dtype == np.float64


# ------------------------------------------------------------------------------ refusals


def test_a_frame_a_matrix_a_readback_or_a_shift_that_cannot_be_used_is_a_value_error() -> (
    None
):
    good = _scene()
    frame = good[0]

    def with_(index: int, value: Any) -> tuple[Any, ...]:
        return (*good[:index], value, *good[index + 1 :])

    with pytest.raises(ValueError, match="origin frame must be 2-D"):
        edge_overlay(*with_(0, np.zeros((4, 4, 3))))
    with pytest.raises(ValueError, match="target frame must be 2-D"):
        edge_overlay(*with_(3, np.zeros(10)))
    nan_frame = np.array(frame, copy=True)
    nan_frame[3, 3] = np.nan
    with pytest.raises(ValueError, match="origin frame holds a value"):
        edge_overlay(*with_(0, nan_frame))
    with pytest.raises(ValueError, match=r"origin matrix .* cannot be inverted"):
        edge_overlay(*with_(1, ((1.0, 2.0), (2.0, 4.0))))
    with pytest.raises(ValueError, match=r"target matrix .* cannot be inverted"):
        edge_overlay(*with_(4, ((0.0, 0.0), (0.0, 0.0))))
    with pytest.raises(ValueError, match="origin's readback"):
        edge_overlay(*with_(2, (math.nan, 0.0)))
    with pytest.raises(ValueError, match="target's readback"):
        edge_overlay(*with_(5, (0.0, math.inf)))
    for bad in ((math.nan, 0.0), (0.0, math.inf), (-math.inf, 1.0)):
        with pytest.raises(ValueError, match="is not a finite shift"):
            edge_overlay(*good, shift_xy_um=bad)
    # And a good one still works after the refusals: nothing was left half done.
    assert edge_overlay(*good).origin.shape == (115, 115)


def test_the_finer_frame_is_smoothed_before_it_is_sampled_coarser_as_the_measure_does() -> (
    None
):
    # 0.25 µm pixels read on a 1 µm grid: the measure blurs a frame by half a step first, so that
    # a texture finer than the grid is not aliased into the picture, and the picture must be the
    # measure's (m3 §34.9 D22). White noise shows it: blurred by 2 px it keeps about a seventh of
    # its spread on the grid; sampled with no blur it keeps all of it (a mutant that dropped the
    # blur left every other test of this module green).
    rng = np.random.default_rng(7)
    shape = (401, 401)
    origin = 1000.0 + 100.0 * rng.standard_normal(shape)
    target = 1000.0 + 100.0 * rng.standard_normal(shape)

    overlay = edge_overlay(
        origin,
        IDENTITY,
        (0.0, 0.0),
        target,
        QUARTER,
        (0.0, 0.0),
        shift_xy_um=(0.0, 0.0),
    )

    kept = np.isfinite(overlay.target)
    assert int(np.count_nonzero(kept)) > 1000
    # The origin is read at its own 1 µm pixel on a 1 µm grid: nothing to blur, its noise stays
    # (the band-pass takes the rest: 18 counts of the 100). Measured: the target's is 4.
    origin_spread = float(np.std(overlay.origin[kept]))
    target_spread = float(np.std(overlay.target[kept]))
    assert origin_spread > 10.0
    assert target_spread < 0.5 * origin_spread


def test_two_frames_that_overlap_wholly_have_no_nan_with_no_shift() -> None:
    # The scene's target is the 0.25 µm one: 57 steps of 1 µm each way lie inside its +-64
    # µm field and inside the origin's, so with no shift nothing is NaN.
    overlay = edge_overlay(*_scene())
    assert not bool(np.isnan(overlay.origin).any())
    assert not bool(np.isnan(overlay.target).any())
