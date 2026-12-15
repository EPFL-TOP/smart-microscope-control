"""The drifting demo sample (timelapse §2.5 D10): an object is imaged at its position plus ``v * t``.

Each snap draws fresh noise, so two frames are compared by the shift that registers one onto
the other (phase correlation), never pixel by pixel. The camera's ``clock`` is the test's.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from skimage import registration

from smc.hardware import Microscope
from smc.hardware.capabilities import Camera, ObjectiveTurret, XYStage
from smc.hardware.profile import Profile
from smc.testing.sample_stand import StandSampleCamera

pytestmark = pytest.mark.demo

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
#: Inside well B2 of the centred 96-well plate (A1 at (-49 500, 31 500) µm): cells to see.
B2_UM = (-40_500.0, 22_500.0)
_correlate: Callable[..., tuple[Any, Any, Any]] = registration.phase_cross_correlation

Opener = Callable[..., AbstractContextManager[Microscope]]


@contextmanager
def _open(**sample: object) -> Iterator[Microscope]:
    profile = Profile.load(DEMO_SAMPLE)
    assert profile.sample is not None
    changed = profile.model_copy(
        update={"sample": profile.sample.model_copy(update=sample)}
    )
    microscope = Microscope.open(changed, dry_run=False)
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def opened(mm_available: bool) -> Opener:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    return _open


def _snap_at(microscope: Microscope, x_um: float, y_um: float) -> np.ndarray:
    microscope.require(XYStage).move_to_um(x_um, y_um)
    return np.asarray(microscope.require(Camera).snap(), dtype=np.float64)


def _shift_px(reference: np.ndarray, moving: np.ndarray) -> tuple[float, float]:
    shift, _, _ = _correlate(reference, moving, upsample_factor=10)
    return float(shift[0]), float(shift[1])


def test_a_drifting_sample_shows_an_object_at_its_position_plus_the_drift(
    opened: Opener,
) -> None:
    # A camera with both an objective's shift and a drift: the render takes the stage at its
    # position minus the shift minus the drift, so after 50 s at (0.2, -0.1) µm/s the plate
    # under the stage at S is the plate a still sample shows at S - (10, -5).
    with opened(
        drift_um_per_s=(0.2, -0.1),
        objective_shift_um={"Nikon 10X S Fluor": (7.0, -3.0)},
    ) as microscope:
        camera = microscope.require(Camera)
        assert isinstance(camera, StandSampleCamera)
        assert microscope.require(ObjectiveTurret).current() == "Nikon 10X S Fluor"
        now = [0.0]
        camera.clock = lambda: now[0]
        x_um, y_um = B2_UM
        still_back = _snap_at(microscope, x_um - 10.0, y_um + 5.0)
        now[0] = 50.0
        drifted = _snap_at(microscope, x_um, y_um)
        not_followed = _snap_at(microscope, x_um - 10.0, y_um + 5.0)

    assert _shift_px(still_back, drifted) == pytest.approx((0.0, 0.0), abs=0.3)
    # The control: the stage that did not follow the drift sees the plate 11.2 px away
    # (sqrt(10² + 5²) µm at 1.0 µm per pixel), so the comparison above can fail.
    rows, cols = _shift_px(still_back, not_followed)
    assert (rows**2 + cols**2) ** 0.5 == pytest.approx(11.18, abs=0.5)


def test_no_drift_changes_no_frame(opened: Opener) -> None:
    with opened() as microscope:
        camera = microscope.require(Camera)
        assert isinstance(camera, StandSampleCamera)
        read: list[float] = []

        def clock() -> float:
            read.append(1.0e6)
            return 1.0e6

        camera.clock = clock
        x_um, y_um = B2_UM
        first = _snap_at(microscope, x_um, y_um)
        second = _snap_at(microscope, x_um, y_um)
    # A still sample never reads the clock, and a million seconds move nothing.
    assert read == []
    assert _shift_px(first, second) == pytest.approx((0.0, 0.0), abs=0.3)
