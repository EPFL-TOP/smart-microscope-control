"""``well-objects``' pure half: a well's picture from its frames and the objects on it (timelapse §4.4 D46).

Synthetic frames: a bright plane with dark discs placed by stage position, rendered through the
camera's matrix, so that what is checked is where the plugin puts an object on the stage and not
the detector (``tests/unit/test_dark_objects*.py`` owns that).
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
import numpy.typing as npt
import pytest
from pydantic import ValidationError

from smc.plugins.slots import WellGeometry
from smc.plugins.well_objects.find import (
    PICTURE_MAX_PX,
    WellPictureF,
    filled_pixels,
    find_objects,
    well_picture,
)
from smc.plugins.well_objects.plugin import EMBRYO_DETECTION, WellObjectsParams
from smc.ui.well_mosaic import MOSAIC_MAX_PX

#: 4 um a pixel, +X to the right and +Y up: a row going down is -Y, as ``Canvas`` has it.
MATRIX = ((4.0, 0.0), (0.0, -4.0))
SHAPE = (256, 256)
LEVEL = 3000.0
DARK = 1000.0
WELL = WellGeometry(
    well="B2",
    center_um=(0.0, 0.0),
    size_um=(4000.0, 4000.0),
    circular=True,
    rotation_deg=0.0,
)
#: A picture of 500 pixels: 8.16 um a pixel on the 4000 um well.
PICTURE_PX = 500
#: The embryo's detection with a smaller smoothing and area, for discs that are not embryos.
SMALL = {
    "background_sigma_um": 500.0,
    "smooth_sigma_um": 8.0,
    "min_area_um2": 500.0,
    "min_contrast": 0.15,
}


def render(
    x_um: float,
    y_um: float,
    discs: Sequence[tuple[float, float, float]] = (),
    *,
    level: float = LEVEL,
    shape: tuple[int, int] = SHAPE,
) -> npt.NDArray[np.float64]:
    """The frame of a bright plane with dark discs ``(x, y, diameter)``, taken at the stage point."""
    rows, cols = shape
    col, row = np.meshgrid(np.arange(cols), np.arange(rows))
    d_col = col - (cols - 1) / 2.0
    d_row = row - (rows - 1) / 2.0
    (m00, m01), (m10, m11) = MATRIX
    x = x_um + m00 * d_col + m01 * d_row
    y = y_um + m10 * d_col + m11 * d_row
    image = np.full(shape, level, dtype=np.float64)
    for cx, cy, diameter in discs:
        image[(x - cx) ** 2 + (y - cy) ** 2 <= (diameter / 2.0) ** 2] = DARK
    return image


def grid_frames(
    discs: Sequence[tuple[float, float, float]] = (), *, step_um: float = 800.0
) -> list[tuple[npt.NDArray[np.float64], float, float]]:
    """Frames of 1024 um over the well, 800 um apart: every point of the well is in one or two."""
    centres = np.arange(-2400.0, 2400.1, step_um)
    return [(render(x, y, discs), float(x), float(y)) for y in centres for x in centres]


def picture_of(
    discs: Sequence[tuple[float, float, float]],
) -> WellPictureF:
    return well_picture(
        grid_frames(discs), well=WELL, matrix_um_per_px=MATRIX, max_px=PICTURE_PX
    )


def params(**overrides: object) -> WellObjectsParams:
    return WellObjectsParams.model_validate(overrides)


def test_the_picture_scale_is_the_pages() -> None:
    # The proposal is placed on the picture the operator sees, at the scale it was found.
    assert PICTURE_MAX_PX == MOSAIC_MAX_PX


def test_a_dark_disc_of_embryo_size_is_found_at_its_stage_position_with_its_diameter() -> (
    None
):
    found = find_objects(
        picture_of([(500.0, -300.0, 500.0)]), well=WELL, params=params()
    )

    assert len(found) == 1
    one = found[0]
    um_per_px = picture_of([]).canvas.um_per_px
    assert one.well == "B2"
    assert math.hypot(one.x_um - 500.0, one.y_um + 300.0) <= um_per_px
    assert one.diameter_um == pytest.approx(500.0, rel=0.2)
    assert 0.0 < one.depth <= 1.0


def test_an_object_outside_the_band_is_left_out() -> None:
    # The detector sees both discs (the smaller smoothing and area of SMALL): it is the band
    # that leaves them out, proved by a band wide enough to keep them.
    discs = [(-1000.0, 0.0, 60.0), (900.0, 0.0, 2000.0 - 1.0)]
    picture = picture_of(discs)
    wide = find_objects(
        picture,
        well=WELL,
        params=params(
            detector_params=SMALL,
            min_diameter_um=10.0,
            max_diameter_um=3000.0,
            wall_margin_um=0.0,
            merge_um=0.0,
        ),
    )
    assert sorted(round(o.diameter_um, -1) for o in wide)[0] < 150.0
    assert any(o.diameter_um > 1000.0 for o in wide)

    narrow = find_objects(
        picture, well=WELL, params=params(detector_params=SMALL, wall_margin_um=0.0)
    )
    assert all(150.0 <= o.diameter_um <= 1000.0 for o in narrow)
    assert len(narrow) < len(wide)


def test_an_object_past_the_wall_margin_or_outside_the_well_is_left_out() -> None:
    # A disc 1800 um from the centre of a 2000 um well's wall is 200 um from it: inside the
    # 300 um margin. The same picture read against a smaller well leaves out what lies past it.
    inside = (0.0, 0.0, 500.0)
    near_wall = (1650.0, 0.0, 400.0)
    picture = picture_of([inside, near_wall])
    kept = find_objects(
        picture, well=WELL, params=params(merge_um=0.0, wall_margin_um=0.0)
    )
    assert len(kept) == 2

    margin = find_objects(
        picture, well=WELL, params=params(merge_um=0.0, wall_margin_um=500.0)
    )
    assert [round(o.x_um, -2) for o in margin] == [0.0]

    smaller = WellGeometry(
        well="B2",
        center_um=(0.0, 0.0),
        size_um=(2400.0, 2400.0),
        circular=True,
        rotation_deg=0.0,
    )
    inner = find_objects(
        picture, well=smaller, params=params(merge_um=0.0, wall_margin_um=0.0)
    )
    assert [round(o.x_um, -2) for o in inner] == [0.0]


def test_a_square_well_keeps_to_its_own_walls() -> None:
    square = WellGeometry(
        well="B2",
        center_um=(0.0, 0.0),
        size_um=(4000.0, 2000.0),
        circular=False,
        rotation_deg=0.0,
    )
    picture = picture_of([(0.0, 0.0, 500.0), (0.0, 1500.0, 400.0)])
    kept = find_objects(
        picture, well=square, params=params(merge_um=0.0, wall_margin_um=0.0)
    )
    assert [round(o.y_um, -2) for o in kept] == [0.0]


def test_the_pixels_no_frame_covers_are_filled_with_the_imaged_median() -> None:
    # 0 in the gap would be the darkest thing of the picture and would pull the detection's
    # background down around it; the median leaves the imaged pixels as they were.
    frames = [(render(-1000.0, 0.0, shape=(100, 100)), -1000.0, 0.0)]
    frames.append(
        (render(1000.0, 0.0, [(1000.0, 0.0, 200.0)], shape=(100, 100)), 1000.0, 0.0)
    )
    picture = well_picture(
        frames, well=WELL, matrix_um_per_px=MATRIX, max_px=PICTURE_PX
    )
    filled = filled_pixels(picture)
    assert (picture.pixels[~picture.imaged] == 0.0).all()
    assert (filled[~picture.imaged] == np.median(picture.pixels[picture.imaged])).all()
    assert (filled[picture.imaged] == picture.pixels[picture.imaged]).all()
    assert picture.pixels[~picture.imaged].min() == 0.0  # the input is not changed


def test_two_sightings_closer_than_merge_um_are_one_the_deeper_kept() -> None:
    # An eye and a yolk of one larva: 450 um apart is one object, 1300 um apart is two.
    close = find_objects(
        picture_of([(-225.0, 0.0, 300.0), (225.0, 0.0, 300.0)]),
        well=WELL,
        params=params(),
    )
    assert len(close) == 1
    apart = find_objects(
        picture_of([(-650.0, 0.0, 300.0), (650.0, 0.0, 300.0)]),
        well=WELL,
        params=params(),
    )
    assert len(apart) == 2


def test_an_unimaged_gap_between_fields_is_not_an_object() -> None:
    # Two small frames far apart leave a gap that holds no pixel: it is dark (0) in the
    # picture and would be the darkest thing in it, but it is not an object.
    frames = [
        (render(-1000.0, 0.0, shape=(100, 100)), -1000.0, 0.0),
        (render(1000.0, 0.0, shape=(100, 100)), 1000.0, 0.0),
    ]
    picture = well_picture(
        frames, well=WELL, matrix_um_per_px=MATRIX, max_px=PICTURE_PX
    )
    assert picture.imaged.any()
    assert not picture.imaged.all()
    assert find_objects(picture, well=WELL, params=params(wall_margin_um=0.0)) == ()


def test_an_object_whose_centre_is_on_an_unimaged_pixel_is_left_out() -> None:
    # A dark disc that is half in a frame and half in a gap: its imaged half is found as
    # an object centred on the imaged side, never in the gap.
    frames = [
        (render(-1000.0, 0.0, [(-200.0, 0.0, 600.0)], shape=(150, 150)), -1000.0, 0.0)
    ]
    picture = well_picture(
        frames, well=WELL, matrix_um_per_px=MATRIX, max_px=PICTURE_PX
    )
    for found in find_objects(picture, well=WELL, params=params(wall_margin_um=0.0)):
        col, row = picture.canvas.px_of(found.x_um, found.y_um)
        assert picture.imaged[round(row), round(col)]


def test_a_hole_in_a_dense_map_is_not_an_object_though_it_is_the_darkest_part_of_the_picture() -> (
    None
):
    # D46: a field the scan did not image (a frame that could not be read) is zeros in the
    # picture, a dark patch of the size of a field in the middle of bright neighbours: the
    # detector sees it as an object, and a proposal there is a visit to a place with no data.
    # The two defences each hold it back: the median fill (the hole is not dark) and the
    # check of the object's centre (it is not on an imaged pixel). The two frames of the test
    # above are too far apart to make a dark patch at all.
    um_per_px = picture_of([]).canvas.um_per_px
    frames = [
        frame
        for frame in grid_frames([(-1200.0, -1000.0, 400.0)])
        if (frame[1], frame[2]) != (0.0, 0.0)
    ]
    picture = well_picture(
        frames, well=WELL, matrix_um_per_px=MATRIX, max_px=PICTURE_PX
    )
    col, row = picture.canvas.px_of(0.0, 0.0)
    assert not picture.imaged[round(row), round(col)]

    found = find_objects(picture, well=WELL, params=params())

    assert len(found) == 1
    assert math.hypot(found[0].x_um + 1200.0, found[0].y_um + 1000.0) <= 2 * um_per_px


def test_an_object_beside_a_hole_is_found_where_it_is_and_not_swallowed_by_the_hole() -> (
    None
):
    # The median fill is what keeps a real object that touches a field the scan did not image: the
    # zeros of the hole are as dark as the object and, left in, make one blob of the two, which
    # the band or the centre check then drops (measured: the disc is lost at 350 and 450 um from
    # the hole's centre without the fill, found with it). The check of the object's centre is a
    # second line behind the fill: no test here reaches it alone, since once the hole is filled a
    # centre on an unimaged pixel needs an object shaped round the hole.
    um_per_px = picture_of([]).canvas.um_per_px
    frames = [
        frame
        for frame in grid_frames([(450.0, 0.0, 300.0)])
        if (frame[1], frame[2]) != (0.0, 0.0)
    ]
    picture = well_picture(
        frames, well=WELL, matrix_um_per_px=MATRIX, max_px=PICTURE_PX
    )

    found = find_objects(picture, well=WELL, params=params())

    assert len(found) == 1
    assert math.hypot(found[0].x_um - 450.0, found[0].y_um) <= 2 * um_per_px


def test_at_most_max_per_well_are_kept_deepest_first() -> None:
    # Three discs of one size: the pictures' mean over two frames dims the one in an overlap
    # less than the others, so the order is the depth's, and the cut keeps the deepest.
    discs = [(-1200.0, -1000.0, 400.0), (0.0, 0.0, 400.0), (1200.0, 1000.0, 400.0)]
    picture = picture_of(discs)
    every = find_objects(picture, well=WELL, params=params(max_per_well=48))
    assert len(every) == 3
    assert [o.depth for o in every] == sorted((o.depth for o in every), reverse=True)
    two = find_objects(picture, well=WELL, params=params(max_per_well=2))
    assert two == every[:2]
    assert len(find_objects(picture, well=WELL, params=params(max_per_well=1))) == 1


def test_the_picture_is_the_frames_mean_where_they_overlap() -> None:
    # 100 and 300 over the same ground: 200 in the overlap, and a pixel no frame covers is
    # marked unimaged with 0 in it.
    small = (64, 64)
    frames = [
        (np.full(small, 100.0), 0.0, 0.0),
        (np.full(small, 300.0), 100.0, 0.0),
    ]
    picture = well_picture(
        frames, well=WELL, matrix_um_per_px=MATRIX, max_px=PICTURE_PX
    )
    canvas = picture.canvas
    for x_um, expected in ((-100.0, 100.0), (50.0, 200.0), (200.0, 300.0)):
        col, row = canvas.px_of(x_um, 0.0)
        assert picture.imaged[round(row), round(col)]
        assert picture.pixels[round(row), round(col)] == pytest.approx(expected)
    col, row = canvas.px_of(1500.0, 0.0)
    assert not picture.imaged[round(row), round(col)]
    assert picture.pixels[round(row), round(col)] == 0.0


def test_a_picture_with_no_frame_proposes_nothing() -> None:
    picture = well_picture([], well=WELL, matrix_um_per_px=MATRIX, max_px=PICTURE_PX)
    assert not picture.imaged.any()
    assert find_objects(picture, well=WELL, params=params()) == ()


def test_a_camera_matrix_that_cannot_be_inverted_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot"):
        well_picture(
            [(np.zeros(SHAPE), 0.0, 0.0)],
            well=WELL,
            matrix_um_per_px=((1.0, 2.0), (2.0, 4.0)),
            max_px=PICTURE_PX,
        )


def test_the_default_detection_is_the_measured_one() -> None:
    assert params().detector_params == EMBRYO_DETECTION
    assert (params().min_diameter_um, params().max_diameter_um) == (150.0, 1000.0)
    assert (params().merge_um, params().wall_margin_um, params().max_per_well) == (
        700.0,
        300.0,
        24,
    )


@pytest.mark.parametrize(
    ("overrides", "words"),
    [
        ({"detector_params": {"min_contrst": 0.2}}, "min_contrst"),
        ({"detector_params": {"min_contrast": 2.0}}, "min_contrast"),
        ({"detector_params": {"background_sigma_um": 9000.0}}, "background_sigma_um"),
        ({"detector_params": {"k_noise": True}}, "boolean"),
        ({"detector": "embryo-net"}, "detector"),
        ({"min_diameter_um": 0.0}, "min_diameter_um"),
        ({"merge_um": -1.0}, "merge_um"),
        ({"wall_margin_um": -1.0}, "wall_margin_um"),
        ({"max_per_well": 0}, "max_per_well"),
        ({"max_per_well": 49}, "max_per_well"),
    ],
)
def test_an_unknown_or_out_of_range_detector_param_is_refused_with_its_name(
    overrides: dict[str, object], words: str
) -> None:
    with pytest.raises(ValidationError, match=words):
        params(**overrides)


def test_max_diameter_must_exceed_min_diameter() -> None:
    with pytest.raises(ValidationError, match=r"max_diameter_um \(150\) must exceed"):
        params(min_diameter_um=150.0, max_diameter_um=150.0)
