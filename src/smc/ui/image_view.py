"""The image view: one frame with its zoom, its scale bar and its boxes (m5 §24, #631).

A component of its own, not a region of the plate page: the page builds one and
feeds it from the controller, and a notebook builds one and feeds it from a run
folder (``docs/ui/views-in-a-notebook.md``), so the frame looks the same in both.
Of ``smc`` it imports ``smc.ui.frames`` (numpy only) and nothing else: no
hardware, no controller, no page, no plugin registry, so that ``smc.analysis`` may
import it on a laptop with no Micro-Manager (``analysis.md`` §2.8). A test walks
its imports and loads it in a fresh interpreter to keep it so.

Three rules the view keeps, each measured (m5 §24.1):

* **The coordinates are micrometres when the pixel size is known**, pixels when it
  is not. Bokeh's scale bar reads the range it is given and has no factor from
  pixels, so a view in pixels has no scale bar and says so in its title: unknown
  beats guessed (D4).
* **Row 0 is on top by the range, not by the array.** ``y_range.flipped`` puts the
  image glyph's first row at the top, so the array shown is the frame's own and a
  box given in the frame's pixels falls on the pixels it names.
* **The figure is never moved.** *Enlarge* adds a CSS class to the view's root
  that turns it into an overlay of the whole window; a figure that left and came
  back would be rebuilt, and the ranges of a DataRange1d keep every bound they
  have had (FM-174).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
import numpy.typing as npt
import panel as pn
from bokeh.events import Tap
from bokeh.models import (
    ColumnDataSource,
    CustomJS,
    LabelSet,
    LinearColorMapper,
    MetricLength,
    ScaleBar,
)
from bokeh.palettes import Greys256
from bokeh.plotting import figure

from smc.ui.frames import SPOT_RADIUS_PX, Box, Spot, display_image

__all__ = [
    "BOX_TEXT_CHARS",
    "ENLARGE_LABEL",
    "IMAGE_FIGURE_NAME",
    "LIVE_MAX_SIDE_PX",
    "NO_SCALE_TEXT",
    "REDUCE_LABEL",
    "SCALE_BAR_BACKGROUND_ALPHA",
    "SPOT_RADIUS_PX",
    "STILL_MAX_SIDE_PX",
    "Box",
    "ImageView",
    "Spot",
]

#: How many pixels of a frame's longer side reach the browser: Live's frames are strided to
#: 1024, as the page always has (m5 §5.3); a still frame (a snap, a plugin's frame, a scanned
#: field) to 2048, so that a zoom into it shows the camera's own pixels on every camera smc
#: drives (D5). Neither changes the coordinates: the extent drawn is the frame's own (FM-136).
LIVE_MAX_SIDE_PX = 1024
STILL_MAX_SIDE_PX = 2048

#: A box's text is cut here: a cells file is data (FM-125), and a label of a few hundred
#: characters would cover the field.
BOX_TEXT_CHARS = 60

ENLARGE_LABEL = "Enlarge"
REDUCE_LABEL = "Reduce"

#: The figure's name, by which a browser script finds it (``/ui-check`` reads its title, m5 §24.6).
IMAGE_FIGURE_NAME = "smc-image-view"

#: What the title says when the pixel size is unknown and the view is in pixels (D4).
NO_SCALE_TEXT = "no scale bar: pixel size unknown"

#: The opacity of the scale bar's box. Bokeh's own is nearly opaque white, about 110 x 45 px in
#: the frame's bottom-right corner: a third of the frame's width and about 5 % of its area at
#: the page's size, where it can hide a cell. 0.6 keeps the figures legible over a noisy frame
#: and lets the frame show through; it is chosen, not measured on a real frame (the owner judges
#: it at the stand), and one constant changes it (#679, #631's follow-up).
SCALE_BAR_BACKGROUND_ALPHA = 0.6

#: The class the root gains while the view is enlarged, and the one the figure's box carries:
#: the stylesheet names both, and a test reads both from here.
_ENLARGED_CLASS = "smc-image-enlarged"
_BOX_CLASS = "smc-image-box"
#: The class the root carries when its box follows the window's height (m5 §30.8 D14).
_FIT_CLASS = "smc-image-fit"

#: The enlarged view (D3): the root over the whole window, the figure's box taking what the
#: bar above it and the controls below it leave. Measured on Panel 1.11.1 (m5 §24.1): a height
#: left ``auto`` without the flex rule collapsed the canvas to 35 px, and a fixed ``top`` below
#: the page's header cannot be written in CSS, because that header's height changes with its
#: outcome lines. The class is on the root and the rule for the box is under it, since the
#: root's own shadow root is the one this stylesheet is loaded into. ``min-height`` keeps a
#: canvas that a short window would squeeze to nothing, and the overlay scrolls instead.
_ENLARGED_CSS = f"""
:host(.{_ENLARGED_CLASS}) {{
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 100vh !important;
  width: auto !important;
  z-index: 1000;
  background-color: white;
  overflow-y: auto;
}}
:host(.{_ENLARGED_CLASS}) .{_BOX_CLASS} {{
  flex: 1 1 auto;
  height: auto !important;
  min-height: 200px;
}}
"""


def _fit_css(below_px: int, min_px: int) -> str:
    """The box as high as the window leaves under the page's rows above it, never below ``min_px`` (m5 §30.8.1, D14).

    Measured in Chromium on Panel 1.11.2: without ``flex: 0 0 auto`` the column's flex rule
    kept the box at its fixed height and the rule did not take. Not while enlarged: the
    overlay's own rule above sizes the box then.
    """
    return (
        f":host(.{_FIT_CLASS}:not(.{_ENLARGED_CLASS})) .{_BOX_CLASS} {{\n"
        "  flex: 0 0 auto;\n"
        f"  height: calc(100vh - {below_px}px) !important;\n"
        f"  min-height: {min_px}px;\n"
        "}\n"
    )


#: Reframe the figure when what ``show`` drew is a picture of another extent than the last one
#: (``reframe`` is 1 for that write, 0 for the others). A wheel zoom made on a 512 px frame is
#: kept across new frames of the same extent (D20), and left on a well's picture of several
#: millimetres it showed that picture's top left corner, which no frame reaches and is dark grey
#: (measured by ``/ui-check``'s ``tool-well-mosaic``, #927: the 10x frames' zoom, x 179 to 350,
#: over the well's picture). The same call as the plate map's frame makes (``plate_map``, D16).
_RESET_ON_REFRAME = (
    "const r = cb_obj.data.reframe;"
    " if (r && r.length > 0 && r[0] > 0) { plot.reset.emit() }"
)

_EMPTY_FRAME: dict[str, list[Any]] = {"image": [], "dw": [], "dh": [], "reframe": []}
_EMPTY_BOXES: dict[str, list[Any]] = {
    "left": [],
    "right": [],
    "top": [],
    "bottom": [],
    "colour": [],
    "text": [],
}
_EMPTY_SPOTS: dict[str, list[Any]] = {"x": [], "y": [], "colour": [], "text": []}


class ImageView:
    """A frame as the page and a notebook show it, with its boxes over it (m5 §24.3).

    ``figure``, ``source``, ``boxes_source``, ``scale_bar`` and ``enlarge_toggle`` are
    public because the page's tests and ``/ui-check`` read them; the view is fed through
    ``show`` and ``clear`` only. Bokeh models are touched by the thread that owns the
    document: the page's callbacks, a notebook's cell.
    """

    figure: Any
    source: Any
    boxes_source: Any
    spots_source: Any
    scale_bar: Any
    enlarge_toggle: pn.widgets.Toggle

    def __init__(
        self,
        *,
        height_px: int = 360,
        enlargeable: bool = False,
        title: str = "",
        fit_window_below_px: int | None = None,
    ) -> None:
        """Build the models, with no frame in them and nothing on a server.

        Args:
            height_px: The height of the figure's box while the view is not enlarged; with
                ``fit_window_below_px``, its least height.
            enlargeable: Whether the *Enlarge* toggle is offered. A notebook's cell is
                the whole of its output: only a page has a window to cover.
            title: The figure's title before the first frame.
            fit_window_below_px: When given, the box is ``calc(100vh - this)`` high, so
                that the frame is as large as the window allows and the rows under it stay
                in the window (the operator's tool, m5 §30.8 D14). ``None``: the fixed
                ``height_px`` (the bench, a notebook).
        """
        self._height_px = height_px
        self._fit = fit_window_below_px is not None
        self._stylesheets = [_ENLARGED_CSS]
        if fit_window_below_px is not None:
            self._stylesheets.append(_fit_css(fit_window_below_px, height_px))
        self._root: pn.viewable.Viewable | None = None
        self._callbacks: list[Callable[[bool], None]] = []
        self._tap_callbacks: list[Callable[[float, float], None]] = []
        #: The extent (width, height in the figure's units) of the last picture drawn.
        self._extent: tuple[float, float] | None = None
        self.source = ColumnDataSource(dict(_EMPTY_FRAME))
        self.boxes_source = ColumnDataSource(dict(_EMPTY_BOXES))
        self.spots_source = ColumnDataSource(dict(_EMPTY_SPOTS))
        self.figure = figure(
            name=IMAGE_FIGURE_NAME,
            match_aspect=True,
            sizing_mode="stretch_both",
            title=title,
            tools="pan,wheel_zoom,box_zoom,reset,save",
            active_scroll="wheel_zoom",
        )
        # Row 0 on top without flipping the array (m5 §24.1): the glyph's first row is at
        # its ``y``, and the flipped range puts ``y = 0`` at the top.
        self.figure.y_range.flipped = True
        self.figure.xaxis.visible = False
        self.figure.yaxis.visible = False
        self.figure.xgrid.visible = False
        self.figure.ygrid.visible = False
        # 8-bit grey from 0 to 255 (``display_image``), whatever the camera's bit depth is.
        self.figure.image(
            image="image",
            x=0,
            y=0,
            dw="dw",
            dh="dh",
            source=self.source,
            color_mapper=LinearColorMapper(palette=Greys256, low=0, high=255),
        )
        self.source.js_on_change(
            "data", CustomJS(args={"plot": self.figure}, code=_RESET_ON_REFRAME)
        )
        # A box is an outline and its text at its top left, both in its own colour: over the
        # same source, so that they follow the zoom and the enlarged view together.
        self.figure.quad(
            left="left",
            right="right",
            top="top",
            bottom="bottom",
            source=self.boxes_source,
            fill_alpha=0,
            line_color="colour",
            line_width=2,
        )
        self.figure.add_layout(
            LabelSet(
                x="left",
                y="top",
                text="text",
                source=self.boxes_source,
                text_color="colour",
                text_baseline="bottom",
                text_font_size="11px",
            )
        )
        # A spot is a ring of a fixed size on the screen and its text beside it: the ring is the
        # reach of a click on it at every zoom (timelapse D27).
        self.figure.scatter(
            x="x",
            y="y",
            source=self.spots_source,
            marker="circle",
            size=2 * SPOT_RADIUS_PX,
            fill_alpha=0,
            line_color="colour",
            line_width=2,
        )
        self.figure.add_layout(
            LabelSet(
                x="x",
                y="y",
                text="text",
                source=self.spots_source,
                text_color="colour",
                text_baseline="middle",
                text_font_size="11px",
                x_offset=SPOT_RADIUS_PX + 2,
            )
        )
        self.scale_bar = ScaleBar(
            range=self.figure.x_range,
            unit="µm",
            dimensional=MetricLength(),
            location="bottom_right",
            bar_length=0.2,
            background_fill_alpha=SCALE_BAR_BACKGROUND_ALPHA,
            visible=False,
        )
        self.figure.add_layout(self.scale_bar)
        self.figure.on_event(Tap, self._tapped)
        self.enlarge_toggle = pn.widgets.Toggle(
            label=ENLARGE_LABEL,
            value=False,
            visible=enlargeable,
            align="start",
        )
        self.enlarge_toggle.param.watch(self._enlarge_changed, "value")

    def show(
        self,
        image: npt.NDArray[np.uint8] | npt.NDArray[np.uint16],
        *,
        bit_depth: int,
        pixel_size_um: float,
        boxes: Sequence[Box] = (),
        title: str = "",
        max_side_px: int = STILL_MAX_SIDE_PX,
        stretch: bool = True,
        spots: Sequence[Spot] = (),
    ) -> None:
        """Draw ``image`` and ``boxes`` and ``spots`` over it, and say in the title what the view could not.

        The extent drawn is the frame's own: ``width x pixel_size_um`` micrometres when
        the pixel size is known, the frame's pixels when it is not, whatever ``max_side_px``
        strides the picture to (FM-136). ``bit_depth`` ``0`` is "unknown", as ``Frame``
        says, and the picture is stretched as ``display_image`` does, unless ``stretch`` is
        ``False``: an 8-bit picture whose greys are its own (a well's mosaic, m5 §30.11) is
        drawn as it is. The title is ``title``, then ``NO_SCALE_TEXT`` when there is no
        scale, then how many boxes were not drawn, each after a ``"; "``. The view is left
        as it was when the frame is refused. A spot that is not finite is left out, and
        each ``show`` draws only the spots it is given: a frame shown after a mosaic has none.

        An operator's zoom stays across pictures of the same extent (new frames, a well being
        imaged) and is undone by one of another extent (a frame, a well, a field's frame):
        the figure is framed on it again, ``_RESET_ON_REFRAME``.

        Raises:
            ValueError: The frame is not 2-D ``uint8`` or ``uint16`` (``uint8`` with
                ``stretch=False``), from ``display_image``.
        """
        shown = display_image(
            image, bit_depth=bit_depth, max_side_px=max_side_px, stretch=stretch
        )
        height, width = image.shape
        known = math.isfinite(pixel_size_um) and pixel_size_um > 0.0
        scale = pixel_size_um if known else 1.0
        drawn = [box for box in boxes if _encloses_an_area(box)]
        notes = [title] if title else []
        if not known:
            notes.append(NO_SCALE_TEXT)
        skipped = len(boxes) - len(drawn)
        if skipped:
            notes.append(f"{skipped} box{'' if skipped == 1 else 'es'} not drawn")
        extent = (width * scale, height * scale)
        reframe = self._extent is not None and extent != self._extent
        self._extent = extent
        # The boxes first, the picture last: the reframe (a ``CustomJS`` on the picture's data)
        # then reads the bounds of the boxes as they are now, not of the last picture's.
        self.boxes_source.data = {
            "left": [box.col0 * scale for box in drawn],
            "right": [box.col1 * scale for box in drawn],
            "top": [box.row0 * scale for box in drawn],
            "bottom": [box.row1 * scale for box in drawn],
            "colour": [box.colour for box in drawn],
            "text": [box.text[:BOX_TEXT_CHARS] for box in drawn],
        }
        placed = [
            spot
            for spot in spots
            if math.isfinite(spot.row) and math.isfinite(spot.col)
        ]
        self.spots_source.data = {
            "x": [spot.col * scale for spot in placed],
            "y": [spot.row * scale for spot in placed],
            "colour": [spot.colour for spot in placed],
            "text": [spot.text[:BOX_TEXT_CHARS] for spot in placed],
        }
        self.source.data = {
            "image": [np.ascontiguousarray(shown)],
            "dw": [extent[0]],
            "dh": [extent[1]],
            "reframe": [1 if reframe else 0],
        }
        self.scale_bar.visible = known
        self.figure.title.text = "; ".join(notes)

    def clear(self, title: str) -> None:
        """Show no frame, no box and no spot, with ``title`` saying why."""
        self.source.data = dict(_EMPTY_FRAME)
        self.boxes_source.data = dict(_EMPTY_BOXES)
        self.spots_source.data = dict(_EMPTY_SPOTS)
        self.scale_bar.visible = False
        self.figure.title.text = title

    def on_enlarge(self, callback: Callable[[bool], None]) -> None:
        """Call ``callback(enlarged)`` after the toggle changes the view, in the order they were given.

        The page shows its second STOP from one (D3). A callback is called as it is: the
        page wraps its own in the guard that makes a failure a line of the page.
        """
        self._callbacks.append(callback)

    def on_tap(self, callback: Callable[[float, float], None]) -> None:
        """Call ``callback(x, y)`` on each click on the figure, with the click's data coordinates (m5 §30.11 D43).

        The coordinates are the ones ``show`` drew: the frame's pixels times the
        ``pixel_size_um`` it was given (pixels when the size is unknown), row 0 on top. The
        mosaic's tool turns one back into a picture pixel. A callback is called as it is, in
        the order they were given: the page wraps its own in the guard that makes a failure a
        line of the page (FM-169), and a Tap that raises would reach no one else here. A click
        on an empty figure still delivers its point: what is under it is the page's to know.
        """
        self._tap_callbacks.append(callback)

    def _tapped(self, event: Any) -> None:
        """Bokeh's ``Tap``: its data point, as floats, to each callback."""
        x, y = float(event.x), float(event.y)
        for callback in self._tap_callbacks:
            callback(x, y)

    def panel(
        self,
        *,
        toolbar: Sequence[pn.viewable.Viewable] = (),
        below: Sequence[pn.viewable.Viewable] = (),
    ) -> pn.viewable.Viewable:
        """The view's root: ``toolbar`` and the *Enlarge* toggle, the figure, then ``below``.

        Built once. A second call returns the same object and **ignores its arguments**:
        a Panel object belongs to one place in one layout, so a view has one root, and
        building a second from other widgets would be a programming error that nothing
        would report. ``get_root()`` works with no server, as a notebook's cell calls it.
        """
        if self._root is None:
            figure_box = pn.Column(
                pn.pane.Bokeh(self.figure, sizing_mode="stretch_both"),
                height=self._height_px,
                sizing_mode="stretch_width",
                css_classes=[_BOX_CLASS],
            )
            self._root = pn.Column(
                pn.Row(*toolbar, self.enlarge_toggle),
                figure_box,
                *below,
                sizing_mode="stretch_width",
                stylesheets=list(self._stylesheets),
                css_classes=self._classes(bool(self.enlarge_toggle.value)),
            )
        return self._root

    def _classes(self, enlarged: bool) -> list[str]:
        """The root's classes: the fit class whenever the view fits the window, the enlarged one while enlarged.

        Kept together: *Reduce* that dropped the fit class would let the box fall back to its
        least height (m5 §30.8.3).
        """
        return [
            *([_FIT_CLASS] if self._fit else []),
            *([_ENLARGED_CLASS] if enlarged else []),
        ]

    def _enlarge_changed(self, event: Any) -> None:
        """Set the class and the label, then tell the callbacks (the order D3 and the page rely on)."""
        enlarged = bool(event.new)
        with pn.io.unlocked():
            self.enlarge_toggle.label = REDUCE_LABEL if enlarged else ENLARGE_LABEL
            if self._root is not None:
                self._root.css_classes = self._classes(enlarged)
        for callback in self._callbacks:
            callback(enlarged)


def _encloses_an_area(box: Box) -> bool:
    """A box with four finite edges and a positive width and height: anything else is data gone wrong (D6, FM-125)."""
    edges = (box.row0, box.col0, box.row1, box.col1)
    return all(math.isfinite(e) for e in edges) and (
        box.row1 > box.row0 and box.col1 > box.col0
    )
