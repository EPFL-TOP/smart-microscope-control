"""``smc.ui.shift_overlay``: the record of ``objective-shift`` as a picture and its words (m5 §37, #1056).

No page and no stand. The record is built by hand with the frames of ``test_objective_shift_texture``'s
synthetic scene written as TIFFs in a run folder, the way the plugin keeps them, and every
expected value (a colour, a corner of the screen, a sentence) is written out here, never read
back from the code under test (FM-124).
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import tifffile
from test_objective_shift_texture import (
    ORIGIN_MATRIX,
    SHIFT_UM,
    TARGET_MATRIX,
    _scene,
)

from smc.plugins.objective_shift.texture import EdgeOverlay, edge_overlay
from smc.plugins.slots import (
    EdgeTexture,
    ObjectiveShiftResult,
    ShiftEdge,
    ShiftWell,
    WallFrame,
    WallSide,
)
from smc.ui.plate_drawing import MapFlips
from smc.ui.shift_overlay import (
    NEUTRAL_GREY,
    SHIFT_APPLIED,
    SHIFT_SWITCH,
    STRETCH_PERCENTILES,
    EdgeChoice,
    colour_overlay,
    default_edge,
    draw_edge,
    edge_choices,
    legend_of,
    read_edge_frame,
    wall_on_screen,
)

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
FOLDER = "objective-shift/0123456789ab"
NOFLIP = MapFlips()
FLIPS = [MapFlips(), MapFlips(x=True), MapFlips(y=True), MapFlips(True, True)]


# ------------------------------------------------------------------------ a hand-made overlay


def _overlay(
    origin: npt.NDArray[np.float64], target: npt.NDArray[np.float64]
) -> EdgeOverlay:
    return EdgeOverlay(
        origin=origin,
        target=target,
        step_um=1.0,
        centre_xy_um=(0.0, 0.0),
        shift_xy_um=(0.0, 0.0),
    )


def test_the_origin_is_magenta_the_target_green_and_agreement_is_grey() -> None:
    hi, lo = 7.0, -3.0
    # grid row 0 is the lowest Y; (0, 0) only the origin is bright, (0, 1) only the target.
    origin = np.array([[hi, lo], [hi, lo]])
    target = np.array([[lo, hi], [hi, lo]])

    picture = colour_overlay(_overlay(origin, target), NOFLIP)

    assert picture.dtype == np.uint8
    assert picture.shape == (2, 2, 3)
    # +Y up: the grid's row 1 is the picture's top row.
    assert picture[0, 0].tolist() == [255, 255, 255]  # both bright: white
    assert picture[0, 1].tolist() == [0, 0, 0]  # both dark: black
    assert picture[1, 0].tolist() == [255, 0, 255]  # the origin alone: magenta
    assert picture[1, 1].tolist() == [0, 255, 0]  # the target alone: green


def test_a_pixel_that_is_nan_in_either_grid_is_neutral_grey() -> None:
    rng = np.random.default_rng(3)
    origin = rng.normal(size=(6, 7))
    target = rng.normal(size=(6, 7))
    origin[1, 2] = np.nan
    target[4, 5] = np.nan
    both = (3, 3)
    origin[both] = target[both] = np.nan

    picture = colour_overlay(_overlay(origin, target), NOFLIP)

    assert NEUTRAL_GREY == 128
    # The picture is turned +Y up: grid row r is picture row 5 - r.
    for row, col in ((1, 2), (4, 5), (3, 3)):
        assert picture[5 - row, col].tolist() == [128, 128, 128], (row, col)
    # No other pixel is the neutral grey of three equal channels by being a hole.
    holes = {(5 - 1, 2), (5 - 4, 5), (5 - 3, 3)}
    for row in range(6):
        for col in range(7):
            if (row, col) in holes:
                continue
            r, _g, b = picture[row, col]
            assert r == b  # magenta, green and the greys all have R equal to B


def test_each_grid_is_stretched_on_its_own_percentiles() -> None:
    rng = np.random.default_rng(5)
    origin = rng.normal(size=(40, 40))
    target = rng.normal(size=(40, 40))

    plain = colour_overlay(_overlay(origin, target), NOFLIP)
    # The origin's values times 1000 and an offset: another contrast mode, the same picture.
    other_mode = colour_overlay(_overlay(origin * 1000.0 + 5000.0, target), NOFLIP)
    # And the target's: a stretch shared by the two would not give the same picture.
    other_target = colour_overlay(_overlay(origin, target * 0.001 - 2.0), NOFLIP)

    assert np.array_equal(plain, other_mode)
    assert np.array_equal(plain, other_target)
    # 2 % of the pixels lie under the 2nd percentile and 2 % over the 98th: clipped.
    assert STRETCH_PERCENTILES == (2.0, 98.0)
    for channel in (0, 1):
        assert float(np.mean(plain[..., channel] == 255)) >= 0.019
        assert float(np.mean(plain[..., channel] == 0)) >= 0.019
    assert int(plain.min()) == 0
    assert int(plain.max()) == 255


def test_a_grid_that_is_flat_or_holds_nothing_is_mid_grey_and_never_a_warning() -> None:
    flat = np.full((4, 4), 2.0)
    texture = np.arange(16.0).reshape(4, 4)

    flat_origin = colour_overlay(_overlay(flat, texture), NOFLIP)
    nothing = colour_overlay(
        _overlay(np.full((4, 4), np.nan), np.full((4, 4), np.nan)), NOFLIP
    )

    assert set(flat_origin[..., 0].ravel().tolist()) == {128}
    assert set(nothing.ravel().tolist()) == {128}


def test_the_picture_is_faced_as_the_well_is_for_each_flip() -> None:
    # FM-73: a marker at a corner whose stage X and Y differ (the lowest X, the highest Y), on
    # a grid that is not square, so that an axis put on the other one fails.
    rows, columns = 6, 8
    origin = np.zeros((rows, columns))
    origin[rows - 1, 0] = (
        1.0  # the grid's last row is the highest Y, column 0 the lowest X
    )
    target = origin.copy()
    expected = {
        (False, False): (0, 0),  # +Y up, +X right: the corner is top left
        (True, False): (0, columns - 1),  # X drawn backwards: top right
        (False, True): (rows - 1, 0),  # Y drawn backwards: bottom left
        (True, True): (rows - 1, columns - 1),
    }
    for flips in FLIPS:
        picture = colour_overlay(_overlay(origin, target), flips)

        assert picture.shape == (rows, columns, 3)
        white = np.argwhere((picture == 255).all(axis=2))
        assert white.tolist() == [list(expected[(flips.x, flips.y)])], flips
        assert picture.flags["C_CONTIGUOUS"]


def test_the_wall_is_named_on_its_side_of_the_screen_under_each_flip() -> None:
    table: dict[tuple[WallSide, bool, bool], str] = {
        ("+Y", False, False): "top",
        ("-Y", False, False): "bottom",
        ("+X", False, False): "right",
        ("-X", False, False): "left",
        ("+Y", False, True): "bottom",
        ("-Y", False, True): "top",
        ("+X", False, True): "right",
        ("-X", False, True): "left",
        ("+Y", True, False): "top",
        ("-Y", True, False): "bottom",
        ("+X", True, False): "left",
        ("-X", True, False): "right",
        ("+Y", True, True): "bottom",
        ("-Y", True, True): "top",
        ("+X", True, True): "left",
        ("-X", True, True): "right",
    }
    for (side, flip_x, flip_y), where in table.items():
        assert wall_on_screen(side, MapFlips(x=flip_x, y=flip_y)) == where, (
            side,
            flip_x,
            flip_y,
        )


def test_the_texts_the_page_offers_are_the_designs() -> None:
    assert SHIFT_SWITCH == ("The fields", "The shift")
    assert SHIFT_APPLIED == ("With the shift", "Without the shift")


# ----------------------------------------------------------------------------- a record


def _u16(frame: npt.NDArray[np.float64]) -> npt.NDArray[np.uint16]:
    return np.clip(frame, 0, 65535).astype(np.uint16)


def _write(run_dir: Path, role: str, name: str, pixels: npt.NDArray[Any]) -> None:
    path = run_dir / FOLDER / role / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tifffile.imwrite(path, pixels)


def _frame(side: WallSide, at: tuple[float, float], name: str) -> WallFrame:
    return WallFrame(
        side=side, x_um=at[0], y_um=at[1], n_points=10, frames=1, file=name, z_um=None
    )


def _edge(
    side: WallSide,
    *,
    shift: tuple[float, float] | None = SHIFT_UM,
    problem: str | None = None,
    texture_problem: str | None = None,
    origin_at: tuple[float, float] = (0.0, 0.0),
    target_at: tuple[float, float] = (0.0, 0.0),
    moved_um: float | None = 0.0,
    names: bool = True,
    texture: bool = True,
    frames: bool = True,
) -> ShiftEdge:
    name = f"B2_{side}.tif" if names else None
    return ShiftEdge(
        side=side,
        first="origin",
        origin=_frame(side, origin_at, name) if frames else None,  # type: ignore[arg-type]
        target=_frame(side, target_at, name) if frames else None,  # type: ignore[arg-type]
        moved_um=moved_um,
        problem=problem,
        texture=EdgeTexture(
            shift_xy_um=shift,
            peak=0.35 if shift is not None else None,
            ratio=2.7 if shift is not None else None,
            problem=texture_problem,
        )
        if texture
        else None,
    )


def _well(well: str, edges: tuple[ShiftEdge, ...]) -> ShiftWell:
    return ShiftWell(
        well=well,
        edges=edges,
        origin_centre_xy_um=None,
        target_centre_xy_um=None,
        radius_um=None,
        rms_um=None,
        shift_xy_um=SHIFT_UM,
        problem=None,
    )


def _record(
    wells: tuple[ShiftWell, ...],
    *,
    folder: str | None = FOLDER,
    matrices: bool = True,
) -> ObjectiveShiftResult:
    return ObjectiveShiftResult(
        origin=TEN,
        target=FORTY,
        wells=wells,
        shift_xy_um=SHIFT_UM,
        spread_um=None,
        max_spread_um=5.0,
        problem=None,
        profile_xy_um=None,
        calibration_origin="the run document",
        calibration_target="calibrations/position-1.json",
        frames=2 * sum(len(w.edges) for w in wells),
        folder=folder,
        elapsed_s=1.0,
        measured_from="texture",
        origin_matrix_um_per_px=ORIGIN_MATRIX if matrices else None,
        target_matrix_um_per_px=TARGET_MATRIX if matrices else None,
    )


@pytest.fixture(scope="module")
def frames() -> tuple[npt.NDArray[np.uint16], npt.NDArray[np.uint16]]:
    """The two frames of the synthetic scene of ``test_objective_shift_texture``, as the camera's 16-bit counts."""
    scene = _scene()
    return _u16(scene[0]), _u16(scene[3])


