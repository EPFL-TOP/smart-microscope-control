"""The pure half of ``well-objects``: a well's picture from its frames, and the objects on it (timelapse §4.4 D45, D46).

An embryo or a larva is larger than a field of the 10x and is cut by the frames' edges, and
a background wide enough for it takes more than 5 s a frame at the 5x (§4.4.1). So the
detection runs once on the well's **stitched picture**: the frames' mean where they overlap,
laid out as ``smc.data.draw``'s mosaic is (``canvas_of``, ``place_frame``), at the page's
scale. The pixels no frame covers are not an object: they are filled with the median of the
imaged ones before the detection and an object whose centre is on one is left out.

No hardware, no file (ADR-0004). The detection is ``dark_objects.contrast_and_objects``,
called as the cells stage's ``dark-objects`` runs it; nothing under ``smc.selection``
changes here (ADR-0010).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import numpy as np
import numpy.typing as npt

from smc.data.draw import Canvas, block_mean, canvas_of, place_frame, reduction_factor
from smc.plugins.geometry import Matrix2, footprint
from smc.plugins.slots import WellGeometry, WellObject
from smc.selection.dark_objects import (
    DarkObjectParams,
    contrast_and_objects,
    pixel_scale_um,
)

if TYPE_CHECKING:
    from smc.plugins.well_objects.plugin import WellObjectsParams

__all__ = [
    "PICTURE_MAX_PX",
    "WellPictureF",
    "filled_pixels",
    "find_objects",
    "well_picture",
]

#: The longer side of a well's picture, in pixels: the page's ``MOSAIC_MAX_PX`` (a test pins the
#: two), so that a proposal is placed on the picture the operator sees at the scale it was found.
PICTURE_MAX_PX: Final = 2000


@dataclass(frozen=True)
class WellPictureF:
    """A well's picture as the frames' mean, with the pixels no frame covers marked.

    ``pixels`` is ``float32`` and ``0`` where no frame is; ``imaged`` says which pixels a
    frame covers; ``canvas`` places the picture on the stage (``smc.data.draw``'s).
    """

    pixels: npt.NDArray[np.float32]
    imaged: npt.NDArray[np.bool_]
    canvas: Canvas


def well_picture(
    frames: Iterable[tuple[npt.NDArray[Any], float, float]],
    *,
    well: WellGeometry,
    matrix_um_per_px: Matrix2,
    max_px: int = PICTURE_MAX_PX,
) -> WellPictureF:
    """The well's picture: each pixel the mean of the frames that cover it.

    ``frames`` are ``(pixels, x_um, y_um)``, the stage position being the readback the scan
    recorded; any iterable, so that a caller reads one frame at a time and holds a well's
    frames only as the canvas (a 24-well at the 10x is hundreds of frames). Each is reduced
    by block means to the canvas's scale, as ``Mosaic.add`` does, and placed on a scratch
    canvas of its own footprint, so that the cost of a frame is its footprint's and not the
    picture's. The camera is the scan's (FM-124).

    Raises:
        ValueError: The camera's matrix cannot be inverted or the pixel size is not finite
            and positive: they are the scan's, not a frame's.
    """
    canvas = canvas_of(well, max_px)
    scale = pixel_scale_um(matrix_um_per_px)
    summed = np.zeros((canvas.height_px, canvas.width_px), dtype=np.float32)
    seen = np.zeros((canvas.height_px, canvas.width_px), dtype=np.uint16)
    k = 1
    tile_matrix = matrix_um_per_px
    reduced = False
    for pixels, x_um, y_um in frames:
        frame = np.asarray(pixels)
        if not reduced:
            # The reduction is the first frame's shape's: the scan's frames share one.
            k = reduction_factor(
                canvas.um_per_px, scale, (frame.shape[0], frame.shape[1])
            )
            (m00, m01), (m10, m11) = matrix_um_per_px
            tile_matrix = ((m00 * k, m01 * k), (m10 * k, m11 * k))
            reduced = True
        tile = block_mean(frame, k)
        corners = footprint(x_um, y_um, matrix=tile_matrix, image_shape_px=tile.shape)
        xs = [x for x, _ in corners]
        ys = [y for _, y in corners]
        col_lo = _clamped(
            math.floor((min(xs) - canvas.x_min_um) / canvas.um_per_px) - 2,
            canvas.width_px,
        )
        col_hi = _clamped(
            math.ceil((max(xs) - canvas.x_min_um) / canvas.um_per_px) + 3,
            canvas.width_px,
        )
        row_lo = _clamped(
            math.floor((canvas.y_max_um - max(ys)) / canvas.um_per_px) - 2,
            canvas.height_px,
        )
        row_hi = _clamped(
            math.ceil((canvas.y_max_um - min(ys)) / canvas.um_per_px) + 3,
            canvas.height_px,
        )
        if col_lo >= col_hi or row_lo >= row_hi:
            continue
        scratch = np.full((row_hi - row_lo, col_hi - col_lo), np.nan, dtype=np.float32)
        place_frame(
            scratch,
            tile,
            x_um,
            y_um,
            matrix=tile_matrix,
            x_min_um=canvas.x_min_um + col_lo * canvas.um_per_px,
            y_max_um=canvas.y_max_um - row_lo * canvas.um_per_px,
            um_per_px=canvas.um_per_px,
        )
        placed = np.isfinite(scratch)
        window = (slice(row_lo, row_hi), slice(col_lo, col_hi))
        summed[window][placed] += scratch[placed]
        seen[window][placed] += 1
    imaged = seen > 0
    mean = np.zeros_like(summed)
    mean[imaged] = summed[imaged] / seen[imaged]
    return WellPictureF(pixels=mean, imaged=imaged, canvas=canvas)


def _clamped(value: int, size: int) -> int:
    """``value`` as an index in ``[0, size]``."""
    return max(0, min(size, value))


def filled_pixels(picture: WellPictureF) -> npt.NDArray[np.float32]:
    """The picture with the pixels no frame covers set to the median of the imaged ones.

    A gap between fields (a map at ``coverage < 1``) holds 0 in ``pixels``: the darkest thing
    of the picture, and it would pull the detection's background down around it. The median
    makes it as unremarkable as the picture is.
    """
    pixels = picture.pixels.copy()
    if picture.imaged.any():
        pixels[~picture.imaged] = np.median(pixels[picture.imaged])
    return pixels


def find_objects(
    picture: WellPictureF, *, well: WellGeometry, params: WellObjectsParams
) -> tuple[WellObject, ...]:
    """The dark objects of a well's picture, deepest first: the proposal of ``well-objects``.

    The detection is ``contrast_and_objects`` with ``params.detector_params`` at the picture's
    scale. Pixels no frame covers are set to the median of the imaged ones first. An object is
    kept when its diameter at half depth lies in the band, its centre is on an imaged pixel and
    inside the well less ``wall_margin_um`` (the wall's meniscus and the vignetted corner of
    a stitched picture are not embryos, §4.4.1); of two objects closer than ``merge_um`` the
    deeper is kept (an eye and a yolk of one larva), and at most ``max_per_well`` remain.

    Raises:
        ValueError: ``params.detector_params`` is not a ``DarkObjectParams`` (the plugin's
            validator refuses that before a run).
    """
    if not picture.imaged.any():
        return ()
    canvas = picture.canvas
    scale = canvas.um_per_px
    pixels = filled_pixels(picture)
    detection = DarkObjectParams.model_validate(params.detector_params)
    _, found, _ = contrast_and_objects(pixels, scale_um_per_px=scale, params=detection)
    rows, cols = picture.imaged.shape
    candidates: list[WellObject] = []
    for row, col, diameter_px, darkest in zip(
        found.row_px.tolist(),
        found.col_px.tolist(),
        found.diameter_px.tolist(),
        found.min_contrast.tolist(),
        strict=True,
    ):
        diameter_um = diameter_px * scale
        if not params.min_diameter_um <= diameter_um <= params.max_diameter_um:
            continue
        centre_row, centre_col = round(row), round(col)
        if not (
            0 <= centre_row < rows
            and 0 <= centre_col < cols
            and bool(picture.imaged[centre_row, centre_col])
        ):
            continue
        x_um = canvas.x_min_um + (col + 0.5) * scale
        y_um = canvas.y_max_um - (row + 0.5) * scale
        if not well.contains(x_um, y_um, margin_um=params.wall_margin_um):
            continue
        candidates.append(
            WellObject(
                well=well.well,
                x_um=x_um,
                y_um=y_um,
                diameter_um=diameter_um,
                depth=min(1.0, max(1e-6, -darkest)),
            )
        )
    kept: list[WellObject] = []
    for candidate in sorted(candidates, key=lambda found_one: -found_one.depth):
        if any(
            math.hypot(candidate.x_um - other.x_um, candidate.y_um - other.y_um)
            < params.merge_um
            for other in kept
        ):
            continue
        kept.append(candidate)
    return tuple(kept[: params.max_per_well])
