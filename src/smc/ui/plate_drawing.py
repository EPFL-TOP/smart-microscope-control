"""What the plate map draws, as plain data: wells, fields, the route, the sides (m5 §24.5, #680).

The pure model of ``smc.ui.plate_map``: the page builds a ``PlateDrawing`` from the
controller's view, a notebook from a run folder (``smc.ui.scan_drawing``), and the map
draws either the same way. It imports the standard library alone (no numpy, nothing
of ``smc``), so that the map's own import stays as light as the image view's (D1).

Two rules it keeps:

* **A field is a turned rectangle, not a polygon.** Every field of a layer has one
  camera, so its shape is one ``(width, height, angle)`` (``field_shape``): exact for a
  rotation, a mirror and a scale, which is what the camera matrix is when its two
  columns are orthogonal. A calibration's shear, a fraction of a percent, moves a corner
  by about a micrometre at the 40x and is not drawn; as polygons, 5000 fields serialise
  to four times the bytes (measured, §24.5).
* **A well holds a point as ``WellGeometry.contains`` says**, with no margin and the
  edge in: the map's double-click and the controller's click name the same well. It is
  written again here and not imported, because ``smc.plugins`` loads what the map must
  not; a test compares the two on a grid of points.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "MAP_CELLS_UP_TO",
    "WELL_FRAME_MARGIN",
    "FieldShape",
    "MapCell",
    "MapField",
    "MapFlips",
    "MapMark",
    "MapSide",
    "MapStop",
    "MapWell",
    "PlateDrawing",
    "cells_title",
    "field_shape",
    "map_frame",
    "operator_flips",
    "thin_cells",
    "well_frame",
]

#: A framed well is drawn with this fraction of its larger side as a margin on each side
#: (m5 §24.5 D12): the fields at its wall stay inside the map, and the wells next to it show
#: a little, so that the operator sees where the well is on the plate.
WELL_FRAME_MARGIN = 0.1

#: The most cells the map draws (m5 §27.2 D7), **chosen**: 20000 dots serialise to 774 kB
#: once (§27.1), and a whole 40x well of cells is several times that. The worker's cells
#: stop at it during a scan; the cells file's are thinned to every k-th over it.
MAP_CELLS_UP_TO = 20000

#: A frame as the map's two ranges take it: ``((x0, x1), (y0, y1))`` in stage µm.
Frame = tuple[tuple[float, float], tuple[float, float]]


@dataclass(frozen=True, slots=True)
class FieldShape:
    """One camera's frame on the stage: a rectangle turned by angle_deg (the image's x axis)."""

    width_um: float
    height_um: float
    angle_deg: float


def field_shape(
    matrix_um_per_px: tuple[tuple[float, float], tuple[float, float]],
    image_shape_px: tuple[int, int],
) -> FieldShape | None:
    """The rectangle a frame covers on the stage, or ``None`` when a side is not finite and positive.

    ``image_shape_px`` is ``(height, width)``, as an array has it. The image's x axis is the
    matrix's first column, ``M·(1, 0) = (m00, m10)``: the frame is ``W`` of those wide and
    ``H`` of the second column high, turned by the first column's angle. A mirror turns the
    rectangle by 180°, which draws the same rectangle. A matrix that is not finite, or a
    frame with no pixels, has no shape: the caller draws what it drew before (D13).
    """
    (m00, m01), (m10, m11) = matrix_um_per_px
    height_px, width_px = image_shape_px
    width_um = width_px * math.hypot(m00, m10)
    height_um = height_px * math.hypot(m01, m11)
    if not (_positive(width_um) and _positive(height_um)):
        return None
    angle_deg = math.degrees(math.atan2(m10, m00))
    if not math.isfinite(angle_deg):
        return None
    return FieldShape(width_um=width_um, height_um=height_um, angle_deg=angle_deg)


def _positive(value: float) -> bool:
    return math.isfinite(value) and value > 0.0


@dataclass(frozen=True, slots=True)
class MapFlips:
    """Which of the stage's axes the map draws backwards (m5 §26 D1).

    The data of the map stay in stage µm whatever the flips; only the figure's two ranges
    run the other way, so that a click needs no mapping back (§26.1). Exactly one flip is a
    mirror, not a turn: the angle of a turned rectangle is the screen's, so it must be
    negated there and only there (§26 D2).
    """

    x: bool = False  # stage X grows towards the left of the map
    y: bool = False  # stage Y grows downwards on the map

    @property
    def mirrored(self) -> bool:
        """Exactly one of the two axes is flipped: the map is a mirror of the stage's drawing, not a turn of it."""
        return self.x != self.y