@pytest.fixture
def run_dir(
    tmp_path: Path, frames: tuple[npt.NDArray[np.uint16], npt.NDArray[np.uint16]]
) -> Path:
    """A run folder with the frames of the ``+Y`` and ``-X`` edges of B2, as ``objective-shift`` keeps them."""
    for side in ("+Y", "-X"):
        _write(tmp_path, "origin", f"B2_{side}.tif", frames[0])
        _write(tmp_path, "target", f"B2_{side}.tif", frames[1])
    return tmp_path


def _by_hand(
    frames: tuple[npt.NDArray[np.uint16], npt.NDArray[np.uint16]],
    flips: MapFlips,
    *,
    shift: tuple[float, float],
    origin_at: tuple[float, float] = (0.0, 0.0),
    target_at: tuple[float, float] = (0.0, 0.0),
    origin_matrix: Any = ORIGIN_MATRIX,
    target_matrix: Any = TARGET_MATRIX,
) -> npt.NDArray[np.uint8]:
    return colour_overlay(
        edge_overlay(
            frames[0],
            origin_matrix,
            origin_at,
            frames[1],
            target_matrix,
            target_at,
            shift_xy_um=shift,
        ),
        flips,
    )


def test_the_edge_choices_follow_the_records_order_and_say_the_shift_or_the_reason() -> (
    None
):
    record = _record(
        (
            _well(
                "B2",
                (
                    _edge("+Y", shift=None, texture_problem="too little of the well"),
                    _edge("-X", shift=SHIFT_UM),
                ),
            ),
            _well(
                "C3",
                (
                    _edge("+Y", shift=(16.04, -39.96)),
                    _edge("-X", problem="no wall found", texture=False, frames=False),
                ),
            ),
        )
    )

    choices = edge_choices(record, NOFLIP)

    assert choices == (
        EdgeChoice("B2", "+Y", "B2 +Y (wall at the top): no shift", False),
        EdgeChoice("B2", "-X", "B2 -X (wall at the left): +13.7, -21.3 um", True),
        EdgeChoice("C3", "+Y", "C3 +Y (wall at the top): +16.0, -40.0 um", True),
        EdgeChoice("C3", "-X", "C3 -X (wall at the left): not measured", False),
    )
    # The wall is named where the flips put it (FM-189), not where the side's letter says.
    flipped = edge_choices(record, MapFlips(x=True, y=True))
    assert [c.label for c in flipped][:2] == [
        "B2 +Y (wall at the bottom): no shift",
        "B2 -X (wall at the right): +13.7, -21.3 um",
    ]
    # The view opens on the first edge with a shift, else on the first, else on nothing.
    assert default_edge(choices) == choices[1]
    assert default_edge(choices[:1]) == choices[0]
    assert default_edge(()) is None


