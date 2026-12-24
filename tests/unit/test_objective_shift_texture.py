"""``texture_shift``: the shift between two objectives measured on what both frames show, not on the wall that each shows differently (m3 §34.8, #1043).

Two kinds of data. A synthetic scene (dots on a glass, the content moved between the two
frames by a known shift, a wall drawn at two places for the two objectives) built here and
rendered analytically through each camera's matrix, so that the expected shift is written
out and never read from the code (FM-124, FM-203). And the frames of the Ti2-E's session 10
(2026-12-15, well B3, water droplets on an old plate's glass), cropped by
``scripts/dev/crop_shift_frames.py`` into ``tests/data/objective-shift-ti2-2026-12-15/``,
which the walls got 50 µm wrong and the droplets right; its full frames are private, and the
test that shows the walls' value skips without them (``SMC_SESSION10_DIR``, else
``local/scans/2026-12-15-s12/t3`` of the checkout).
"""

from __future__ import annotations

import io
import json
import lzma
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import tifffile

from smc.plugins.geometry import Matrix2
from smc.plugins.objective_shift import texture as texture_module
from smc.plugins.objective_shift.algorithm import fit_two_centres
from smc.plugins.objective_shift.texture import (
    MIN_TEXTURE_RATIO,
    TextureShift,
    finer_origin,
    texture_shift,
)
from smc.plugins.plate_walls.algorithm import OUTWARD, find_wall, wall_points_um
from smc.plugins.slots import WallSide

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

DATA = Path(__file__).resolve().parents[1] / "data" / "objective-shift-ti2-2026-12-15"
SESSION10 = Path(
    os.environ.get("SMC_SESSION10_DIR")
    or Path(__file__).resolve().parents[2] / "local/scans/2026-12-15-s12/t3"
)
#: What the droplets of session 10's two frames give, written from the issue's evidence
#: (#1043, #1049): to add to a position found with the 10x to have it with the 40x.
EXPECTED_SESSION10 = (17.0, -38.0)

# --------------------------------------------------------------- the synthetic scene

SHIFT_UM = (13.7, -21.3)
#: How far out along a side's outward direction each objective draws its wall, in its own
#: frame's stage µm: the 40x sees it 30 µm further out than the 10x does (the Ti2-E's 66 to
#: 93 µm, scaled to a 128 µm field).
WALL_ORIGIN_UM = 20.0
WALL_TARGET_UM = 50.0
SIGMA_UM = 1.5
DOTS = 8000
SQUARE_UM = 800.0


def _matrix(pixel_um: float, turn_deg: float, *, mirrored: bool) -> Matrix2:
    """``pixel_um`` per pixel, the camera turned by ``turn_deg`` and its columns running along -X when mirrored."""
    angle = math.radians(turn_deg)
    c, s = math.cos(angle), math.sin(angle)
    sign = -1.0 if mirrored else 1.0
    return (
        (pixel_um * c * sign, -pixel_um * s),
        (pixel_um * s * sign, pixel_um * c),
    )


ORIGIN_MATRIX = _matrix(1.0, 0.0, mirrored=True)
TARGET_MATRIX = _matrix(0.25, 2.0, mirrored=True)
SHAPE = (512, 512)


def _dots(seed: int) -> npt.NDArray[np.float64]:
    """8000 dots in an 800 µm square: one per 80 µm²."""
    rng = np.random.default_rng(seed)
    return rng.uniform(-SQUARE_UM / 2.0, SQUARE_UM / 2.0, size=(DOTS, 2))


