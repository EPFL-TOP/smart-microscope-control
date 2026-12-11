"""The plate map: the wells, the scanned and chosen fields, the route and the stage's cross (m5 §24.5, #680).

A component of its own, not a region of the plate page: the page builds one and feeds it
a ``PlateDrawing`` made from the controller's view, and a notebook builds one and feeds
it a drawing made from a run folder (``smc.ui.scan_drawing``). Of ``smc`` it imports its
pure model, ``smc.ui.plate_drawing``, and nothing else: no hardware, no controller, no
page, no plugin registry, so that ``smc.analysis`` may import it on a laptop with no
Micro-Manager. A test walks its imports and loads it in a fresh interpreter to keep it so.

Five rules the map keeps, each measured:

* **The data stay the stage's µm; only the ranges are flipped** (m5 §26 D1). A drawing that
  faces the operator sets ``x_range.flipped`` and ``y_range.flipped``, and a click then
  needs no mapping back: a tap's ``x`` and ``y`` are data coordinates, flipped or not.
  What the flip leaves in screen space (a turned rectangle's ``angle``, a label's turn and
  alignment) is handled by name below.

* **The frame is one invisible glyph the ranges follow** (m5 §17.12 D16). Changing a
  range's ``renderers`` after the page is drawn does not reframe, so they are set once and
  what moves is the frame source's two points. A frame written with an increasing ``ask``
  also resets the plot (a ``CustomJS`` on the source's data), which undoes the operator's
  wheel zoom; one written with ``ask = 0`` (a change of screen) leaves that zoom alone.
* **A double-click is a click first.** Bokeh delivers one ``Tap`` then one ``DoubleTap``
  for a double-click (Chromium, §24.5): whoever listens to both must undo in the second
  what the first changed, and must not act twice.
* **The figure is never moved** (FM-174): ``panel`` builds one root, once.
* **Bokeh models are written under ``pn.io.unlocked()``** when the map writes them from
  an event of its own (FM-171): the page's handlers have their own guard.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

import panel as pn
from bokeh.events import DoubleTap, Tap
from bokeh.models import (
    BasicTickFormatter,
    ColorBar,
    ColumnDataSource,
    CustomJS,
    HoverTool,
    LabelSet,
    LinearColorMapper,
)
from bokeh.palettes import Viridis256
from bokeh.plotting import figure

from smc.ui.plate_drawing import (
    Frame,
    MapCell,
    MapField,
    MapFlips,
    MapWell,
    PlateDrawing,
    plate_frame,
    well_frame,
)

__all__ = ["CELLS_COLOR", "MAP_FIGURE_NAME", "WHOLE_PLATE_LABEL", "PlateMap"]

#: The figure's name, by which a browser script finds it (``/ui-check`` clicks the map at a
#: stage point through BokehJS, §24.5).
MAP_FIGURE_NAME = "smc-plate-map"
WHOLE_PLATE_LABEL = "Whole plate"

_SELECTED_OUTLINE = "#1f77b4"
_PLAIN_OUTLINE = "#888888"
_UNKNOWN_FILL = "#eeeeee"
_PLANNED_ORANGE = "#ff7f0e"
#: The colour of the fields a scan has a frame for, over the plan's orange (m5 §17.10.2): a
#: green that differs from Viridis (the wells' fill), the route's red and the plan's orange.
_IMAGED_GREEN = "#2ca02c"
_ROUTE_RED = "#d62728"
#: The cells' dots (m5 §27.2 D7): a pink that differs from Viridis (the wells' fill), the plan's
#: orange, the scan's green, the route's red and the cross's black, and reads over the green.
CELLS_COLOR = "#e377c2"
#: The marks' dots (timelapse D28): a dark blue ringed in white, which differs from the cells'
#: pink, the plan's orange, the scan's green and the route's red, and reads over Viridis.
MARKS_COLOR = "#1f3a93"

#: Reset the plot when the frame was asked for (D12): ``ask`` is 0 for a frame that follows
#: the screen, which leaves an operator's zoom as D16 does, and grows with each ask, so that
#: *Whole plate* twice reframes twice though its two points are the same.
_RESET_ON_ASK = "if (cb_obj.data.ask[0] > 0) { plot.reset.emit() }"

_WELL_KEYS = (
    "name",
    "x",
    "y",
    "r",
    "w",
    "h",
    "angle",
    "value",
    "outline",
    "outline_width",
    "tip",
)


class PlateMap:
    """The plate as the page and a notebook show it (m5 §24.5).

    The sources, renderers and annotations are public because the page's tests and
    ``/ui-check`` read them; the map is fed through ``draw``, ``draw_imaged``,
    ``draw_cells``, ``draw_cross``, ``set_frame_wells`` and ``frame_well`` only. Bokeh models are touched
    by the thread that owns the document: the page's callbacks, a notebook's cell.
    """

    figure: Any
    frame_source: Any
    frame_renderer: Any
    wells_source: Any
    wells_renderer: Any
    fields_source: Any
    imaged_source: Any
    cells_source: Any
    cells_renderer: Any
    marks_source: Any
    marks_renderer: Any
    route_source: Any
    route_points: Any
    stage_source: Any
    side_source: Any
    a1_source: Any
    names: Any
    cross_label: Any
    mapper: Any
    colour_bar: Any
    hover: Any
    whole_plate_button: pn.widgets.Button

    def __init__(
        self,
        *,
        height_px: int = 360,
        title_visible: bool = True,
        tools_visible: bool = True,
        axes_visible: bool = True,
        name: str = MAP_FIGURE_NAME,
        whole_plate: bool = True,
    ) -> None:
        """Build the models, with nothing drawn and nothing on a server.

        Args:
            height_px: The figure's height.
            title_visible: Whether the figure shows its own title. The page hides it and
                wraps the same words in a pane above the map, where a long title is not cut
                at the figure's width (``/ui-check``, #443).
            tools_visible: Whether the figure shows Bokeh's toolbar and the colour bar. The
                operator's tool hides both (m5 §30 D9): a newcomer is shown a plate to tap,
                and the bar, empty until a density exists, took a strip of the figure. The
                tools still work (the wheel zooms, a hover names a well); only their
                chrome is hidden.
            axes_visible: Whether the figure shows its axes, their ticks and labels, and its
                grid. The operator's tool hides them (m5 §30.8 D19, the owner after session
                9: "the axes of the plots go"): stage micrometres mean nothing to an operator
                following a scan, and the wells' names say where the stage is.
            name: The figure's name, by which a browser script finds it. The bench's map
                keeps ``MAP_FIGURE_NAME``; the tool's three maps take their own, so that
                ``/ui-check`` finds the one it taps (§30.8 D22).
            whole_plate: Whether ``panel()`` draws the *Whole plate* button above the figure.
                The tool's focus and going screens put two maps side by side and draw one
                button of their own for both (m5 §30.9 D23, #911): two maps would draw it
                twice. The bench and a notebook keep one on each map. The button's own
                handler is kept either way.
        """
        self._whole_plate = whole_plate
        self._drawing: PlateDrawing | None = None
        # The last drawing's flips: a scan's progress redraws the green layer alone, and a
        # cross's label is aligned from the screen's side, so both read them from here.
        self._flips = MapFlips()
        self._imaged: tuple[MapField, ...] = ()
        self._frame_wells: tuple[str, ...] = ()
        self._framed: str | None = None
        self._frame_drawn: Frame | None = None
        self._asks = 0
        self._cross_xy: tuple[float, float] | None = None
        self._circular: bool | None = None
        self._tap_callbacks: list[Callable[[Any], None]] = []
        self._double_tap_callbacks: list[Callable[[Any], None]] = []
        self._root: pn.viewable.Viewable | None = None

        self.wells_source = ColumnDataSource({key: [] for key in _WELL_KEYS})
        self.route_source = ColumnDataSource(
            {"x": [], "y": [], "order": [], "well": [], "tip": []}
        )
        # ``x``, ``y`` and ``text`` are always set together and of one length: a LabelSet
        # over columns of different lengths raises in Bokeh, and the map stops redrawing.
        self.stage_source = ColumnDataSource({"x": [], "y": [], "text": []})
        # The map's frame (m5 §17.12 D16): two points, the corners of the box the map shows,
        # and ``ask``, which resets the plot when it is above 0 (D12).
        self.frame_source = ColumnDataSource({"x": [], "y": [], "ask": []})
        # The plan's fields, one turned rectangle each (m5 §14.2, §24.5): ``angle`` in
        # radians, Bokeh's default unit.
        self.fields_source = ColumnDataSource(
            {"x": [], "y": [], "w": [], "h": [], "angle": []}
        )
        # The fields a scan has a frame for, drawn over them in green (m5 §17.10.2), with the
        # frame's index (``-1`` for none: a field drawn from a scan's progress) and its names.
        self.imaged_source = ColumnDataSource(
            {
                "x": [],
                "y": [],
                "w": [],
                "h": [],
                "angle": [],
                "frame": [],
                "well": [],
                "name": [],
            }
        )
        self.mapper = LinearColorMapper(
            palette=Viridis256, low=0.0, high=1.0, nan_color=_UNKNOWN_FILL
        )
        self.figure = figure(
            name=name,
            match_aspect=True,
            height=height_px,
            sizing_mode="stretch_width",
            x_axis_label="stage X (µm)",
            y_axis_label="stage Y (µm)",
            tools="pan,wheel_zoom,box_zoom,reset,save",
            active_scroll="wheel_zoom",
        )
        # The frame: an invisible glyph at the two corners of the box the map shows, and the
        # only renderer the two ranges follow (D16). A view sets its two points and the map
        # reframes, keeping ``match_aspect``; changing a range's ``renderers`` after the page
        # is drawn does not reframe (measured on Panel 1.10.0 / Bokeh 3.10.2), so they are set
        # **once, here**, and what moves is the source's data. It is the map's own and in
        # no hover's list (``self.hover.renderers`` names the wells only, FM-174). No padding:
        # the frame already holds a margin on each side.
        self.frame_renderer = self.figure.scatter(
            "x", "y", source=self.frame_source, size=1, alpha=0.0
        )
        self.figure.x_range.renderers = [self.frame_renderer]
        self.figure.y_range.renderers = [self.frame_renderer]
        self.figure.x_range.range_padding = 0.0
        self.figure.y_range.range_padding = 0.0
        # A frame the operator asked for (a double-click, *Whole plate*) reframes even after
        # the wheel zoom, which stops the ranges following the frame: a reset does, and keeps
        # the aspect, where setting ``start`` and ``end`` would drop ``match_aspect`` (§24.5).
        self.frame_source.js_on_change(
            "data", CustomJS(args={"plot": self.figure}, code=_RESET_ON_ASK)
        )
        # Stage positions are whole micrometres up to a few hundred thousand: plain labels
        # (-60000), never ``4.000e+4``, which Bokeh picks as soon as one tick reaches 1e5
        # and which, in a 440 px map, ran the labels of the x axis into one another
        # (``/ui-check``, #443; FM-174 reads the tick labels for it).
        self.figure.xaxis.formatter = BasicTickFormatter(use_scientific=False)
        self.figure.yaxis.formatter = BasicTickFormatter(use_scientific=False)
        if not axes_visible:
            self.figure.xaxis.visible = False
            self.figure.yaxis.visible = False
            self.figure.xgrid.visible = False
            self.figure.ygrid.visible = False
        self.wells_renderer = None
        self.hover = HoverTool(tooltips="@tip")
        self.figure.add_tools(self.hover)
        self.names = LabelSet(
            x="x",
            y="y",
            text="name",
            source=self.wells_source,
            text_align="center",
            text_baseline="middle",
            text_font_size="9px",
        )
        self.figure.add_layout(self.names)
        # The stand's sides around the wells and A1's name (m5 §16 D8): plain text, each
        # source's ``x``, ``y`` and ``text`` set together, as the cross's. A1 is drawn on
        # every plate, bold: the one name the operator checks against the plate, which
        # the names above leave out on a large plate.
        self.side_source = ColumnDataSource({"x": [], "y": [], "text": [], "angle": []})
        # The labels sit half a pitch outside the wells, inside the frame (which holds a pitch
        # of margin, D16), so no glyph is needed for the range to take them in: a label alone
        # beyond the top row was drawn off the canvas under the auto range (#422). The left
        # and the right one are turned 90° along the plate's sides, which is where a long word
        # fits (``operator's left`` was clipped, the owner's walk).
        self.figure.add_layout(
            LabelSet(
                x="x",
                y="y",
                text="text",
                angle="angle",
                angle_units="deg",
                source=self.side_source,
                text_align="center",
                text_baseline="middle",
                text_font_size="11px",
                text_color="#555555",
            )
        )
        self.a1_source = ColumnDataSource({"x": [], "y": [], "text": []})
        self.figure.add_layout(
            LabelSet(
                x="x",
                y="y",
                text="text",
                source=self.a1_source,
                text_align="center",
                text_baseline="middle",
                text_font_size="11px",
                text_font_style="bold",
            )
        )
        # Kept: its title names the class the drawing's values count (m5 §17.4.5).
        self.colour_bar = ColorBar(color_mapper=self.mapper, visible=tools_visible)
        self.figure.add_layout(self.colour_bar, "right")
        if not tools_visible:
            self.figure.toolbar_location = None
        # Before the route's line, so that the route is drawn over the fields; the wells
        # are `underlay`, below both, and the only renderer the hover reads with the route's
        # points. The orange differs from Viridis (the wells' fill) and from the route's red.
        # A field is a turned rectangle (§24.5): its camera's frame, not its bounding box.
        self.figure.rect(
            "x",
            "y",
            "w",
            "h",
            angle="angle",
            source=self.fields_source,
            fill_color=_PLANNED_ORANGE,
            fill_alpha=0.2,
            line_color=_PLANNED_ORANGE,
            line_width=1,
        )
        # After the plan's fields and before the route: the green is over the orange and the
        # route over both.
        self.figure.rect(
            "x",
            "y",
            "w",
            "h",
            angle="angle",
            source=self.imaged_source,
            fill_color=_IMAGED_GREEN,
            fill_alpha=0.45,
            line_color=_IMAGED_GREEN,
            line_width=1,
        )
        # The cells found (m5 §27.2 D7): one dot each, above the fields and below the route and
        # the cross, one colour and in no hover's list. ``x`` and ``y`` only, so that a stream of
        # new cells sends two numbers a cell (FM-145).
        self.cells_source = ColumnDataSource({"x": [], "y": []})
        self.cells_renderer = self.figure.scatter(
            "x",
            "y",
            source=self.cells_source,
            marker="circle",
            size=3,
            color=CELLS_COLOR,
            alpha=0.8,
        )
        # Every well's marks (timelapse D28): one dot each, over the fields and the cells, in
        # stage µm as every layer, so that the drawing's flips turn them with the wells. The
        # name goes with the dot for a hover-less map (``x``, ``y`` and ``name`` set together).
        self.marks_source = ColumnDataSource({"x": [], "y": [], "name": []})
        self.marks_renderer = self.figure.scatter(
            "x",
            "y",
            source=self.marks_source,
            marker="circle",
            size=8,
            fill_color=MARKS_COLOR,
            line_color="#ffffff",
            line_width=1.5,
        )
        self.figure.line(
            "x", "y", source=self.route_source, line_width=2, color=_ROUTE_RED
        )
        # The route's circles are in the hover's list (``_ensure_renderer``): a stop says its
        # name, its visit number and, when the selector gave them, its score and measures
        # (m5 §21, D10).
        self.route_points = self.figure.scatter(
            "x",
            "y",
            source=self.route_source,
            marker="circle",
            size=5,
            color=_ROUTE_RED,
        )
        self.figure.scatter(
            "x",
            "y",
            source=self.stage_source,
            marker="cross",
            size=18,
            line_width=3,
            color="#000000",
        )
        # The well the cross is over, beside it: on a white ground, so that it reads over
        # the wells' fill and the names (m5 §15 D5). The label is drawn **away from the
        # frame's nearer edge** (``_align_cross_label``): beside the right edge it ran off
        # the map (``over A12`` was cut, the owner's walk, D16).
        self.cross_label = LabelSet(
            x="x",
            y="y",
            text="text",
            source=self.stage_source,
            x_offset=12,
            y_offset=12,
            text_align="left",
            text_baseline="bottom",
            text_font_size="11px",
            text_font_style="bold",
            background_fill_color="#ffffff",
            background_fill_alpha=0.8,
        )
        self.figure.add_layout(self.cross_label)
        self.figure.title.visible = title_visible
        self.figure.on_event(Tap, self.tap)
        self.figure.on_event(DoubleTap, self.double_tap)
        self.whole_plate_button = pn.widgets.Button(
            label=WHOLE_PLATE_LABEL, align="end"
        )
        self.whole_plate_button.on_click(lambda event: self.frame_well(None))

    # --- drawing ------------------------------------------------------------------------

    def draw(self, drawing: PlateDrawing) -> None:
        """Draw everything ``drawing`` holds, and frame it.

        A redraw keeps the framed well when the drawing still has it (D12), and frames the
        drawing's ``frame_wells`` otherwise (D16); the frame is written only when its two
        points change, with no reset, so that a redraw leaves an operator's zoom alone.

        The drawing's ``flips`` run the two ranges backwards so that the map faces the
        operator (m5 §26 D1); the data stay stage µm, and a Bokeh model written with an
        equal value sends nothing. The flips are written here and never at the frame tick
        (FM-145), and a turned rectangle's angle is negated for a mirror (``_angle_sign``).
        """
        self._drawing = drawing
        self._flips = drawing.flips
        self.figure.x_range.flipped = drawing.flips.x
        self.figure.y_range.flipped = drawing.flips.y
        sign = self._angle_sign()
        wells = drawing.wells
        self._ensure_renderer(bool(wells[0].circular) if wells else True)
        self.wells_source.data = {
            "name": [w.name for w in wells],
            "x": [w.center_um[0] for w in wells],
            "y": [w.center_um[1] for w in wells],
            "r": [w.size_um[0] / 2.0 for w in wells],
            "w": [w.size_um[0] for w in wells],
            "h": [w.size_um[1] for w in wells],
            "angle": [math.radians(sign * w.rotation_deg) for w in wells],
            "value": [w.value for w in wells],
            "outline": [
                _SELECTED_OUTLINE if w.selected else _PLAIN_OUTLINE for w in wells
            ],
            "outline_width": [3 if w.selected else 1 for w in wells],
            "tip": [w.tip for w in wells],
        }
        known = [w.value for w in wells if math.isfinite(w.value)]
        self.mapper.low = 0.0
        self.mapper.high = max(known) if known and max(known) > 0.0 else 1.0
        # The bar says which class its colours count (m5 §17.4.5).
        self.colour_bar.title = drawing.colour_title or None
        self.names.visible = drawing.names_visible
        self.side_source.data = {
            "x": [side.x_um for side in drawing.sides],
            "y": [side.y_um for side in drawing.sides],
            "text": [side.text for side in drawing.sides],
            "angle": [side.angle_deg for side in drawing.sides],
        }
        a1 = [w for w in wells if w.name == "A1"]
        self.a1_source.data = {
            "x": [w.center_um[0] for w in a1],
            "y": [w.center_um[1] for w in a1],
            "text": [w.name for w in a1],
        }
        self.route_source.data = {
            "x": [stop.x_um for stop in drawing.route],
            "y": [stop.y_um for stop in drawing.route],
            "order": [stop.order for stop in drawing.route],
            "well": [stop.well for stop in drawing.route],
            "tip": [stop.tip for stop in drawing.route],
        }
        self.fields_source.data = _field_columns(drawing.fields, sign)
        self.marks_source.data = {
            "x": [mark.x_um for mark in drawing.marks],
            "y": [mark.y_um for mark in drawing.marks],
            "name": [mark.name for mark in drawing.marks],
        }
        self.draw_imaged(drawing.imaged)
        self.figure.title.text = drawing.title
        self._frame_wells = drawing.frame_wells
        if self._framed is not None and self._well(self._framed) is None:
            # Another plate: the well is not on it, and the frame is the screen's again (D12).
            self._framed = None
        self._write_frame(ask=0, always=False)
        # The frame may be the same while the flips are not: the label's side is the screen's.
        self._align_cross_label()

    def draw_imaged(self, fields: Sequence[MapField]) -> None:
        """The green layer alone: a scan's progress, or the record's frames (m5 §17.10.2, D13).

        A progress redraw has no drawing of its own, so it takes the flips of the last
        ``draw``: a mirror's rectangles are turned the same way as the plan's.
        """
        self._imaged = tuple(fields)
        columns = _field_columns(self._imaged, self._angle_sign())
        columns["frame"] = [-1 if f.frame is None else f.frame for f in self._imaged]
        columns["well"] = [f.well for f in self._imaged]
        columns["name"] = [f.name for f in self._imaged]
        self.imaged_source.data = columns

    def draw_cells(self, cells: Sequence[MapCell], *, replace: bool = False) -> None:
        """Replace the layer's data (replace) or stream the new cells onto it (m5 §27.2 D7).

        A tick streams the worker's new cells only, so that what goes to the browser is the
        new dots and never the layer again (FM-145); a redraw replaces it once, with the
        cells file's cells or with none. Nothing is sent for a stream of no cell.
        """
        columns = {"x": [c.x_um for c in cells], "y": [c.y_um for c in cells]}
        if replace:
            self.cells_source.data = columns
        elif cells:
            self.cells_source.stream(columns)

    def draw_cross(self, xy_um: tuple[float, float] | None, label: str = "") -> None:
        """Draw the stage's cross at ``xy_um``, or none, with ``label`` beside it.

        The one place that sets ``stage_source``, so that ``x``, ``y`` and ``text`` are set
        at once and of one length (a closed stand gives three empty lists). It computes
        nothing but the label's side: the frame tick calls it ten times a second (FM-145).
        """
        self._cross_xy = xy_um
        self._align_cross_label()
        self.stage_source.data = {
            "x": [] if xy_um is None else [xy_um[0]],
            "y": [] if xy_um is None else [xy_um[1]],
            "text": [] if xy_um is None else [label],
        }

    # --- the frame ----------------------------------------------------------------------

    def set_frame_wells(self, wells: Sequence[str]) -> None:
        """The wells D16 frames (the screen's), written with no reset when no well is framed.

        A framed well stays framed across a change of screen (D12): the names are kept for
        *Whole plate* and for a drawing without that well.
        """
        self._frame_wells = tuple(wells)
        self._write_frame(ask=0, always=False)

    def frame_well(self, well: str | None) -> None:
        """Frame ``well`` (the operator's double-click), or D16's frame with ``None`` (*Whole plate*).

        Always written, with a reset (D12): *Whole plate* also undoes an operator's wheel
        zoom, and a second *Whole plate* reframes again. A well the drawing does not have is
        D16's frame.
        """
        self._framed = None if well is None or self._well(well) is None else well
        self._asks += 1
        with pn.io.unlocked():
            self._write_frame(ask=self._asks, always=True)

    @property
    def framed_well(self) -> str | None:
        """The well the operator framed, ``None`` while the map shows D16's frame."""
        return self._framed

    def _frame(self) -> Frame | None:
        drawing = self._drawing
        if drawing is None:
            return None
        if self._framed is not None:
            well = self._well(self._framed)
            if well is not None:
                return well_frame(well)
        return plate_frame(
            PlateDrawing(
                wells=drawing.wells,
                pitch_um=drawing.pitch_um,
                frame_wells=self._frame_wells,
            )
        )

    def _write_frame(self, *, ask: int, always: bool) -> None:
        """Set the frame's two points when they changed (or ``always``), then the cross's label's side.

        With no well drawn the frame is left as it is: a frame of nothing is no frame.
        """
        frame = self._frame()
        if frame is None or (frame == self._frame_drawn and not always):
            return
        self._frame_drawn = frame
        (x0, x1), (y0, y1) = frame
        self.frame_source.data = {"x": [x0, x1], "y": [y0, y1], "ask": [ask, ask]}
        # The label's side depends on where the frame's middle is.
        self._align_cross_label()

    def _align_cross_label(self) -> None:
        """Put the cross's label on the side of the cross that faces the frame's middle (m5 §17.12 D16).

        Beside the right edge the label is drawn to the left of the cross, beside the top edge
        below it: the label is a single point's, so its alignment is the layer's, set at each
        draw. Without a frame or a position the defaults stand (up and to the right).

        The label's sides are the screen's: the stage's comparison with the frame's middle
        is negated for an axis the map draws backwards (m5 §26 D6), or the label would sit
        on the edge it is nearer to and run off the map.
        """
        frame = self._frame_drawn
        xy_um = self._cross_xy
        if xy_um is None or frame is None:
            return
        (x0, x1), (y0, y1) = frame
        near_right = (xy_um[0] > (x0 + x1) / 2.0) != self._flips.x
        near_top = (xy_um[1] > (y0 + y1) / 2.0) != self._flips.y
        self.cross_label.text_align = "right" if near_right else "left"
        self.cross_label.x_offset = -12 if near_right else 12
        self.cross_label.text_baseline = "top" if near_top else "bottom"
        self.cross_label.y_offset = -12 if near_top else 12

    # --- what is under a point ----------------------------------------------------------

    def well_at(self, x_um: float, y_um: float) -> MapWell | None:
        """The well of the drawing that holds the point (the first, as wells do not overlap), or ``None``."""
        drawing = self._drawing
        if drawing is None:
            return None
        for well in drawing.wells:
            if well.contains(x_um, y_um):
                return well
        return None

    def field_at(self, x_um: float, y_um: float) -> MapField | None:
        """The imaged field with a frame whose rectangle holds the point, the nearest centre first (D11).

        A tie is the later field, which is drawn on top. A planned field and a field drawn
        from a scan's progress have no frame, and are never one.
        """
        found: MapField | None = None
        best = math.inf
        for field in self._imaged:
            if field.frame is None or field.frame < 0:
                continue
            if not field.contains(x_um, y_um):
                continue
            distance = math.hypot(x_um - field.x_um, y_um - field.y_um)
            if distance <= best:
                found, best = field, distance
        return found

    def _angle_sign(self) -> float:
        """``-1.0`` when the map is a mirror of the stage's drawing, ``1.0`` for none or a turn (m5 §26 D2).

        A rectangle's ``angle`` is turned on the screen, not in the data (measured, §26.1):
        a stage angle drawn after one flip would be the mirror image of the stage's picture,
        so a mirror negates it; two flips are a turn of 180°, which maps a rectangle's
        angle onto itself.
        """
        return -1.0 if self._flips.mirrored else 1.0

    def _well(self, name: str) -> MapWell | None:
        drawing = self._drawing
        if drawing is None:
            return None
        for well in drawing.wells:
            if well.name == name:
                return well
        return None

    # --- events -------------------------------------------------------------------------

    def on_tap(self, callback: Callable[[Any], None]) -> None:
        """Call ``callback(event)`` on each ``Tap``, a double-click's first click included."""
        self._tap_callbacks.append(callback)

    def on_double_tap(self, callback: Callable[[Any], None]) -> None:
        """Call ``callback(event)`` on a ``DoubleTap`` on a well, after the map framed it (D10)."""
        self._double_tap_callbacks.append(callback)

    def tap(self, event: Any) -> None:
        """Bokeh's ``Tap``: the callbacks, in the order they were given. The map does nothing of its own."""
        for callback in self._tap_callbacks:
            callback(event)

    def double_tap(self, event: Any) -> None:
        """Bokeh's ``DoubleTap``: frame the well under the point, then call the callbacks; on no well, nothing.

        The framing writes Bokeh models under ``pn.io.unlocked()`` (FM-171, in
        ``frame_well``), and the callbacks run outside it: the page's carry their own guard.
        """
        well = self.well_at(float(event.x), float(event.y))
        if well is None:
            return
        self.frame_well(well.name)
        for callback in self._double_tap_callbacks:
            callback(event)

    # --- layout -------------------------------------------------------------------------

    def panel(
        self,
        *,
        toolbar: Sequence[pn.viewable.Viewable] = (),
        above: Sequence[pn.viewable.Viewable] = (),
    ) -> pn.viewable.Viewable:
        """The map's root: ``toolbar`` and *Whole plate*, then ``above``, then the figure.

        Built once. A second call returns the same object and **ignores its arguments**: a
        Panel object belongs to one place in one layout, and a figure that left the model
        tree has its view destroyed (FM-174). ``get_root()`` works with no server, as a
        notebook's cell calls it. A map made with ``whole_plate=False`` has no *Whole plate*
        in its root, and no row at all when ``toolbar`` is empty too.
        """
        if self._root is None:
            top = [*toolbar, *([self.whole_plate_button] if self._whole_plate else [])]
            self._root = pn.Column(
                *([pn.Row(*top)] if top else []),
                *above,
                pn.pane.Bokeh(self.figure, sizing_mode="stretch_width"),
                sizing_mode="stretch_width",
            )
        return self._root

    def _ensure_renderer(self, circular: bool) -> None:
        """Round wells are circles and square ones rectangles: swap the glyph when the plate changes."""
        if self._circular == circular and self.wells_renderer is not None:
            return
        if self.wells_renderer is not None:
            self.figure.renderers.remove(self.wells_renderer)
        fill = {"field": "value", "transform": self.mapper}
        common: dict[str, Any] = {
            "source": self.wells_source,
            "fill_color": fill,
            "fill_alpha": 0.85,
            "line_color": "outline",
            "line_width": "outline_width",
        }
        if circular:
            renderer = self.figure.circle(x="x", y="y", radius="r", **common)
        else:
            renderer = self.figure.rect(
                x="x", y="y", width="w", height="h", angle="angle", **common
            )
        renderer.level = "underlay"
        # The wells' and the route's circles: the frame renderer is the map's own and stays
        # in no hover's list (FM-174).
        self.hover.renderers = [renderer, self.route_points]
        self.wells_renderer = renderer
        self._circular = circular


def _field_columns(
    fields: Sequence[MapField], sign: float = 1.0
) -> dict[str, list[Any]]:
    """A layer's rectangles: centre, the camera's sides, and its turn in radians (Bokeh's default unit, §24.5).

    ``sign`` is ``-1.0`` on a map that is a mirror of the stage's drawing (``_angle_sign``):
    the angle is the screen's, the centre and the sides are the stage's.
    """
    return {
        "x": [f.x_um for f in fields],
        "y": [f.y_um for f in fields],
        "w": [f.shape.width_um for f in fields],
        "h": [f.shape.height_um for f in fields],
        "angle": [math.radians(sign * f.shape.angle_deg) for f in fields],
    }