def test_the_edge_that_is_not_measured_says_so_whatever_frames_or_texture_it_holds() -> (
    None
):
    # D4: an edge with a problem, one frame missing, or no texture is "not measured".
    record = _record(
        (
            _well(
                "B2",
                (
                    _edge("+Y", frames=False, texture=False),
                    _edge("-X", texture=False),
                ),
            ),
        )
    )

    labels = [c.label for c in edge_choices(record, NOFLIP)]

    assert labels == [
        "B2 +Y (wall at the top): not measured",
        "B2 -X (wall at the left): not measured",
    ]


def test_each_frame_is_read_with_its_own_matrix_and_readback_from_the_record(
    run_dir: Path, frames: tuple[npt.NDArray[np.uint16], npt.NDArray[np.uint16]]
) -> None:
    # The two matrices differ (1.0 and 0.25 µm a pixel) and so do the two readbacks (40 µm
    # apart): the picture is the one `edge_overlay` makes of exactly these, and a record that
    # swapped either would draw another.
    origin_at, target_at = (30.0, 10.0), (70.0, 10.0)
    record = _record(
        (_well("B2", (_edge("+Y", origin_at=origin_at, target_at=target_at),)),)
    )

    drawn = draw_edge(
        record,
        run_dir,
        "B2",
        "+Y",
        applied=True,
        flips=NOFLIP,
        list_adds_xy_um=None,
    )

    expected = _by_hand(
        frames, NOFLIP, shift=SHIFT_UM, origin_at=origin_at, target_at=target_at
    )
    assert drawn.image is not None
    assert np.array_equal(drawn.image, expected)
    assert drawn.pixel_size_um == pytest.approx(1.0)  # the coarser of 1.0 and 0.25 µm
    swapped_readbacks = _by_hand(
        frames, NOFLIP, shift=SHIFT_UM, origin_at=target_at, target_at=origin_at
    )
    swapped_matrices = _by_hand(
        frames,
        NOFLIP,
        shift=SHIFT_UM,
        origin_at=origin_at,
        target_at=target_at,
        origin_matrix=TARGET_MATRIX,
        target_matrix=ORIGIN_MATRIX,
    )
    assert not np.array_equal(drawn.image, swapped_readbacks)
    assert not np.array_equal(drawn.image, swapped_matrices)


