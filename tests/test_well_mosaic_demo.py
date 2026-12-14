"""The map scan's mosaic on the demo-sample stand: every cell where the sample put it (m5 §30.11, #927).

The unit tests place frames on a synthetic camera; this is the walk that matters to the
operator: the recipe's own 10x map scan, through the stand session's builder, on a stand whose
camera is turned 30 degrees and mirrored and whose plate is turned a little, and then the
simulated cells, which the sample put at known positions (``scatter_cells``), read back off the
float canvas of each well. A matrix placed wrong (a sign, a turn, a mirror) moves a cell by
tens of micrometres at the edge of a frame, so a cell within two canvas pixels of where the
sample put it proves the frame went where the camera looked, at the stage's readback.

The canvas is read as it is before the 8-bit stretch rounds it (``_Well.finish`` is wrapped to
copy it first: a finished well keeps only its 8 bits). The cells judged are the isolated ones
(no other spot within 30 um) that lie at least 20 px inside one frame of the well, so that no
seam or edge cuts them. The kept calibrations are measured first, as the recipe's own walks do
(a measurement that succeeds is kept, m3 §30.5).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from PIL import Image

from recipe_stand_ins import put_the_stand_ins
from smc.data.draw import Canvas
from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.geometry import pixel_of_stage
from smc.run import RunDocument
from smc.testing.sample_stand import scatter_cells
from smc.ui import well_mosaic as well_mosaic_mod
from smc.ui.controller import PlatePage
from test_recipe_demo import (
    ASKS,
    DEMO_SAMPLE,
    WAIT_S,
    _click,
    _keep_calibrations,
    _lock_by_hand,
    _open,
)

pytestmark = pytest.mark.demo

#: How near a cell must be on the canvas to where the sample put it (the plan's measure).
TOLERANCE_PX = 2.0
#: A cell is judged when no other spot of the sample is within this of it, and when it lies this
#: many frame pixels inside a frame (the plan's rule).
ISOLATION_UM = 30.0
MARGIN_PX = 20
#: The window the centroid is read in, in canvas pixels: smaller than the margin, in um.
WINDOW_PX = 3.5
#: A pixel is the cell's when it is this far above the window's median (counts; a cell is 3000
#: above the well's level, the texture is 40 and the noise of a block mean less).
CELL_FLOOR = 300.0
#: The plate's turn about A1. The recipe registers the plate from its walls, searched within
#: half a well's radius (1600 um) of where the holder puts each well: the far corner of a 96-well
#: plate is 117 mm from A1, so a turn of 1.2 degrees (the plan's) puts it 2.4 mm off and the
#: registration ends ``no registration``; half a degree is 1.0 mm.
PLATE_TURN_DEG = 0.5
#: The mean of the cells of a well (the sample's, which gives a well half of it in the first column
#: and one and a half times in the last): enough that the cells in a frame's interior are many.
CELLS_PER_WELL = 200


def _turned_profile(folder: Path) -> Path:
    """A copy of ``demo-sample`` with the camera turned 30 degrees and mirrored and the plate turned ``PLATE_TURN_DEG``."""
    text = DEMO_SAMPLE.read_text(encoding="utf-8")
    # Anchored at the line's start: ``camera_rotation_deg`` ends the same way.
    for old, new in (
        ("\nrotation_deg = 0.0 ", f"\nrotation_deg = {PLATE_TURN_DEG} "),
        ("\ncamera_rotation_deg = 0.0 ", "\ncamera_rotation_deg = 30.0 "),
        ("\nmirrored = false ", "\nmirrored = true "),
        # Many single spots: a few cells are in a frame's interior at the map's coverage.
        ("\ncells_per_well = 40 ", f"\ncells_per_well = {CELLS_PER_WELL} "),
        ("\ndoublet_fraction = 0.3 ", "\ndoublet_fraction = 0.0 "),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path = folder / "demo-sample-turned.toml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def turned(mm_available: bool, tmp_path: Path) -> Path:
    """The turned copy of the profile, every objective's calibration kept with it."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    profile = _turned_profile(tmp_path)
    _keep_calibrations(tmp_path / "scratch.json", profile=profile)
    return profile


@pytest.fixture
def make_page(tmp_path: Path) -> Iterator[Callable[[Path], PlatePage]]:
    pages: list[PlatePage] = []
    stands: list[Microscope] = []

    def make(profile: Path) -> PlatePage:
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(profile=profile)
            stands.append(stand)
            return stand

        page = PlatePage.closed(Profile.load(profile), run_doc, opener=opener)
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in stands:
            stand.close()


