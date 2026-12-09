"""The pure image functions of ``low-mag-survey`` on synthetic frames (#636).

At 10x a cell is a dark round blob of 12-15 um on a bright, vignetted, noisy
background; these frames are built to that description with a seeded noise,
and none is square (FM-73).
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt
import pytest

from select_fields_seed import matrix_of
from smc.plugins.geometry import pixel_of_stage, stage_of_pixel
from smc.plugins.route.plugin import RouteParams, selector_params_of
from smc.selection.dark_objects import (
    OBJECT_LABEL,
    DarkObjectParams,
    contrast_and_objects,
    detect_dark_objects,
    detector_sha256,
    find_dark_objects,
    relative_contrast,
    tile_texture,
)
from smc.selection.low_mag_survey import LowMagSurveyParams
from smc.selection.registry import selector

PIXEL_UM = 1.124
LEVEL = 20000.0
BACKGROUND_SIGMA_PX = 30.0


def _frame(
    shape: tuple[int, int] = (300, 420),
    *,
    vignetting: float = 0.0,
    noise: float = 0.01,
    seed: int = 0,
) -> npt.NDArray[np.float64]:
    """A bright frame, darker towards its corners by ``vignetting``, with relative Gaussian noise."""
    rows, cols = np.mgrid[0 : shape[0], 0 : shape[1]].astype(np.float64)
    r = np.hypot((rows - shape[0] / 2) / shape[0], (cols - shape[1] / 2) / shape[1])
    level = LEVEL * (1.0 - vignetting * (r / r.max()) ** 2)
    rng = np.random.default_rng(seed)
    return level * (1.0 + noise * rng.standard_normal(shape))


def _disc(
    image: npt.NDArray[np.float64],
    row: float,
    col: float,
    diameter_um: float,
    depth: float,
) -> None:
    """Darken a disc of ``diameter_um`` centred at ``(row, col)`` by the fraction ``depth``."""
    rows, cols = np.mgrid[0 : image.shape[0], 0 : image.shape[1]]
    inside = np.hypot(rows - row, cols - col) <= diameter_um / PIXEL_UM / 2
    image[inside] *= 1.0 - depth


def _objects(image: npt.NDArray[np.float64], min_contrast: float = 0.06):  # type: ignore[no-untyped-def]
    contrast = relative_contrast(image, background_sigma_px=BACKGROUND_SIGMA_PX)
    return find_dark_objects(
        contrast,
        smooth_sigma_px=1.5,
        k_noise=5.0,
        min_contrast=min_contrast,
        min_area_px=12,
        extent_fraction=0.5,
        diameter_depth_fraction=0.5,
    )


def test_a_dark_disc_of_12_um_is_found_at_its_centre_with_its_diameter() -> None:
    image = _frame()
    _disc(image, 140.0, 251.0, 12.0, 0.2)
    objects, mask = _objects(image)
    assert len(objects.row_px) == 1
    assert abs(objects.row_px[0] - 140.0) < 0.5
    assert abs(objects.col_px[0] - 251.0) < 0.5
    assert abs(objects.diameter_px[0] * PIXEL_UM - 12.0) < 0.15 * 12.0
    assert objects.min_contrast[0] < -0.1
    assert mask[140, 251]
    assert not mask[20, 20]


def test_a_vignetted_flat_frame_has_no_object() -> None:
    image = _frame(vignetting=0.4)
    objects, mask = _objects(image)
    assert len(objects.row_px) == 0
    assert not mask.any()


def test_a_disc_fainter_than_min_contrast_is_not_an_object() -> None:
    image = _frame(noise=0.002)
    _disc(image, 150.0, 210.0, 14.0, 0.04)
    faint, _ = _objects(image, min_contrast=0.06)
    assert len(faint.row_px) == 0
    found, _ = _objects(image, min_contrast=0.03)
    assert len(found.row_px) == 1


def test_a_large_dark_disc_does_not_drag_the_background_down_around_it() -> None:
    # A clump of 150 um, half dark, 30 um from a cell: a plain blur of the frame
    # takes the clump into the cell's background, and the cell then reads paler.
    alone = _frame(noise=0.002)
    _disc(alone, 150.0, 260.0, 12.0, 0.2)
    beside = _frame(noise=0.002)
    _disc(beside, 150.0, 150.0, 150.0, 0.5)
    _disc(beside, 150.0, 260.0, 12.0, 0.2)
    cell_alone, _ = _objects(alone)
    found, _ = _objects(beside)
    diameters_um = found.diameter_px * PIXEL_UM
    cell = int(np.argmin(np.abs(diameters_um - 12.0)))
    assert len(found.row_px) == 2
    assert abs(diameters_um[cell] - 12.0) < 0.15 * 12.0
    assert abs(found.col_px[cell] - 260.0) < 0.5
    assert found.min_contrast[cell] < 0.9 * cell_alone.min_contrast[0]


def test_rows_and_columns_are_not_swapped_on_a_frame_that_is_not_square() -> None:
    image = _frame((200, 500))
    _disc(image, 40.0, 430.0, 13.0, 0.2)
    objects, mask = _objects(image)
    assert len(objects.row_px) == 1
    assert abs(objects.row_px[0] - 40.0) < 0.5
    assert abs(objects.col_px[0] - 430.0) < 0.5
    assert mask.shape == (200, 500)


def test_texture_is_higher_on_a_rough_tile_than_on_a_smooth_one_and_nan_where_masked() -> (
    None
):
    image = _frame((256, 320), noise=0.01, seed=3)
    rng = np.random.default_rng(4)
    # The rough tile (rows 0-63, cols 64-127): dried droplets, dark spots of a few um.
    for _ in range(60):
        _disc(image, rng.uniform(4, 60), rng.uniform(68, 124), rng.uniform(4, 8), 0.05)
    contrast = relative_contrast(image, background_sigma_px=BACKGROUND_SIGMA_PX)
    masked = np.zeros(contrast.shape, dtype=bool)
    masked[192:256, 0:64] = True  # one tile wholly under objects
    texture = tile_texture(
        contrast,
        masked,
        tile_px=64,
        band_sigmas_px=(1.5, 6.0),
        noise_sigma_px=1.0,
        dilate_px=0,
        min_kept_fraction=0.25,
    )
    assert texture.shape == (4, 5)
    assert np.isnan(texture[3, 0])
    smooth = texture[1:3, 1:4]
    assert texture[0, 1] > 2.0 * float(np.nanmax(smooth))


def test_texture_of_pure_noise_does_not_depend_on_the_brightness() -> None:
    bright = _frame((256, 256), noise=0.005, seed=5)
    dark = _frame(
        (256, 256), noise=0.05, seed=5
    )  # ten times noisier: a dim frame near the wall
    masked = np.zeros((256, 256), dtype=bool)
    textures = [
        tile_texture(
            relative_contrast(image, background_sigma_px=BACKGROUND_SIGMA_PX),
            masked,
            tile_px=64,
            band_sigmas_px=(1.5, 6.0),
            noise_sigma_px=1.0,
            dilate_px=0,
            min_kept_fraction=0.25,
        )
        for image in (bright, dark)
    ]
    low, high = sorted(float(np.median(t)) for t in textures)
    # Ten times the noise, the same texture: within 20 %.
    assert high < 1.2 * low


# --- the detector: one frame to cells (#930) ---------------------------------------

#: The module's turned, non-square camera (FM-73): 178.3 degrees, not mirrored.
TURNED = matrix_of(PIXEL_UM, 178.3, False)
SHAPE = (300, 420)
FRAME_AT = (12000.0, -4500.0)


def _detect(image: npt.NDArray[np.float64], **params: float):  # type: ignore[no-untyped-def]
    return detect_dark_objects(
        image,
        well="B2",
        frame_index=7,
        frame_x_um=FRAME_AT[0],
        frame_y_um=FRAME_AT[1],
        matrix_um_per_px=TURNED,
        params=DarkObjectParams(**params),
    )


def _disc_at_stage(
    image: npt.NDArray[np.float64],
    x_um: float,
    y_um: float,
    diameter_um: float,
    depth: float,
) -> None:
    col, row = pixel_of_stage(
        *FRAME_AT, x_um, y_um, matrix=TURNED, image_shape_px=image.shape
    )
    _disc(image, row, col, diameter_um, depth)


def _three_discs() -> npt.NDArray[np.float64]:
    image = _frame(SHAPE)
    _disc(image, 60.0, 90.0, 13.0, 0.2)
    _disc(image, 210.0, 300.0, 18.0, 0.35)
    _disc(image, 150.0, 360.0, 9.0, 0.5)
    return image


def test_the_detector_places_each_object_on_the_stage_through_the_matrix() -> None:
    # Off the frame's centre on both axes: a swap of rows and columns, or a
    # mirrored axis, lands the object elsewhere.
    point = (FRAME_AT[0] + 137.0, FRAME_AT[1] - 61.0)
    image = _frame(SHAPE)
    _disc_at_stage(image, *point, 13.0, 0.2)
    cells = _detect(image)
    assert len(cells) == 1
    assert math.hypot(cells[0].x_um - point[0], cells[0].y_um - point[1]) < 1.0


def test_a_cells_box_is_the_disc_of_its_diameter_and_gives_it_back() -> None:
    image = _three_discs()
    cells = _detect(image)
    _, found, _ = contrast_and_objects(
        image, scale_um_per_px=PIXEL_UM, params=DarkObjectParams()
    )
    assert len(cells) == len(found.row_px) == 3
    for cell, row, col, diameter in zip(
        cells, found.row_px, found.col_px, found.diameter_px, strict=True
    ):
        row0, col0, row1, col1 = cell.box_px
        assert row1 - row0 == pytest.approx(col1 - col0, abs=1e-9)
        assert (row0 + row1) / 2.0 == pytest.approx(row, abs=1e-9)
        assert (col0 + col1) / 2.0 == pytest.approx(col, abs=1e-9)
        assert (col1 - col0) * PIXEL_UM == pytest.approx(diameter * PIXEL_UM, abs=1e-9)
        # The box's centre is the point the cell was placed at.
        x, y = stage_of_pixel(
            *FRAME_AT,
            (col0 + col1) / 2.0,
            (row0 + row1) / 2.0,
            matrix=TURNED,
            image_shape_px=SHAPE,
        )
        assert (x, y) == pytest.approx((cell.x_um, cell.y_um), abs=1e-9)


def test_a_cells_score_is_its_depth_in_0_1() -> None:
    image = _three_discs()
    _, found, _ = contrast_and_objects(
        image, scale_um_per_px=PIXEL_UM, params=DarkObjectParams()
    )
    assert [c.score for c in _detect(image)] == (-found.min_contrast).tolist()
    black = _frame(SHAPE, noise=0.002)
    _disc(black, 150.0, 200.0, 14.0, 1.0)  # pixels 0: the deepest an object can be
    faint = _frame(SHAPE, noise=0.002)
    _disc(faint, 150.0, 200.0, 14.0, 0.2)
    (deep,) = _detect(black)
    (shallow,) = _detect(faint)
    assert 0.99 < deep.score <= 1.0
    assert shallow.score == pytest.approx(0.2, abs=0.02)


def test_the_detector_has_one_class() -> None:
    cells = _detect(_three_discs())
    assert OBJECT_LABEL == "dark-object"
    assert {c.label for c in cells} == {OBJECT_LABEL}
    assert {c.frame for c in cells} == {7}
    assert {c.well for c in cells} == {"B2"}


def test_the_detector_finds_what_the_survey_finds_in_a_frame() -> None:
    image = _three_discs()
    params = DarkObjectParams(k_noise=4.0)
    _, found, _ = contrast_and_objects(image, scale_um_per_px=PIXEL_UM, params=params)
    expected = [
        stage_of_pixel(*FRAME_AT, col, row, matrix=TURNED, image_shape_px=SHAPE)
        for row, col in zip(found.row_px.tolist(), found.col_px.tolist(), strict=True)
    ]
    cells = _detect(image, k_noise=4.0)
    assert [(c.x_um, c.y_um) for c in cells] == expected


def test_the_detector_refuses_a_singular_matrix_and_a_frame_that_is_not_2d() -> None:
    with pytest.raises(ValueError, match="matrix"):
        detect_dark_objects(
            _frame(SHAPE),
            well="B2",
            frame_index=0,
            frame_x_um=0.0,
            frame_y_um=0.0,
            matrix_um_per_px=((1.0, 2.0), (2.0, 4.0)),
            params=DarkObjectParams(),
        )
    with pytest.raises(ValueError, match="two-dimensional"):
        _detect(np.stack([_frame(SHAPE)] * 2))


_CHANGED = {
    "background_sigma_um": 40.0,
    "smooth_sigma_um": 2.0,
    "k_noise": 4.0,
    "min_contrast": 0.08,
    "extent_fraction": 0.6,
    "diameter_depth_fraction": 0.4,
    "min_area_um2": 20.0,
}


@pytest.mark.parametrize("field", sorted(_CHANGED))
def test_detector_sha256_changes_with_each_parameter(field: str) -> None:
    assert set(_CHANGED) == set(DarkObjectParams.model_fields)
    default = detector_sha256(DarkObjectParams())
    assert detector_sha256(DarkObjectParams()) == default
    changed = DarkObjectParams.model_validate({field: _CHANGED[field]})
    assert detector_sha256(changed) != default


def test_the_detection_parameters_are_the_detectors_and_the_selector_still_accepts_them() -> (
    None
):
    detector_fields = list(DarkObjectParams.model_fields)
    selector_fields = list(LowMagSurveyParams.model_fields)
    assert len(detector_fields) == 7
    assert selector_fields[:7] == detector_fields
    detector_schema = DarkObjectParams.model_json_schema()["properties"]
    selector_schema = LowMagSurveyParams.model_json_schema()["properties"]
    for name in detector_fields:
        assert selector_schema[name] == detector_schema[name]
    assert LowMagSurveyParams(k_noise=4.0).detection == DarkObjectParams(k_noise=4.0)
    route = RouteParams(
        selector="low-mag-survey",
        selector_params={"k_noise": 4.0, "min_contrast": 0.05},
    )
    params = selector_params_of(route, selector("low-mag-survey"))
    assert isinstance(params, LowMagSurveyParams)
    assert params.detection.k_noise == 4.0
    assert params.detection.min_contrast == 0.05