def _render(
    dots: npt.NDArray[np.float64],
    matrix: Matrix2,
    centre_xy_um: tuple[float, float],
    *,
    moved_um: tuple[float, float],
    side: WallSide,
    wall_um: float,
    seed: int,
) -> npt.NDArray[np.float64]:
    """A frame of the scene at ``centre_xy_um``: the dots (300 counts on 1000, sigma 1.5 µm) moved by ``moved_um``, noise of 10 counts, and 100 counts of plastic beyond ``side``'s wall, ``wall_um`` out along it.

    Each dot is added where its Gaussian is not zero, at the stage position of each pixel
    that the matrix gives: no resampling, so the content is exact.
    """
    height, width = SHAPE
    (m00, m01), (m10, m11) = matrix
    det = m00 * m11 - m01 * m10
    cols, rows = np.meshgrid(np.arange(width), np.arange(height))
    d_col = cols - (width - 1) / 2.0
    d_row = rows - (height - 1) / 2.0
    x = centre_xy_um[0] + m00 * d_col + m01 * d_row
    y = centre_xy_um[1] + m10 * d_col + m11 * d_row
    image = np.full(SHAPE, 1000.0)
    pixel_um = math.sqrt(abs(det))
    reach_px = math.ceil(4.0 * SIGMA_UM / pixel_um) + 1
    for dot_x, dot_y in dots:
        px, py = dot_x + moved_um[0], dot_y + moved_um[1]
        dx, dy = px - centre_xy_um[0], py - centre_xy_um[1]
        col = (width - 1) / 2.0 + (m11 * dx - m01 * dy) / det
        row = (height - 1) / 2.0 + (-m10 * dx + m00 * dy) / det
        c0, c1 = max(0, int(col) - reach_px), min(width, int(col) + reach_px + 2)
        r0, r1 = max(0, int(row) - reach_px), min(height, int(row) + reach_px + 2)
        if c0 >= c1 or r0 >= r1:
            continue
        distance2 = (x[r0:r1, c0:c1] - px) ** 2 + (y[r0:r1, c0:c1] - py) ** 2
        image[r0:r1, c0:c1] += 300.0 * np.exp(-distance2 / (2.0 * SIGMA_UM**2))
    outward = OUTWARD[side]
    image[outward[0] * x + outward[1] * y > wall_um] = 100.0
    return image + np.random.default_rng(seed).normal(0.0, 10.0, SHAPE)


def _wall_points(side: WallSide, wall_um: float) -> npt.NDArray[np.float64]:
    """``side``'s wall as the walk reads it: a line ``wall_um`` out along the side's outward direction."""
    outward = OUTWARD[side]
    along = np.linspace(-60.0, 60.0, 40)
    out = np.full_like(along, wall_um)
    if outward[0] != 0.0:
        return np.column_stack((outward[0] * out, along))
    return np.column_stack((along, outward[1] * out))


def _scene(
    *,
    side: WallSide = "-X",
    target_dots: int = 1,
    wall_target_um: float = WALL_TARGET_UM,
    shift_um: tuple[float, float] = SHIFT_UM,
) -> tuple[Any, ...]:
    """The arguments of ``texture_shift`` for the scene: the origin sees the dots, the target sees them moved by ``SHIFT_UM``."""
    origin = _render(
        _dots(1),
        ORIGIN_MATRIX,
        (0.0, 0.0),
        moved_um=(0.0, 0.0),
        side=side,
        wall_um=WALL_ORIGIN_UM,
        seed=11,
    )
    target = _render(
        _dots(target_dots),
        TARGET_MATRIX,
        (0.0, 0.0),
        moved_um=shift_um,
        side=side,
        wall_um=wall_target_um,
        seed=12,
    )
    return (origin, ORIGIN_MATRIX, (0.0, 0.0), target, TARGET_MATRIX, (0.0, 0.0))


def _texture(
    scene: tuple[Any, ...],
    *,
    search_um: float = 60.0,
    wall_um: float = WALL_TARGET_UM,
    side: WallSide = "-X",
) -> TextureShift:
    return texture_shift(
        *scene,
        side=side,
        target_wall_um=_wall_points(side, wall_um),
        search_um=search_um,
    )


def test_the_texture_gives_the_shift_where_the_two_objectives_see_the_wall_apart() -> (
    None
):
    # The 40x draws the -X wall 30 µm further out than the 10x, and the content is moved by
    # (+13.7, -21.3) µm between the two: what the texture inside the wall says.
    got = _texture(_scene())

    assert got.problem is None
    assert got.shift_xy_um is not None
    assert got.shift_xy_um == pytest.approx(SHIFT_UM, abs=0.5)
    assert got.ratio is not None
    assert got.ratio >= 2.0
    assert got.peak is not None
    assert got.peak > 0.0


