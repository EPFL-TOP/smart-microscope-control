"""``low-mag-survey``: the 40x fields worth scanning, chosen from the 10x frames themselves (#636).

The survey is tested on run folders written by ``select_fields_seed.seed_run``
with frames painted here (dark discs at known stage points, on a camera turned by
178.3 degrees and not square, FM-73); the candidates and the bans on hand-built
surveys over ``make_input``; and the whole selector once through ``route``'s own
checks (FM-124).
"""

from __future__ import annotations

import dataclasses
import logging
import math
from collections.abc import Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Literal

import numpy as np
import numpy.typing as npt
import pydantic
import pytest

from select_fields_seed import CENTRES, matrix_of, seed_run
from smc.data import load_scan
from smc.plugins.cells.algorithm import merge_across_fields
from smc.plugins.geometry import Matrix2, pixel_of_stage, stage_of_pixel
from smc.plugins.route.algorithm import _inverse_of
from smc.plugins.route.plugin import RouteParams, selector_params_of
from smc.plugins.slots import Cell, ScanFrame
from smc.selection import SelectionError, SelectionInput, check_choices, low_mag_survey
from smc.selection.dark_objects import (
    DETECTOR,
    OBJECT_LABEL,
    DarkObjectParams,
    detect_dark_objects,
    detector_sha256,
)
from smc.selection.low_mag_survey import (
    Candidate,
    LowMagSurvey,
    LowMagSurveyParams,
    WellSurvey,
    _held,
    _inner_size_px,
    _merged,
    _recorded_objects,
    candidates_of,
    frame_scale_um_per_px,
    rank_candidates,
    recentre_fields,
    survey_well,
)
from smc.selection.registry import selector, selector_names
from smc.selection.testing import make_input

PIXEL_UM = 1.124
SCAN_MATRIX = matrix_of(PIXEL_UM, 178.3, False)
#: The 40x of the 10x: a quarter of the pixel, the same camera.
IMAGING_MATRIX = matrix_of(PIXEL_UM / 4.0, 178.3, False)
A1 = CENTRES["A1"]
WELL_RADIUS_UM = 3200.0
LEVEL = 20000.0


def _painter(
    discs: Sequence[tuple[float, float, float]], shape: tuple[int, int], seed: int = 0
):  # type: ignore[no-untyped-def]
    """A ``frame_pixels`` that paints dark discs ``(x_um, y_um, diameter_um)`` at their stage points."""
    rows, cols = np.mgrid[0 : shape[0], 0 : shape[1]].astype(np.float64)

    def paint(frame: ScanFrame) -> npt.NDArray[np.uint16]:
        rng = np.random.default_rng(seed + frame.index)
        image = LEVEL * (1.0 + 0.01 * rng.standard_normal(shape))
        for x_um, y_um, diameter_um in discs:
            col, row = pixel_of_stage(
                frame.x_um,
                frame.y_um,
                x_um,
                y_um,
                matrix=SCAN_MATRIX,
                image_shape_px=shape,
            )
            inside = np.hypot(rows - row, cols - col) <= diameter_um / PIXEL_UM / 2.0
            image[inside] *= 0.8
        return np.clip(image, 0, 65535).astype(np.uint16)

    return paint


def _input(
    path: Path,
    *,
    fields_per_well: int = 500,
    wall_margin_um: float = 0.0,
    imaging: Matrix2 = IMAGING_MATRIX,
    shape: tuple[int, int] = (300, 400),
) -> SelectionInput:
    return SelectionInput(
        scan=load_scan(path),
        labels=("single",),
        fields_per_well=fields_per_well,
        wall_margin_um=wall_margin_um,
        exclude_centre_um=0.0,
        objective="40x",
        matrix_um_per_px=imaging,
        image_shape_px=shape,
    )


def _seed(
    tmp_path: Path,
    discs: Sequence[tuple[float, float, float]],
    *,
    shape: tuple[int, int] = (300, 400),
    rows: int = 2,
    columns: int = 2,
    focus_of: dict[tuple[str, int], str] | None = None,
) -> Path:
    seed = seed_run(
        tmp_path,
        cells=[],
        matrix=SCAN_MATRIX,
        shape=shape,
        rows=rows,
        columns=columns,
        focus_of=focus_of,  # type: ignore[arg-type]
        frame_pixels=_painter(discs, shape),
    )
    return seed.path


def _near(survey: WellSurvey, x_um: float, y_um: float, within_um: float) -> int:
    return int(np.sum(np.hypot(survey.x_um - x_um, survey.y_um - y_um) <= within_um))


# --- the survey: frames to objects and tiles on the stage -------------------------


def test_objects_are_placed_on_the_stage_through_the_scans_matrix(
    tmp_path: Path,
) -> None:
    point = (A1[0] + 137.0, A1[1] - 61.0)
    path = _seed(tmp_path, [(*point, 13.0)])
    survey = survey_well(_input(path), "A1", LowMagSurveyParams())
    assert len(survey.x_um) == 1
    assert math.hypot(survey.x_um[0] - point[0], survey.y_um[0] - point[1]) < 1.0
    assert abs(survey.diameter_um[0] - 13.0) < 0.15 * 13.0


def test_an_object_in_the_overlap_of_two_frames_is_counted_once(
    tmp_path: Path,
) -> None:
    # The well's centre is in all four frames of a 2 x 2 plan with 10 % overlap.
    path = _seed(tmp_path, [(A1[0], A1[1], 13.0)])
    data = _input(path)
    frames = data.scan.frames("A1")
    seen_by = [
        f
        for f in frames
        if abs(
            pixel_of_stage(
                f.x_um, f.y_um, *A1, matrix=SCAN_MATRIX, image_shape_px=(300, 400)
            )[0]
            - 199.5
        )
        < 200
    ]
    assert len(seen_by) >= 2
    survey = survey_well(data, "A1", LowMagSurveyParams())
    assert _near(survey, *A1, within_um=5.0) == 1


def test_an_object_outside_the_well_is_not_counted(tmp_path: Path) -> None:
    # Two frames 3600 um wide reach past the wall (radius 3200 um) on each side.
    inside = (A1[0] + 3000.0, A1[1])
    outside = (A1[0] + 3300.0, A1[1])
    path = _seed(
        tmp_path,
        [(*inside, 13.0), (*outside, 13.0)],
        shape=(400, 3200),
        rows=1,
        columns=2,
    )
    survey = survey_well(_input(path, shape=(400, 3200)), "A1", LowMagSurveyParams())
    assert _near(survey, *inside, within_um=5.0) == 1
    assert _near(survey, *outside, within_um=5.0) == 0
    radii = np.hypot(survey.tile_x_um - A1[0], survey.tile_y_um - A1[1])
    assert radii.max() <= WELL_RADIUS_UM


def test_an_unlocked_frame_is_not_read_and_its_fields_lose_coverage(
    tmp_path: Path,
) -> None:
    locked = _seed(tmp_path / "locked", [])
    frames = load_scan(locked).frames("A1")
    lost = frames[0]
    point = (lost.x_um, lost.y_um)
    path = _seed(
        tmp_path / "unlocked",
        [(*point, 13.0)],
        focus_of={("A1", lost.index): "unlocked"},
    )
    data = _input(path)
    params = LowMagSurveyParams(min_cells=0)
    survey = survey_well(data, "A1", params)
    assert _near(survey, *point, within_um=5.0) == 0
    full = survey_well(_input(locked), "A1", params)
    assert len(survey.tile_x_um) < 0.85 * len(full.tile_x_um)
    near_lost = [
        c
        for c in candidates_of(data, "A1", survey, params)
        if math.hypot(c.x_um - point[0], c.y_um - point[1]) < 60.0
    ]
    assert near_lost
    assert all(c.coverage < params.min_coverage for c in near_lost)


def test_a_singular_or_empty_matrix_is_a_selection_error() -> None:
    assert abs(frame_scale_um_per_px(SCAN_MATRIX) - PIXEL_UM) < 1e-9
    for matrix in (
        ((0.0, 0.0), (0.0, 0.0)),
        ((1.0, 2.0), (2.0, 4.0)),
        ((math.nan, 0.0), (0.0, 1.0)),
    ):
        with pytest.raises(SelectionError, match="matrix"):
            frame_scale_um_per_px(matrix)


