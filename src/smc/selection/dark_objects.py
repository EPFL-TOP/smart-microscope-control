"""Dark objects and rough background in a low-magnification frame: the image half of ``low-mag-survey`` (#636).

At 10x in phase contrast a cell is a dark round blob of 12-15 um with a bright
halo, on a bright background that the illumination vignettes (each frame is
brighter in its centre) and that shot noise makes grainy. The cell model was
trained on 40x frames and misses almost all of them, so these functions find
them by contrast: the frame divided by a wide blur of itself, which removes the
vignetting, then a threshold on the frame's own robust noise. Near a well's wall
the glass carries dried droplets and the meniscus, which look like many small
dark spots: ``tile_texture`` measures that roughness so that a field on it can be
banned.

The detector (#930): ``detect_dark_objects`` turns one frame into its dark
objects as the cells record's ``Cell``, so that the cells stage can write them
(``detector=dark-objects``, #931) and ``low-mag-survey`` and ``route`` read the
same objects. Its parameters are ``DarkObjectParams``, which ``low-mag-survey``'s
parameters inherit.

Pure: arrays in, arrays out, no ``smc.data``, no I/O (ADR-0004, algorithms
design §5); a pixel is placed on the stage only through the scan's matrix
(``smc.plugins.geometry``). The thresholds were measured on the 10x scan of
2026-11-24 (``docs/algorithms/low-mag-survey.md``).
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict, Field
from skimage import filters, measure, morphology

from smc.plugins.geometry import Matrix2, stage_of_pixel
from smc.plugins.slots import Cell

__all__ = [
    "DETECTOR",
    "OBJECT_LABEL",
    "DarkObjectParams",
    "DarkObjects",
    "contrast_and_objects",
    "detect_dark_objects",
    "detector_sha256",
    "find_dark_objects",
    "pixel_scale_um",
    "relative_contrast",
    "tile_texture",
]

#: The cells stage's ``detector`` value for this detector, and its result's ``model``.
DETECTOR = "dark-objects"
#: The one class of the detector: a dark object, of any size (the selector sorts them by size).
OBJECT_LABEL = "dark-object"
#: Raised when the detection changes in a way its parameters do not show.
_IDENTITY_VERSION = 1

#: The robust standard deviation of a normal sample is its median absolute deviation times this.
_MAD_TO_SIGMA = 1.4826

# scikit-image is untyped: its functions are given a type once, here, as
# `smc.plugins.cells.detector` does, so that the rest of the module is checked.
# scipy (which these wrap) has no stubs at all and is not imported directly.
_gaussian: Callable[..., npt.NDArray[np.floating[Any]]] = filters.gaussian
_label: Callable[..., npt.NDArray[np.int_]] = measure.label
_regions: Callable[..., dict[str, npt.NDArray[Any]]] = measure.regionprops_table
_dilate: Callable[..., npt.NDArray[np.bool_]] = morphology.dilation
_diamond: Callable[[int], npt.NDArray[np.uint8]] = morphology.diamond


def _chosen(default: Any, description: str, **constraints: Any) -> Any:
    """A parameter whose default was **chosen**, not measured: said in its description and its schema."""
    return Field(
        default,
        description=f"Chosen, not measured: {description}",
        json_schema_extra={"basis": "chosen"},
        **constraints,
    )


class DarkObjectParams(BaseModel):
    """The detection of steps 1-3 of ``docs/algorithms/low-mag-survey.md``: contrast, threshold, diameter at half depth.

    Shared by the cells stage's ``dark-objects`` detector (#931) and
    ``low-mag-survey``, whose parameters inherit these seven fields (its fallback
    finds the objects with them, and on both of its paths they make the mask
    that the tiles' texture leaves out). It is not a selector's model, but it
    follows ``SelectorParams``' rules: an unknown key, a nan or an infinity is
    refused, and the values never change after validation.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    background_sigma_um: float = _chosen(
        34.0,
        "the blur that estimates a frame's background (30 px at 10x): well above a "
        "cell (~10 um), well below the vignetting's slope (hundreds of um).",
        gt=0.0,
        le=500.0,
    )
    smooth_sigma_um: float = _chosen(
        1.7,
        "the blur against the shot noise (1.5 px at 10x): small next to a cell.",
        gt=0.0,
        le=20.0,
    )
    k_noise: float = _chosen(
        5.0,
        "how many noise levels (the frame's robust spread) dark an object's pixel is.",
        gt=0.0,
    )
    min_contrast: float = _chosen(
        0.06,
        "how much darker than its background an object's darkest point is; "
        "checked only through the per-field match with the 40x counts.",
        gt=0.0,
        lt=1.0,
    )
    extent_fraction: float = _chosen(
        0.5,
        "an object's pixels are at least this fraction of min_contrast dark, so "
        "its extent reaches past its darkest core.",
        gt=0.0,
        le=1.0,
    )
    diameter_depth_fraction: float = _chosen(
        0.5,
        "the diameter is that of the pixels at least this fraction of the object's "
        "own darkest contrast (0.5: the width at half depth).",
        gt=0.0,
        lt=1.0,
    )
    min_area_um2: float = _chosen(
        15.0, "the smallest object, in um2 (12 px at 10x): below is noise.", gt=0.0
    )


def pixel_scale_um(matrix: Matrix2) -> float:
    """The side of a pixel in um, ``sqrt(|det|)`` of the matrix that placed it on the stage.

    Raises:
        ValueError: The scale is not finite and positive.
    """
    (a, b), (c, d) = matrix
    determinant = a * d - b * c
    if not (math.isfinite(determinant) and determinant != 0.0):
        raise ValueError(
            f"the scan's camera matrix {matrix!r} cannot place a pixel on the stage "
            f"(its determinant is {determinant!r}): run camera-calibration again"
        )
    return math.sqrt(abs(determinant))


def contrast_and_objects(
    image: npt.NDArray[Any], *, scale_um_per_px: float, params: DarkObjectParams
) -> tuple[npt.NDArray[np.float32], DarkObjects, npt.NDArray[np.bool_]]:
    """A frame's relative contrast, its dark objects and their mask, with the parameters turned into pixels.

    The one place the detection runs, so that the detector and ``low-mag-survey``
    find the same objects in a frame and the tiles' mask is theirs.
    """
    contrast = relative_contrast(
        image, background_sigma_px=params.background_sigma_um / scale_um_per_px
    )
    found, mask = find_dark_objects(
        contrast,
        smooth_sigma_px=params.smooth_sigma_um / scale_um_per_px,
        k_noise=params.k_noise,
        min_contrast=params.min_contrast,
        min_area_px=max(1, math.ceil(params.min_area_um2 / scale_um_per_px**2)),
        extent_fraction=params.extent_fraction,
        diameter_depth_fraction=params.diameter_depth_fraction,
    )
    return contrast, found, mask


def detector_sha256(params: DarkObjectParams) -> str:
    """The identity of the detection run with ``params``: what the cells stage records as ``model_sha256``.

    The detector has no weights, so its identity is that of its name, its
    version and its parameters; ``low-mag-survey`` compares it with its own to
    say when a record was found with other detection parameters.
    """
    text = f"{DETECTOR}/{_IDENTITY_VERSION}:{params.model_dump_json()}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def detect_dark_objects(
    image: npt.NDArray[Any],
    *,
    well: str,
    frame_index: int,
    frame_x_um: float,
    frame_y_um: float,
    matrix_um_per_px: Matrix2,
    params: DarkObjectParams,
) -> list[Cell]:
    """The dark objects of one frame, as cells on the stage, in label order.

    How an object fits ``Cell`` with no change to the record: ``x_um``,
    ``y_um`` are its centroid placed on the stage through the scan's matrix;
    ``box_px`` the square whose side is its diameter at half depth, centred on
    the centroid (so the box's centre is the centroid, as ``merge_across_fields``
    and the report read it, and ``(box_px[3] - box_px[1]) * pixel_scale_um``
    gives the diameter back); ``score`` its depth ``-min_contrast`` clipped to
    [0, 1] (the contrast is ``image / background - 1`` with a background of at
    least 1, so a non-negative frame gives a depth in (min_contrast, 1]);
    ``label`` ``OBJECT_LABEL``, the one class; ``frame`` ``frame_index``, the
    frame's position in ``ScanResult.frames``.

    One frame only: the caller merges the sightings of overlapping frames and
    skips a frame whose autofocus was ``unlocked`` (FM-154).

    Raises:
        ValueError: The frame is not two-dimensional, or the matrix cannot
            place a pixel on the stage.
    """
    scale = pixel_scale_um(matrix_um_per_px)
    if np.ndim(image) != 2:
        raise ValueError(f"a frame is two-dimensional, got shape {np.shape(image)}")
    shape = (int(image.shape[0]), int(image.shape[1]))
    _, found, _ = contrast_and_objects(image, scale_um_per_px=scale, params=params)
    cells: list[Cell] = []
    for row, col, diameter, darkest in zip(
        found.row_px.tolist(),
        found.col_px.tolist(),
        found.diameter_px.tolist(),
        found.min_contrast.tolist(),
        strict=True,
    ):
        x, y = stage_of_pixel(
            frame_x_um,
            frame_y_um,
            col,
            row,
            matrix=matrix_um_per_px,
            image_shape_px=shape,
        )
        half = diameter / 2.0
        cells.append(
            Cell(
                well=well,
                x_um=x,
                y_um=y,
                label=OBJECT_LABEL,
                score=min(1.0, max(0.0, -darkest)),
                frame=frame_index,
                box_px=(row - half, col - half, row + half, col + half),
            )
        )
    return cells


