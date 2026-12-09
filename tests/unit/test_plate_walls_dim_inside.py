"""A dim inside beside a bright rim is read at its wall (m3 §17.9, #837).

At Ti2-E session 8 every lost wall was a +X wall whose well inside read as a
plateau of 472-525 counts on a black level of 100, beside a rim of 900-1130
counts that set the frame's 98th percentile. The frame's midpoint then fell on
the plateau, and every line "started dark". These frames are built from the
numbers of that measurement: a plastic of 100 counts, a rim of 48 columns
against the wall, and an inside at a fraction of the way from the plastic to
the rim. 96 x 640, not square (FM-73), at 1.125 µm per pixel.

The last tests read session 8's own frames. They are private and not in the
repository (FM-50): ``SMC_SESSION8_DIR``, else ``local/scans/2026-12-07`` of the
checkout, each skipped with the reason when its file is absent.
"""

from __future__ import annotations

import math
import os
import re
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pytest
import tifffile

from smc.plugins.geometry import Matrix2
from smc.plugins.plate_walls.algorithm import (
    INSIDE_LEVEL,
    MAX_DARK_RATIO,
    OUTWARD,
    SIDES,
    CircleFit,
    find_wall,
    fit_circle,
    wall_points_um,
    why_no_wall,
)

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

_PLASTIC = 100.0
_HEIGHT, _WIDTH = 96, 640
_RIM_COLUMNS = 48
#: ``_matrix(1.125, 0.0, False)`` of test_plate_walls.py, written out: an upright
#: camera at 1.125 µm per pixel, whose +X is along +column.
_MATRIX: Matrix2 = ((1.125, 0.0), (0.0, -1.125))


def _dim_inside(
    ratio: float,
    wall_fraction: float,
    *,
    rim: float = 1_000.0,
    ramp: tuple[float, float] | None = None,
) -> npt.NDArray[np.uint16]:
    """An inside at ``ratio`` of the way from the plastic (100) to 1 000, a rim, the wall, then the plastic.

    The wall is at column ``round(wall_fraction * 640)``: the plastic from it to
    the end, the rim in the 48 columns before it, the inside before the rim. A
    ``ramp`` ``(a, b)`` makes the inside rise from ``a`` to ``b`` of that way,
    along the columns.
    """
    wall = round(wall_fraction * _WIDTH)
    frame = np.full((_HEIGHT, _WIDTH), _PLASTIC)
    inside_end = wall - _RIM_COLUMNS
    if ramp is None:
        frame[:, :inside_end] = _PLASTIC + ratio * 900.0
    else:
        levels = _PLASTIC + np.linspace(ramp[0], ramp[1], inside_end) * 900.0
        frame[:, :inside_end] = levels
    frame[:, inside_end:wall] = rim
    return np.round(frame).astype(np.uint16)


def _wall_column(wall_fraction: float) -> int:
    return round(wall_fraction * _WIDTH)


_RATIOS = (1.0, 0.7, 0.45, 0.3, 0.25)
_WALLS = (0.25, 0.5, 0.85)


@pytest.mark.parametrize("wall_fraction", _WALLS)
@pytest.mark.parametrize("ratio", _RATIOS)
def test_a_dim_inside_beside_a_bright_rim_is_read_at_its_wall(
    ratio: float, wall_fraction: float
) -> None:
    # The inside at 1.0 down to 0.25 of the rim's height: the midpoint of the
    # frame falls on the plateau below 0.7, and every line began "dark" (session 8).
    frame = _dim_inside(ratio, wall_fraction)
    edge = find_wall(frame, outward_xy=(1.0, 0.0), matrix=_MATRIX)
    assert edge is not None
    assert edge.points_px.shape == (12, 2)
    assert edge.points_px[:, 0] == pytest.approx(_wall_column(wall_fraction) - 0.5)


@pytest.mark.parametrize("wall_fraction", _WALLS)
@pytest.mark.parametrize("ratio", _RATIOS)
def test_a_rim_brighter_by_a_fifth_changes_neither_the_verdict_nor_the_column(
    ratio: float, wall_fraction: float
) -> None:
    # Z enters the frame through the rim alone (session 8: +20 % from 4130 to
    # 4215), and the plateau stays where it was.
    plain = find_wall(
        _dim_inside(ratio, wall_fraction), outward_xy=(1.0, 0.0), matrix=_MATRIX
    )
    brighter = find_wall(
        _dim_inside(ratio, wall_fraction, rim=1_200.0),
        outward_xy=(1.0, 0.0),
        matrix=_MATRIX,
    )
    assert plain is not None
    assert brighter is not None
    assert np.array_equal(brighter.points_px, plain.points_px)


