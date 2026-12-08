"""``plate-walls`` at two magnifications: the same walls register at 0.65 and at 1.625 µm per pixel (m3 §17.10, #846).

The recipe registers the plate at the stand's lowest-magnification objective that is calibrated
(m5 §28.12): the 4x on the Ti2-E once a calibration there is kept, the 10x elsewhere. m3 §17.10
D1 says that every bound of ``plate-walls`` that is a length on the plate is in µm or a fraction
of the field already, so that the plugin needs no change for it; this module keeps it so. The
same 96-well plate, turned 1.2° with A1 at the origin, is seen by a camera turned 30° and
mirrored on a 384 x 512 frame, at each pixel size in turn (a ``SampleCamera`` built at that size
on ``demo_microscope_with_sample``, as m3 §17.10.1's measurement did); ``camera-calibration``
runs first on the same run document, and A1, H12 and H1 are given at their rough references.

The expected centres come from the plate's geometry, written out here, never from a result
(FM-124).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy.typing as npt
import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import Camera
from smc.plugins import run_plugin
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
)
from smc.plugins.plate_walls.plugin import PlateWallsParams, PlateWallsPlugin
from smc.plugins.slots import CameraCalibration, PlateResult, WellRef
from smc.run import StageStatus
from smc.testing.fixtures import SampleMicroscopeFactory
from smc.testing.synthetic import PlateSample, SampleCamera

pytestmark = [pytest.mark.demo, pytest.mark.filterwarnings("error::RuntimeWarning")]

SHAPE = (384, 512)  # (height, width): not square, on purpose (FM-73)
CAMERA_DEG = 30.0
MIRRORED = True
PLATE_DEG = 1.2
PITCH_UM = 9000.0  # the 96-well plate's
#: The two pixel sizes of m3 §17.10.3: the demo's 10x, and two and a half times larger.
SIZES_UM = (0.65, 1.625)
#: Where each well is off from where the operator "centred" it, as in test_plate_walls_demo.
ROUGH_UM = {"A1": (300.0, -200.0), "H12": (-250.0, 150.0), "H1": (200.0, 250.0)}
#: The wells' (column, row) indices, written out here and not read from useq.
INDEX = {"A1": (0, 0), "H1": (0, 7), "H12": (11, 7)}


def _truth(well: str) -> tuple[float, float]:
    """A well's centre: ``A1 + R(theta) * (col * pitch, -row * pitch)``, as the plate is placed."""
    col, row = INDEX[well]
    angle = math.radians(PLATE_DEG)
    dx, dy = col * PITCH_UM, -row * PITCH_UM
    return (
        math.cos(angle) * dx - math.sin(angle) * dy,
        math.sin(angle) * dx + math.cos(angle) * dy,
    )


def _refs() -> tuple[WellRef, ...]:
    refs = []
    for well in ("A1", "H12", "H1"):
        x, y = _truth(well)
        off_x, off_y = ROUGH_UM[well]
        refs.append(WellRef(well=well, x_um=x + off_x, y_um=y + off_y))
    return tuple(refs)


class _Counting(SampleCamera):
    """A sample camera that counts its snaps; ``snaps`` is set back to 0 after the calibration."""

    snaps = 0

    def snap(self) -> npt.NDArray[Any]:
        self.snaps += 1
        return super().snap()


def _register_at(
    factory: SampleMicroscopeFactory, pixel_size_um: float, run_doc: Path
) -> tuple[PlateResult, int]:
    """The calibration, then the registration, at ``pixel_size_um``: the plate and the frames the walls took."""
    sample = PlateSample("96-well", (0.0, 0.0), PLATE_DEG, seed=11)
    stand: Microscope = factory(
        sample,
        pixel_size_um=pixel_size_um,
        shape=SHAPE,
        camera_rotation_deg=CAMERA_DEG,
        mirrored=MIRRORED,
    )
    # The demo moves at 10 mm/s; at 100 000 a 100 mm move takes 13 ms (measured).
    stand.core.setProperty("XY", "Velocity", "100000")
    camera = _Counting(
        stand,
        sample,
        pixel_size_um=pixel_size_um,
        shape=SHAPE,
        camera_rotation_deg=CAMERA_DEG,
        mirrored=MIRRORED,
    )
    stand.override(Camera, camera)
    calibrated = run_plugin(
        CameraCalibrationPlugin(), stand, CameraCalibrationParams(), run_doc
    )
    assert calibrated.status is StageStatus.done, calibrated.error
    assert calibrated.result is not None
    measured = CameraCalibration.model_validate(calibrated.result)
    assert measured.pixel_size_um == pytest.approx(pixel_size_um, rel=0.03)
    camera.snaps = 0
    record = run_plugin(
        PlateWallsPlugin(),
        stand,
        PlateWallsParams(plate="96-well", refs=_refs()),
        run_doc,
    )
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return PlateResult.model_validate(record.result), camera.snaps


def test_the_same_walls_register_at_two_pixel_sizes(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    frames: dict[float, int] = {}
    for size_um in SIZES_UM:
        plate, snaps = _register_at(
            demo_microscope_with_sample, size_um, tmp_path / f"run-{size_um}.json"
        )

        assert plate.method == "wall-images"
        assert [ref.well for ref in plate.refs] == ["A1", "H12", "H1"]
        for ref in plate.refs:
            error_um = math.dist((ref.x_um, ref.y_um), _truth(ref.well))
            assert error_um < 1.0, (size_um, ref.well, error_um)
        # m3 §17.10 D3: the result names the pixel size it used, the calibration's measured one.
        assert plate.walls is not None
        assert plate.walls.pixel_size_um == pytest.approx(size_um, rel=0.03)
        assert plate.walls.frames == snaps
        frames[size_um] = snaps

    # A larger pixel is a larger field and a longer step: fewer frames for the same walls
    # (m3 §17.10.1 measured 42 and 24).
    small, large = SIZES_UM
    assert frames[large] < frames[small], frames