def _blur(
    pixels: npt.NDArray[np.float32], sigma_px: float, mode: str = "nearest"
) -> npt.NDArray[np.float32]:
    """A Gaussian blur that keeps the values and the float32 type."""
    return _gaussian(pixels, sigma=sigma_px, mode=mode, preserve_range=True).astype(
        np.float32
    )


@dataclass(frozen=True)
class DarkObjects:
    """The dark objects of one frame, one entry per object in each array, in label order.

    ``diameter_px`` is the diameter of the disc of the object's area, and
    ``min_contrast`` its darkest smoothed relative contrast (negative: -0.2 is
    20 % darker than the background).
    """

    row_px: npt.NDArray[np.float64]
    col_px: npt.NDArray[np.float64]
    diameter_px: npt.NDArray[np.float64]
    min_contrast: npt.NDArray[np.float64]


def relative_contrast(
    image: npt.NDArray[Any], *, background_sigma_px: float
) -> npt.NDArray[np.float32]:
    """``image / background - 1``, the background being a wide blur of the image with its dark objects filled in.

    A plain blur is pulled down around a large dark object (a bubble, a clump),
    and the cells next to it would then look less dark than they are; so the
    image is first raised to a first blur wherever it is darker than it, and the
    background is the blur of that. A background below 1 count (the black
    outside a well) is taken as 1, so the division never meets a zero.

    The blur is taken on the frame extended by an **odd reflection** (the edge
    continues its own slope), not by repeating the edge: the vignetting falls
    towards the frame's edges, a flat extension makes the background there too
    bright, and the edges then read as dark objects (a 40 % vignetting gave two
    false objects of 85 um at the edges of an empty frame, and the real 10x
    frames showed the same).

    Raises:
        ValueError: ``image`` is not two-dimensional, or the sigma is not positive.
    """
    if background_sigma_px <= 0.0:
        raise ValueError(
            f"background_sigma_px must be positive, got {background_sigma_px!r}"
        )
    pixels = np.asarray(image, dtype=np.float32)
    if pixels.ndim != 2:
        raise ValueError(f"a frame is two-dimensional, got shape {pixels.shape}")
    first = _blur_extended(pixels, background_sigma_px)
    background = _blur_extended(np.maximum(pixels, first), background_sigma_px)
    contrast: npt.NDArray[np.float32] = (
        pixels / np.maximum(background, 1.0) - 1.0
    ).astype(np.float32)
    return contrast


