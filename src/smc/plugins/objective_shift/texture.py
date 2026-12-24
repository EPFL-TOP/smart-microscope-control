"""The shift between two objectives, measured on the texture inside the well that both frames show (m3 §34.8, #1043).

Pure: frames in, a shift out; no device and no file. ``objective-shift`` images each edge of a
well's wall at two objectives and the shift to add to a position found with the first to have
it with the second is, here, what moves the **texture** the two frames share: the droplets,
the scratches, the debris on the glass, the cells.

**Why the walls are not the measure** (D13, §34.8.1). A wall is not the same feature at the
two objectives: in phase contrast at the 10x it is a soft dark band, in DIC at the 40x a sharp
edge further out (the Ti2-E's 40x put the ``+Y`` wall 92.8 µm and the ``-X`` wall 66.0 µm
further out than the 10x, on 2026-12-15). A fit of the two objectives' walls with one radius
(``fit_two_centres``) puts each objective's edge on its own circle, the rms is small, and the
difference of the two centres is the difference of the two imaging modes, not the shift: it
gave (-48.1, +51.2) µm where the droplets of the same frames put it at (+17, -38) µm, and
``nis-export`` moved a list by it (FM-356). So the walls place the frames (where the stage
goes, which edge is imaged) and the texture gives the shift.

The method, for one edge:

1. Both frames are put on **one stage-aligned grid** at the coarser pixel size, each smoothed
   first by half a grid step (against aliasing), then sampled bilinearly. The target's grid
   is centred on its readback; the origin's extends it by the search on every side.
2. Both grids are band-passed (1.5 to 6 µm): what is left is the droplets' scale, not the
   frame's illumination.
3. The template is the target's grid **inside its own wall by** ``TEXTURE_MARGIN_UM``: the
   wall's edge is what the two objectives see apart, and it wins the correlation along its own
   length when it stays in the template (ratios of 1.0 to 1.4 with a margin of 0 on the
   session's frames, against 2.8 and 5.5 with 25 µm). The plastic is never matched.
4. The template is matched over the origin's grid by normalised cross-correlation; a window
   that holds a pixel outside the origin's frame is not a candidate.
5. The best placement is refined by a parabola per axis. It stands only when it is
   ``MIN_TEXTURE_RATIO`` times the next best one outside ``PEAK_EXCLUSION_UM`` of it: a field
   with no texture in common (another scene, a flat glass) has a ratio near 1 and gives **no
   shift**, which the caller says, and never a shift of zero.

The shift is ``target - origin``, the convention of ``objective_shift_um``. No matrix product
on coordinates (FM-131): the map from the grid to the frame's pixels is written out entry by
entry. Frames are read as ``float64`` and never cast back (FM-75); a ratio is tested as
``not ratio >= bound`` (FM-104).

``edge_overlay`` (m3 §34.9, #1056) gives the operator the same two grids to look at: the
measure's step, size, smoothing and band-pass, with the target sampled at the grid moved by a
shift that is given (the edge's own), never searched. It lives here so that the picture is
built from the functions the measure is built from, and cannot drift from them.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
import numpy.typing as npt
from skimage import feature, filters, transform

from smc.plugins.geometry import Matrix2
from smc.plugins.plate_walls.algorithm import OUTWARD
from smc.plugins.slots.plate import WallSide

__all__ = [
    "COARSE_SIGMA_UM",
    "FINE_SIGMA_UM",
    "HALF_SHARE",
    "MIN_PIXEL_RATIO",
    "MIN_TEXTURE_PX",
    "MIN_TEXTURE_RATIO",
    "PEAK_EXCLUSION_UM",
    "TEXTURE_MARGIN_UM",
    "EdgeOverlay",
    "TextureShift",
    "edge_overlay",
    "finer_origin",
    "texture_shift",
]

#: How far inside the target's wall the template is cut, in µm: the wall's edge is what the
#: two objectives see apart (session 10: a margin of 0 gives ratios of 1.40 and 1.11, 40 µm of
#: the plastic kept 1.10 and 1.03, 25 µm 2.76 and 5.47). Measured on one plate.
TEXTURE_MARGIN_UM: Final = 25.0
#: The band-pass keeps what lies between these two scales, in µm: the droplets and the
#: debris (about 1.5 to 6 µm), not the frame's gradients or its pixel noise. Chosen on the
#: session's frames.
FINE_SIGMA_UM: Final = 1.5
COARSE_SIGMA_UM: Final = 6.0
#: The target's grid spans this share of its frame's shorter side: just inside half of it,
#: so that the grid holds no pixel outside a frame the camera has turned by a few degrees.
HALF_SHARE: Final = 0.45
#: The origin's pixel is at least this share of the target's (m3 §34.10 D25): the target's
#: template spans ``2 * HALF_SHARE`` of the target's shorter side and is looked for in the
#: origin's frame, which holds it only when the origin's pixel is not finer. Measured on
#: synthetic frames of 512 px, the target at 0.5 µm: 0.99 of it gave the shift, 0.95 and 0.92
#: no second match to compare the best with, 0.9 and below no placement at all. Two
#: objectives of one magnification pass: their calibrations differ by a percent or two.
MIN_PIXEL_RATIO: Final = 0.95
#: A template of fewer lines (columns for an X side, rows for a Y side) is no template.
MIN_TEXTURE_PX: Final = 16
#: The best match must be this many times the next, as ``camera-calibration``'s bound for the
#: same question: a field with no texture in common has a ratio near 1 (1.01 to 1.21 on the
#: wrong frames of the session).
MIN_TEXTURE_RATIO: Final = 1.5
#: The next best match is looked for outside a square of this half-width around the best.
PEAK_EXCLUSION_UM: Final = 10.0
#: The ratio of a best match over a next best one that is not positive: a number a JSON
#: document keeps (``inf`` is not one).
_RATIO_CEILING: Final = 1000.0
#: Below this a matrix is a camera that images nothing (``smc.plugins.geometry``).
_MIN_DETERMINANT: Final = 1e-12

_warp: Callable[..., npt.NDArray[np.float64]] = transform.warp
_gaussian: Callable[..., npt.NDArray[np.float64]] = filters.gaussian
_match_template: Callable[..., npt.NDArray[np.floating[Any]]] = feature.match_template


@dataclass(frozen=True, slots=True)
class TextureShift:
    """What the texture of two frames says of the shift between them: ``target - origin`` in stage µm, or why none.

    ``peak`` is the best normalised correlation and ``ratio`` the best over the next best
    one (outside ``PEAK_EXCLUSION_UM`` of it), both ``None`` when no match was tried.
    ``shift_xy_um`` is ``None`` whenever ``problem`` is not.
    """

    shift_xy_um: tuple[float, float] | None
    peak: float | None
    ratio: float | None
    problem: str | None


@dataclass(frozen=True, slots=True)
class EdgeOverlay:
    """The two frames of an edge on the measure's grid, band-passed, the target moved by the shift (m3 §34.9 D22).

    ``origin`` and ``target`` are ``(n, n)`` ``float64`` grids with rows along +Y and columns
    along +X, ``NaN`` wherever either frame does not reach. ``step_um`` is the grid's pixel
    (the coarser of the two frames'), ``centre_xy_um`` its centre in stage µm (the target's
    readback) and ``shift_xy_um`` the shift the target was moved by.
    """

    origin: npt.NDArray[np.float64]
    target: npt.NDArray[np.float64]
    step_um: float
    centre_xy_um: tuple[float, float]
    shift_xy_um: tuple[float, float]


def _refused(problem: str) -> TextureShift:
    return TextureShift(shift_xy_um=None, peak=None, ratio=None, problem=problem)


def finer_origin(origin_px_um: float, target_px_um: float) -> str | None:
    """Why an origin of this pixel cannot be measured against a target of that one, else ``None`` (m3 §34.10 D25).

    The target's texture is cut from the target's frame and looked for in the origin's, which
    must be at least as wide: an origin below ``MIN_PIXEL_RATIO`` of the target's pixel is one
    objective of a higher magnification than the target, and every edge of such a run turns the
    turret and walks before it says it has no placement. ``objective-shift`` asks this before
    anything turns or moves, ``texture_shift`` before anything is sampled.
    """
    # `not >=`: a pixel size that is not a number is refused too (FM-104).
    if not origin_px_um >= MIN_PIXEL_RATIO * target_px_um:
        return (
            f"the origin's pixel ({origin_px_um:.3g} µm) is finer than the target's "
            f"({target_px_um:.3g} µm), so the target's texture cannot be looked for in "
            "the origin's frame: give the objective of the lower magnification as origin"
        )
    return None


def _determinant(matrix: Matrix2, name: str) -> float:
    (m00, m01), (m10, m11) = matrix
    det = m00 * m11 - m01 * m10
    # `not >=`: a matrix that is not a number is refused as one that cannot be inverted.
    if not abs(det) >= _MIN_DETERMINANT:
        raise ValueError(
            f"the {name} matrix {matrix!r} cannot be inverted (|det| {abs(det):.3g}, "
            f"{_MIN_DETERMINANT:g} at least): a camera that images nothing"
        )
    return det


def _checked_frame(frame: npt.NDArray[Any], name: str) -> npt.NDArray[np.float64]:
    """The frame as ``float64`` (FM-75), refused unless 2-D and made of finite numbers."""
    pixels = np.asarray(frame, dtype=np.float64)
    if pixels.ndim != 2 or pixels.size == 0:
        raise ValueError(
            f"the {name} frame must be 2-D and not empty, got {pixels.shape}"
        )
    # Counted, never compared: a nan in a comparison is a RuntimeWarning (FM-131).
    if int(np.count_nonzero(np.isfinite(pixels))) != pixels.size:
        raise ValueError(f"the {name} frame holds a value that is not a finite number")
    return pixels


def _checked_xy(xy_um: tuple[float, float], name: str) -> tuple[float, float]:
    if not (math.isfinite(xy_um[0]) and math.isfinite(xy_um[1])):
        raise ValueError(f"the {name}'s readback {xy_um!r} is not a finite position")
    return float(xy_um[0]), float(xy_um[1])


def _checked_wall(points_um: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    points = np.asarray(points_um, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 2 or points.shape[0] == 0:
        raise ValueError(
            f"the target's wall points must be (n, 2) with n of at least 1, got "
            f"{points.shape}"
        )
    if int(np.count_nonzero(np.isfinite(points))) != points.size:
        raise ValueError("the target's wall points hold a value that is not finite")
    return points


def _smoothed(
    pixels: npt.NDArray[np.float64], pixel_size_um: float, step_um: float
) -> npt.NDArray[np.float64]:
    """Half a grid step of Gaussian, in this frame's pixels, when that is more than half a pixel: the frame is sampled coarser than it is."""
    sigma_px = 0.5 * step_um / pixel_size_um
    if sigma_px > 0.5:
        return _gaussian(pixels, sigma=sigma_px, preserve_range=True)
    return pixels