# --- the candidates and the bans, on hand-built surveys ---------------------------

FIELD_UM = (400.0, 300.0)
#: The bans are tested on the touching lattice, where a field's place is known.
LATTICE = "lattice"


def _hand_input(
    fields_per_well: int = 500, wall_margin_um: float = 0.0
) -> SelectionInput:
    return make_input(
        [],
        wells=("B2",),
        field_um=FIELD_UM,
        fields_per_well=fields_per_well,
        wall_margin_um=wall_margin_um,
    )


def _hand_survey(
    data: SelectionInput,
    objects: Sequence[tuple[float, float, float]] = (),
    *,
    rough: Sequence[tuple[float, float]] = (),
    holes: Sequence[tuple[float, float]] = (),
) -> WellSurvey:
    """A survey of B2: objects ``(dx, dy, diameter)`` from the centre; tiles of 25 um everywhere in the well, texture 1.0 in the fields centred at ``rough``, none read in those at ``holes``."""
    cx, cy = data.scan.geometry["B2"].center_um
    radius = data.scan.geometry["B2"].size_um[0] / 2.0
    step = 25.0
    grid = np.arange(-radius + step / 2, radius, step)
    tx, ty = np.meshgrid(grid, grid)
    tx, ty = tx.ravel(), ty.ravel()
    keep = np.hypot(tx, ty) <= radius
    tx, ty = tx[keep], ty[keep]
    texture = np.zeros(len(tx))
    w, h = FIELD_UM
    for dx, dy in rough:
        texture[(np.abs(tx - dx) <= w / 2) & (np.abs(ty - dy) <= h / 2)] = 1.0
    read = np.ones(len(tx), dtype=bool)
    for dx, dy in holes:
        read &= ~((np.abs(tx - dx) <= w / 2) & (np.abs(ty - dy) <= h / 2))
    ox = np.array([cx + o[0] for o in objects], dtype=np.float64)
    oy = np.array([cy + o[1] for o in objects], dtype=np.float64)
    return WellSurvey(
        well="B2",
        x_um=ox,
        y_um=oy,
        diameter_um=np.array([o[2] for o in objects], dtype=np.float64),
        min_contrast=np.full(len(objects), -0.2),
        tile_x_um=cx + tx[read],
        tile_y_um=cy + ty[read],
        tile_texture=texture[read],
        tile_area_um2=step * step,
    )


def _at(
    candidates: Sequence[Candidate], data: SelectionInput, dx: float, dy: float
) -> Candidate:
    cx, cy = data.scan.geometry["B2"].center_um
    return min(candidates, key=lambda c: math.hypot(c.x_um - cx - dx, c.y_um - cy - dy))


def _chosen_at(
    chosen: Sequence[Candidate], data: SelectionInput, dx: float, dy: float
) -> bool:
    cx, cy = data.scan.geometry["B2"].center_um
    return any(
        abs(c.x_um - cx - dx) < 1e-6 and abs(c.y_um - cy - dy) < 1e-6 for c in chosen
    )


def _rank(
    data: SelectionInput, survey: WellSurvey, params: LowMagSurveyParams
) -> list[Candidate]:
    return rank_candidates(candidates_of(data, "B2", survey, params), params, data)


def test_candidates_are_the_imaging_objectives_footprint_and_never_overlap() -> None:
    data = _hand_input(fields_per_well=1000)
    params = LowMagSurveyParams(min_cells=0, placement=LATTICE)
    candidates = candidates_of(data, "B2", _hand_survey(data), params)
    xs = sorted({round(c.x_um, 6) for c in candidates})
    ys = sorted({round(c.y_um, 6) for c in candidates})
    assert min(np.diff(xs)) == pytest.approx(FIELD_UM[0])
    assert min(np.diff(ys)) == pytest.approx(FIELD_UM[1])
    assert all(data.allowed(c.x_um, c.y_um, "B2") for c in candidates)
    assert len(candidates) > 100
    chosen = [c.choice("B2") for c in rank_candidates(candidates, params, data)]
    check_choices(chosen, data)


def test_a_field_holding_a_large_object_is_banned() -> None:
    data = _hand_input()
    cells = [(0.0, 0.0, 13.0)] * 3 + [(800.0, 0.0, 13.0)] * 3
    survey = _hand_survey(data, [*cells, (10.0, 10.0, 45.0)])
    chosen = _rank(data, survey, LowMagSurveyParams(placement=LATTICE))
    assert not _chosen_at(chosen, data, 0.0, 0.0)
    assert _chosen_at(chosen, data, 800.0, 0.0)
    assert (
        _at(
            candidates_of(data, "B2", survey, LowMagSurveyParams()), data, 0.0, 0.0
        ).n_large
        == 1
    )


def test_a_field_on_rough_tiles_is_banned() -> None:
    data = _hand_input()
    cells = [(0.0, 0.0, 13.0), (800.0, 0.0, 13.0)]
    survey = _hand_survey(data, cells, rough=[(0.0, 0.0)])
    chosen = _rank(data, survey, LowMagSurveyParams(max_texture=0.5, placement=LATTICE))
    assert not _chosen_at(chosen, data, 0.0, 0.0)
    assert _chosen_at(chosen, data, 800.0, 0.0)
    no_ban = _rank(
        data, survey, LowMagSurveyParams(max_texture=None, placement=LATTICE)
    )
    assert _chosen_at(no_ban, data, 0.0, 0.0)


def test_a_field_with_a_few_rough_tiles_is_not_banned() -> None:
    # One rough tile among the ~190 of a 400 x 300 um field: the clean glass has
    # such tiles (1.6 % of C4's interior on 2026-11-24), and banning on one emptied
    # a fifth of the well.
    data = _hand_input()
    survey = _hand_survey(data, [(0.0, 0.0, 13.0)])
    cx, cy = data.scan.geometry["B2"].center_um
    nearest = int(np.argmin(np.hypot(survey.tile_x_um - cx, survey.tile_y_um - cy)))
    survey.tile_texture[nearest] = 1.0
    params = LowMagSurveyParams(max_texture=0.5, placement=LATTICE)
    candidate = _at(candidates_of(data, "B2", survey, params), data, 0.0, 0.0)
    assert 0.0 < candidate.rough_fraction < params.max_rough_fraction
    assert _chosen_at(_rank(data, survey, params), data, 0.0, 0.0)
    strict = LowMagSurveyParams(
        max_texture=0.5, max_rough_fraction=0.0, placement=LATTICE
    )
    assert not _chosen_at(_rank(data, survey, strict), data, 0.0, 0.0)


def test_a_fully_read_well_covers_every_field_whatever_the_tiles_alignment() -> None:
    # Tiles 72 um wide, shifted by a third of a tile against the fields' lattice: a
    # count of the tile centres inside each field read some fully read fields as
    # 80 % covered, and min_coverage 0.9 banned them (315 of C4's 885).
    data = _hand_input()
    cx, cy = data.scan.geometry["B2"].center_um
    radius = data.scan.geometry["B2"].size_um[0] / 2.0
    step = 72.0
    grid = np.arange(-radius, radius + step, step) + step / 3.0
    tx, ty = (a.ravel() for a in np.meshgrid(grid, grid))
    keep = np.hypot(tx, ty) <= radius
    survey = WellSurvey(
        well="B2",
        x_um=np.zeros(0),
        y_um=np.zeros(0),
        diameter_um=np.zeros(0),
        min_contrast=np.zeros(0),
        tile_x_um=cx + tx[keep],
        tile_y_um=cy + ty[keep],
        tile_texture=np.zeros(int(keep.sum())),
        tile_area_um2=step * step,
    )
    params = LowMagSurveyParams(min_cells=0)
    inner = [
        c
        for c in candidates_of(data, "B2", survey, params)
        if c.wall_distance_um > step
    ]
    assert len(inner) > 50
    assert min(c.coverage for c in inner) >= params.min_coverage