def test_a_line_that_starts_under_the_inside_level_is_not_read() -> None:
    # 0.15 of the way is under INSIDE_LEVEL (0.2), as the meniscus's darkest
    # shadow (0.16) joined to a wall is the plastic's side of it: the lines start
    # dark. This pins the level from below.
    frame = _dim_inside(0.15, 0.5)
    assert INSIDE_LEVEL > 0.15
    assert find_wall(frame, outward_xy=(1.0, 0.0), matrix=_MATRIX) is None
    assert why_no_wall(frame, outward_xy=(1.0, 0.0), matrix=_MATRIX) == (
        "reads 100 to 1000 counts (2nd to 98th percentile) and 0 of its 12 lines "
        "fall from a well's inside to the plastic, under the 6 needed: "
        "12 start dark and 0 reach no plastic"
    )


@pytest.mark.parametrize("wall_fraction", [0.85, 0.92])
def test_a_dim_inside_that_fills_most_of_the_frame_is_not_taken_for_shading(
    wall_fraction: float,
) -> None:
    # A plateau rising from 0.40 to 0.55 of the way fills 85 to 92 % of the frame.
    # Split at the midpoint, the plateau's lower half goes with the plastic and the
    # dark part reads as shading: that is the premise, computed here from the
    # pixels. Split at INSIDE_LEVEL the dark part is the plastic alone, and the
    # wall is found. This fails if the dark-ratio split goes back to the midpoint.
    frame = _dim_inside(0.0, wall_fraction, ramp=(0.40, 0.55))
    pixels = frame.astype(np.float64)
    low, high = np.percentile(pixels, (2.0, 98.0))
    dark = pixels < (low + high) / 2.0
    assert pixels[dark].mean() / pixels[~dark].mean() > MAX_DARK_RATIO
    edge = find_wall(frame, outward_xy=(1.0, 0.0), matrix=_MATRIX)
    assert edge is not None
    assert edge.points_px[:, 0] == pytest.approx(_wall_column(wall_fraction) - 0.5)
    assert edge.dark_ratio < 0.25


def test_a_float_frame_whose_two_levels_are_a_rounding_apart_is_refused_not_averaged_empty() -> (
    None
):
    # Two values two ulp apart (1e4 and 1e4 + 3.7e-12), 30 % of the columns at the lower:
    # the class count at the midpoint passes, and 0.2 of the way from the 2nd to the
    # 98th percentile rounds to the 2nd, so that nothing lies under the split. A
    # real camera's counts are a whole count apart at least; a float frame from a
    # file need not be. The mean of an empty part would be a nan, which no gate
    # refuses (and a RuntimeWarning, an error in this module), where the midpoint
    # rule gave a plain refusal.
    frame = np.full((_HEIGHT, _WIDTH), 1e4)
    frame[:, 192:] = 1e4 + 3.7e-12
    assert find_wall(frame, outward_xy=(1.0, 0.0), matrix=_MATRIX) is None
    reason = why_no_wall(frame, outward_xy=(1.0, 0.0), matrix=_MATRIX)
    assert reason is not None
    assert "its two parts cannot be told apart" in reason


def _a_dip_before_the_plastic() -> npt.NDArray[np.uint16]:
    # The inside at 1 000 counts to column 299, then two plateaus of 30 columns that do not
    # reach the line's end: 145 counts (0.05 of the way from the plastic to the inside, under
    # INSIDE_LEVEL) and 370 (0.3 of the way, over it, under the midpoint), then the plastic
    # at 100 to the end. Written out from m3 §17.11.1.
    frame = np.full((_HEIGHT, _WIDTH), _PLASTIC)
    frame[:, :300] = 1_000.0
    frame[:, 300:330] = 145.0
    frame[:, 330:360] = 370.0
    return frame.astype(np.uint16)


def test_the_runs_stay_at_the_midpoint_and_not_at_the_inside_level() -> None:
    """Pins §17.9.2's decision on the runs below the midpoint, not that the dip is the wall.

    The runs of the plastic are read below the midpoint (550 counts here), where #409's
    meniscus rule was measured, and not below ``INSIDE_LEVEL`` of the way (280): the
    first dip, a run of 30 samples, reaches no end and would be skipped at 280, and the
    plastic found behind it at column 359.5 where the midpoint's run starts at the dip.
    The wall is then at 299.5, the dip's own edge. Moving a found wall by up to 19.5 µm
    was the reason the runs were left alone (#837); this fails if they go back to the
    split of the classes.
    """
    frame = _a_dip_before_the_plastic()

    edge = find_wall(frame, outward_xy=(1.0, 0.0), matrix=_MATRIX)

    assert edge is not None
    assert edge.points_px.shape == (12, 2)
    assert float(np.median(edge.points_px[:, 0])) == pytest.approx(299.5, abs=1.0)


