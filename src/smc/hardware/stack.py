"""A Z-stack is one call of the layer (ADR-0013, timelapse §2.6 D11).

Plane by plane today: for each target, the caller's ``before_plane`` (the time-lapse
passes ``ctx.raise_if_stopped``, so that a STOP takes no further plane), one absolute
Z move with the autofocus left as it is (``keep_autofocus=False``: the caller owns Z,
and a stack is never a reason to engage), its readback kept, then one snap. A
sequenced stack (a piezo, #135; the camera's sequence) later replaces the body,
never the signature, so the tools that call it do not change.

**Z is not moved back** at the end (FM-88): the next visit moves anyway, and a move
back would be a move nobody asked for. Every error is the layer's and passes as it
came: a refusal, a halt, a stop of the motion.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import numpy.typing as npt

from smc.hardware.capabilities import Camera, ZStage
from smc.hardware.errors import HardwareError

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = ["Stack", "acquire_stack"]


@dataclass(frozen=True, slots=True)
class Stack:
    """The planes of one stack, in the order of ``targets_um``, with where each was taken."""

    #: ``(Z, Y, X)``, in the camera's dtype.
    planes: npt.NDArray[Any]
    #: Each plane's Z, read back after its move.
    z_um: tuple[float, ...]
    targets_um: tuple[float, ...]


def _nothing() -> None:
    """The default ``before_plane``: nothing is checked between planes."""


def acquire_stack(
    microscope: Microscope,
    targets_um: Sequence[float],
    *,
    before_plane: Callable[[], None] = _nothing,
) -> Stack:
    """Move to each Z of ``targets_um`` and snap, in that order; Z stays at the last plane.

    Raises:
        ValueError: ``targets_um`` is empty.
        CapabilityMissingError: The stand has no ``ZStage`` (or no ``Camera``).
        HardwareError: A frame of another shape than the first; the layer's own
            errors (a refusal, a halt, a fault) pass unchanged, and so does
            whatever ``before_plane`` raises.
    """
    targets = tuple(float(z) for z in targets_um)
    if not targets:
        raise ValueError("a stack needs at least one Z target")
    z_stage = microscope.require(ZStage)
    camera = microscope.require(Camera)
    frames: list[npt.NDArray[Any]] = []
    readbacks: list[float] = []
    for z_um in targets:
        before_plane()
        readbacks.append(float(z_stage.move_to_um(z_um, keep_autofocus=False)))
        frame = np.asarray(camera.snap())
        if frames and frame.shape != frames[0].shape:
            raise HardwareError(
                f"the camera gave a frame of shape {frame.shape} at Z {z_um:g} µm, "
                f"after {frames[0].shape} at the stack's first plane: a binning or a "
                "region of interest changed during the stack"
            )
        frames.append(frame)
    return Stack(planes=np.stack(frames), z_um=tuple(readbacks), targets_um=targets)