def test_a_field_with_fewer_than_min_cells_is_not_chosen() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data, [(0.0, 0.0, 13.0), (800.0, 0.0, 13.0), (810.0, 10.0, 13.0)]
    )
    chosen = _rank(data, survey, LowMagSurveyParams(min_cells=2, placement=LATTICE))
    assert [
        (round(c.x_um - data.scan.geometry["B2"].center_um[0]), c.n_cells)
        for c in chosen
    ] == [(800, 2)]


def test_a_field_above_max_density_is_not_chosen() -> None:
    data = _hand_input()
    # A 400 x 300 um field is 0.12 mm2: 3 cells are 25 per mm2, 6 are 50.
    survey = _hand_survey(data, [(0.0, 0.0, 13.0)] * 6 + [(800.0, 0.0, 13.0)] * 3)
    # The density ban on the whole field: no count margin.
    chosen = _rank(
        data,
        survey,
        LowMagSurveyParams(
            max_density_per_mm2=40.0, placement=LATTICE, count_margin_um=0.0
        ),
    )
    assert not _chosen_at(chosen, data, 0.0, 0.0)
    assert _chosen_at(chosen, data, 800.0, 0.0)
    assert _at(chosen, data, 800.0, 0.0).density_per_mm2 == pytest.approx(25.0)


def test_a_field_short_of_min_coverage_is_not_chosen() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data, [(0.0, 0.0, 13.0), (800.0, 0.0, 13.0)], holes=[(0.0, 0.0)]
    )
    chosen = _rank(data, survey, LowMagSurveyParams(placement=LATTICE))
    assert not _chosen_at(chosen, data, 0.0, 0.0)
    assert _chosen_at(chosen, data, 800.0, 0.0)


def test_fields_are_ranked_by_cells_then_by_distance_from_the_wall() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data,
        [(0.0, 0.0, 13.0)] * 2
        + [(-1600.0, 0.0, 13.0)] * 2
        + [(800.0, 900.0, 13.0)] * 3,
    )
    chosen = _rank(data, survey, LowMagSurveyParams(placement=LATTICE))
    cx, cy = data.scan.geometry["B2"].center_um
    first = [(round(c.x_um - cx), round(c.y_um - cy)) for c in chosen[:3]]
    # (-1600, 0) comes before (0, 0) in the lattice: only the wall distance puts it after.
    assert first == [(800, 900), (0, 0), (-1600, 0)]
    assert chosen[1].wall_distance_um > chosen[2].wall_distance_um


def test_no_more_than_fields_per_well_are_chosen_and_they_are_the_best() -> None:
    data = _hand_input(fields_per_well=2)
    survey = _hand_survey(
        data,
        [(0.0, 0.0, 13.0)] * 1 + [(800.0, 0.0, 13.0)] * 3 + [(0.0, 900.0, 13.0)] * 2,
    )
    chosen = _rank(data, survey, LowMagSurveyParams(placement=LATTICE))
    assert [c.n_cells for c in chosen] == [3, 2]


def test_the_cell_class_is_the_diameter_band_and_large_starts_above_it() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data,
        [
            (0.0, 0.0, 5.0),
            (0.0, 0.0, 8.0),
            (0.0, 0.0, 25.0),
            (0.0, 0.0, 27.0),
            (0.0, 0.0, 30.0),
        ],
    )
    candidate = _at(
        candidates_of(data, "B2", survey, LowMagSurveyParams()), data, 0.0, 0.0
    )
    assert candidate.n_cells == 2
    assert candidate.n_large == 1


def test_every_parameter_says_whether_its_default_was_measured_or_chosen() -> None:
    # A number the algorithm decides with is a parameter, never a constant of the
    # module, and its description and schema say what its default rests on.
    schema = LowMagSurveyParams.model_json_schema()["properties"]
    assert len(schema) >= 25
    for name, field in schema.items():
        basis = field.get("basis")
        assert basis in ("measured", "chosen"), name
        prefix = "Chosen, not measured:" if basis == "chosen" else "Measured on "
        assert field["description"].startswith(prefix), name
    measured = {n for n, f in schema.items() if f["basis"] == "measured"}
    assert measured == {"cell_min_diameter_um", "max_texture", "placement"}


@pytest.mark.parametrize("placement", ["lattice", "greedy"])
def test_the_lattice_offset_moves_every_candidate_by_it(placement: str) -> None:
    # 37 um is no multiple of greedy's quarter step (100 um): a candidate at
    # centre + 37 exists only if the offset is applied.
    data = _hand_input()
    survey = _hand_survey(data)
    params = LowMagSurveyParams(min_cells=0, placement=placement)
    moved = params.model_copy(
        update={"lattice_offset_x_um": 37.0, "lattice_offset_y_um": -50.0}
    )
    cx, cy = data.scan.geometry["B2"].center_um

    def at(candidates: Sequence[Candidate], dx: float, dy: float) -> int:
        return sum(
            1
            for c in candidates
            if abs(c.x_um - cx - dx) < 1e-6 and abs(c.y_um - cy - dy) < 1e-6
        )

    plain = candidates_of(data, "B2", survey, params)
    shifted = candidates_of(data, "B2", survey, moved)
    assert at(plain, 0.0, 0.0) == 1
    assert at(shifted, 37.0, -50.0) == 1
    assert at(shifted, 0.0, 0.0) == 0
    assert at(shifted, 37.0, 0.0) == 0
    assert at(shifted, 0.0, -50.0) == 0


def test_greedy_keeps_fields_that_touch_and_stops_at_fields_per_well() -> None:
    # Three clusters 305 um apart in y: the best fields are at 0 and +-300 um, one
    # field (300 um) apart, touching and not overlapping, so greedy keeps all three;
    # the cap drops the fourth. (Exactly 300 um apart, one field would hold two
    # clusters on its edges: route's inside test includes the edge.)
    data = _hand_input(fields_per_well=3)
    cells = (
        [(0.0, 0.0, 13.0)] * 6
        + [(0.0, 305.0, 13.0)] * 5
        + [(0.0, -305.0, 13.0)] * 4
        + [(-1200.0, 0.0, 13.0)] * 3
    )
    chosen = _rank(data, _hand_survey(data, cells), LowMagSurveyParams())
    cx, cy = data.scan.geometry["B2"].center_um
    assert [c.n_cells for c in chosen] == [6, 5, 4]
    assert sorted(round(c.y_um - cy) for c in chosen) == [-300, 0, 300]
    assert all(round(c.x_um - cx) == 0 for c in chosen)
    check_choices([c.choice("B2") for c in chosen], data)


def _with_geometry(data: SelectionInput, **changes: object) -> SelectionInput:
    geometry = dict(data.scan.geometry)
    geometry["B2"] = dataclasses.replace(geometry["B2"], **changes)  # type: ignore[arg-type]
    scan = dataclasses.replace(data.scan, geometry=MappingProxyType(geometry))
    return dataclasses.replace(data, scan=scan)


def test_a_well_that_is_not_circular_is_a_selection_error() -> None:
    data = _with_geometry(_hand_input(), circular=False)
    with pytest.raises(SelectionError, match="not circular"):
        candidates_of(data, "B2", _hand_survey(_hand_input()), LowMagSurveyParams())


def test_a_well_that_is_not_the_scans_is_a_selection_error() -> None:
    data = _hand_input()
    with pytest.raises(SelectionError, match="Z9"):
        candidates_of(data, "Z9", _hand_survey(data), LowMagSurveyParams())


def test_an_imaging_camera_that_cannot_be_inverted_is_a_selection_error() -> None:
    data = _hand_input()
    singular = dataclasses.replace(data, matrix_um_per_px=((4.0, 0.0), (8.0, 0.0)))
    with pytest.raises(SelectionError, match="cannot be inverted"):
        candidates_of(singular, "B2", _hand_survey(data), LowMagSurveyParams())


def test_a_frame_that_cannot_be_read_is_a_selection_error(tmp_path: Path) -> None:
    path = _seed(tmp_path, [(A1[0], A1[1], 13.0)])
    data = _input(path)
    first = data.scan.frames("A1")[0]
    data.scan.image(first)  # readable before
    frame_files = sorted(p for p in tmp_path.rglob("*.tif*") if p.is_file())
    assert frame_files
    for f in frame_files:
        f.unlink()
    with pytest.raises(SelectionError):
        survey_well(_input(path), "A1", LowMagSurveyParams())


