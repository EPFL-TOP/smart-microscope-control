# Views in a notebook

The plate page's views are components of their own: a notebook shows the same object the page
does, fed from a run folder with **no stand and no microscope**. This page is the image view
(`smc.ui.image_view`) and the plate map (`smc.ui.plate_map`), [m5 §24](../design/m5-web-ui.md).

It needs the `ui` extra (Panel and Bokeh) and `smc.data`, which reads a run folder:

```text
pip install -e ".[ui]"
```

`smc.ui.image_view` imports of `smc` only `smc.ui.frames` (numpy), so it loads without
Micro-Manager and `smc.analysis` may import it. What it draws is a frame with its **zoom and
pan**, a **scale bar in micrometres**, and **boxes** over it, in the frame's pixels.

## A scanned field with its cells

Point `RUN_DOC` at a run document whose `scan` is done (and, for the boxes, whose `cells` is
done):

```python
from pathlib import Path

RUN_DOC = Path("runs/2026-11-24/run.json")  # your run document
```

then, in the next cell:

```python
import panel as pn

from smc.data import load_scan
from smc.data.draw import CLASS_COLOURS
from smc.ui.image_view import Box, ImageView

pn.extension()
scan = load_scan(RUN_DOC)
frame = scan.frames(scan.wells[0])[0]
index = scan.result.frames.index(frame)
classes = scan.cells_result.classes if scan.cells_result is not None else ()
colour = {
    label: "#%02x%02x%02x" % CLASS_COLOURS[k % len(CLASS_COLOURS)][1]
    for k, label in enumerate(classes)
}
cells = scan.cells_of(frame=index) if scan.cells is not None else ()
boxes = [
    Box(*cell.box_px, colour=colour[cell.label], text=f"{cell.label} {cell.score:.2f}")
    for cell in cells
]
view = ImageView()
view.show(
    scan.image(frame),
    bit_depth=0,
    pixel_size_um=scan.pixel_size_um,
    boxes=boxes,
    title=f"{frame.well} {frame.name}",
)
view.panel()
```

The last line is the cell's value: Jupyter shows a Panel object as its output. Scroll over the
image to zoom, drag to pan, and use the toolbar to box-zoom or reset; the scale bar follows the
zoom.

## What the example does, and what it does not

- **The colours are `smc dataset draw`'s.** `CLASS_COLOURS` is the one definition of the picture
  and of its legend, in the cells stage's order, so a class has the same colour here and in the
  PNG.
- **`bit_depth=0` means "unknown"**, as a `Frame` of the page says it, and the picture is stretched
  between the 0.5 and 99.5 percentiles of the frame, as the page's is. A flat frame is shown against
  the dtype's range.
- **A scan with no `cells` stage shows no box.** `scan.cells` is `None` then, and the example
  passes no box; `scan.cells_absent` says why.
- **A box is `(row0, col0, row1, col1)` in the frame's pixels**, the edges, as `Cell.box_px` is.
  A box that is not finite or encloses no area is **not drawn**, and the title says how many were
  not (`; 2 boxes not drawn`): a cells file is data, and one bad cell must not hide the field.
  Its text is drawn on the canvas, cut at 60 characters.
- **Micrometres when the pixel size is known.** A scan's `pixel_size_um` is the camera's, so the
  view is in micrometres and the bar reads a length. With an unknown pixel size (`0` or not
  finite) the view is in the frame's pixels, has **no scale bar**, and its title says
  `no scale bar: pixel size unknown`.
- **It is a view of a folder, not a second live client.** A stand is held by one process, the
  page's; a notebook shows what a run left.

## The plate map

The map the page draws, from the same scan: the plan's wells, the plan's fields in orange, the
scan's frames in green **at the stage's readback and at the camera's real size** (a turned camera
draws turned frames), and the route's stops in their order when the run document has a usable
`route`. A click on a green field shows that field's frame, with its cells' boxes, in an image
view beside the map. In the next cell:

```python
from smc.ui.plate_map import PlateMap
from smc.ui.scan_drawing import cell_boxes, scan_drawing

plate_map = PlateMap()
plate_map.draw(scan_drawing(scan))
field_view = ImageView()


def show_field(event):
    field = plate_map.field_at(event.x, event.y)
    if field is None or field.frame is None:
        return
    clicked = scan.result.frames[field.frame]
    cells = scan.cells_of(frame=field.frame) if scan.cells is not None else ()
    field_view.show(
        scan.image(clicked),
        bit_depth=0,
        pixel_size_um=scan.pixel_size_um,
        boxes=cell_boxes(cells, classes),
        title=f"{clicked.well} {clicked.name}",
    )


plate_map.on_tap(show_field)
pn.Row(plate_map.panel(), field_view.panel())
```

- **Double-click a well** to zoom to it; **Whole plate**, above the map, frames the plan's wells
  again. The wheel zooms as in any Bokeh figure.
- **`field_at` finds a field with a frame**: of the green fields that hold the point, the one whose
  centre is nearest. A planned field with no frame (one that failed) is never one.
- **`cell_boxes` colours a cell by its class's place in the `cells` record**, in `smc dataset draw`'s
  colours, as the first example does by hand.
- **The map draws no stage and no side of the stand**: those are the page's, which knows the stand.

The examples' code is run by `tests/unit/test_image_view_notebook_example.py` on a seeded scan, so
that it cannot rot; the test calls `show_field` at a frame's readback. **Not verified:** the
examples opened in Jupyter (the venv has none): the first person to open them says what the output
cells look like, and whether a click on the map reaches `show_field` there.