def operator_flips(back: str | None, right: str | None) -> MapFlips | None:
    """The flips that draw the map as the operator faces the stand, or ``None`` when the profile cannot say (m5 §26 D2).

    ``back`` and ``right`` are the profile's ``[holder]`` directions (``"-Y"``, ``"+X"``),
    found by direction and never by name (FM-73): the map's top is the back of the stand,
    so Y is drawn backwards when the back is at ``-Y``, and its right is the operator's
    right, so X is backwards when that is ``-X``. ``None`` for a side that is not set and
    for a pair that does not put the back on Y and the right on X (a quarter turn, which
    the map does not draw): the map then keeps the stage's axes, and the page says so.
    """
    if back is None or right is None:
        return None
    if back[1:] != "Y" or right[1:] != "X":
        return None
    return MapFlips(x=right == "-X", y=back == "-Y")


@dataclass(frozen=True, slots=True)
class MapWell:
    """One well as the map draws it, in stage µm.

    ``rotation_deg`` is the plate's, in which a square well is axis-aligned (as
    ``WellGeometry``'s); ``value`` the density of the class drawn, per mm², ``nan`` when
    unknown; ``tip`` what the hover says.
    """

    name: str
    center_um: tuple[float, float]
    size_um: tuple[float, float]
    circular: bool
    rotation_deg: float
    selected: bool = False
    value: float = math.nan  # the density of the class drawn, per mm²; nan is unknown
    tip: str = ""

    def outline(self) -> tuple[float, float, float, float]:
        """The box the well occupies, ``(x0, y0, x1, y1)``: a square well's turned box, a round one's the same whatever the turn."""
        x_um, y_um = self.center_um
        width_um, height_um = self.size_um
        if self.circular:
            half_x, half_y = width_um / 2.0, height_um / 2.0
        else:
            angle = math.radians(self.rotation_deg)
            cos, sin = abs(math.cos(angle)), abs(math.sin(angle))
            half_x = (width_um * cos + height_um * sin) / 2.0
            half_y = (width_um * sin + height_um * cos) / 2.0
        return (x_um - half_x, y_um - half_y, x_um + half_x, y_um + half_y)

    def contains(self, x_um: float, y_um: float) -> bool:
        """``WellGeometry.contains`` with a margin of 0: the edge is in, a point that is not finite is out."""
        if not (math.isfinite(x_um) and math.isfinite(y_um)):
            return False
        dx, dy = x_um - self.center_um[0], y_um - self.center_um[1]
        angle = math.radians(self.rotation_deg)
        cos, sin = math.cos(angle), math.sin(angle)
        u, v = cos * dx + sin * dy, -sin * dx + cos * dy
        half_u = self.size_um[0] / 2.0
        if self.circular:
            return half_u > 0.0 and u * u + v * v <= half_u * half_u
        half_v = self.size_um[1] / 2.0
        return half_u > 0.0 and half_v > 0.0 and abs(u) <= half_u and abs(v) <= half_v


@dataclass(frozen=True, slots=True)
class MapField:
    """A field on the map: its centre, its camera's rectangle, and the frame that was taken there.

    ``frame`` is the index in ``ScanResult.frames`` (as ``Cell.frame``), ``None`` for a
    planned field and for one drawn from a scan's progress: only a field with a frame can
    show one (D11).
    """

    x_um: float
    y_um: float
    shape: FieldShape
    well: str = ""
    name: str = ""
    frame: int | None = None  # index in ScanResult.frames; None for a planned field

    def contains(self, x_um: float, y_um: float) -> bool:
        """Whether the turned rectangle holds the point; the edge is in, a point that is not finite is out."""
        if not (math.isfinite(x_um) and math.isfinite(y_um)):
            return False
        dx, dy = x_um - self.x_um, y_um - self.y_um
        angle = math.radians(self.shape.angle_deg)
        cos, sin = math.cos(angle), math.sin(angle)
        u, v = cos * dx + sin * dy, -sin * dx + cos * dy
        return (
            abs(u) <= self.shape.width_um / 2.0 and abs(v) <= self.shape.height_um / 2.0
        )


@dataclass(frozen=True, slots=True)
class MapStop:
    """One stop of the route, in its order; ``tip`` is what the hover says of it."""

    order: int
    well: str
    x_um: float
    y_um: float
    tip: str = ""


@dataclass(frozen=True, slots=True)
class MapMark:
    """An object the operator marked, as the map draws it: a dot at its stage point, in µm (timelapse D28)."""

    name: str
    x_um: float
    y_um: float