def test_two_objects_of_one_frame_closer_than_the_merge_radius_are_both_kept() -> None:
    # Rows: x, y, diameter, contrast, frame, distance to the frame's centre. A and
    # B are two objects of frame 0, 3 um apart; C is frame 1's sighting of A.
    objects = np.array(
        [
            [0.0, 0.0, 9.0, -0.2, 0.0, 1.0],
            [3.0, 0.0, 9.0, -0.2, 0.0, 2.0],
            [0.5, 0.0, 9.0, -0.2, 1.0, 5.0],
        ]
    )
    kept = _merged(objects, 5.0)
    assert sorted(kept[:, 0].tolist()) == [0.0, 3.0]


def test_a_merge_radius_of_zero_keeps_every_frames_sighting() -> None:
    # Two frames see one object at the same stage point. A radius of 0 (allowed by
    # the params, ge=0) means no merging: both sightings stay, and nothing divides
    # by the radius.
    objects = np.array(
        [
            [120.0, -40.0, 9.0, -0.2, 0.0, 1.0],
            [120.0, -40.0, 9.0, -0.2, 1.0, 2.0],
        ]
    )
    kept = _merged(objects, 0.0)
    assert kept.shape == (2, 6)


def test_a_field_holds_its_width_along_its_columns_and_its_height_along_its_rows() -> (
    None
):
    # FM-73: the 40x frame is not square (300 rows x 400 columns) and the camera is
    # turned by 178.3 degrees. A point 180 px from the centre along the columns lies
    # inside (180 < 400 / 2); the same distance along the rows lies outside
    # (180 > 300 / 2). Swapping width and height swaps both answers.
    height, width = 300, 400
    centre_col, centre_row = (width - 1) / 2.0, (height - 1) / 2.0
    along_cols = stage_of_pixel(
        0.0,
        0.0,
        centre_col + 180.0,
        centre_row,
        matrix=IMAGING_MATRIX,
        image_shape_px=(height, width),
    )
    along_rows = stage_of_pixel(
        0.0,
        0.0,
        centre_col,
        centre_row + 180.0,
        matrix=IMAGING_MATRIX,
        image_shape_px=(height, width),
    )
    dx = np.array([along_cols[0], along_rows[0]])
    dy = np.array([along_cols[1], along_rows[1]])
    held = _held(dx, dy, _inverse_of(IMAGING_MATRIX), width, height)
    assert held.tolist() == [True, False]


def test_the_selector_is_registered_by_name() -> None:
    assert "low-mag-survey" in selector_names()
    assert isinstance(selector("low-mag-survey"), LowMagSurvey)


def test_greedy_placement_centres_a_field_on_a_cluster_the_lattice_cuts() -> None:
    # Four cells astride the lattice's edge at x = +200 um: the lattice splits them
    # two and two, a field moved by half a step holds all four.
    data = _hand_input()
    cluster = [(x, 0.0, 13.0) for x in (185.0, 195.0, 205.0, 215.0)]
    survey = _hand_survey(data, cluster)
    # The placement on the whole field: no count margin.
    lattice = _rank(
        data, survey, LowMagSurveyParams(placement=LATTICE, count_margin_um=0.0)
    )
    greedy = _rank(data, survey, LowMagSurveyParams(count_margin_um=0.0))
    assert [c.n_cells for c in lattice] == [2, 2]
    assert [c.n_cells for c in greedy] == [4]


def test_greedy_fields_never_overlap_and_pass_routes_checks() -> None:
    data = _hand_input(fields_per_well=500)
    rng = np.random.default_rng(3)
    cells = [(dx, dy, 13.0) for dx, dy in rng.uniform(-2000, 2000, size=(400, 2))]
    survey = _hand_survey(data, cells)
    params = LowMagSurveyParams()
    chosen = _rank(data, survey, params)
    assert len(chosen) > 20
    for a, c in enumerate(chosen):
        for b in chosen[a + 1 :]:
            assert (
                abs(b.x_um - c.x_um) >= FIELD_UM[0] - 1e-6
                or abs(b.y_um - c.y_um) >= FIELD_UM[1] - 1e-6
            )
    check_choices([c.choice("B2") for c in chosen], data)


def test_greedy_takes_more_cells_in_its_first_fields_than_the_lattice() -> None:
    data = _hand_input(fields_per_well=5)
    rng = np.random.default_rng(5)
    clusters = rng.uniform(-1500, 1500, size=(12, 2))
    cells = [
        (cx + dx, cy + dy, 13.0)
        for cx, cy in clusters
        for dx, dy in rng.normal(0.0, 60.0, size=(8, 2))
    ]
    survey = _hand_survey(data, cells)
    lattice = _rank(data, survey, LowMagSurveyParams(placement=LATTICE))
    greedy = _rank(data, survey, LowMagSurveyParams())
    assert len(greedy) == len(lattice) == 5
    assert sum(c.n_cells for c in greedy) > sum(c.n_cells for c in lattice)


def test_greedy_candidates_are_the_lattice_shifted_by_each_fraction_of_a_step() -> None:
    data = _hand_input()
    survey = _hand_survey(data)
    cx, cy = data.scan.geometry["B2"].center_um
    candidates = candidates_of(
        data, "B2", survey, LowMagSurveyParams(min_cells=0, greedy_subdivisions=4)
    )
    phases = {
        (round((c.x_um - cx) % FIELD_UM[0], 6), round((c.y_um - cy) % FIELD_UM[1], 6))
        for c in candidates
    }
    assert phases == {
        (x, y) for x in (0.0, 100.0, 200.0, 300.0) for y in (0.0, 75.0, 150.0, 225.0)
    }


def test_greedy_on_one_subdivision_is_the_lattice() -> None:
    data = _hand_input()
    rng = np.random.default_rng(9)
    cells = [(dx, dy, 13.0) for dx, dy in rng.uniform(-2000, 2000, size=(200, 2))]
    survey = _hand_survey(data, cells)
    lattice = _rank(data, survey, LowMagSurveyParams(placement=LATTICE))
    one = _rank(data, survey, LowMagSurveyParams(greedy_subdivisions=1))
    assert one == lattice


def test_params_refuse_a_cell_band_that_is_empty_or_overlaps_large() -> None:
    with pytest.raises(ValueError, match="cell_min_diameter_um"):
        LowMagSurveyParams(cell_min_diameter_um=20.0, cell_max_diameter_um=10.0)
    with pytest.raises(ValueError, match="large_min_diameter_um"):
        LowMagSurveyParams(cell_max_diameter_um=30.0, large_min_diameter_um=25.0)


# --- the count margin (#913) -------------------------------------------------------


def _n_cells_at_centre(
    data: SelectionInput,
    objects: Sequence[tuple[float, float, float]],
    params: LowMagSurveyParams | None = None,
) -> int:
    params = params or LowMagSurveyParams(placement=LATTICE)
    survey = _hand_survey(data, objects)
    return _at(candidates_of(data, "B2", survey, params), data, 0.0, 0.0).n_cells


def test_a_cell_inside_the_count_margin_counts_and_one_outside_does_not() -> None:
    # 400 x 300 um field, margin 13.5 um: the inner half width is 186.5 um, the inner
    # half height 136.5 um.
    data = _hand_input()
    assert _n_cells_at_centre(data, [(186.0, 0.0, 13.0)]) == 1
    assert _n_cells_at_centre(data, [(187.0, 0.0, 13.0)]) == 0
    assert _n_cells_at_centre(data, [(0.0, 136.0, 13.0)]) == 1
    assert _n_cells_at_centre(data, [(0.0, 137.0, 13.0)]) == 0