def _on_grid(
    pixels: npt.NDArray[np.float64],
    matrix: Matrix2,
    determinant: float,
    readback_xy_um: tuple[float, float],
    centre_xy_um: tuple[float, float],
    size: int,
    step_um: float,
) -> npt.NDArray[np.float64]:
    """The frame sampled on a ``size`` x ``size`` stage-aligned grid about ``centre_xy_um``; NaN where the grid leaves the frame.

    Rows run along +Y and columns along +X. The coordinate map is the inverse of the frame's
    matrix applied to each grid point, written out entry by entry: a matrix product over
    700 000 points is where FM-131's warnings came from, and ``warp`` takes the array.
    """
    (m00, m01), (m10, m11) = matrix
    i00, i01 = m11 / determinant, -m01 / determinant
    i10, i11 = -m10 / determinant, m00 / determinant
    steps = (np.arange(size, dtype=np.float64) - (size - 1) / 2.0) * step_um
    dx = (centre_xy_um[0] + steps - readback_xy_um[0])[np.newaxis, :]
    dy = (centre_xy_um[1] + steps - readback_xy_um[1])[:, np.newaxis]
    height, width = pixels.shape
    cols = (width - 1) / 2.0 + (i00 * dx + i01 * dy)
    rows = (height - 1) / 2.0 + (i10 * dx + i11 * dy)
    return _warp(
        pixels,
        np.stack((rows, cols)),
        order=1,
        mode="constant",
        cval=np.nan,
        clip=False,
        preserve_range=True,
    )


