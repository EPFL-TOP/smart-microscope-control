"""A camera frame as the page keeps and shows it (m5 §2.2): numpy only, no Panel, no device.

The frame is kept exactly as the camera gave it, and what reaches the screen is
a copy: ``display_image`` stretches and strides a copy, so the measurement is
never rescaled and no session's drawing changes what another session sees.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import cast

import numpy as np
import numpy.typing as npt

__all__ = [
    "MAX_MEAN_FRAMES",
    "SMOOTHING_FRAMES",
    "SPOT_RADIUS_PX",
    "Box",
    "Frame",
    "FrameMean",
    "Spot",
    "display_image",
]

#: The percentiles of the stretch: a hot pixel or a dead one must not decide the contrast.
_LOW_PERCENTILE = 0.5
_HIGH_PERCENTILE = 99.5

#: What the page's *Smoothing* select offers besides *off* (m5 §24.4): the number of
#: frames of Live a mean is made of. About a second and a half of the past at 8 frames
#: and the Ti2-E's six frames a second.
SMOOTHING_FRAMES = (2, 4, 8)

#: The most frames a ``FrameMean`` takes. The sum is kept in ``uint32``, exact up to
#: 65 537 frames of 16 bits; 1024 is a bound the page never nears and that keeps a
#: mistaken argument from holding gigabytes of references.
MAX_MEAN_FRAMES = 1024


@dataclass(frozen=True, slots=True)
class Frame:
    """One frame, snapped by the page or handed by a plugin's run, and what the page needs to say of it.

    ``image`` is the camera's own array, never rescaled and read-only, so that
    the sessions that draw it cannot change it. ``number`` counts the
    controller's frames from 1, snaps, live and a run's alike: a view redraws
    when it changes, never on the tick alone (FM-145, FM-151).
    ``pixel_size_um`` is ``0.0`` when the camera does not know it, as ``smc
    snap`` writes it, and ``xy_um`` is ``None`` when the stand has no XY stage
    or cannot read it. A plugin's frame (m3 §25.5) is not read from the camera
    by the page, so what the page did not read is said to be unknown, never
    guessed: ``bit_depth`` is ``0`` (``display_image`` then stretches a flat
    frame against the dtype's range), ``exposure_ms`` is ``None`` and
    ``pixel_size_um`` is ``0.0``.

    ``series`` is ``None`` for a snap and for a plugin's frame; a frame of Live
    carries the controller's series number: the frames of one series were taken
    with nothing moved between them from the page, so that a view may average
    them for the screen (m5 §24.4). It is the controller's note on how the frame
    was taken, never a property of the image.
    """

    number: int
    image: npt.NDArray[np.uint8] | npt.NDArray[np.uint16]
    bit_depth: int
    exposure_ms: float | None
    pixel_size_um: float
    xy_um: tuple[float, float] | None
    taken_utc: datetime
    summary: str
    series: int | None = None


@dataclass(frozen=True, slots=True)
class Box:
    """A box over a frame, in the frame's own pixels (m5 §24.2 D6).

    ``(row0, col0)`` and ``(row1, col1)`` are the box's **edges**, in
    ``Cell.box_px``'s order: a pixel ``(r, c)`` covers ``[c, c + 1) x [r, r + 1)``,
    so a box that encloses one pixel is ``(r, c, r + 1, c + 1)``. They are floats
    because a cells file is data and a detector may give a fraction of a pixel; a
    box that is not finite or encloses no area is not drawn by the view that is
    given it. ``colour`` is a CSS colour and ``text`` is drawn at the box's top
    left, as canvas text and never as markup (FM-139).
    """

    row0: float
    col0: float
    row1: float
    col1: float
    colour: str
    text: str = ""


#: A spot's circle, in screen pixels whatever the zoom: the operator's tool takes a click within
#: it for a click on the mark it draws (timelapse D27, ``smc.ui.marks.MARK_RADIUS_PX``).
SPOT_RADIUS_PX = 12


@dataclass(frozen=True, slots=True)
class Spot:
    """A point over a frame, in the frame's own pixels, drawn as a circle of a fixed size on the screen (timelapse D27).

    A mark on a well's mosaic: its circle stays the size a click reaches whatever the zoom,
    so the operator sees where a click removes it. ``(row, col)`` is a point, not a pixel's
    corner (pixel ``(r, c)`` covers ``[c, c + 1) x [r, r + 1)``); a point that is not finite
    is not drawn. ``text`` is drawn beside it as canvas text, never as markup (FM-139).
    """

    row: float
    col: float
    colour: str
    text: str = ""


class FrameMean:
    """The mean of the last frames of one series, for the screen only (m5 §24.2 D7).

    Live's frames differ by the camera's noise, and a screen that shows them as
    they come shows pixels changing for ever. A view that wants it calmer holds
    one of these: **the mean is the view's own**, made from the frame the view
    is given into a new array, never kept on the ``Frame`` and never written
    into it, so that what a snap, a scan or a tool reads stays the camera's
    (FM-281, "a display transform that reaches what a tool reads").

    It averages only frames of one series (``Frame.series``): a move from the
    page, a new Live, a snap or a frame of another shape or dtype starts it again
    from that frame, so that a move is shown sharp at once and never as a blur
    of where the stage was. It keeps references to the frames' read-only arrays,
    not copies: eight frames of 2048 x 2048 cost no memory of their own.

    Not thread-safe, and it need not be: a view calls it on the server's loop,
    once per frame it draws.
    """

    def __init__(self, frames: int) -> None:
        """A mean of up to ``frames`` frames.

        Raises:
            ValueError: ``frames`` is below 1 or above ``MAX_MEAN_FRAMES``; the
                message names it.
        """
        if not 1 <= frames <= MAX_MEAN_FRAMES:
            raise ValueError(
                f"a mean of {frames} frames is refused: it takes 1 to "
                f"{MAX_MEAN_FRAMES} frames"
            )
        self._images: deque[npt.NDArray[np.uint8] | npt.NDArray[np.uint16]] = deque(
            maxlen=frames
        )
        self._series: int | None = None

    @property
    def count(self) -> int:
        """How many frames the mean is of now: up to the most it takes, 0 before the first."""
        return len(self._images)

    def add(self, frame: Frame) -> npt.NDArray[np.uint8] | npt.NDArray[np.uint16]:
        """Take ``frame`` and return the mean of the frames held, in the frame's dtype and shape.

        With one frame held the mean is that frame's own array; with more it is
        a new array: the sum in ``uint32`` (exact: no 16-bit sum of eight frames
        fits in 16 bits), divided by the count and rounded half to even by
        ``np.rint``, so that ``display_image`` takes it as it takes a frame.
        """
        image = frame.image
        held = self._images[-1] if self._images else None
        if (
            frame.series is None
            or frame.series != self._series
            or held is None
            or held.shape != image.shape
            or held.dtype != image.dtype
        ):
            self._images.clear()
        self._series = frame.series
        self._images.append(image)
        count = len(self._images)
        if count == 1:
            return image
        total = np.zeros(image.shape, dtype=np.uint32)
        for each in self._images:
            total += each
        mean = np.rint(total / count).astype(image.dtype)
        return cast("npt.NDArray[np.uint8] | npt.NDArray[np.uint16]", mean)


def display_image(
    image: npt.NDArray[np.uint8] | npt.NDArray[np.uint16],
    *,
    bit_depth: int,
    max_side_px: int = 1024,
    stretch: bool = True,
) -> npt.NDArray[np.uint8]:
    """The frame as 8-bit grey for the screen, in the camera's orientation (row 0 is the top row).

    A frame larger than ``max_side_px`` is strided, not averaged: the screen
    needs the picture, not a measurement, and a stride is cheap enough for live
    (m5 §5). The stretch is the 0.5 to 99.5 percentile of what is shown. A
    **flat** frame has no range to stretch, and stretching it would show noise,
    or a black one white: it is shown against the camera's range (``bit_depth``
    bits, or the dtype's when ``bit_depth`` cannot be that), so a saturated frame
    is white and a dark one black. The function never flips: Bokeh draws an
    image's first row at its ``y``, and the image view flips its range so that
    this row is on top (m5 §24.1).

    ``stretch=False`` is for a picture that is already the screen's 8 bits, whose
    greys mean something (a well's mosaic: the dark grey of the pixels no frame
    reached is not black, m5 §30.11 D39): it is strided and nothing else, since
    stretching it again would turn that grey white when most of the picture is it
    (measured on the mosaic of three fields of a well). Only an ``uint8`` picture is
    taken so.

    Raises:
        ValueError: The frame is not 2-D ``uint8`` or ``uint16`` (``uint8`` with
            ``stretch=False``); the message names its dtype and shape.
    """
    allowed = (np.uint8, np.uint16) if stretch else (np.uint8,)
    if not (image.ndim == 2 and image.dtype in allowed):
        raise ValueError(f"a {image.dtype} frame of shape {image.shape} is not shown")
    height, width = image.shape
    stride = max(1, math.ceil(max(height, width) / max_side_px))
    if not stretch:
        return np.ascontiguousarray(image[::stride, ::stride], dtype=np.uint8)
    seen = image[::stride, ::stride].astype(np.float64)
    low, high = (
        float(v) for v in np.percentile(seen, (_LOW_PERCENTILE, _HIGH_PERCENTILE))
    )
    if high <= low:
        dtype_bits = 8 * image.dtype.itemsize
        bits = bit_depth if 1 <= bit_depth <= dtype_bits else dtype_bits
        scaled = seen * 255.0 / (2**bits - 1)
    else:
        # Multiplied before it is divided: 255 / (high - low) rounds, and the
        # brightest pixel would show as 254.
        scaled = (seen - low) * 255.0 / (high - low)
    return np.asarray(np.clip(scaled, 0.0, 255.0).astype(np.uint8), dtype=np.uint8)
