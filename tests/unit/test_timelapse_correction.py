"""A tracker's step turned into a correction of the stage: the sign, the clamp, the drift (timelapse §2.7 D12)."""

from __future__ import annotations

import pytest

from smc.inference.tracker import TrackState, TrackStep
from smc.plugins.geometry import Matrix2
from smc.plugins.timelapse.correction import (
    Correction,
    correct,
    stage_step_um,
    target_um,
)

#: Measured on demo-sample with the camera turned 30° and mirrored (timelapse §1).
MEASURED: Matrix2 = ((-0.8652, 0.4993), (-0.4993, -0.866))
IDENTITY: Matrix2 = ((1.0, 0.0), (0.0, 1.0))


def _step(
    dx_px: float, dy_px: float, dz_planes: float = 0.0, state: TrackState = "tracking"
) -> TrackStep:
    return TrackStep(dx_px, dy_px, dz_planes, state, (), 0.001)


def _correct(
    drift: tuple[float, float, float],
    step: TrackStep,
    matrix: Matrix2 = IDENTITY,
    clamp_xy_um: float = 50.0,
    clamp_z_um: float = 20.0,
) -> tuple[tuple[float, float, float], Correction]:
    return correct(
        drift,
        step,
        matrix=matrix,
        z_step_um=2.0,
        clamp_xy_um=clamp_xy_um,
        clamp_z_um=clamp_z_um,
        z_owner="stage",
    )


def test_the_step_converts_with_plus_the_calibration_matrix() -> None:
    # §1: the object moved by (d_col, d_row) = (-6.95, 12.0) px when the sample drifted by
    # (12, -7) µm; +M @ (d_col, d_row) is that drift, the stage's correction.
    x_um, y_um, z_um = stage_step_um(_step(-6.95, 12.0), MEASURED, z_step_um=2.0)
    assert (x_um, y_um) == pytest.approx((12.01, -6.92), abs=0.05)
    assert z_um == 0.0


def test_a_step_in_planes_is_a_step_in_z() -> None:
    assert stage_step_um(_step(0.0, 0.0, dz_planes=1.5), IDENTITY, 2.0) == (
        0.0,
        0.0,
        3.0,
    )


def test_each_axis_is_clamped_per_step_and_the_drift_is_not() -> None:
    # An 80 µm step against a 50 µm clamp, twice: 50 µm each time, a drift of 100 µm.
    drift, first = _correct((0.0, 0.0, 0.0), _step(80.0, -10.0))
    assert first.applied_um == (50.0, -10.0, 0.0)
    assert first.step_um == (80.0, -10.0, 0.0)
    assert first.clamped is True
    drift, second = _correct(drift, _step(80.0, -10.0))
    assert drift == (100.0, -20.0, 0.0)
    assert second.clamped is True


def test_z_is_clamped_with_its_own_bound() -> None:
    drift, done = _correct((0.0, 0.0, 1.0), _step(3.0, 4.0, dz_planes=-15.0))
    # -15 planes of 2 µm is -30 µm, clamped to -20 µm.
    assert done.applied_um == (3.0, 4.0, -20.0)
    assert drift == (3.0, 4.0, -19.0)


def test_a_step_inside_the_clamp_is_not_clamped() -> None:
    drift, done = _correct((1.0, 2.0, 0.0), _step(49.5, -49.5))
    assert done.clamped is False
    assert drift == (50.5, -47.5, 0.0)


@pytest.mark.parametrize("state", ["waiting", "lost"])
def test_a_step_that_is_not_tracking_changes_no_drift(state: TrackState) -> None:
    drift, done = _correct((5.0, -3.0, 1.0), _step(20.0, 30.0, state=state))
    assert drift == (5.0, -3.0, 1.0)
    assert done.applied_um == (0.0, 0.0, 0.0)
    assert done.step_um == (20.0, 30.0, 0.0)
    assert done.clamped is False


def test_the_target_is_the_baseline_plus_the_drift_never_a_readback() -> None:
    # The stage landed 2 µm off at the last visit: the next target does not carry it.
    baseline = (1000.0, -500.0, 12.0)
    drift, _ = _correct((0.0, 0.0, 0.0), _step(7.0, -3.0))
    readback = (1009.0, -503.0, 12.0)
    target = target_um(baseline, drift)
    assert target == (1007.0, -503.0, 12.0)
    assert target != readback