def find_dark_objects(
    contrast: npt.NDArray[np.float32],
    *,
    smooth_sigma_px: float,
    k_noise: float,
    min_contrast: float,
    min_area_px: int,
    extent_fraction: float,
    diameter_depth_fraction: float,
) -> tuple[DarkObjects, npt.NDArray[np.bool_]]:
    """The objects darker than the frame's noise and than ``min_contrast``, and the mask of their pixels.

    The contrast is smoothed against the shot noise, and the noise is measured
    on the smoothed frame itself (its median absolute deviation), so that a dim,
    noisy frame needs a darker object than a bright one. A pixel belongs to an
    object when it is ``k_noise`` noise levels dark **and** ``extent_fraction``
    of ``min_contrast`` dark (so the object's extent reaches past its darkest
    core); an object is kept when its darkest point reaches ``min_contrast`` and
    it has ``min_area_px`` pixels.

    The diameter is that of the object's pixels at least
    ``diameter_depth_fraction`` as dark as its own darkest point (at 0.5, its
    width at half depth), not of every pixel past the detection threshold: the
    smoothing spreads an object, and a fixed threshold makes a dark object
    larger than a faint one of the same size (a sharp 12 um disc read 15 um).

    Every number is the caller's: the selector's parameters hold the defaults
    and say which were measured and which were chosen.
    """
    smoothed = _blur(contrast.astype(np.float32), smooth_sigma_px, "reflect")
    noise = float(np.median(np.abs(smoothed - np.median(smoothed)))) * _MAD_TO_SIGMA
    dark = (smoothed < -k_noise * noise) & (smoothed < -min_contrast * extent_fraction)
    labels = _label(dark)
    table = _regions(
        labels,
        intensity_image=smoothed,
        properties=("label", "centroid", "area", "intensity_min"),
    )
    label_ids = np.asarray(table["label"], dtype=np.int64)
    area = np.asarray(table["area"], dtype=np.float64)
    darkest = np.asarray(table["intensity_min"], dtype=np.float64)
    keep = (area >= min_area_px) & (darkest <= -min_contrast)
    # A fraction of each object's own darkest contrast, spread over its pixels.
    depth = np.zeros(int(labels.max()) + 1, dtype=np.float64)
    depth[label_ids] = darkest * diameter_depth_fraction
    core = (labels > 0) & (smoothed <= depth[labels])
    core_area = np.asarray(
        np.bincount(labels.ravel(), weights=core.ravel())[label_ids], dtype=np.float64
    )
    kept_labels = label_ids[keep]
    objects = DarkObjects(
        row_px=np.asarray(table["centroid-0"], dtype=np.float64)[keep],
        col_px=np.asarray(table["centroid-1"], dtype=np.float64)[keep],
        diameter_px=np.sqrt(4.0 * core_area[keep] / np.pi),
        min_contrast=darkest[keep],
    )
    mask: npt.NDArray[np.bool_] = np.isin(labels, kept_labels) & (labels > 0)
    return objects, mask