def test_an_edge_with_a_shift_is_drawn_with_it_and_without_it(
    run_dir: Path, frames: tuple[npt.NDArray[np.uint16], npt.NDArray[np.uint16]]
) -> None:
    record = _record((_well("B2", (_edge("-X"),)),))

    def draw(applied: bool) -> Any:
        return draw_edge(
            record,
            run_dir,
            "B2",
            "-X",
            applied=applied,
            flips=NOFLIP,
            list_adds_xy_um=None,
        )

    with_it, without_it = draw(True), draw(False)

    assert with_it.image is not None
    assert without_it.image is not None
    assert np.array_equal(with_it.image, _by_hand(frames, NOFLIP, shift=SHIFT_UM))
    assert np.array_equal(without_it.image, _by_hand(frames, NOFLIP, shift=(0.0, 0.0)))
    assert not np.array_equal(with_it.image, without_it.image)
    assert with_it.title == (
        f"B2, -X wall: {TEN} (magenta) and {FORTY} (green), "
        "shift (+13.7, -21.3) um applied"
    )
    assert without_it.title == (
        f"B2, -X wall: {TEN} (magenta) and {FORTY} (green), "
        "as the stage read them, no shift applied"
    )
    # The words are the edge's own, whichever way it is drawn.
    assert with_it.words == without_it.words
    assert with_it.words == (
        f"{FORTY} sees this edge (+13.7, -21.3) um from {TEN}: the best match is "
        "2.7 times the next (1.5 asked), correlation 0.35."
    )


