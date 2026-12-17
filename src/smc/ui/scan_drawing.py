"""A scan's run folder as the plate map draws it, and its cells as boxes (m5 §24.5 D11, D15, #680).

What a notebook and the page share: ``scan_drawing`` builds the map's ``PlateDrawing``
from a ``Scan`` that ``smc.data.load_scan`` read, with no stand, and ``cell_boxes``
turns the cells of a frame into the image view's boxes, in the colours of ``smc dataset
draw``. It imports ``smc.data`` (and so Pillow, through ``smc.data.draw``), which the
two views themselves must not: it is the bridge, not a component.
"""

from __future__ import annotations

from collections.abc import Sequence

from smc.data import Scan
from smc.data.draw import CLASS_COLOURS, route_of
from smc.plugins.slots import Cell
from smc.ui.frames import Box
from smc.ui.plate_drawing import (
    FieldShape,
    MapField,
    MapStop,
    MapWell,
    PlateDrawing,
    field_shape,
)

__all__ = ["cell_boxes", "scan_drawing"]


def cell_boxes(cells: Sequence[Cell], classes: Sequence[str]) -> tuple[Box, ...]:
    """The cells' boxes, coloured by their class's place in ``classes`` (the cells record's order).

    The colours are ``smc.data.draw.CLASS_COLOURS``, so that a class has the same colour on
    the page, in a notebook and in ``smc dataset draw``'s PNG; a class past the sixth takes
    the first's again, as there. A label the record's classes do not name takes the colour
    after the last class's: a cells file is data (FM-125), and an unknown label is drawn, not
    dropped. The text is ``<label> <score>`` to two decimals; the image view cuts it.
    """
    index = {label: k for k, label in enumerate(classes)}
    boxes: list[Box] = []
    for cell in cells:
        k = index.get(cell.label, len(classes))
        red, green, blue = CLASS_COLOURS[k % len(CLASS_COLOURS)][1]
        row0, col0, row1, col1 = cell.box_px
        boxes.append(
            Box(
                row0=row0,
                col0=col0,
                row1=row1,
                col1=col1,
                colour=f"#{red:02x}{green:02x}{blue:02x}",
                text=f"{cell.label} {cell.score:.2f}",
            )
        )
    return tuple(boxes)


def scan_drawing(scan: Scan) -> PlateDrawing:
    """The plate map of a scan (D15): its wells, its fields, its frames and its route.

    The wells are the plan's, each outlined as selected and with no density; the orange
    layer is the plan's fields with the plan's camera, the green one the scan's frames at
    their readbacks with the **scan's** camera (FM-124: the frames were taken with it) and
    their index, so that a click on one finds its frame. The route's stops are drawn in
    their order when ``route_of`` finds a usable record, and nothing otherwise. The frame is
    the plan's wells; there is no side and no cross (no stand).

    A camera whose shape cannot be drawn (a matrix that is not finite) falls back to the
    plan's ``fov_um`` with no turn, as the page does (D13).
    """
    plan = scan.plan
    fallback = FieldShape(
        width_um=plan.fov_um[0], height_um=plan.fov_um[1], angle_deg=0.0
    )
    planned = field_shape(plan.matrix_um_per_px, plan.image_shape_px) or fallback
    taken = field_shape(scan.matrix_um_per_px, scan.image_shape_px) or fallback
    spacing_mm = plan.plate_plan.plate.well_spacing
    # `abs`: a mirrored plate's Y pitch is negative (m3 §35 D9).
    pitch_um = max(abs(v) for v in spacing_mm) * 1000.0
    wells = tuple(
        MapWell(
            name=well,
            center_um=geometry.center_um,
            size_um=geometry.size_um,
            circular=geometry.circular,
            rotation_deg=geometry.rotation_deg,
            selected=True,
            tip=well,
        )
        for well, geometry in scan.geometry.items()
    )
    fields = tuple(
        MapField(f.x_um, f.y_um, planned, well=f.well, name=f.name) for f in plan.fields
    )
    imaged = tuple(
        MapField(f.x_um, f.y_um, taken, well=f.well, name=f.name, frame=index)
        for index, f in enumerate(scan.result.frames)
    )
    route, _why_not = route_of(scan)
    stops = (
        ()
        if route is None
        else tuple(
            MapStop(order=p.order, well=p.well, x_um=p.x_um, y_um=p.y_um, tip=p.name)
            for p in sorted(route.result.positions, key=lambda p: p.order)
        )
    )
    return PlateDrawing(
        wells=wells,
        pitch_um=pitch_um,
        fields=fields,
        imaged=imaged,
        route=stops,
        frame_wells=tuple(scan.wells),
        title=f"{plan.plate_plan.plate.name}: {len(scan.wells)} wells, "
        f"{len(scan.result.frames)} frames",
        names_visible=True,
    )