def _centroid(
    pixels: npt.NDArray[np.float32], col: float, row: float
) -> tuple[float, float]:
    """The centre of the cell near canvas pixel ``(col, row)``: the weighted mean of what stands above the window's median.

    Read on the float canvas, whose every pixel in the window is a placed one (the cell lies
    well inside a frame), so a ``nan`` here is a finding and not a pixel to skip.
    """
    rows = np.arange(
        max(0, math.floor(row - WINDOW_PX)), math.ceil(row + WINDOW_PX) + 1
    )
    cols = np.arange(
        max(0, math.floor(col - WINDOW_PX)), math.ceil(col + WINDOW_PX) + 1
    )
    rows = rows[rows < pixels.shape[0]]
    cols = cols[cols < pixels.shape[1]]
    grid_cols, grid_rows = np.meshgrid(cols, rows)
    inside = (grid_cols - col) ** 2 + (grid_rows - row) ** 2 <= WINDOW_PX**2
    values = pixels[grid_rows[inside], grid_cols[inside]].astype(np.float64)
    assert np.isfinite(values).all(), "a pixel beside the cell was never placed"
    weights = values - np.median(values)
    weights[weights < CELL_FLOOR] = 0.0
    assert weights.sum() > 0.0, "no cell on the canvas where the sample put one"
    return (
        float((weights * grid_cols[inside]).sum() / weights.sum()),
        float((weights * grid_rows[inside]).sum() / weights.sum()),
    )


def test_the_simulated_cells_are_within_two_canvas_pixels_of_their_true_positions(
    turned: Path,
    make_page: Callable[[Path], PlatePage],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The float canvas of each well, copied when the well is finished, before its 8 bits.
    floats: dict[str, tuple[Canvas, npt.NDArray[np.float32]]] = {}
    real_finish = well_mosaic_mod._Well.finish

    def copy_then_finish(self: Any, *, complete: bool) -> None:
        if self.mosaic is not None:
            floats[self.name] = (self.canvas, self.mosaic.pixels())
        real_finish(self, complete=complete)

    monkeypatch.setattr(well_mosaic_mod._Well, "finish", copy_then_finish)
    # After the map, version 7 reads the objects and chooses the fields (#946): stand-ins.
    put_the_stand_ins(monkeypatch)

    page = make_page(turned)
    assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASKS['focus-map']}"
    _lock_by_hand(page)
    # The click after the lock measures B3's plane and asks to confirm it (#926); the one that
    # confirms it maps the wells and stops at the focus question of the scan objective (#988);
    # the next one reads the objects and chooses the fields, and stops at the question of the
    # choice (#947): the mosaics are finished by then.
    assert _click(page) == f"Run the recipe: {ASKS['well-plane']}"
    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"
    assert page.join(WAIT_S)
    assert _click(page) == f"Run the recipe: {ASKS['choice']}"
    assert page.join(WAIT_S)

    doc = RunDocument.load(page.run_doc)
    assert sorted(floats) == ["B2", "B3"]
    assert sorted(record.well for record in doc.mosaics) == ["B2", "B3"]

    section = Profile.load(turned).sample
    assert section is not None
    assert (section.rotation_deg, section.camera_rotation_deg, section.mirrored) == (
        PLATE_TURN_DEG,
        30.0,
        True,
    )
    spots = np.array([(blob.x_um, blob.y_um) for blob in scatter_cells(section)])
    errors: list[float] = []
    for record in doc.mosaics:
        canvas, pixels = floats[record.well]
        # The record is the canvas's own (D44), and the camera is the turned one.
        assert (record.x_min_um, record.y_max_um, record.um_per_px) == (
            canvas.x_min_um,
            canvas.y_max_um,
            canvas.um_per_px,
        )
        assert abs(record.matrix_um_per_px[0][1]) > 0.2
        # Every field of the plan arrived: the well is whole, so a cell not found is the placement's.
        assert record.missing == ()
        assert len(record.fields) >= 8, record.fields
        for x_um, y_um in spots:
            col, row = canvas.px_of(float(x_um), float(y_um))
            if not (0.0 <= col < canvas.width_px and 0.0 <= row < canvas.height_px):
                continue  # another well's spot
            near = np.hypot(spots[:, 0] - x_um, spots[:, 1] - y_um)
            if (near < ISOLATION_UM).sum() > 1:
                continue
            if not any(
                MARGIN_PX <= c <= record.image_shape_px[1] - 1 - MARGIN_PX
                and MARGIN_PX <= r <= record.image_shape_px[0] - 1 - MARGIN_PX
                for c, r in (
                    pixel_of_stage(
                        field.x_um,
                        field.y_um,
                        float(x_um),
                        float(y_um),
                        matrix=record.matrix_um_per_px,
                        image_shape_px=record.image_shape_px,
                    )
                    for field in record.fields
                )
            ):
                continue
            found_col, found_row = _centroid(pixels, col, row)
            errors.append(math.hypot(found_col - col, found_row - row))

    # Cells that were judged, and each within the tolerance: the worst is what the Report says.
    assert len(errors) >= 20, errors
    assert max(errors) <= TOLERANCE_PX, sorted(errors)[-3:]

    # The PNG written is the picture the page serves, unflipped, and as large as the record says.
    mosaics = page.mosaics()
    assert mosaics is not None
    for record in doc.mosaics:
        picture = mosaics.picture(record.well)
        assert picture is not None
        with Image.open(page.run_doc.parent / record.file) as png:
            assert png.size == (record.width_px, record.height_px)
            assert np.array_equal(np.asarray(png), picture.grey)