def _band_passed(
    grid: npt.NDArray[np.float64], step_um: float
) -> npt.NDArray[np.float64]:
    """The grid's band: the NaN filled with the median first, then a fine Gaussian less a coarse one."""
    finite = np.isfinite(grid)
    if not bool(finite.any()):
        return np.zeros_like(grid)
    filled = np.where(finite, grid, float(np.median(grid[finite])))
    return _gaussian(
        filled, sigma=FINE_SIGMA_UM / step_um, preserve_range=True
    ) - _gaussian(filled, sigma=COARSE_SIGMA_UM / step_um, preserve_range=True)


def _windows_with_nan(
    unusable: npt.NDArray[np.bool_], height: int, width: int
) -> npt.NDArray[np.int64]:
    """For each placement of a ``height`` x ``width`` window, how many of its pixels are ``unusable``, by an integral image."""
    rows, cols = unusable.shape
    integral = np.zeros((rows + 1, cols + 1), dtype=np.int64)
    integral[1:, 1:] = unusable.astype(np.int64).cumsum(axis=0).cumsum(axis=1)
    counts: npt.NDArray[np.int64] = (
        integral[height:, width:]
        - integral[:-height, width:]
        - integral[height:, :-width]
        + integral[:-height, :-width]
    )
    return counts