def test_the_count_margin_is_taken_along_the_columns_and_along_the_rows() -> None:
    # A camera turned by 178.3 degrees whose pixel is 4 um along its columns and 3 um
    # along its rows, 30 rows x 40 columns: the margin (13.5 um) is 3.375 px along
    # the columns and 4.5 px along the rows, so the inner half sizes are 16.625 and
    # 10.5 px. A point 16 px along the columns counts; one 11 px along the rows does
    # not. Taking the margin with the other axis's pixel (15.5 and 11.625 px) swaps
    # both answers.
    turn = math.radians(178.3)
    cos, sin = math.cos(turn), math.sin(turn)
    matrix: Matrix2 = ((4.0 * cos, 3.0 * sin), (4.0 * sin, -3.0 * cos))
    height, width = 30, 40
    data = dataclasses.replace(
        _hand_input(), matrix_um_per_px=matrix, image_shape_px=(height, width)
    )
    centre_col, centre_row = (width - 1) / 2.0, (height - 1) / 2.0

    def offset(d_col: float, d_row: float) -> tuple[float, float]:
        return stage_of_pixel(
            0.0,
            0.0,
            centre_col + d_col,
            centre_row + d_row,
            matrix=matrix,
            image_shape_px=(height, width),
        )

    along_cols = offset(16.0, 0.0)
    along_rows = offset(0.0, 11.0)
    assert _n_cells_at_centre(data, [(*along_cols, 13.0)]) == 1
    assert _n_cells_at_centre(data, [(*along_rows, 13.0)]) == 0


def test_the_density_is_over_the_area_inside_the_count_margin() -> None:
    # 400 x 300 um less 13.5 um on every side: 373 x 273 um, 0.101829 mm2.
    data = _hand_input()
    survey = _hand_survey(data, [(0.0, 0.0, 13.0)])
    params = LowMagSurveyParams(placement=LATTICE)
    candidate = _at(candidates_of(data, "B2", survey, params), data, 0.0, 0.0)
    assert candidate.density_per_mm2 == pytest.approx(1 / 0.101829)


def test_a_large_object_in_the_margin_still_bans_the_field() -> None:
    # 195 um from the centre along x: in the 400 um wide field, outside the inner
    # rectangle (186.5 um). A clump at the edge still spoils the image.
    data = _hand_input()
    survey = _hand_survey(data, [(0.0, 0.0, 13.0), (195.0, 0.0, 40.0)])
    params = LowMagSurveyParams(placement=LATTICE)
    assert _at(candidates_of(data, "B2", survey, params), data, 0.0, 0.0).n_large == 1
    assert not _chosen_at(_rank(data, survey, params), data, 0.0, 0.0)
    tolerant = LowMagSurveyParams(placement=LATTICE, max_large=1)
    assert _chosen_at(_rank(data, survey, tolerant), data, 0.0, 0.0)


def test_min_cells_reads_the_cells_inside_the_count_margin() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data, [(190.0, 0.0, 13.0), (-190.0, 0.0, 13.0), (0.0, 0.0, 13.0)]
    )
    params = LowMagSurveyParams(min_cells=2, placement=LATTICE)
    assert not _chosen_at(_rank(data, survey, params), data, 0.0, 0.0)
    whole = LowMagSurveyParams(min_cells=2, placement=LATTICE, count_margin_um=0.0)
    assert _chosen_at(_rank(data, survey, whole), data, 0.0, 0.0)


def test_a_count_margin_of_half_the_shorter_side_is_a_selection_error() -> None:
    data = _hand_input()
    survey = _hand_survey(data)
    with pytest.raises(
        SelectionError,
        match=r"count_margin_um \(150 um\) leaves nothing of the 400 x 300 um field: "
        r"it must be below half its shorter side \(150 um\)",
    ):
        candidates_of(data, "B2", survey, LowMagSurveyParams(count_margin_um=150.0))
    assert candidates_of(data, "B2", survey, LowMagSurveyParams(count_margin_um=149.0))
    # A field narrower than tall (50 columns of 4 um, 100 rows of 3 um): the width
    # alone runs out.
    narrow = dataclasses.replace(data, image_shape_px=(100, 50))
    with pytest.raises(SelectionError, match=r"shorter side \(100 um\)"):
        candidates_of(narrow, "B2", survey, LowMagSurveyParams(count_margin_um=100.0))
    assert candidates_of(narrow, "B2", survey, LowMagSurveyParams(count_margin_um=99.0))


def test_a_count_margin_of_zero_counts_the_whole_field() -> None:
    data = _hand_input()
    whole = LowMagSurveyParams(placement=LATTICE, count_margin_um=0.0)
    assert _n_cells_at_centre(data, [(199.0, 0.0, 13.0)], whole) == 1
    assert _n_cells_at_centre(data, [(199.0, 0.0, 13.0)]) == 0


# --- recentring the kept fields (#932) ---------------------------------------------


def _kept_at(
    data: SelectionInput, survey: WellSurvey, dx: float, dy: float
) -> Candidate:
    """The candidate centred exactly at ``(dx, dy)`` from the well's centre, as a kept field."""
    pin = LowMagSurveyParams(
        placement=LATTICE,
        min_cells=0,
        lattice_offset_x_um=dx,
        lattice_offset_y_um=dy,
    )
    return _at(candidates_of(data, "B2", survey, pin), data, dx, dy)


def _slid(
    data: SelectionInput,
    survey: WellSurvey,
    kept_at: Sequence[tuple[float, float]],
    params: LowMagSurveyParams | None = None,
) -> list[Candidate]:
    kept = [_kept_at(data, survey, dx, dy) for dx, dy in kept_at]
    return recentre_fields(kept, data, "B2", survey, params or LowMagSurveyParams())


def _edge_cluster(*xs: float) -> list[tuple[float, float, float]]:
    return [(x, 0.0, 13.0) for x in xs]


def test_a_cluster_against_an_edge_ends_on_its_bounding_box_centre_by_default() -> None:
    data = _hand_input()
    survey = _hand_survey(data, _edge_cluster(150.0, 152.0, 154.0, 180.0))
    cx, _ = data.scan.geometry["B2"].center_um
    (field,) = _slid(data, survey, [(0.0, 0.0)])
    assert field.x_um - cx == pytest.approx(165.0)
    assert field.recentred_um == pytest.approx(165.0)
    assert field.n_cells == 4


def test_a_cluster_against_an_edge_ends_on_its_centroid_under_centroid() -> None:
    data = _hand_input()
    survey = _hand_survey(data, _edge_cluster(150.0, 152.0, 154.0, 180.0))
    cx, _ = data.scan.geometry["B2"].center_um
    (field,) = _slid(
        data, survey, [(0.0, 0.0)], LowMagSurveyParams(recentre="centroid")
    )
    assert field.x_um - cx == pytest.approx(159.0)


def test_a_lone_cell_on_the_far_edge_stays_held_and_stops_the_slide() -> None:
    # The cell at -180 um is 45.0 px from the centre, the inner half width is
    # 46.625 px: the slide may only be 46.625 - 0.5 - 45.0 = 1.125 px (4.5 um). Taking
    # the clamp with the rows' half size (45.5 px) gives no slide at all.
    data = _hand_input()
    survey = _hand_survey(data, _edge_cluster(-180.0, 150.0, 160.0, 170.0, 180.0))
    cx, _ = data.scan.geometry["B2"].center_um
    (field,) = _slid(
        data, survey, [(0.0, 0.0)], LowMagSurveyParams(recentre="centroid")
    )
    assert field.x_um - cx == pytest.approx(4.5)
    assert field.n_cells == 5


def test_a_lone_cell_on_the_far_row_edge_stops_the_slide_along_the_rows() -> None:
    # The cell at y = -130 um is 43.33 px (3 um rows) from the centre, the inner half
    # height is 45.5 px: the slide may only be 45.5 - 0.5 - 43.33 = 1.667 px (5 um).
    # With the columns' half size (46.625 px) it would be 8.4 um.
    data = _hand_input()
    survey = _hand_survey(
        data, [(0.0, -130.0, 13.0), (0.0, 100.0, 13.0), (0.0, 110.0, 13.0)]
    )
    _, cy = data.scan.geometry["B2"].center_um
    (field,) = _slid(
        data, survey, [(0.0, 0.0)], LowMagSurveyParams(recentre="centroid")
    )
    assert field.y_um - cy == pytest.approx(5.0)
    assert field.n_cells == 3