def _plastic_stripe_at_the_start() -> npt.NDArray[np.uint16]:
    # A plateau at 505 with plastic in columns 0-119, a rim of 560 and the wall:
    # every line starts on the plastic, whatever follows.
    frame = np.full((_HEIGHT, _WIDTH), _PLASTIC)
    frame[:, :320] = 505.0
    frame[:, 272:320] = 560.0
    frame[:, :120] = _PLASTIC
    return frame.astype(np.uint16)


def _a_disc_of_plastic() -> npt.NDArray[np.uint16]:
    # A plateau at 640 with a disc of plastic of radius 40 px in the middle: a
    # fall to the plastic that ends inside the frame, not a wall.
    rows, columns = np.mgrid[0:_HEIGHT, 0:_WIDTH]
    disc = (columns - _WIDTH / 2) ** 2 + (rows - _HEIGHT / 2) ** 2 <= 40**2
    return np.where(disc, _PLASTIC, 640.0).astype(np.uint16)


def _a_bright_band_on_a_plateau() -> npt.NDArray[np.uint16]:
    # A plateau at 730 with a band of 1 000 in columns 300-347: no plastic at all.
    frame = np.full((_HEIGHT, _WIDTH), 730.0)
    frame[:, 300:348] = 1_000.0
    return frame.astype(np.uint16)


def _plastic_noise() -> npt.NDArray[np.uint16]:
    rng = np.random.default_rng(3)
    return np.round(100.0 + rng.normal(0.0, 3.0, (_HEIGHT, _WIDTH))).astype(np.uint16)


def _a_ramp() -> npt.NDArray[np.uint16]:
    rng = np.random.default_rng(4)
    ramp = np.linspace(6_000.0, 9_000.0, _WIDTH)[None, :] + rng.normal(
        0.0, 20.0, (_HEIGHT, _WIDTH)
    )
    return np.round(ramp).astype(np.uint16)


@pytest.mark.parametrize(
    ("make", "outward", "expected"),
    [
        (_plastic_noise, (1.0, 0.0), "its dark part is"),
        (_a_ramp, (1.0, 0.0), "its dark part is"),
        (_plastic_stripe_at_the_start, (1.0, 0.0), "12 start dark"),
        (lambda: _dim_inside(0.45, 0.5), (-1.0, 0.0), "12 start dark"),
        (_a_disc_of_plastic, (1.0, 0.0), "0 start dark and 12 reach no plastic"),
        (_a_bright_band_on_a_plateau, (1.0, 0.0), "dark part is 0.73"),
    ],
    ids=[
        "plastic noise",
        "a ramp",
        "a plastic stripe at the line's start",
        "a reversed outward sign",
        "a dark disc",
        "a bright band",
    ],
)
def test_what_has_no_wall_is_still_refused(
    make: object, outward: tuple[float, float], expected: str
) -> None:
    frame = make()  # type: ignore[operator]
    assert find_wall(frame, outward_xy=outward, matrix=_MATRIX) is None
    reason = why_no_wall(frame, outward_xy=outward, matrix=_MATRIX)
    assert reason is not None
    assert expected in reason
    if expected == "its dark part is":
        # Shading, not a plastic: its dark part is over what the plastic reads.
        ratio = float(re.search(r"dark part is (\d\.\d+)", reason).group(1))  # type: ignore[union-attr]
        assert ratio > MAX_DARK_RATIO


# --- the frames of Ti2-E session 8 (private; skipped when absent) -----------------

SESSION8 = Path(
    os.environ.get("SMC_SESSION8_DIR")
    or Path(__file__).resolve().parents[2] / "local/scans/2026-12-07"
)
#: The camera of that day's calibration, in µm per pixel (the run's own).
MATRIX_SESSION8: Matrix2 = (
    (-1.1239745004099573, 0.04848017141382336),
    (0.04848017141382336, 1.124293448906101),
)
#: The wells' centres, from `65bd50a5da2b`'s fitted B3, B5 and C3, carried one
#: column at a time by (B5 - B3) / 2.
CENTRES_SESSION8 = {
    "B5": (-28_920.86, -9_822.28),
    "B2": (29_607.92, -9_920.96),
    "C2": (29_593.31, 9_570.82),
    "C5": (-28_935.47, 9_669.50),
}
#: A well's radius, from the registration's fitted radii (7 767 to 7 830 µm).
RADIUS_SESSION8_UM = 7_790.0