def test_the_shift_does_not_depend_on_how_the_search_rounds() -> None:
    # The grid is rounded to whole steps; the zero shift is the same placement whatever
    # the search, so 60 and 61 µm give the same number.
    scene = _scene()

    a = _texture(scene, search_um=60.0)
    b = _texture(scene, search_um=61.0)

    assert a.shift_xy_um is not None
    assert b.shift_xy_um is not None
    assert a.shift_xy_um == pytest.approx(b.shift_xy_um, abs=1e-9)


def test_a_shift_between_two_steps_of_the_grid_is_read_to_a_quarter_of_a_step() -> None:
    # The grid's step is the origin's 1.0 µm pixel: a shift of (+13.5, -21.5) lies half a
    # step from the nearest placement on each axis. The parabola through the peak and its
    # neighbours puts it within 0.25 µm; rounding to the grid would be 0.5 µm off.
    truth = (13.5, -21.5)

    got = _texture(_scene(shift_um=truth))

    assert got.problem is None
    assert got.shift_xy_um is not None
    assert got.shift_xy_um == pytest.approx(truth, abs=0.25)


def test_another_scene_at_the_target_does_not_tell() -> None:
    # The target's dots from another seed: no texture in common. No shift, never a zero.
    got = _texture(_scene(target_dots=2))

    assert got.shift_xy_um is None
    assert got.ratio is not None
    assert got.ratio < MIN_TEXTURE_RATIO
    assert got.problem is not None
    assert "does not tell" in got.problem


def test_too_little_of_the_well_inside_the_target_s_wall_gives_no_shift() -> None:
    # The -X wall drawn at x = +36 µm (36 µm out the other way): the well lies beyond it,
    # and 25 µm inside leaves nothing of a grid that ends at x = +57 µm.
    got = _texture(_scene(wall_target_um=-36.0), wall_um=-36.0)

    assert got.shift_xy_um is None
    assert got.peak is None
    assert got.ratio is None
    assert got.problem is not None
    assert "too little" in got.problem


def test_the_too_little_problem_says_how_far_out_from_the_frames_centre_the_wall_lies() -> (
    None
):
    # The wall points are stage coordinates and the frames sit far from the stage's origin
    # (a plate's well is thousands of µm out): the operator reads how far out of the frame's
    # centre the wall lies, here 36 µm the other way, never the wall's stage coordinate.
    origin, origin_matrix, _, target, target_matrix, _ = _scene(wall_target_um=-36.0)
    centre = (3000.0, 0.0)
    wall = _wall_points("-X", -36.0)
    wall[:, 0] += centre[0]

    got = texture_shift(
        origin,
        origin_matrix,
        centre,
        target,
        target_matrix,
        centre,
        side="-X",
        target_wall_um=wall,
        search_um=60.0,
    )

    assert got.shift_xy_um is None
    assert got.problem is not None
    assert "too little" in got.problem
    assert "saw -36 µm out" in got.problem
    assert "3036" not in got.problem


def test_the_wall_left_in_the_template_does_not_tell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # With no margin the template holds the wall's edge, which the two objectives see apart
    # and which wins the match along its own length: the ratio falls to about 1.
    monkeypatch.setattr(texture_module, "TEXTURE_MARGIN_UM", 0.0)

    got = _texture(_scene())

    assert got.shift_xy_um is None
    assert got.problem is not None
    assert "does not tell" in got.problem


