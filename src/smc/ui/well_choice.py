"""The survey's choice on one well, as layers in the drawn picture's pixels (m5 §34, #947).

The operator's tool shows the well's mosaic large and puts over it what ``route`` chose: the
candidate objects, the 40x fields, the route in its order and the band left out along the wall.
This module turns a ``route`` record, the ``cells`` record's cells and the well's geometry into
those layers and nothing else: no Panel, no Bokeh, no stand and no page, so that the rule that
puts a field corner on the picture is tested on records written by hand, under the four flips
of ``MapFlips`` and a camera turned and mirrored, and the view only draws.

Three rules it keeps, each from a failure the plan names:

* **A point is drawn where the mosaic is drawn** (``drawn_point``, the inverse of the click's
  ``picture_point``): a corner of a field, a cell and the wall's ring go through the same
  function the marks went through (#990), so the layers cannot be off the picture the operator
  clicks on.
* **A record is data** (FM-125, FM-74, FM-75): a stop or a cell whose position is not a number
  is left out, a field corner past the picture is held to its edge, and a cell off the picture
  is not drawn. Nothing here can grow the figure's range to a mistake of a file.
* **The band is ``route``'s own rule** (``outline_of(margin_um=)`` is ``WellGeometry.contains``'
  margin): the ring's inner edge is where a field's every corner may still lie.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from smc.data.draw import Canvas, outline_of
from smc.plugins.geometry import footprint
from smc.plugins.slots import Cell, RouteResult, WellGeometry
from smc.recipes.plate_to_nis import WALL_MARGIN_UM
from smc.ui.plate_drawing import MapFlips
from smc.ui.well_mosaic import drawn_point

__all__ = [
    "BAND_ALPHA",
    "BAND_COLOUR",
    "BAND_NOT_VALID",
    "BAND_STEP_UM",
    "CELL_COLOUR",
    "CHOICE_KEYS_LINE",
    "CHOICE_LAYERS",
    "CHOOSE_AGAIN_TITLE",
    "FIELD_COLOUR",
    "MAX_BAND_UM",
    "NOT_AT_THE_CHOICE",
    "ROUTE_COLOUR",
    "WELL_KEYS",
    "Point",
    "WellChoice",
    "band_of",
    "band_rings",
    "choice_counts",
    "well_choice",
]

#: The keys of the choice screen's wells, with the editor closed (timelapse §4.6 D67): the
#: marks screen's and the editor's *next* and *previous*, on the wells of the select.
WELL_KEYS: Final[Mapping[str, str]] = {
    "n": "next",
    "PageDown": "next",
    "p": "previous",
    "PageUp": "previous",
}
#: The keys, said in the choice's column when the select has two wells or more.
CHOICE_KEYS_LINE: Final = "Keys: N next well, P previous well"

#: The widest band the tool offers: wider than the radius of a 6-well plate's well (17 mm), so
#: that nothing is left, and a value that cannot be typed past it by a slip (FM-74).
MAX_BAND_UM: Final = 5000.0
#: One step of the band's input: the stand's 800 um is a multiple of it.
BAND_STEP_UM: Final = 50.0
#: The layers, bottom to top is Band, Cells, Fields, Route (m5 §34 D7); this is the order of
#: the toggles, which the operator reads left to right.
CHOICE_LAYERS: Final = ("Cells", "Fields", "Route", "Band")
BAND_COLOUR: Final = "#ff9800"
#: The band's fill: ``ImageView``'s ring fills at ``RING_FILL_ALPHA``, which a test pins to this.
BAND_ALPHA: Final = 0.3
CELL_COLOUR: Final = "#00e5ff"
FIELD_COLOUR: Final = "#76ff03"
ROUTE_COLOUR: Final = "#ffd54f"

#: What *Choose again* says when it starts nothing: the strip's outcome, ASCII (FM-20). The
#: session says them, the tool's line reads them back as the outcome.
CHOOSE_AGAIN_TITLE: Final = "Choose again"
BAND_NOT_VALID: Final = (
    "Choose again: the band is {band:g} um; give a number from 0 to {maximum:g} um"
)
NOT_AT_THE_CHOICE: Final = (
    "Choose again: the recipe does not wait at the choice of the fields (it has not "
    "reached it, or the list was written)"
)

Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class WellChoice:
    """One well's layers, in the drawn picture's pixels ``(col, row)``, row 0 on top, flips applied.

    ``fields`` are the four corners of each stop's footprint and ``orders`` each one's 1-based
    place in the whole list (the list's own number, ``order + 1``); ``route`` is the well's stops'
    centres in the route's order. ``band_outer`` is the wall and ``band_inner`` the wall shrunk by
    ``band_um``, empty when the band leaves nothing. ``n_fields`` and ``n_objects`` are the
    well's stops and the cells those stops hold, as the record counts them: a stop whose
    position is not a number is counted and not drawn.
    """

    well: str
    band_um: float
    cells: tuple[Point, ...]
    fields: tuple[tuple[Point, ...], ...]
    orders: tuple[int, ...]
    route: tuple[Point, ...]
    band_outer: tuple[Point, ...]
    band_inner: tuple[Point, ...]
    n_fields: int
    n_objects: int


def well_choice(
    canvas: Canvas,
    flips: MapFlips,
    geometry: WellGeometry,
    route: RouteResult,
    cells: Sequence[Cell],
    *,
    well: str,
    band_um: float,
) -> WellChoice:
    """The layers of ``well`` from what ``route`` chose: the footprints of its own stops only, in the picture the operator faces.

    The fields are ``footprint(x, y, matrix=route.matrix_um_per_px, image_shape_px=
    route.image_shape_px)`` of each stop of the well (the route's stops are in the 10x scan's
    stage frame, which is the mosaic's: m5 §34.1, FM-207), each corner drawn by ``drawn_point``
    so that a camera turned or mirrored turns the rectangle as it turns the picture. The cells
    are the ``cells`` record's of the well whose label ``route`` wanted (``route.labels``), the
    candidates the selector chose among.

    Args:
        canvas: The well's mosaic canvas (the picture drawn has its size).
        flips: How the maps face the operator, which the picture is drawn as.
        geometry: The well's registered geometry.
        route: The ``route`` record's result.
        cells: The ``cells`` record's cells, every well's.
        well: The well drawn.
        band_um: The band to draw: the value the route was made with.

    Raises:
        ValueError: ``band_um`` is negative or not finite (``outline_of``'s refusal).
    """
    stops = sorted(
        (stop for stop in route.positions if stop.well == well),
        key=lambda stop: stop.order,
    )
    fields: list[tuple[Point, ...]] = []
    orders: list[int] = []
    centres: list[Point] = []
    for stop in stops:
        centre = _pixel(canvas, flips, stop.x_um, stop.y_um)
        corners = [
            _pixel(canvas, flips, x, y)
            for x, y in footprint(
                stop.x_um,
                stop.y_um,
                matrix=route.matrix_um_per_px,
                image_shape_px=route.image_shape_px,
            )
        ]
        if centre is None or any(corner is None for corner in corners):
            continue
        centres.append(_held(canvas, centre))
        fields.append(tuple(_held(canvas, c) for c in corners if c is not None))
        orders.append(stop.order + 1)
    wanted = set(route.labels)
    drawn_cells: list[Point] = []
    for cell in cells:
        if cell.well != well or cell.label not in wanted:
            continue
        pixel = _pixel(canvas, flips, cell.x_um, cell.y_um)
        if pixel is not None and _on_picture(canvas, pixel):
            drawn_cells.append(pixel)
    band_outer, band_inner = band_rings(canvas, flips, geometry, band_um=band_um)
    return WellChoice(
        well=well,
        band_um=band_um,
        cells=tuple(drawn_cells),
        fields=tuple(fields),
        orders=tuple(orders),
        route=tuple(centres),
        band_outer=band_outer,
        band_inner=band_inner,
        n_fields=len(stops),
        n_objects=sum(sum(stop.counts.values()) for stop in stops),
    )


def band_rings(
    canvas: Canvas, flips: MapFlips, geometry: WellGeometry, *, band_um: float
) -> tuple[tuple[Point, ...], tuple[Point, ...]]:
    """The wall and the wall shrunk by ``band_um``, in the drawn picture's pixels: what the screen still shows of a choice that was not made.

    A choice that was stopped or failed has no route to draw fields from, but the band it was
    asked with is the operator's own number: the picture keeps it (m5 §34 D5). The inner ring
    is empty when the band leaves nothing.

    Raises:
        ValueError: ``band_um`` is negative or not finite (``outline_of``'s refusal).
    """
    return (
        _ring(canvas, flips, outline_of(geometry)),
        _ring(canvas, flips, outline_of(geometry, margin_um=band_um)),
    )


def choice_counts(
    route: RouteResult, wells: Sequence[str]
) -> dict[str, tuple[int, int]]:
    """Per well of ``wells``, in that order: how many fields the route holds there and how many objects they hold.

    A well with no stop is ``(0, 0)``: it is in the plan and the select lists it as having no
    field. A stop of a well that is not in ``wells`` is counted nowhere.
    """
    counts = {well: (0, 0) for well in wells}
    for stop in route.positions:
        if stop.well not in counts:
            continue
        fields, objects = counts[stop.well]
        counts[stop.well] = (fields + 1, objects + sum(stop.counts.values()))
    return counts


def band_of(params: Mapping[str, object]) -> float:
    """The band a ``route`` record was made with: its ``params["wall_margin_um"]``, the stand's ``WALL_MARGIN_UM`` when the key is missing or not a finite number of 0 or more.

    A stage record's parameters are data (FM-125): a hand-edited string, a ``nan`` or a
    negative would otherwise reach the band's input and the ring. A ``bool`` is not a number
    here, whatever Python says.
    """
    value = params.get("wall_margin_um")
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0.0
    ):
        return WALL_MARGIN_UM
    return float(value)


def _pixel(canvas: Canvas, flips: MapFlips, x_um: float, y_um: float) -> Point | None:
    """A stage point as the drawn picture's ``(col, row)``; ``None`` when it is not a number (FM-74, FM-75)."""
    row, col = drawn_point(canvas, flips, x_um, y_um)
    if not (math.isfinite(row) and math.isfinite(col)):
        return None
    return (col, row)


def _on_picture(canvas: Canvas, pixel: Point) -> bool:
    """Whether the pixel is on the picture: the picture is ``width_px`` x ``height_px``, row 0 on top."""
    col, row = pixel
    return 0.0 <= col <= canvas.width_px and 0.0 <= row <= canvas.height_px


def _held(canvas: Canvas, pixel: Point) -> Point:
    """The pixel held within the picture: a corner past its edge is drawn on the edge, so that no record grows the figure's range."""
    col, row = pixel
    return (
        max(0.0, min(float(canvas.width_px), col)),
        max(0.0, min(float(canvas.height_px), row)),
    )


def _ring(
    canvas: Canvas, flips: MapFlips, outline: Sequence[Point]
) -> tuple[Point, ...]:
    """A polyline of the wall, in stage um, as the drawn picture's pixels, held within it; ``()`` for no outline."""
    pixels = [_pixel(canvas, flips, x, y) for x, y in outline]
    return tuple(_held(canvas, p) for p in pixels if p is not None)