@pytest.mark.parametrize(
    ("rule", "expected"),
    [("centroid", (38.8909, 30.4056)), ("bbox", (41.0122, 32.5269))],
)
def test_the_slide_is_taken_in_the_cameras_pixel_axes(
    rule: Literal["centroid", "bbox"], expected: tuple[float, float]
) -> None:
    # A 4 x 3 um pixel camera turned by 45 degrees, 30 rows x 40 columns. Cells at
    # pixel offsets (d_col, d_row) (10, -4), (11, 0), (12, 4), (16, 8). The centroid
    # is (12.25, 2) px, the bounding box's centre (13, 2) px. A bounding box taken in
    # stage axes (41.0122, 31.1127), or with the axes swapped, lands elsewhere.
    turn = math.radians(45.0)
    cos, sin = math.cos(turn), math.sin(turn)
    matrix: Matrix2 = ((4.0 * cos, 3.0 * sin), (4.0 * sin, -3.0 * cos))
    height, width = 30, 40
    data = dataclasses.replace(
        _hand_input(), matrix_um_per_px=matrix, image_shape_px=(height, width)
    )

    def offset(d_col: float, d_row: float) -> tuple[float, float]:
        return stage_of_pixel(
            0.0,
            0.0,
            (width - 1) / 2.0 + d_col,
            (height - 1) / 2.0 + d_row,
            matrix=matrix,
            image_shape_px=(height, width),
        )

    cells = [offset(*p) for p in ((10, -4), (11, 0), (12, 4), (16, 8))]
    survey = _hand_survey(data, [(x, y, 13.0) for x, y in cells])
    cx, cy = data.scan.geometry["B2"].center_um
    (field,) = _slid(data, survey, [(0.0, 0.0)], LowMagSurveyParams(recentre=rule))
    assert field.x_um - cx == pytest.approx(expected[0], abs=1e-3)
    assert field.y_um - cy == pytest.approx(expected[1], abs=1e-3)
    assert field.n_cells == 4


def test_a_slide_onto_a_neighbour_is_refused_and_the_field_stays() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data, [*_edge_cluster(150.0, 160.0, 170.0, 180.0), (400.0, 0.0, 13.0)]
    )
    a, b = _slid(data, survey, [(0.0, 0.0), (400.0, 0.0)])
    assert a.recentred_um == 0.0
    assert b.recentred_um == 0.0


def test_a_neighbour_is_checked_where_it_was_slid() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data,
        _edge_cluster(150.0, 160.0, 170.0, 180.0, 550.0, 560.0, 570.0, 580.0),
    )
    cx, _ = data.scan.geometry["B2"].center_um
    b, a = _slid(data, survey, [(400.0, 0.0), (0.0, 0.0)])
    assert b.x_um - cx == pytest.approx(565.0)
    assert a.x_um - cx == pytest.approx(165.0)
    a2, b2 = _slid(data, survey, [(0.0, 0.0), (400.0, 0.0)])
    assert a2.recentred_um == 0.0
    assert b2.x_um - cx == pytest.approx(565.0)


def test_a_slide_onto_a_large_object_is_refused() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data, [*_edge_cluster(150.0, 160.0, 170.0, 180.0), (300.0, 0.0, 40.0)]
    )
    (field,) = _slid(data, survey, [(0.0, 0.0)])
    assert field.recentred_um == 0.0


def test_a_slide_onto_rough_tiles_is_refused() -> None:
    data = _hand_input()
    survey = _hand_survey(
        data, _edge_cluster(150.0, 160.0, 170.0, 180.0), rough=[(400.0, 0.0)]
    )
    (field,) = _slid(data, survey, [(0.0, 0.0)])
    assert field.recentred_um == 0.0


def test_a_slide_out_of_the_well_is_refused() -> None:
    # Radius 3200 um, wall margin 800 um: a field at +2150 has its far corner at
    # 2354.8 um (allowed); slid to the cells at +2300..+2330 the corner would be at
    # 2519 um, past the margin, while every tile is read and no ban sees it: only
    # `data.allowed` refuses.
    data = _hand_input(wall_margin_um=800.0)
    survey = _hand_survey(data, _edge_cluster(2300.0, 2310.0, 2320.0, 2330.0))
    (field,) = _slid(data, survey, [(2150.0, 0.0)])
    assert field.recentred_um == 0.0
    assert field.n_cells == 4


def test_a_field_with_no_counted_cell_stays() -> None:
    # No cell at all, and one in the margin band only (not counted): nothing to slide
    # toward, and no crash on the empty set.
    data = _hand_input()
    for objects in ([], _edge_cluster(190.0)):
        survey = _hand_survey(data, objects)
        kept = [_kept_at(data, survey, 0.0, 0.0)]
        assert kept[0].n_cells == 0
        assert recentre_fields(kept, data, "B2", survey, LowMagSurveyParams()) == kept


def test_cells_spanning_the_inner_field_leave_no_room_to_slide() -> None:
    # Cells at -185 and +185 um span 92.5 px, the inner width less twice the guard is
    # 92.25 px: the clamp's interval is empty and the shift is 0, not the interval's
    # nearest end.
    data = _hand_input()
    survey = _hand_survey(data, _edge_cluster(-185.0, 185.0, 150.0))
    (field,) = _slid(
        data, survey, [(0.0, 0.0)], LowMagSurveyParams(recentre="centroid")
    )
    assert field.recentred_um == 0.0


def test_a_slide_recounts_the_cells_of_the_new_centre() -> None:
    data = _hand_input()
    survey = _hand_survey(data, _edge_cluster(150.0, 160.0, 170.0, 180.0, 300.0))
    (field,) = _slid(data, survey, [(0.0, 0.0)])
    assert field.recentred_um > 0.0
    assert field.n_cells == 5
    assert field.choice("B2").score == 5.0


def test_a_slide_that_would_lose_a_counted_cell_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # With a guard of -1 px the clamp lets the slide reach 10.5 um: the cell at -180
    # leaves the inner field and the one at +195 joins it, so n_cells does not drop
    # and only the "every counted cell stays counted" check refuses it.
    data = _hand_input()
    survey = _hand_survey(
        data, _edge_cluster(-180.0, 150.0, 160.0, 170.0, 180.0, 195.0)
    )
    centroid = LowMagSurveyParams(recentre="centroid")
    (default,) = _slid(data, survey, [(0.0, 0.0)], centroid)
    assert default.recentred_um == pytest.approx(4.5)
    monkeypatch.setattr(low_mag_survey, "_EDGE_GUARD_PX", -1.0)
    (field,) = _slid(data, survey, [(0.0, 0.0)], centroid)
    assert field.recentred_um == 0.0


def _random_greedy_input() -> tuple[SelectionInput, WellSurvey]:
    data = _hand_input(fields_per_well=500)
    rng = np.random.default_rng(3)
    cells = [(dx, dy, 13.0) for dx, dy in rng.uniform(-2000, 2000, size=(400, 2))]
    return data, _hand_survey(data, cells)


def test_recentre_none_keeps_the_placed_fields() -> None:
    data, survey = _random_greedy_input()
    params = LowMagSurveyParams(recentre="none")
    ranked = _rank(data, survey, params)
    assert recentre_fields(ranked, data, "B2", survey, params) == ranked
    assert all(c.recentred_um == 0.0 for c in ranked)


def test_a_lattice_left_at_the_default_is_not_recentred() -> None:
    data = _hand_input()
    survey = _hand_survey(data, _edge_cluster(150.0, 152.0, 154.0, 180.0))
    (field,) = _slid(data, survey, [(0.0, 0.0)], LowMagSurveyParams(placement=LATTICE))
    assert field.recentred_um == 0.0


@pytest.mark.parametrize("rule", ["centroid", "bbox"])
def test_a_lattice_with_a_recentre_rule_is_refused(rule: str) -> None:
    with pytest.raises(pydantic.ValidationError, match="recentre="):
        LowMagSurveyParams.model_validate({"placement": "lattice", "recentre": rule})
    assert LowMagSurveyParams(placement=LATTICE, recentre="none").recentre == "none"


