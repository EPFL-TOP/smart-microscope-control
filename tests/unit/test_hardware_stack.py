"""``acquire_stack`` on the fake core: move, snap, in order, and Z left at the last plane (timelapse §2.6 D11)."""

from __future__ import annotations

import numpy as np
import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import ZStage
from smc.hardware.errors import HardwareError
from smc.hardware.stack import acquire_stack
from smc.testing import FakeCore


class _StopAskedError(Exception):
    """What the test's ``before_plane`` raises: a STOP asked between two planes."""


def _moves_and_snaps(fake_core: FakeCore) -> list[str]:
    return [
        line
        for line in fake_core.log
        if line.startswith(("setPosition(", "snapImage("))
    ]


def test_each_plane_is_moved_then_snapped_in_order(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    # Each frame carries the Z it was snapped at, so the planes' order is read in the pixels.
    fake_core.image_shape = (4, 6)
    fake_core.frame_source = lambda _x, _y, z: np.full((4, 6), 100 + z, np.uint16)
    fake_core.log.clear()

    stack = acquire_stack(fake_microscope, [8.0, 10.0, 12.0])

    focus = fake_core.getFocusDevice()
    assert _moves_and_snaps(fake_core) == [
        f"setPosition({focus!r}, 8.0)",
        "snapImage()",
        f"setPosition({focus!r}, 10.0)",
        "snapImage()",
        f"setPosition({focus!r}, 12.0)",
        "snapImage()",
    ]
    assert stack.planes.shape == (3, 4, 6)
    assert stack.planes.dtype == np.uint16
    assert [int(plane[0, 0]) for plane in stack.planes] == [108, 110, 112]
    assert stack.targets_um == (8.0, 10.0, 12.0)
    assert stack.z_um == pytest.approx((8.0, 10.0, 12.0))


def test_z_is_not_moved_back_after_the_stack(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    z_stage = fake_microscope.require(ZStage)
    z_stage.move_to_um(3.0)
    fake_core.log.clear()

    acquire_stack(fake_microscope, [-2.0, 0.0, 2.0])

    focus = fake_core.getFocusDevice()
    moves = [line for line in fake_core.log if line.startswith("setPosition(")]
    assert moves[-1] == f"setPosition({focus!r}, 2.0)"
    assert f"setPosition({focus!r}, 3.0)" not in moves
    assert z_stage.position_um() == pytest.approx(2.0)


def test_a_stop_before_a_plane_takes_no_more_planes(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    calls = [0]

    def before_plane() -> None:
        calls[0] += 1
        if calls[0] == 3:
            raise _StopAskedError

    fake_core.log.clear()
    with pytest.raises(_StopAskedError):
        acquire_stack(fake_microscope, [1.0, 2.0, 3.0, 4.0], before_plane=before_plane)

    focus = fake_core.getFocusDevice()
    assert _moves_and_snaps(fake_core) == [
        f"setPosition({focus!r}, 1.0)",
        "snapImage()",
        f"setPosition({focus!r}, 2.0)",
        "snapImage()",
    ]


def test_a_frame_of_another_shape_is_a_hardware_error(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    shapes = iter([(4, 6), (4, 6), (5, 6)])
    fake_core.frame_source = lambda _x, _y, _z: np.zeros(next(shapes), np.uint16)

    with pytest.raises(HardwareError, match=r"\(5, 6\).*\(4, 6\)"):
        acquire_stack(fake_microscope, [1.0, 2.0, 3.0])


def test_no_target_is_refused_before_anything_moves(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    fake_core.log.clear()
    with pytest.raises(ValueError, match="at least one"):
        acquire_stack(fake_microscope, [])
    assert _moves_and_snaps(fake_core) == []
