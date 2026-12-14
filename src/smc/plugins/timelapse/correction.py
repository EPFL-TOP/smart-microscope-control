"""A tracker's step turned into a correction of the stage: pure, in one place (timelapse §2.7 D12, ADR-0013).

The step is the object's displacement in the frame's axes; the stage follows it with
``+M @ (d_col, d_row)``, ``M`` the camera calibration's matrix, rotation and mirror
included (measured on ``demo-sample``, timelapse §1: a sample that drifted by ``+d``
gave ``M @ (d_col, d_row) = d``). Each axis of a step is clamped per step, as
LiLiTTool does, and the drift itself is unbounded: a slow creep over a night is
followed whole, and one wild step moves the stage by the clamp at most.

The target of a visit is the position's baseline plus the drift, **never a
readback** (LiLiTTool's invariant): a stage that landed 2 µm off does not move the
next target by 2 µm.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from smc.inference.tracker import TrackStep
from smc.plugins.geometry import Matrix2

__all__ = ["Correction", "correct", "stage_step_um", "target_um"]

Vector3 = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class Correction:
    """What one step did to a position's drift."""

    #: The step in stage axes, before the clamp.
    step_um: Vector3
    #: After the clamp; Z 0.0 where the autofocus owns Z.
    applied_um: Vector3
    #: Whether any axis was clamped.
    clamped: bool


def stage_step_um(step: TrackStep, matrix: Matrix2, z_step_um: float) -> Vector3:
    """``(m00*dx + m01*dy, m10*dx + m11*dy, dz_planes * z_step_um)``: ``+M @ (d_col, d_row)`` (§1)."""
    (m00, m01), (m10, m11) = matrix
    return (
        m00 * step.dx_px + m01 * step.dy_px,
        m10 * step.dx_px + m11 * step.dy_px,
        step.dz_planes * z_step_um,
    )


def _clamp(value: float, bound: float) -> float:
    return max(-bound, min(bound, value))


def correct(
    drift_um: Vector3,
    step: TrackStep,
    *,
    matrix: Matrix2,
    z_step_um: float,
    clamp_xy_um: float,
    clamp_z_um: float,
    z_owner: Literal["stage"],
) -> tuple[Vector3, Correction]:
    """The new drift, and what was done (D12).

    A step whose state is not ``"tracking"`` changes nothing: its ``applied_um`` is
    zero and the drift is returned as it was. ``z_owner`` is ``"stage"`` in this
    version (D4); #556 adds the autofocus, under which Z is not applied.
    """
    raw = stage_step_um(step, matrix, z_step_um)
    if step.state != "tracking":
        return drift_um, Correction(
            step_um=raw, applied_um=(0.0, 0.0, 0.0), clamped=False
        )
    bounds = (clamp_xy_um, clamp_xy_um, clamp_z_um if z_owner == "stage" else 0.0)
    applied = (
        _clamp(raw[0], bounds[0]),
        _clamp(raw[1], bounds[1]),
        _clamp(raw[2], bounds[2]),
    )
    clamped = applied != raw
    new_drift = (
        drift_um[0] + applied[0],
        drift_um[1] + applied[1],
        drift_um[2] + applied[2],
    )
    return new_drift, Correction(step_um=raw, applied_um=applied, clamped=clamped)


def target_um(baseline_um: Vector3, drift_um: Vector3) -> Vector3:
    """A visit's target: the baseline plus the drift, never a readback (D12)."""
    return (
        baseline_um[0] + drift_um[0],
        baseline_um[1] + drift_um[1],
        baseline_um[2] + drift_um[2],
    )