def _vertex_offset(before: float, best: float, after: float) -> float:
    """Where the parabola through three neighbouring scores peaks, from the middle one, within half a placement; 0 when they do not make a peak.

    A neighbour that is no candidate (``-inf``) or a curvature that is not negative gives 0:
    the placement stays an integer on that axis.
    """
    if not (math.isfinite(before) and math.isfinite(after)):
        return 0.0
    curvature = before - 2.0 * best + after
    if not curvature < 0.0:
        return 0.0
    return max(-0.5, min(0.5, 0.5 * (before - after) / curvature))


def _refined(
    scores: npt.NDArray[np.float64], row: int, col: int
) -> tuple[float, float]:
    """The best placement ``(row, col)`` refined by a parabola per axis; an axis at the border of the placements keeps its integer."""
    best = float(scores[row, col])
    d_row = d_col = 0.0
    if 0 < row < scores.shape[0] - 1:
        d_row = _vertex_offset(
            float(scores[row - 1, col]), best, float(scores[row + 1, col])
        )
    if 0 < col < scores.shape[1] - 1:
        d_col = _vertex_offset(
            float(scores[row, col - 1]), best, float(scores[row, col + 1])
        )
    return row + d_row, col + d_col


def texture_shift(
    origin_frame: npt.NDArray[Any],
    origin_matrix: Matrix2,
    origin_xy_um: tuple[float, float],
    target_frame: npt.NDArray[Any],
    target_matrix: Matrix2,
    target_xy_um: tuple[float, float],
    *,
    side: WallSide,
    target_wall_um: npt.NDArray[np.float64],
    search_um: float,
) -> TextureShift:
    """The shift to add to a position found with the origin to have it with the target, from the texture inside the target's wall (m3 §34.8.2 D13).

    Each frame is read with its own matrix (µm per pixel, ``(dx, dy) = M @ (d_col,
    d_row)``) at its own readback, so that an edge whose second frame was taken after a walk
    is measured as well as one taken where the stage was. ``target_wall_um`` are the target's
    wall points in stage µm; the template is cut ``TEXTURE_MARGIN_UM`` inside their median
    along ``side``'s outward direction. ``search_um`` is how far the content may lie from
    where the readbacks put it, never more than the origin's frame holds.

    An origin whose pixel is finer than the target's (``finer_origin``), a frame that shows too
    little of the well inside the wall, a field whose best match is not ``MIN_TEXTURE_RATIO``
    times the next, and a match that lies wholly outside the origin's frame give
    ``shift_xy_um`` ``None`` with the ``problem``: no shift, never zero.

    Raises:
        ValueError: A frame that is not 2-D or holds a value that is not finite, a matrix
            that cannot be inverted, a readback that is not finite, wall points that are not
            ``(n, 2)`` and finite, or a ``search_um`` that is not finite and positive.
    """
    origin = _checked_frame(origin_frame, "origin")
    target = _checked_frame(target_frame, "target")
    origin_det = _determinant(origin_matrix, "origin")
    target_det = _determinant(target_matrix, "target")
    origin_at = _checked_xy(origin_xy_um, "origin")
    target_at = _checked_xy(target_xy_um, "target")
    wall = _checked_wall(target_wall_um)
    if not (math.isfinite(search_um) and search_um > 0.0):
        raise ValueError(f"search_um {search_um!r} must be finite and positive")

    origin_px_um = math.sqrt(abs(origin_det))
    target_px_um = math.sqrt(abs(target_det))
    finer = finer_origin(origin_px_um, target_px_um)
    if finer is not None:
        return _refused(finer)
    step = max(origin_px_um, target_px_um)
    half = math.floor(HALF_SHARE * min(target.shape) * target_px_um / step)
    size_target = 2 * half + 1
    # The origin's grid reaches the search past the target's, but no further than the origin's
    # own frame: beyond it every window holds a pixel outside the frame and is no candidate.
    reach_um = 0.5 * math.hypot(*origin.shape) * origin_px_um
    k = max(1, min(math.ceil(search_um / step), math.ceil(reach_um / step)))
    size_origin = size_target + 2 * k

    target_grid = _on_grid(
        _smoothed(target, target_px_um, step),
        target_matrix,
        target_det,
        target_at,
        target_at,
        size_target,
        step,
    )
    origin_grid = _on_grid(
        _smoothed(origin, origin_px_um, step),
        origin_matrix,
        origin_det,
        origin_at,
        target_at,
        size_origin,
        step,
    )

    # The template: the target's lines inside its own wall, by the margin.
    outward = OUTWARD[side]
    along_x = outward[0] != 0.0
    steps = (np.arange(size_target, dtype=np.float64) - (size_target - 1) / 2.0) * step
    if along_x:
        position = outward[0] * (target_at[0] + steps)
    else:
        position = outward[1] * (target_at[1] + steps)
    wall_um = float(np.median(wall[:, 0] * outward[0] + wall[:, 1] * outward[1]))
    inside = np.nonzero(position <= wall_um - TEXTURE_MARGIN_UM)[0]
    if inside.size < MIN_TEXTURE_PX:
        # ``wall_um`` is a stage coordinate (the wells lie thousands of µm out): the
        # operator is told how far out of the frame's centre the wall lies.
        wall_from_centre_um = wall_um - (
            outward[0] * target_at[0] + outward[1] * target_at[1]
        )
        return _refused(
            f"too little of the well inside the wall in the target's frame: "
            f"{inside.size} lines of {MIN_TEXTURE_PX} px at least, {TEXTURE_MARGIN_UM:g} "
            f"µm inside the wall the target saw {wall_from_centre_um:.0f} µm out of the "
            f"frame's centre"
        )
    first = int(inside[0])
    last = int(inside[-1]) + 1
    target_band = _band_passed(target_grid, step)
    template = target_band[:, first:last] if along_x else target_band[first:last, :]
    row0, col0 = (0, first) if along_x else (first, 0)

    origin_band = _band_passed(origin_grid, step)
    scores = np.asarray(
        _match_template(origin_band, template, pad_input=False), dtype=np.float64
    )
    nan_in_window = _windows_with_nan(
        ~np.isfinite(origin_grid), template.shape[0], template.shape[1]
    )
    # A placement whose window leaves the origin's frame, and a score that is no number
    # (a flat window), are no candidates; argmax would return a nan's index.
    candidate = (nan_in_window == 0) & np.isfinite(scores)
    if not bool(candidate.any()):
        return _refused(
            "the origin's frame holds no placement of the target's texture: it is "
            "smaller than the template, or the readbacks put the two frames too far apart"
        )
    scores = np.where(candidate, scores, -np.inf)
    best_index = int(np.argmax(scores))
    best_row, best_col = divmod(best_index, scores.shape[1])
    best = float(scores[best_row, best_col])
    if not best > 0.0:
        return _refused(
            "the texture does not tell: no placement of the target's texture inside the "
            "origin's frame correlates"
        )

    exclusion = math.ceil(PEAK_EXCLUSION_UM / step)
    rest = scores.copy()
    rest[
        max(0, best_row - exclusion) : best_row + exclusion + 1,
        max(0, best_col - exclusion) : best_col + exclusion + 1,
    ] = -np.inf
    next_best = float(rest.max())
    if not math.isfinite(next_best):
        return TextureShift(
            shift_xy_um=None,
            peak=best,
            ratio=None,
            problem=(
                "the texture does not tell: no second match to compare the best with, "
                f"the search of {search_um:g} µm leaves none outside {PEAK_EXCLUSION_UM:g} "
                "µm of it"
            ),
        )
    ratio = min(best / next_best, _RATIO_CEILING) if next_best > 0.0 else _RATIO_CEILING
    # `not >=`: a ratio that is not a number is below the bound (FM-104).
    if not ratio >= MIN_TEXTURE_RATIO:
        return TextureShift(
            shift_xy_um=None,
            peak=best,
            ratio=ratio,
            problem=(
                f"the texture does not tell: the best match is {ratio:.2f} times the "
                f"next, {MIN_TEXTURE_RATIO:g} asked"
            ),
        )

    row, col = _refined(scores, best_row, best_col)
    # The content lies at (placement - zero placement) steps in the origin's grid; the shift
    # to add is its opposite. `+ 0.0` turns a -0.0 into a 0.0.
    shift_x = -(col - (k + col0)) * step + 0.0
    shift_y = -(row - (k + row0)) * step + 0.0
    return TextureShift(
        shift_xy_um=(shift_x, shift_y), peak=best, ratio=ratio, problem=None
    )