@dataclass(frozen=True, slots=True)
class MapCell:
    """A cell as the map draws it: a dot at its centre, in stage µm (m5 §27.3)."""

    x_um: float
    y_um: float


def thin_cells(cells: Sequence[MapCell], up_to: int) -> tuple[tuple[MapCell, ...], int]:
    """Every k-th cell, k = ceil(n / up_to) (1 when n <= up_to), and k (m5 §27.2 D7).

    Every k-th and not the first ``up_to``: the cells file lists a well's cells together,
    so the first ones would draw the first wells whole and the last ones not at all. A
    bound under 1 is taken as 1, so that a bad caller draws one cell rather than raising.
    """
    total = len(cells)
    bound = max(up_to, 1)
    every = 1 if total <= bound else math.ceil(total / bound)
    return tuple(cells[::every]), every


def cells_title(total: int, every: int) -> str:
    """'' when every is 1, else ', 1 in <every> of the <total> cells drawn' (m5 §27.2 D7)."""
    if every <= 1:
        return ""
    return f", 1 in {every} of the {total} cells drawn"


@dataclass(frozen=True, slots=True)
class MapSide:
    """A side of the stand as the map labels it (m5 §16 D8): plain text, turned by ``angle_deg``."""

    x_um: float
    y_um: float
    text: str
    angle_deg: float


@dataclass(frozen=True, slots=True)
class PlateDrawing:
    """Everything the map draws but the cross, which moves ten times a second."""

    wells: tuple[MapWell, ...]
    pitch_um: float  # the plate's larger well spacing; <= 0 for a plate with none
    fields: tuple[MapField, ...] = ()  # the plan's, orange
    imaged: tuple[MapField, ...] = ()  # the scan's, green
    route: tuple[MapStop, ...] = ()
    sides: tuple[MapSide, ...] = ()
    # the wells D16 frames; () or none of them on the plate: all
    frame_wells: tuple[str, ...] = ()
    title: str = ""
    colour_title: str = ""
    names_visible: bool = True
    # which axes the map draws backwards so that it faces the operator (§26 D1); the
    # data above stay in stage µm. A scan's drawing has none: it carries no sides (D8).
    flips: MapFlips = MapFlips()
    # every well's marks at once (timelapse D28), in stage µm like every layer: the flips
    # above draw them facing the operator with the wells
    marks: tuple[MapMark, ...] = ()


def map_frame(
    outlines: Sequence[tuple[float, float, float, float]], pitch_um: float
) -> Frame:
    """The frame the map is drawn in: the bounding box of ``outlines`` grown by one pitch, as ``((x0, x1), (y0, y1))`` (m5 §17.12 D16).

    Each outline is ``(x0, y0, x1, y1)`` in stage µm, a well's (or the plate's). The margin is
    one pitch on each side, so that the side labels and the stage's cross have room inside
    the frame.

    Raises:
        ValueError: ``outlines`` is empty: a frame of nothing is no frame, and the caller keeps
            the one it has.
    """
    if not outlines:
        raise ValueError("a frame needs at least one outline")
    x0 = min(min(o[0], o[2]) for o in outlines) - pitch_um
    x1 = max(max(o[0], o[2]) for o in outlines) + pitch_um
    y0 = min(min(o[1], o[3]) for o in outlines) - pitch_um
    y1 = max(max(o[1], o[3]) for o in outlines) + pitch_um
    return ((x0, x1), (y0, y1))


def well_frame(well: MapWell) -> Frame:
    """The frame of one well (m5 §24.5 D12): its outline grown by ``WELL_FRAME_MARGIN`` of its larger side on each side."""
    x0, y0, x1, y1 = well.outline()
    margin = WELL_FRAME_MARGIN * max(well.size_um)
    return ((x0 - margin, x1 + margin), (y0 - margin, y1 + margin))


def plate_frame(drawing: PlateDrawing) -> Frame | None:
    """D16's frame of ``drawing``: its ``frame_wells`` on the plate, or every well, grown by a pitch; ``None`` with no well.

    A plate with no spacing (a coverslip) takes the larger extent of the outlines as its
    margin, as the page always has.
    """
    named = set(drawing.frame_wells)
    chosen = [well for well in drawing.wells if well.name in named]
    outlines = [well.outline() for well in (chosen or drawing.wells)]
    if not outlines:
        return None
    pitch_um = drawing.pitch_um
    if not pitch_um > 0.0:
        pitch_um = max(max(abs(o[2] - o[0]), abs(o[3] - o[1])) for o in outlines)
    return map_frame(outlines, pitch_um)