def test_an_edge_that_gave_no_shift_is_drawn_unmoved_with_the_reason(
    run_dir: Path, frames: tuple[npt.NDArray[np.uint16], npt.NDArray[np.uint16]]
) -> None:
    reason = (
        "the texture does not tell: the best match is 1.10 times the next, 1.5 asked"
    )
    record = _record((_well("B2", (_edge("+Y", shift=None, texture_problem=reason),)),))

    for applied in (True, False):
        drawn = draw_edge(
            record,
            run_dir,
            "B2",
            "+Y",
            applied=applied,
            flips=NOFLIP,
            list_adds_xy_um=(1.0, 2.0),
        )

        assert drawn.image is not None
        assert np.array_equal(drawn.image, _by_hand(frames, NOFLIP, shift=(0.0, 0.0)))
        assert drawn.words == (
            f"This edge gave no shift: {reason}. Its two frames are shown as the stage "
            "read them."
        )
        assert drawn.title.endswith("as the stage read them, no shift applied")


def test_an_edge_not_measured_draws_nothing_and_says_its_problem(
    run_dir: Path,
) -> None:
    problem = "no wall found at the +Y side of B2 within 60 um"
    record = _record(
        (
            _well(
                "B2",
                (
                    _edge("+Y", problem=problem, shift=None, texture=False),
                    _edge("-X", frames=False, texture=False),
                    _edge("+X", texture=False),
                ),
            ),
        )
    )

    said = {}
    for side in ("+Y", "-X", "+X"):
        drawn = draw_edge(
            record,
            run_dir,
            "B2",
            side,  # type: ignore[arg-type]
            applied=True,
            flips=NOFLIP,
            list_adds_xy_um=None,
        )
        assert drawn.image is None
        assert drawn.title == f"B2, {side} wall: nothing to overlay"
        said[side] = drawn.words

    assert said["+Y"] == f"This edge was not measured: {problem}."
    assert said["-X"] == (
        "This edge was not measured: one of the two objectives found no wall to image."
    )
    assert said["+X"] == (
        "This edge was not measured: the edge holds no texture measure."
    )


def test_a_run_that_kept_no_frames_says_so(run_dir: Path) -> None:
    expected = (
        "This run did not keep the frames of this edge: there is nothing to overlay."
    )
    no_folder = _record((_well("B2", (_edge("+Y"),)),), folder=None)
    no_file = _record((_well("B2", (_edge("+Y", names=False),)),))

    for record in (no_folder, no_file):
        drawn = draw_edge(
            record,
            run_dir,
            "B2",
            "+Y",
            applied=True,
            flips=NOFLIP,
            list_adds_xy_um=None,
        )

        assert drawn.image is None
        assert drawn.words == expected


def test_a_frame_that_cannot_be_read_says_the_systems_words_without_a_path(
    run_dir: Path,
) -> None:
    # FM-50: the sentence is pasted into reports; a path of this PC is not in it.
    (run_dir / FOLDER / "target" / "B2_+Y.tif").unlink()
    (run_dir / FOLDER / "origin" / "B2_-X.tif").write_bytes(b"this is not a tiff file")
    record = _record((_well("B2", (_edge("+Y"), _edge("-X"))),))

    for side in ("+Y", "-X"):
        drawn = draw_edge(
            record,
            run_dir,
            "B2",
            side,  # type: ignore[arg-type]
            applied=True,
            flips=NOFLIP,
            list_adds_xy_um=None,
        )

        assert drawn.image is None
        assert drawn.words.startswith("The frames of this edge could not be read: ")
        assert drawn.words.endswith(".")
        assert str(run_dir) not in drawn.words
        assert str(run_dir.resolve()) not in drawn.words
        assert "B2_" not in drawn.words  # not even the file's name