def edge_overlay(
    origin_frame: npt.NDArray[Any],
    origin_matrix: Matrix2,
    origin_xy_um: tuple[float, float],
    target_frame: npt.NDArray[Any],
    target_matrix: Matrix2,
    target_xy_um: tuple[float, float],
    *,
    shift_xy_um: tuple[float, float] = (0.0, 0.0),
) -> EdgeOverlay:
    """The two frames of an edge on the measure's grid, the target moved by ``shift_xy_um``, for the operator to look at (m3 §34.9 D22).

    Everything the measure does to the pixels is done here by the same private functions:
    the grid's step is the coarser pixel of the two frames and its size the target's
    (``HALF_SHARE`` of its shorter side), centred on the target's readback; each frame is
    smoothed by half a step first and sampled by ``_on_grid``; both grids are band-passed.
    The origin is sampled at the grid and the target at the grid moved by the shift: what
    the origin sees at ``x`` the target sees at ``x + shift`` (``target - origin``, the
    convention of ``texture_shift``), so with the edge's own shift the two grids coincide
    wherever the texture is common. Nothing is searched: the shift is given, so the picture
    cannot disagree with the record about what was found, and no wall is drawn.

    The grids are ``NaN`` wherever **either sampled grid** leaves its frame (the mask is
    taken before the band-pass fills holes with a median), so the overlay holds the region
    both frames hold and nothing else. ``(0, 0)`` draws the frames as the stage read them.

    Raises:
        ValueError: A frame that is not 2-D or holds a value that is not finite, a matrix
            that cannot be inverted, a readback or a shift that is not finite.
    """
    origin = _checked_frame(origin_frame, "origin")
    target = _checked_frame(target_frame, "target")
    origin_det = _determinant(origin_matrix, "origin")
    target_det = _determinant(target_matrix, "target")
    origin_at = _checked_xy(origin_xy_um, "origin")
    target_at = _checked_xy(target_xy_um, "target")
    if not (math.isfinite(shift_xy_um[0]) and math.isfinite(shift_xy_um[1])):
        raise ValueError(f"the shift {shift_xy_um!r} is not a finite shift")
    shift = (float(shift_xy_um[0]), float(shift_xy_um[1]))

    origin_px_um = math.sqrt(abs(origin_det))
    target_px_um = math.sqrt(abs(target_det))
    step = max(origin_px_um, target_px_um)
    half = math.floor(HALF_SHARE * min(target.shape) * target_px_um / step)
    size = 2 * half + 1

    origin_grid = _on_grid(
        _smoothed(origin, origin_px_um, step),
        origin_matrix,
        origin_det,
        origin_at,
        target_at,
        size,
        step,
    )
    target_grid = _on_grid(
        _smoothed(target, target_px_um, step),
        target_matrix,
        target_det,
        target_at,
        (target_at[0] + shift[0], target_at[1] + shift[1]),
        size,
        step,
    )
    # Taken from the sampled grids, before the band-pass fills them: the band-passed grid
    # has no NaN, and a hole it filled is not a place both frames saw.
    common = np.isfinite(origin_grid) & np.isfinite(target_grid)
    origin_band = _band_passed(origin_grid, step)
    target_band = _band_passed(target_grid, step)
    return EdgeOverlay(
        origin=np.where(common, origin_band, np.nan),
        target=np.where(common, target_band, np.nan),
        step_um=step,
        centre_xy_um=target_at,
        shift_xy_um=shift,
    )