def test_the_rule_left_out_is_bbox_on_greedy_and_none_on_a_lattice() -> None:
    assert LowMagSurveyParams().recentre_rule == "bbox"
    assert LowMagSurveyParams(placement=LATTICE).recentre_rule == "none"
    dump = LowMagSurveyParams(placement=LATTICE).model_dump()
    assert dump["recentre"] is None
    assert LowMagSurveyParams.model_validate(dump).recentre_rule == "none"


def test_recentre_reaches_the_selector_through_routes_selector_params() -> None:
    params = selector_params_of(
        RouteParams(selector="low-mag-survey", selector_params={"recentre": "bbox"}),
        selector("low-mag-survey"),
    )
    assert isinstance(params, LowMagSurveyParams)
    assert params.recentre == "bbox"
    with pytest.raises(pydantic.ValidationError) as caught:
        RouteParams(
            selector="low-mag-survey",
            selector_params={"placement": "lattice", "recentre": "centroid"},
        )
    assert "selector_params:" in str(caught.value)
    assert "recentre" in str(caught.value)


@pytest.mark.parametrize("rule", ["centroid", "bbox"])
def test_recentred_fields_never_overlap_lose_no_cell_and_pass_routes_checks(
    rule: Literal["centroid", "bbox"],
) -> None:
    data, survey = _random_greedy_input()
    params = LowMagSurveyParams(recentre=rule)
    ranked = _rank(data, survey, params)
    slid = recentre_fields(ranked, data, "B2", survey, params)
    assert len(slid) == len(ranked) > 20
    assert any(c.recentred_um > 0.0 for c in slid)
    for k, c in enumerate(slid):
        for other in slid[k + 1 :]:
            assert (
                abs(other.x_um - c.x_um) >= FIELD_UM[0] - 1e-6
                or abs(other.y_um - c.y_um) >= FIELD_UM[1] - 1e-6
            )
    check_choices([c.choice("B2") for c in slid], data)
    height, width = data.image_shape_px
    inverse = _inverse_of(data.matrix_um_per_px)
    inner_w, inner_h = _inner_size_px(
        data.matrix_um_per_px, width, height, params.count_margin_um
    )
    for before, after in zip(ranked, slid, strict=True):
        was = _held(
            survey.x_um - before.x_um,
            survey.y_um - before.y_um,
            inverse,
            inner_w,
            inner_h,
        )
        now = _held(
            survey.x_um - after.x_um,
            survey.y_um - after.y_um,
            inverse,
            inner_w,
            inner_h,
        )
        assert not (was & ~now).any()
        assert after.n_cells >= before.n_cells


# --- the whole selector ------------------------------------------------------------


def _seeded_selection(tmp_path: Path) -> tuple[SelectionInput, list]:  # type: ignore[type-arg]
    rng = np.random.default_rng(7)
    discs = [
        (A1[0] + dx, A1[1] + dy, 13.0)
        for dx, dy in rng.uniform(-300, 300, size=(25, 2))
    ]
    path = _seed(tmp_path, discs)
    data = _input(path, fields_per_well=8)
    return data, list(LowMagSurvey().select(data, LowMagSurveyParams()))


def test_the_choices_pass_routes_checks_on_a_seeded_run(tmp_path: Path) -> None:
    data, chosen = _seeded_selection(tmp_path)
    assert 1 <= len(chosen) <= 8
    check_choices(chosen, data)
    assert all(choice.well == "A1" for choice in chosen)


def test_measures_carry_their_units_and_are_finite(tmp_path: Path) -> None:
    _, chosen = _seeded_selection(tmp_path)
    expected = {
        "n_cells",
        "density_per_mm2",
        "n_large",
        "rough_fraction",
        "coverage",
        "wall_distance_um",
        "recentred_um",
        "objects_from_cells_record",
    }
    for choice in chosen:
        assert set(choice.measures) == expected
        assert all(math.isfinite(v) for v in choice.measures.values())
        assert choice.score == choice.measures["n_cells"]


def test_the_same_input_gives_the_same_choices(tmp_path: Path) -> None:
    data, chosen = _seeded_selection(tmp_path)
    again = list(LowMagSurvey().select(data, LowMagSurveyParams()))
    assert again == chosen


# --- the objects from a dark-objects cells record (#930) ---------------------------

_LOGGER = "smc.selection.low_mag_survey"


def _with_record(
    data: SelectionInput,
    cells: Sequence[Cell] | None,
    *,
    model: str = DETECTOR,
    sha256: str | None = None,
) -> SelectionInput:
    """``data`` with its scan's cells record replaced, as the cells stage of #931 will write it.

    ``cells=None`` is a scan with no record at all.
    """
    scan = data.scan
    if cells is None:
        scan = dataclasses.replace(
            scan, cells=None, cells_result=None, cells_absent="no cells record"
        )
    else:
        assert scan.cells_result is not None
        result = scan.cells_result.model_copy(
            update={
                "model": model,
                "model_sha256": sha256
                if sha256 is not None
                else detector_sha256(DarkObjectParams()),
                "classes": (OBJECT_LABEL,),
            }
        )
        scan = dataclasses.replace(
            scan, cells=tuple(cells), cells_result=result, cells_absent=None
        )
    return dataclasses.replace(data, scan=scan)


def _detected(
    data: SelectionInput, params: DarkObjectParams | None = None
) -> list[Cell]:
    """The record #931 writes: the detector on every frame in the scan's order, merged at 5 um."""
    scan = data.scan
    found: list[Cell] = []
    for index, frame in enumerate(scan.result.frames):
        found.extend(
            detect_dark_objects(
                scan.image(frame),
                well=frame.well,
                frame_index=index,
                frame_x_um=frame.x_um,
                frame_y_um=frame.y_um,
                matrix_um_per_px=scan.matrix_um_per_px,
                params=params or DarkObjectParams(),
            )
        )
    merged, _ = merge_across_fields(
        found, image_shape_px=scan.image_shape_px, radius_um=5.0
    )
    return list(merged)


def _frame_centres(tmp_path: Path) -> list[tuple[float, float]]:
    """Where ``_seed``'s four frames of A1 stand: a disc at a frame's centre is in that frame only."""
    frames = load_scan(_seed(tmp_path / "plan", [])).frames("A1")
    return [(f.x_um, f.y_um) for f in frames]


def _alone_in_their_frames(tmp_path: Path) -> list[tuple[float, float, float]]:
    """Discs of 13 um near each frame's centre, none of them in two frames."""
    offsets = [(-40.0, 25.0), (35.0, -30.0), (0.0, 0.0)]
    return [
        (x + dx, y + dy, 13.0)
        for x, y in _frame_centres(tmp_path)
        for dx, dy in offsets
    ]


def _record_cell(
    data: SelectionInput, frame: int, x_um: float, y_um: float, score: float = 0.2
) -> Cell:
    side_px = 13.0 / PIXEL_UM
    return Cell(
        well="A1",
        x_um=x_um,
        y_um=y_um,
        label=OBJECT_LABEL,
        score=score,
        frame=frame,
        box_px=(100.0, 100.0, 100.0 + side_px, 100.0 + side_px),
    )


def test_a_dark_objects_record_gives_the_survey_its_objects(tmp_path: Path) -> None:
    data = _input(_seed(tmp_path, _alone_in_their_frames(tmp_path)))
    record = _detected(data)
    assert len(record) == 12
    params = LowMagSurveyParams()
    survey = survey_well(_with_record(data, record), "A1", params)
    assert survey.x_um.tolist() == [c.x_um for c in record]
    assert survey.y_um.tolist() == [c.y_um for c in record]
    assert survey.diameter_um.tolist() == [
        (c.box_px[3] - c.box_px[1]) * PIXEL_UM for c in record
    ]
    assert survey.min_contrast.tolist() == [-c.score for c in record]
    fallback = survey_well(_with_record(data, None), "A1", params)
    np.testing.assert_array_equal(survey.tile_x_um, fallback.tile_x_um)
    np.testing.assert_array_equal(survey.tile_y_um, fallback.tile_y_um)
    np.testing.assert_array_equal(survey.tile_texture, fallback.tile_texture)
    # The detector and the fallback find the same objects where no frame overlaps.
    np.testing.assert_allclose(survey.x_um, fallback.x_um, atol=1e-9)
    np.testing.assert_allclose(survey.diameter_um, fallback.diameter_um, atol=1e-9)