def test_a_frame_that_another_program_holds_for_a_moment_is_read_on_a_later_try(
    run_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-24: antivirus or an indexer refuses a read, on Windows, for a moment: four refusals and
    # the fifth try reads the frame; five refusals are the edge's words, with no path.
    real = tifffile.imread
    refusals = {"left": 4, "tried": 0}

    def held(path: Any, *args: Any, **kwargs: Any) -> Any:
        refusals["tried"] += 1
        if refusals["left"] > 0:
            refusals["left"] -= 1
            raise PermissionError(13, "Permission denied")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(tifffile, "imread", held)
    frame = _frame("+Y", (0.0, 0.0), "B2_+Y.tif")

    pixels = read_edge_frame(run_dir, FOLDER, "origin", frame)

    assert pixels.ndim == 2
    assert refusals["tried"] == 5

    refusals.update(left=5, tried=0)
    record = _record((_well("B2", (_edge("+Y"),)),))
    drawn = draw_edge(
        record, run_dir, "B2", "+Y", applied=True, flips=NOFLIP, list_adds_xy_um=None
    )
    assert refusals["tried"] == 5
    assert drawn.image is None
    assert drawn.words.startswith("The frames of this edge could not be read: ")
    assert str(run_dir) not in drawn.words


def test_a_record_the_overlay_refuses_is_the_edges_words_and_never_an_exception(
    run_dir: Path,
) -> None:
    # FM-125: a record is data. A singular matrix and a frame with a value that is not a number
    # make `edge_overlay` raise `ValueError`; `draw_edge` says it as the edge's words (D6), without
    # a path of this PC, and the page's draw does not end in "the choice view failed".
    record = _record((_well("B2", (_edge("+Y"), _edge("-X"))),))
    singular = record.model_copy(
        update={"origin_matrix_um_per_px": ((1.0, 2.0), (2.0, 4.0))}
    )
    holes = np.full((64, 64), 1000.0, dtype=np.float32)
    holes[3, 3] = np.nan
    _write(run_dir, "target", "B2_-X.tif", holes)

    for drawn, what in (
        (
            draw_edge(
                singular,
                run_dir,
                "B2",
                "+Y",
                applied=True,
                flips=NOFLIP,
                list_adds_xy_um=None,
            ),
            "cannot be inverted",
        ),
        (
            draw_edge(
                record,
                run_dir,
                "B2",
                "-X",
                applied=True,
                flips=NOFLIP,
                list_adds_xy_um=None,
            ),
            "not a finite number",
        ),
    ):
        assert drawn.image is None
        assert drawn.title.endswith(": nothing to overlay")
        assert drawn.words.startswith("The frames of this edge could not be read: ")
        assert what in drawn.words
        assert str(run_dir) not in drawn.words
        assert str(run_dir.resolve()) not in drawn.words


def test_a_frame_that_is_not_a_2d_picture_is_refused_with_its_shape(
    run_dir: Path,
) -> None:
    _write(run_dir, "target", "B2_+Y.tif", np.zeros((5, 6, 3), dtype=np.uint8))
    frame = _frame("+Y", (0.0, 0.0), "B2_+Y.tif")

    with pytest.raises(ValueError, match=r"not a 2-D picture.*\(5, 6, 3\)"):
        read_edge_frame(run_dir, FOLDER, "target", frame)
    record = _record((_well("B2", (_edge("+Y"),)),))
    drawn = draw_edge(
        record, run_dir, "B2", "+Y", applied=True, flips=NOFLIP, list_adds_xy_um=None
    )
    assert drawn.image is None
    assert "not a 2-D picture" in drawn.words


def test_a_record_that_names_a_windows_device_as_a_frame_is_words_and_not_a_read(
    run_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-125, FM-24: on Windows, opening `COM3.tif` waits on a serial port and `CON` on the
    # console, so the view would hang. The name is refused before anything is opened.
    opened: list[object] = []
    monkeypatch.setattr(
        tifffile, "imread", lambda *args, **kwargs: opened.append(args) or None
    )
    edge = _record((_well("B2", (_edge("+Y"),)),)).wells[0].edges[0]
    assert edge.origin is not None
    for name in ("COM3.tif", "CON"):
        origin = edge.origin.model_copy(update={"file": name})
        crafted = _record((_well("B2", (edge.model_copy(update={"origin": origin}),)),))

        drawn = draw_edge(
            crafted,
            run_dir,
            "B2",
            "+Y",
            applied=True,
            flips=NOFLIP,
            list_adds_xy_um=None,
        )

        assert drawn.image is None
        assert drawn.words.startswith("The frames of this edge could not be read: ")
        assert "names a Windows device" in drawn.words
    assert opened == []


def test_a_frame_name_that_leaves_the_run_folder_is_refused(
    run_dir: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    # FM-125: the record's file name is data. A valid picture waits outside the folder at
    # every place the name could reach; none of them is read.
    outside = tmp_path_factory.mktemp("outside")
    secret = outside / "secret.tif"
    tifffile.imwrite(secret, np.zeros((64, 64), dtype=np.uint16))
    relative = Path(os.path.relpath(secret, run_dir / FOLDER / "origin")).as_posix()
    record_dotdot = _record(
        (_well("B2", (_edge("+Y"),)),),
    )
    edge = record_dotdot.wells[0].edges[0]
    assert edge.origin is not None
    for name in (relative, secret.as_posix(), "..\\..\\secret.tif"):
        origin = edge.origin.model_copy(update={"file": name})
        crafted = _record((_well("B2", (edge.model_copy(update={"origin": origin}),)),))

        drawn = draw_edge(
            crafted,
            run_dir,
            "B2",
            "+Y",
            applied=True,
            flips=NOFLIP,
            list_adds_xy_um=None,
        )

        assert drawn.image is None, name
        assert drawn.words.startswith("The frames of this edge could not be read: ")
        assert str(outside) not in drawn.words
    # And a folder of the record that leaves it, with a good file name.
    escaping = _record((_well("B2", (_edge("+Y"),)),), folder="../outside")
    drawn = draw_edge(
        escaping,
        run_dir,
        "B2",
        "+Y",
        applied=True,
        flips=NOFLIP,
        list_adds_xy_um=None,
    )
    assert drawn.image is None
    assert "could not be read" in drawn.words


def test_a_record_without_matrices_says_it_cannot_be_drawn(run_dir: Path) -> None:
    expected = (
        "This record did not keep the two objectives' calibrations (an older smc "
        "measured it): run objective-shift again to see its frames overlaid."
    )
    record = _record(
        (
            _well(
                "B2",
                (_edge("+Y"), _edge("-X", problem="no wall", texture=False)),
            ),
        ),
        matrices=False,
    )

    for side in ("+Y", "-X"):
        drawn = draw_edge(
            record,
            run_dir,
            "B2",
            side,  # type: ignore[arg-type]
            applied=True,
            flips=NOFLIP,
            list_adds_xy_um=None,
        )

        assert drawn.image is None
        assert drawn.words == expected  # for every edge, measured or not
    # One of the two matrices is as good as none.
    only_one = record.model_copy(update={"origin_matrix_um_per_px": ORIGIN_MATRIX})
    drawn = draw_edge(
        only_one, run_dir, "B2", "+Y", applied=True, flips=NOFLIP, list_adds_xy_um=None
    )
    assert drawn.image is None
    assert drawn.words == expected


def test_a_shift_that_leaves_no_common_region_says_so(run_dir: Path) -> None:
    # A shift of 2 mm: the target's field (128 µm) is nowhere near the origin's grid.
    record = _record(
        (_well("B2", (_edge("+Y", shift=(2000.0, 0.0)),)),),
    )

    drawn = draw_edge(
        record, run_dir, "B2", "+Y", applied=True, flips=NOFLIP, list_adds_xy_um=None
    )

    assert drawn.image is not None
    assert set(drawn.image.ravel().tolist()) == {NEUTRAL_GREY}
    assert drawn.words.startswith(
        "With this shift the two frames hold no region in common. "
    )
    # Without the shift the same edge has a region.
    unmoved = draw_edge(
        record, run_dir, "B2", "+Y", applied=False, flips=NOFLIP, list_adds_xy_um=None
    )
    assert unmoved.image is not None
    assert len(set(unmoved.image.ravel().tolist())) > 1
    assert "no region in common" not in unmoved.words


def test_the_words_say_the_walk_and_the_distance_from_the_lists_shift(
    run_dir: Path,
) -> None:
    def words(moved: float | None, list_adds: tuple[float, float] | None) -> str:
        record = _record((_well("B2", (_edge("+Y", moved_um=moved),)),))
        return draw_edge(
            record,
            run_dir,
            "B2",
            "+Y",
            applied=True,
            flips=NOFLIP,
            list_adds_xy_um=list_adds,
        ).words

    base = (
        f"{FORTY} sees this edge (+13.7, -21.3) um from {TEN}: the best match is 2.7 "
        "times the next (1.5 asked), correlation 0.35."
    )
    assert words(0.0, None) == base
    assert words(None, None) == base
    assert words(0.99, None) == base
    assert words(1.0, None) == base + " The stage moved 1.0 um between the two frames."
    assert words(12.34, None).endswith(
        " The stage moved 12.3 um between the two frames."
    )
    # (14.0, -20.0) lies sqrt(0.3**2 + 1.3**2) = 1.334 um from (13.7, -21.3).
    assert words(0.0, (14.0, -20.0)) == (
        base + " The list adds (+14.0, -20.0) um, 1.3 um from this edge's."
    )
    assert math.isclose(math.dist(SHIFT_UM, (14.0, -20.0)), 1.334, abs_tol=0.001)
    both = words(5.0, (-0.0, 0.0))
    assert both == (
        base
        + " The stage moved 5.0 um between the two frames."
        + " The list adds (+0.0, +0.0) um, 25.3 um from this edge's."
    )


def test_an_edge_the_record_does_not_hold_is_a_line_and_not_an_exception(
    run_dir: Path,
) -> None:
    record = _record((_well("B2", (_edge("+Y"),)),))

    for well, side in (("B2", "-Y"), ("Z9", "+Y")):
        drawn = draw_edge(
            record,
            run_dir,
            well,
            side,  # type: ignore[arg-type]
            applied=True,
            flips=NOFLIP,
            list_adds_xy_um=None,
        )

        assert drawn.image is None
        assert drawn.words == f"The record holds no {side} edge of {well}."


def test_the_picture_is_faced_as_the_well_is_in_a_drawn_edge(
    run_dir: Path, frames: tuple[npt.NDArray[np.uint16], npt.NDArray[np.uint16]]
) -> None:
    record = _record((_well("B2", (_edge("+Y"),)),))
    for flips in FLIPS:
        drawn = draw_edge(
            record,
            run_dir,
            "B2",
            "+Y",
            applied=True,
            flips=flips,
            list_adds_xy_um=None,
        )

        assert drawn.image is not None
        assert np.array_equal(drawn.image, _by_hand(frames, flips, shift=SHIFT_UM))
    # The four are four different pictures: a flip that did nothing would repeat one.
    pictures = [
        draw_edge(
            record,
            run_dir,
            "B2",
            "+Y",
            applied=True,
            flips=flips,
            list_adds_xy_um=None,
        ).image
        for flips in FLIPS
    ]
    for i in range(4):
        for j in range(i + 1, 4):
            assert not np.array_equal(pictures[i], pictures[j]), (i, j)


def test_the_legend_names_the_two_objectives() -> None:
    record = _record((_well("B2", (_edge("+Y"),)),))

    legend = legend_of(record)

    assert legend.startswith(f"Magenta: what {TEN} sees. Green: what {FORTY} sees. ")
    assert "read the picture inside the well, away from the wall" in legend
    assert legend.endswith("Shown: the texture the shift was measured on.")


def test_the_texts_are_ascii() -> None:
    # FM-20: a text of the page reaches a console and a report as typed.
    import smc.ui.shift_overlay as module

    for name in dir(module):
        value = getattr(module, name)
        if name.startswith("SHIFT_") and isinstance(value, str):
            assert value.isascii(), name
        if name.startswith("SHIFT_") and isinstance(value, tuple):
            assert all(text.isascii() for text in value), name


def test_the_module_imports_no_panel_and_no_hardware() -> None:
    code = (
        "import sys\n"
        "for name in ('panel', 'bokeh', 'pymmcore_plus', 'pymmcore'):\n"
        "    sys.modules[name] = None\n"
        "import smc.ui.shift_overlay\n"
    )

    # No `-I`: the interpreter keeps PYTHONPATH, so it imports the code under test.
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )

    assert done.returncode == 0, done.stderr