def tile_texture(
    contrast: npt.NDArray[np.float32],
    object_mask: npt.NDArray[np.bool_],
    *,
    tile_px: int,
    band_sigmas_px: tuple[float, float],
    noise_sigma_px: float,
    dilate_px: int,
    min_kept_fraction: float,
) -> npt.NDArray[np.float64]:
    """The roughness of each ``tile_px`` square of the frame, objects left out: ``(rows // tile_px, cols // tile_px)``.

    The roughness is the spread of the contrast's structure at the scale of
    dried droplets (a difference of two blurs, ``band_sigmas_px``) divided by
    the spread of the tile's own pixel noise (the contrast less a blur of
    ``noise_sigma_px``). The plain spread of the contrast also grows where a frame is dim, as
    the shot noise is relatively larger there, and on the 10x scan of 2026-11-24
    it called 44 to 83 % of the clean glass 1.0 to 1.5 mm from the wall rough;
    the ratio does not depend on the brightness. Both spreads are medians of
    absolute deviations, robust to the cells that the mask leaves.

    The objects' pixels, grown by ``dilate_px`` to take their halos, are left
    out; a tile with less than ``min_kept_fraction`` of its pixels left is
    ``nan``. Pixels beyond the last whole tile are not read.
    """
    if tile_px < 1:
        raise ValueError(f"tile_px must be at least 1, got {tile_px!r}")
    low, high = band_sigmas_px
    image = contrast.astype(np.float32)
    band = _blur(image, low, "reflect") - _blur(image, high, "reflect")
    fine = image - _blur(image, noise_sigma_px, "reflect")
    left_out = (
        _dilate(object_mask, _diamond(dilate_px)) if dilate_px > 0 else object_mask
    )
    rows, cols = image.shape[0] // tile_px, image.shape[1] // tile_px
    texture = np.full((rows, cols), np.nan, dtype=np.float64)
    least = math.ceil(tile_px * tile_px * min_kept_fraction)
    for i in range(rows):
        for j in range(cols):
            window = (
                slice(i * tile_px, (i + 1) * tile_px),
                slice(j * tile_px, (j + 1) * tile_px),
            )
            kept = ~left_out[window]
            if int(kept.sum()) < least:
                continue
            structure = _spread(band[window][kept])
            noise = _spread(fine[window][kept])
            if noise > 0.0:
                texture[i, j] = structure / noise
    return texture


def _blur_extended(
    pixels: npt.NDArray[np.float32], sigma_px: float
) -> npt.NDArray[np.float32]:
    """A Gaussian blur of ``pixels`` extended by an odd reflection of four sigmas, cut back to its shape.

    The extension is at most the frame's own size on each side: a sigma larger
    than the frame would otherwise grow the array with it (FM-74).
    """
    pad = min(int(np.ceil(4.0 * sigma_px)), *pixels.shape)
    extended = np.pad(pixels, pad, mode="reflect", reflect_type="odd")
    blurred = _blur(extended, sigma_px)
    out: npt.NDArray[np.float32] = blurred[
        pad : pad + pixels.shape[0], pad : pad + pixels.shape[1]
    ]
    return out


def _spread(values: npt.NDArray[np.float32]) -> float:
    """The robust standard deviation of ``values``: their median absolute deviation, scaled."""
    return float(np.median(np.abs(values - np.median(values)))) * _MAD_TO_SIGMA