def test_a_finer_origin_is_refused_before_anything_is_sampled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m3 §34.10 D25: the 40x as origin and the 10x as target. The target's texture cannot be
    # looked for in a frame a quarter as wide, and saying so costs no warp.
    origin, origin_matrix, origin_at, target, target_matrix, target_at = _scene()

    def _never(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("sampled a frame")

    monkeypatch.setattr(texture_module, "_on_grid", _never)

    got = texture_shift(
        target,
        target_matrix,
        target_at,
        origin,
        origin_matrix,
        origin_at,
        side="-X",
        target_wall_um=_wall_points("-X", WALL_TARGET_UM),
        search_um=60.0,
    )

    assert got.shift_xy_um is None
    assert got.ratio is None
    assert got.problem == (
        "the origin's pixel (0.25 µm) is finer than the target's (1 µm), so the "
        "target's texture cannot be looked for in the origin's frame: give the "
        "objective of the lower magnification as origin"
    )


def test_an_origin_a_percent_finer_than_the_target_is_measured() -> None:
    # Two objectives of one magnification: their calibrations differ by a percent or two, and
    # the origin's pixel a little under the target's is no refusal.
    shift = (3.0, -4.0)
    wall_um = 500.0
    origin_matrix = _matrix(0.495, 0.0, mirrored=True)
    target_matrix = _matrix(0.5, 2.0, mirrored=True)
    frames = [
        _render(
            _dots(1),
            matrix,
            (0.0, 0.0),
            moved_um=moved,
            side="-X",
            wall_um=wall_um,
            seed=seed,
        )
        for matrix, moved, seed in (
            (origin_matrix, (0.0, 0.0), 11),
            (target_matrix, shift, 12),
        )
    ]

    got = texture_shift(
        frames[0],
        origin_matrix,
        (0.0, 0.0),
        frames[1],
        target_matrix,
        (0.0, 0.0),
        side="-X",
        target_wall_um=_wall_points("-X", wall_um),
        search_um=20.0,
    )

    assert got.problem is None, got.problem
    assert got.shift_xy_um == pytest.approx(shift, abs=0.1)


def test_the_finest_origin_taken_is_095_of_the_targets_pixel() -> None:
    assert finer_origin(0.95, 1.0) is None
    for origin_px_um in (0.949, math.nan):
        problem = finer_origin(origin_px_um, 1.0)
        assert problem is not None
        assert "is finer than the target's" in problem
    assert finer_origin(1.0, math.nan) is not None


def test_a_detail_only_the_target_resolves_does_not_move_the_shift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m3 §34.10 D26: a grating of 0.95 µm, 600 counts, in the target's frame only. The target is
    # sampled at the origin's 1 µm: without D13's smoothing the grating aliases into the band
    # the two frames are matched in.
    origin, origin_matrix, origin_at, target, target_matrix, target_at = _scene()
    (m00, m01), (m10, m11) = target_matrix
    cols, rows = np.meshgrid(np.arange(SHAPE[1]), np.arange(SHAPE[0]))
    d_col = cols - (SHAPE[1] - 1) / 2.0
    d_row = rows - (SHAPE[0] - 1) / 2.0
    # The grating is part of the content: it moves with it, by the shift.
    x = target_at[0] + m00 * d_col + m01 * d_row - SHIFT_UM[0]
    y = target_at[1] + m10 * d_col + m11 * d_row - SHIFT_UM[1]
    grating = 600.0 * np.cos(2.0 * np.pi * x / 0.95) * np.cos(2.0 * np.pi * y / 0.95)
    scene = (
        origin,
        origin_matrix,
        origin_at,
        target + grating,
        target_matrix,
        target_at,
    )

    got = _texture(scene)

    assert got.problem is None, got.problem
    assert got.shift_xy_um == pytest.approx(SHIFT_UM, abs=0.5)
    assert got.ratio is not None
    assert got.ratio >= 2.0

    # What the smoothing is for: the same scene sampled without it tells nothing.
    monkeypatch.setattr(texture_module, "_smoothed", lambda pixels, *args: pixels)
    unsmoothed = _texture(scene)

    assert unsmoothed.shift_xy_um is None
    assert unsmoothed.problem is not None
    assert "does not tell" in unsmoothed.problem


@pytest.mark.parametrize("side", ["+X", "-X", "+Y", "-Y"])
def test_every_side_gives_the_shift(side: WallSide) -> None:
    # The same scene with its walls drawn on each side in turn: the side only says which
    # lines of the target's grid lie inside the wall, and the shift is the same on all four
    # (the lines are columns for an X side and rows for a Y side).
    got = _texture(_scene(side=side), side=side)

    assert got.problem is None, got.problem
    assert got.shift_xy_um is not None
    assert got.shift_xy_um == pytest.approx(SHIFT_UM, abs=0.5)


def test_a_frame_that_is_not_2d_or_a_matrix_that_cannot_be_inverted_is_refused() -> (
    None
):
    scene = _scene()
    origin, origin_matrix, origin_at, target, target_matrix, target_at = scene
    wall = _wall_points("-X", WALL_TARGET_UM)

    def run(**changed: Any) -> TextureShift:
        given: dict[str, Any] = {
            "origin_frame": origin,
            "origin_matrix": origin_matrix,
            "origin_xy_um": origin_at,
            "target_frame": target,
            "target_matrix": target_matrix,
            "target_xy_um": target_at,
            "side": "-X",
            "target_wall_um": wall,
            "search_um": 60.0,
        }
        given.update(changed)
        return texture_shift(**given)

    with pytest.raises(ValueError, match="2-D"):
        run(origin_frame=origin[0])
    with pytest.raises(ValueError, match="2-D"):
        run(target_frame=np.zeros((4, 4, 3)))
    with pytest.raises(ValueError, match="cannot be inverted"):
        run(target_matrix=((0.25, 0.5), (0.5, 1.0)))
    with pytest.raises(ValueError, match="cannot be inverted"):
        run(origin_matrix=((math.nan, 0.0), (0.0, 1.0)))
    with pytest.raises(ValueError, match="not a finite number"):
        run(origin_frame=np.where(origin > 0, math.nan, origin))
    with pytest.raises(ValueError, match="readback"):
        run(target_xy_um=(math.nan, 0.0))
    with pytest.raises(ValueError, match="wall points"):
        run(target_wall_um=np.zeros((0, 2)))
    with pytest.raises(ValueError, match="wall points"):
        run(target_wall_um=np.zeros((5, 3)))
    for bad in (0.0, -5.0, math.nan, math.inf):
        with pytest.raises(ValueError, match="search_um"):
            run(search_um=bad)


def test_a_search_that_leaves_no_second_match_says_so() -> None:
    # A wall far outside the grid keeps the whole grid as the template, and a search of 3 µm
    # then has 7 x 7 placements, all inside the exclusion square around the best: nothing to
    # compare it with.
    got = _texture(_scene(), search_um=3.0, wall_um=500.0)

    assert got.shift_xy_um is None
    assert got.problem is not None
    assert "no second match" in got.problem


def test_an_origin_frame_that_cannot_hold_the_template_gives_no_shift() -> None:
    # The origin's frame cut to 64 x 64 µm about its centre; the target's template is over
    # 80 µm across: every placement leaves the frame, and a window that holds pixels the
    # frame does not have is no candidate (it would be matched on the median that fills them).
    origin, origin_matrix, origin_at, target, target_matrix, target_at = _scene()

    got = texture_shift(
        origin[224:288, 224:288],
        origin_matrix,
        origin_at,
        target,
        target_matrix,
        target_at,
        side="-X",
        target_wall_um=_wall_points("-X", WALL_TARGET_UM),
        search_um=60.0,
    )

    assert got.shift_xy_um is None
    assert got.problem is not None
    assert "holds no placement" in got.problem


def test_a_window_with_pixels_outside_the_frame_is_counted_by_the_integral_image() -> (
    None
):
    rng = np.random.default_rng(7)
    unusable = rng.random((23, 31)) < 0.1

    counts = texture_module._windows_with_nan(unusable, 5, 7)

    assert counts.shape == (23 - 5 + 1, 31 - 7 + 1)
    for row in range(counts.shape[0]):
        for col in range(counts.shape[1]):
            assert counts[row, col] == int(
                np.count_nonzero(unusable[row : row + 5, col : col + 7])
            )


# ------------------------------------------------------ session 10's frames (committed)


def _load(name: str) -> npt.NDArray[np.uint16]:
    data = lzma.decompress((DATA / name).read_bytes())
    frame: npt.NDArray[np.uint16] = np.load(io.BytesIO(data), allow_pickle=False)
    return frame


def _session10() -> list[dict[str, Any]]:
    described: dict[str, Any] = json.loads(
        (DATA / "frames.json").read_text(encoding="utf-8")
    )
    assert tuple(described["expected_xy_um"]) == EXPECTED_SESSION10
    edges: list[dict[str, Any]] = described["edges"]
    return edges


def _matrix_of(entry: dict[str, Any]) -> Matrix2:
    (m00, m01), (m10, m11) = entry["matrix_um_per_px"]
    return ((m00, m01), (m10, m11))


def test_session_10s_frames_give_the_shift_the_droplets_give() -> None:
    # The walls of these frames gave (-48.1, +51.2) µm; the droplets of the same frames put
    # the shift at (+17, -38) µm (#1049). Each edge alone, the two together.
    found: list[tuple[float, float]] = []
    for edge in _session10():
        origin, target = edge["origin"], edge["target"]
        side: WallSide = edge["side"]
        target_frame = _load(target["file"])
        edge_found = find_wall(
            target_frame, outward_xy=OUTWARD[side], matrix=_matrix_of(target)
        )
        assert edge_found is not None, f"no wall in the {side} target frame"
        wall = wall_points_um(
            edge_found.points_px,
            *target["readback_xy_um"],
            matrix=_matrix_of(target),
            image_shape_px=target_frame.shape,
        )

        got = texture_shift(
            _load(origin["file"]),
            _matrix_of(origin),
            tuple(origin["readback_xy_um"]),
            target_frame,
            _matrix_of(target),
            tuple(target["readback_xy_um"]),
            side=side,
            target_wall_um=wall,
            search_um=60.0,
        )

        assert got.problem is None, f"{side}: {got.problem}"
        assert got.shift_xy_um is not None
        assert got.shift_xy_um == pytest.approx(EXPECTED_SESSION10, abs=5.0), side
        assert got.ratio is not None
        assert got.ratio > 2.0, side
        found.append(got.shift_xy_um)

    assert math.dist(found[0], found[1]) < 5.0
    mean = (
        (found[0][0] + found[1][0]) / 2.0,
        (found[0][1] + found[1][1]) / 2.0,
    )
    assert mean == pytest.approx(EXPECTED_SESSION10, abs=5.0)


def test_session_10s_walls_alone_give_a_shift_50_um_off() -> None:
    # The full frames are private (4 MB each, an old plate's glass): without them this test
    # says so and skips, as the session 8 ones do. With them it shows what the walls gave.
    folder = SESSION10 / "objective-shift" / "63a13727ffd1"
    run = SESSION10 / "run.json"
    if not run.is_file():
        pytest.skip(
            "the frames of session 10 are private and not in this checkout: "
            f"{run} is absent (set SMC_SESSION10_DIR)"
        )
    record = json.loads(run.read_text(encoding="utf-8"))
    document = record["stages"]
    result = document["objective-shift"]["result"]
    matrices: dict[str, Matrix2] = {}
    for role, source in (
        ("origin", run),
        ("target", SESSION10 / "calibrations" / "position-3.json"),
    ):
        calibration = json.loads(source.read_text(encoding="utf-8"))
        (m00, m01), (m10, m11) = calibration["stages"]["camera-calibration"]["result"][
            "matrix_um_per_px"
        ]
        matrices[role] = ((m00, m01), (m10, m11))
    points: dict[str, list[npt.NDArray[np.float64]]] = {"origin": [], "target": []}
    for edge in result["wells"][0]["edges"]:
        side: WallSide = edge["side"]
        for role in ("origin", "target"):
            path = folder / role / edge[role]["file"]
            frame = tifffile.imread(path)
            found = find_wall(frame, outward_xy=OUTWARD[side], matrix=matrices[role])
            assert found is not None
            points[role].append(
                wall_points_um(
                    found.points_px,
                    edge[role]["x_um"],
                    edge[role]["y_um"],
                    matrix=matrices[role],
                    image_shape_px=frame.shape,
                )
            )

    fit = fit_two_centres(
        np.vstack(points["origin"]),
        np.vstack(points["target"]),
        start_xy_um=(10096.0, -9970.0),
        start_radius_um=7750.0,
    )

    walls = (
        fit.target_xy_um[0] - fit.origin_xy_um[0],
        fit.target_xy_um[1] - fit.origin_xy_um[1],
    )
    assert math.dist(walls, EXPECTED_SESSION10) >= 50.0, walls
