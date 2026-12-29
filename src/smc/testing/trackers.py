"""The synthetic tracker: phase correlation of a stack's projection against its first (timelapse §2.4 D9).

A tool for the demo stand, named so; it is no model of an embryo. The demo sample is
one flat plane (``synthetic.py``), so the tracker is 2-D: it projects each stack to
its maximum over Z, cuts the first ROI's box when there is one, and returns the
displacement of the content from the reference, measured by
``skimage.registration.phase_cross_correlation``. That function returns the shift
that registers the moving image onto the reference, so the object's displacement is
its negative (measured on ``demo-sample``, timelapse §1).

Registered as ``synthetic`` in the group ``smc.trackers`` by smc's own
``pyproject.toml``: ``smc.inference`` reaches it by that name only.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
import numpy.typing as npt

from smc.inference.tracker import RoiPx, TrackStep

__all__ = ["SyntheticTrack", "SyntheticTracker"]

#: The sub-pixel precision of the correlation: a tenth of a pixel.
_UPSAMPLE = 10


def _phase_shift(reference: npt.NDArray[Any], moving: npt.NDArray[Any]) -> Any:
    """The shift that registers ``moving`` onto ``reference``, ``(rows, columns)``.

    scikit-image is imported here, at the first update, so that ``import
    smc.testing`` stays light; its function is unannotated, which ``mypy --strict``
    refuses at the call, so it is bound with the shape of what it returns (as
    ``camera_calibration/algorithm.py`` does).
    """
    from skimage import registration

    correlate: Callable[..., tuple[Any, Any, Any]] = (
        registration.phase_cross_correlation
    )
    shift, _, _ = correlate(reference, moving, upsample_factor=_UPSAMPLE)
    return shift


def _projected(stack: npt.NDArray[Any], roi: RoiPx | None) -> npt.NDArray[np.float64]:
    """The maximum over Z of ``stack``, as ``float64``, cut to ``roi``'s box when one is given."""
    # Declared: numpy 2.6's stubs type this chain as ``Any``.
    projection: npt.NDArray[np.float64] = (
        np.asarray(stack).max(axis=0).astype(np.float64)
    )
    if roi is None:
        return projection
    height, width = projection.shape
    col0 = max(0, math.floor(roi.col0_px))
    row0 = max(0, math.floor(roi.row0_px))
    col1 = min(width, math.ceil(roi.col1_px))
    row1 = min(height, math.ceil(roi.row1_px))
    if col1 - col0 < 2 or row1 - row0 < 2:
        raise ValueError(
            f"the ROI ({roi.col0_px}, {roi.row0_px}) to ({roi.col1_px}, {roi.row1_px}) "
            f"px leaves less than 2 x 2 pixels of a {width} x {height} frame"
        )
    return projection[row0:row1, col0:col1]


class SyntheticTrack:
    """One position's track: the reference projection, and the boxes as they were given."""

    def __init__(self, reference: npt.NDArray[Any], rois: Sequence[RoiPx]) -> None:
        stack = np.asarray(reference)
        if stack.ndim != 3:
            raise ValueError(
                f"the synthetic tracker takes a ZYX stack; the reference has shape "
                f"{stack.shape}"
            )
        self._shape = stack.shape
        self._rois = tuple(rois)
        self._roi = self._rois[0] if self._rois else None
        self._reference = _projected(stack, self._roi)

    def update(self, stack: npt.NDArray[Any], t: int) -> TrackStep:
        """The content's displacement from the reference, in pixels; ``dz_planes`` 0 (a flat sample).

        Raises:
            ValueError: ``stack`` is not 3-D or not of the reference's shape; both
                shapes are named.
        """
        started = time.perf_counter()
        moving = np.asarray(stack)
        if moving.ndim != 3 or moving.shape != self._shape:
            raise ValueError(
                f"the stack has shape {moving.shape}, the reference {self._shape}: "
                "the synthetic tracker compares stacks of one shape"
            )
        shift = _phase_shift(self._reference, _projected(moving, self._roi))
        return TrackStep(
            dx_px=-float(shift[1]),
            dy_px=-float(shift[0]),
            dz_planes=0.0,
            state="tracking",
            rois=self._rois,
            took_s=time.perf_counter() - started,
        )


class SyntheticTracker:
    """Phase correlation on the maximum projection, for the demo stand (D9)."""

    name = "synthetic"
    identity = "synthetic:phase-correlation:v1"

    def start(
        self,
        position: str,
        stack: npt.NDArray[Any],
        rois: Sequence[RoiPx],
        voxel_um: tuple[float, float],
    ) -> SyntheticTrack:
        """Keep ``stack``'s projection as the reference; nothing is measured (D8)."""
        return SyntheticTrack(stack, rois)