def test_a_dark_objects_record_is_not_merged_again(tmp_path: Path) -> None:
    data = _input(_seed(tmp_path, []))
    a = _record_cell(data, 0, A1[0], A1[1])
    b = _record_cell(data, 1, A1[0] + 3.0, A1[1])
    survey = survey_well(_with_record(data, [a, b]), "A1", LowMagSurveyParams())
    assert _near(survey, *A1, within_um=5.0) == 2
    # The same two sightings, merged as the fallback merges a frame's: one object.
    sightings = np.array(
        [[a.x_um, a.y_um, 13.0, -0.2, 0.0, 1.0], [b.x_um, b.y_um, 13.0, -0.2, 1.0, 2.0]]
    )
    assert len(_merged(sightings, 5.0)) == 1


def test_a_record_cell_of_an_unlocked_frame_is_not_read(tmp_path: Path) -> None:
    frames = load_scan(_seed(tmp_path / "plan", [])).frames("A1")
    lost = frames[0]
    path = _seed(tmp_path, [], focus_of={("A1", lost.index): "unlocked"})
    data = _input(path)
    position = {f: k for k, f in enumerate(data.scan.result.frames)}
    assert len(position) == len(data.scan.result.frames)
    unlocked = data.scan.frames("A1")[0]
    assert unlocked.focus == "unlocked"
    kept = data.scan.frames("A1")[1]
    cells = [
        _record_cell(data, position[unlocked], unlocked.x_um, unlocked.y_um),
        _record_cell(data, position[kept], kept.x_um, kept.y_um),
    ]
    survey = survey_well(_with_record(data, cells), "A1", LowMagSurveyParams())
    assert _near(survey, unlocked.x_um, unlocked.y_um, within_um=5.0) == 0
    assert _near(survey, kept.x_um, kept.y_um, within_um=5.0) == 1


def test_a_record_cell_outside_the_well_is_not_counted(tmp_path: Path) -> None:
    data = _input(_seed(tmp_path, []))
    outside = (A1[0] + 3300.0, A1[1])
    cells = [
        _record_cell(data, 0, *outside),
        _record_cell(data, 0, A1[0] + 10.0, A1[1]),
    ]
    survey = survey_well(_with_record(data, cells), "A1", LowMagSurveyParams())
    assert _near(survey, *outside, within_um=5.0) == 0
    assert len(survey.x_um) == 1


def test_a_record_cell_of_another_well_is_not_read_even_where_it_would_fit(
    tmp_path: Path,
) -> None:
    data = _input(_seed(tmp_path, []))
    beyond = len(data.scan.result.frames)
    own = _record_cell(data, 0, A1[0] + 10.0, A1[1])
    # Another well's cells, placed inside A1 so that only their well leaves them out:
    # one on a frame A1's scan has, one on a frame it has not (no SelectionError for A1).
    other = own.model_copy(update={"well": "B2", "x_um": A1[0] - 10.0})
    other_beyond = own.model_copy(update={"well": "B2", "frame": beyond})
    record = _with_record(data, [own, other, other_beyond])
    survey = survey_well(record, "A1", LowMagSurveyParams())
    assert survey.x_um.tolist() == [own.x_um]


def test_a_recorded_object_keeps_its_frame(tmp_path: Path) -> None:
    data = _input(_seed(tmp_path, _alone_in_their_frames(tmp_path)))
    record = _detected(data)
    assert len({c.frame for c in record}) > 1
    rows = _recorded_objects(_with_record(data, record), "A1", PIXEL_UM)
    assert rows[:, 4].tolist() == [float(c.frame) for c in record]


def test_a_record_naming_a_frame_the_scan_does_not_have_is_a_selection_error(
    tmp_path: Path,
) -> None:
    data = _input(_seed(tmp_path, []))
    beyond = len(data.scan.result.frames)
    record = _with_record(data, [_record_cell(data, beyond, *A1)])
    with pytest.raises(SelectionError, match="run cells again"):
        survey_well(record, "A1", LowMagSurveyParams())


def test_a_record_of_another_detector_is_not_read_and_the_frames_are(
    tmp_path: Path,
) -> None:
    data = _input(_seed(tmp_path, _alone_in_their_frames(tmp_path)))
    nowhere = (A1[0] + 1500.0, A1[1] + 1500.0)
    other = _with_record(data, [_record_cell(data, 0, *nowhere)], model="m.pth")
    params = LowMagSurveyParams()
    survey = survey_well(other, "A1", params)
    fallback = survey_well(_with_record(data, None), "A1", params)
    for name in ("x_um", "y_um", "diameter_um", "min_contrast", "tile_texture"):
        np.testing.assert_array_equal(getattr(survey, name), getattr(fallback, name))
    assert _near(survey, *nowhere, within_um=5.0) == 0


@pytest.mark.parametrize("placement", ["greedy", "lattice"])
def test_the_record_and_the_frames_give_the_same_choices_on_a_painted_scan(
    tmp_path: Path, placement: Literal["greedy", "lattice"]
) -> None:
    data = _input(_seed(tmp_path, _alone_in_their_frames(tmp_path)), fields_per_well=8)
    # The whole field counts and no tile is rough: on this small scan the touching
    # lattice keeps no field whose cells are 13.5 um inside its edges, and the
    # painted discs make their own tiles read as rough.
    params = LowMagSurveyParams(
        placement=placement, count_margin_um=0.0, max_texture=None
    )
    from_record = LowMagSurvey().select(_with_record(data, _detected(data)), params)
    from_frames = LowMagSurvey().select(_with_record(data, None), params)
    assert sum(c.score for c in from_record) >= 4
    np.testing.assert_allclose(
        [(c.x_um, c.y_um, c.score) for c in from_record],
        [(c.x_um, c.y_um, c.score) for c in from_frames],
        rtol=0.0,
        atol=1e-9,
    )
    assert {c.measures["objects_from_cells_record"] for c in from_record} == {1.0}
    assert {c.measures["objects_from_cells_record"] for c in from_frames} == {0.0}


def test_every_choice_says_whether_its_objects_came_from_the_record(
    tmp_path: Path,
) -> None:
    data, chosen = _seeded_selection(tmp_path)
    assert chosen
    assert all(c.measures["objects_from_cells_record"] == 0.0 for c in chosen)
    recorded = LowMagSurvey().select(
        _with_record(data, _detected(data)), LowMagSurveyParams()
    )
    assert recorded
    assert all(c.measures["objects_from_cells_record"] == 1.0 for c in recorded)


def test_the_fallback_is_logged_with_its_reason(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    data = _input(_seed(tmp_path, []), fields_per_well=2)
    params = LowMagSurveyParams(min_cells=0)
    cases = [
        (_with_record(data, None), "has no cells record"),
        (data, "made by 'm.pth'"),
    ]
    for case, reason in cases:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            LowMagSurvey().select(case, params)
        messages = [r.getMessage() for r in caplog.records if r.name == _LOGGER]
        assert len(messages) == 1
        assert "found the objects in the frames itself" in messages[0]
        assert reason in messages[0]
    caplog.clear()
    same = _with_record(data, [], sha256=detector_sha256(params.detection))
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        LowMagSurvey().select(same, params)
    assert not [r for r in caplog.records if r.name == _LOGGER]


def test_a_record_made_with_other_detection_parameters_is_read_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    data = _input(_seed(tmp_path, []), fields_per_well=2)
    cell = _record_cell(data, 0, A1[0] + 10.0, A1[1])
    other = _with_record(
        data, [cell], sha256=detector_sha256(DarkObjectParams(k_noise=4.0))
    )
    params = LowMagSurveyParams()
    survey = survey_well(other, "A1", params)
    assert survey.x_um.tolist() == [cell.x_um]
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        LowMagSurvey().select(other, params)
    messages = [r.getMessage() for r in caplog.records if r.name == _LOGGER]
    assert len(messages) == 1
    assert "other detection parameters" in messages[0]