#: Each frame that the midpoint rule lost: B2 and C2 at Z 4130 (b1); B2, B5, C2
#: and C5 at the cells' plane (the registration); and B5 in the scan's plate check.
LOST_FRAMES = [
    ("b1/plate-walls/31dd461b6e46", "B2"),
    ("b1/plate-walls/31dd461b6e46", "C2"),
    ("b1-2/plate-walls/2aff9d46c429", "B2"),
    ("b1-2/plate-walls/2aff9d46c429", "B5"),
    ("b1-2/plate-walls/2aff9d46c429", "C2"),
    ("b1-2/plate-walls/2aff9d46c429", "C5"),
    ("b1-2/plate-walls/65bd50a5da2b", "B2"),
    ("b1-2/plate-walls/65bd50a5da2b", "C2"),
    ("b1-2/plate-check/481471ea2dfb", "B5"),
]


def _session8_frame(path: Path) -> tuple[npt.NDArray[np.uint16], float, float]:
    """A frame of the session and the stage position its own metadata records."""
    if not path.is_file():
        pytest.skip(
            "the frames of session 8 are private and not in this checkout: "
            f"{path} is absent (set SMC_SESSION8_DIR)"
        )
    with tifffile.TiffFile(path) as handle:
        frame = np.asarray(handle.asarray())
        shaped = handle.shaped_metadata
    assert shaped is not None, f"{path.name} has no metadata"
    return frame, float(shaped[0]["x_um"]), float(shaped[0]["y_um"])


@pytest.mark.parametrize(
    ("run", "well"),
    LOST_FRAMES,
    ids=[
        f"{run.split('/')[0]}-{run.split('/')[1]}-{run[-12:]}-{w}"
        for run, w in LOST_FRAMES
    ],
)
def test_session_8s_lost_plus_x_walls_are_found_where_the_plate_puts_them(
    run: str, well: str
) -> None:
    # The midpoint rule gave no wall on any of these nine frames (176 of 176 lines
    # started "dark"); the wall is in each, sharp and within 60 µm of the plate's
    # geometry: the median of its points lies 7 744 to 7 814 µm from the well's
    # centre, against a radius of 7 767 to 7 830 µm.
    frame, x_um, y_um = _session8_frame(SESSION8 / run / f"{well}_+X_walk1.tif")
    edge = find_wall(frame, outward_xy=OUTWARD["+X"], matrix=MATRIX_SESSION8)
    assert edge is not None, f"no wall on {well}'s +X side in {run}"
    assert len(edge.points_px) >= 0.9 * edge.n_lines
    points = wall_points_um(
        edge.points_px,
        x_um,
        y_um,
        matrix=MATRIX_SESSION8,
        image_shape_px=(frame.shape[0], frame.shape[1]),
    )
    cx, cy = CENTRES_SESSION8[well]
    distance = float(np.median(np.hypot(points[:, 0] - cx, points[:, 1] - cy)))
    assert distance == pytest.approx(RADIUS_SESSION8_UM, abs=60.0)


#: What the run's own registration fitted for the three wells it found.
REGISTERED_CENTRES = {
    "B5": (-28_920.86, -9_822.28),
    "C3": (10_083.72, 9_603.72),
    "B3": (10_098.33, -9_888.07),
}


def _session8_fit(well: str) -> CircleFit:
    """A well's circle from its four centred frames of `65bd50a5da2b`, as the plugin fits it."""
    run = SESSION8 / "b1-2/plate-walls/65bd50a5da2b"
    kept = []
    for side in SIDES:
        frame, x_um, y_um = _session8_frame(run / f"{well}_{side}.tif")
        edge = find_wall(frame, outward_xy=OUTWARD[side], matrix=MATRIX_SESSION8)
        assert edge is not None, f"no wall on {well}'s {side} side"
        kept.append(
            wall_points_um(
                edge.points_px,
                x_um,
                y_um,
                matrix=MATRIX_SESSION8,
                image_shape_px=(frame.shape[0], frame.shape[1]),
            )
        )
    return fit_circle(np.vstack(kept), floor_um=2.0 * 1.125178872254868)


@pytest.mark.parametrize("well", sorted(REGISTERED_CENTRES))
def test_session_8s_registered_wells_keep_their_centres(well: str) -> None:
    # The walls that the midpoint rule found are found by the new rule too, and the
    # circle moves by 2.3 µm at most (B5, which gains 19 to 51 lines of its dim
    # inside), 0.1 µm for B3 and C3.
    fit = _session8_fit(well)
    assert math.dist(fit.center_xy_um, REGISTERED_CENTRES[well]) < 5.0
