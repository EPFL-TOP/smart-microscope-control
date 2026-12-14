"""The synthetic tracker: a known shift of a textured stack comes back as the object's displacement (timelapse §2.4 D9)."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
import pytest

from smc.inference.tracker import RoiPx, Track, Tracker
from smc.testing.trackers import SyntheticTracker


def _stack(
    seed: int = 3, shape: tuple[int, int, int] = (3, 64, 80)
) -> npt.NDArray[np.uint16]:
    """A textured ZYX stack: smoothed noise, each plane a little dimmer than the middle one."""
    rng = np.random.default_rng(seed)
    noise = rng.random(shape[1:])
    # A 3 x 3 box blur keeps the texture correlating at sub-pixel shifts.
    padded = np.pad(noise, 1, mode="wrap")
    smooth = sum(
        padded[1 + dr : 1 + dr + shape[1], 1 + dc : 1 + dc + shape[2]]
        for dr in (-1, 0, 1)
        for dc in (-1, 0, 1)
    )
    planes = [smooth * (1.0 - 0.1 * abs(z - shape[0] // 2)) for z in range(shape[0])]
    return (np.stack(planes) * 4000.0).astype(np.uint16)


def test_the_synthetic_tracker_is_a_tracker_and_its_track_a_track() -> None:
    tracker = SyntheticTracker()
    assert isinstance(tracker, Tracker)
    assert isinstance(tracker.start("p1", _stack(), (), (1.0, 2.0)), Track)


def test_a_known_shift_is_returned_as_the_objects_displacement() -> None:
    reference = _stack()
    # The content moves 5 rows down and 3 columns left (np.roll wraps, as the texture does).
    moved = np.roll(reference, shift=(5, -3), axis=(1, 2))
    track = SyntheticTracker().start("p1", reference, (), (1.0, 2.0))

    step = track.update(moved, 1)

    assert step.dy_px == pytest.approx(5.0, abs=0.2)
    assert step.dx_px == pytest.approx(-3.0, abs=0.2)
    assert step.dz_planes == 0.0
    assert step.state == "tracking"
    assert step.rois == ()
    assert step.took_s >= 0.0


def test_the_same_stack_is_no_displacement() -> None:
    reference = _stack()
    step = (
        SyntheticTracker().start("p1", reference, (), (1.0, 2.0)).update(reference, 1)
    )
    assert (step.dx_px, step.dy_px) == pytest.approx((0.0, 0.0), abs=0.05)


def test_a_stack_of_another_shape_is_refused() -> None:
    track = SyntheticTracker().start("p1", _stack(), (), (1.0, 2.0))
    with pytest.raises(ValueError, match=r"\(3, 64, 81\).*\(3, 64, 80\)"):
        track.update(_stack(shape=(3, 64, 81)), 1)
    with pytest.raises(ValueError, match="ZYX"):
        SyntheticTracker().start("p1", _stack()[0], (), (1.0, 2.0))


def test_the_first_roi_cuts_the_reference() -> None:
    # The left half holds a texture that moves by (+4 rows, +6 columns); the right half a
    # texture that does not move. Cut to the left half, the step is the left half's.
    left = _stack(seed=5, shape=(3, 64, 40))
    right = _stack(seed=9, shape=(3, 64, 40))
    reference = np.concatenate([left, right], axis=2)
    moved = np.concatenate([np.roll(left, (4, 6), axis=(1, 2)), right], axis=2)
    roi = RoiPx(col0_px=0.0, row0_px=0.0, col1_px=40.0, row1_px=64.0)
    other = RoiPx(col0_px=40.0, row0_px=0.0, col1_px=80.0, row1_px=64.0)

    step = (
        SyntheticTracker()
        .start("p1", reference, (roi, other), (1.0, 2.0))
        .update(moved, 1)
    )
    whole = (
        SyntheticTracker().start("p1", reference, (other,), (1.0, 2.0)).update(moved, 1)
    )

    assert (step.dx_px, step.dy_px) == pytest.approx((6.0, 4.0), abs=0.2)
    assert step.rois == (roi, other)
    # The other box, which did not move, says so: the cut is the first ROI's.
    assert (whole.dx_px, whole.dy_px) == pytest.approx((0.0, 0.0), abs=0.2)
