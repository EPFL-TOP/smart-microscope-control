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
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np
import numpy.typing as npt
import panel as pn
from bokeh.core.properties import field
from bokeh.events import Tap
from bokeh.models import (
    ColumnDataSource,
    CustomJS,
    LabelSet,
    LinearColorMapper,
    MetricLength,
    ScaleBar,
    Title,
)
from bokeh.palettes import Greys256
from bokeh.plotting import figure

from smc.ui.frames import SPOT_RADIUS_PX, Box, Spot, display_image

__all__ = [
    "BOX_NAME_INSIDE_FRAC",
    "BOX_TEXT_CHARS",
    "ENLARGE_LABEL",
    "IMAGE_FIGURE_NAME",
    "LIVE_MAX_SIDE_PX",
    "NO_SCALE_TEXT",
    "OVERLAY_POINT_PX",
    "REDUCE_LABEL",
    "RING_FILL_ALPHA",
    "SCALE_BAR_BACKGROUND_ALPHA",
    "SPOT_RADIUS_PX",
    "STILL_MAX_SIDE_PX",
    "Box",
    "ImageView",
    "Overlay",
    "OverlayKind",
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

#: A box whose top lies within this share of the picture's height from the picture's top draws
#: its name under the box's top line: above it, the name would be cut off by the picture's edge
#: (m5 §43 D5, #1194; a box at row 0 of a 40x frame).
BOX_NAME_INSIDE_FRAC: Final = 0.05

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
#: The class the root carries while the lines under the picture need more room than the page
#: reserved (``ImageView.make_room_below``, m5 §37 D9).
_ROOM_CLASS = "smc-image-room"
#: The CSS custom property that says how much the lines above the picture take beyond what the
#: page reserved (``ImageView.make_room_above``, #1169). A property and not one more class: the
#: amount follows the text. It is set on the root's host and inherits into its shadow root, where
#: the rules of the box read it (measured in Chromium on Panel 1.12.0).
_ABOVE_VAR = "--smc-image-above"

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


def _fit_css(below_px: int, min_px: int, max_px: int | None = None) -> str:
    """The box as high as the window leaves under the page's rows above it, never below ``min_px`` (m5 §30.8.1, D14) nor above ``max_px`` when one is given (m5 §39 D2).

    Measured in Chromium on Panel 1.11.2: without ``flex: 0 0 auto`` the column's flex rule
    kept the box at its fixed height and the rule did not take. Not while enlarged: the
    overlay's own rule above sizes the box then.

    ``_ABOVE_VAR`` is what the page's lines above the picture take beyond ``below_px``
    while they are there (``ImageView.make_room_above``), nothing when unset.
    """
    at_most = "" if max_px is None else f"  max-height: {max_px}px;\n"
    return (
        f":host(.{_FIT_CLASS}:not(.{_ENLARGED_CLASS})) .{_BOX_CLASS} {{\n"
        "  flex: 0 0 auto;\n"
        f"  height: calc(100vh - {below_px}px - var({_ABOVE_VAR}, 0px)) !important;\n"
        f"  min-height: {min_px}px;\n"
        f"{at_most}"
        "}\n"
    )


def _room_css(below_px: int, room_px: int) -> str:
    """The box ``room_px`` shorter while the root carries the room class, under the fit rule's own conditions (m5 §37 D9).

    Another class on the root, not another stylesheet written at run time: the rule is
    loaded once with the others and the class is what the page toggles (the way the
    enlarged view is). It names every class of the fit rule and one more, so that it wins
    the fit rule whatever the order of the two in the sheet; not while enlarged.
    """
    return (
        f":host(.{_FIT_CLASS}.{_ROOM_CLASS}:not(.{_ENLARGED_CLASS})) .{_BOX_CLASS} {{\n"
        f"  height: calc(100vh - {below_px + room_px}px - var({_ABOVE_VAR}, 0px)) !important;\n"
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
    "baseline": [],
}
_EMPTY_SPOTS: dict[str, list[Any]] = {"x": [], "y": [], "colour": [], "text": []}

#: The layers a view can draw over its picture (m5 §34.3), one renderer a kind: a point each
#: (``points``), closed outlines with a text at each centre (``outlines``), one open line
#: (``path``) and one ring with a hole (``ring``).
OverlayKind = Literal["points", "outlines", "path", "ring"]

#: A point layer's circles, in screen pixels at every zoom (the objects the survey found).
OVERLAY_POINT_PX: Final = 3
#: A ring's fill: the band left out along a wall is tinted, not hidden, so that the picture
#: shows through it (m5 §34.2 D7). ``smc.ui.well_choice.BAND_ALPHA`` is this value, which a test
#: pins: that module is pure and may not import this one.
RING_FILL_ALPHA: Final = 0.3
#: The kinds' sources start empty, each with the columns its glyph reads.
_EMPTY_POINTS: dict[str, list[Any]] = {"x": [], "y": []}
_EMPTY_LINES: dict[str, list[Any]] = {"xs": [], "ys": []}
#: The outlines carry a colour a shape (``Overlay.colours``, m5 §36.2 D10).
_EMPTY_OUTLINES: dict[str, list[Any]] = {"xs": [], "ys": [], "colour": []}
_EMPTY_LABELS: dict[str, list[Any]] = {"x": [], "y": [], "text": []}
_OVERLAY_KINDS: Final[tuple[OverlayKind, ...]] = ("ring", "points", "outlines", "path")


@dataclass(frozen=True, slots=True)
class Overlay:
    """One layer over the picture, in the picture's pixels ``(col, row)``, row 0 on top (m5 §34.3).

    ``rings`` hold the geometry by ``kind``: ``points`` one ring of one point each, ``outlines`` one
    closed ring a shape, ``path`` one open ring and ``ring`` the pair ``(outer, inner)``, the inner
    one empty for no hole. ``texts`` belong to ``outlines`` alone: one a shape, drawn at its
    centre, ``""`` drawing none, and ``()`` no text at all; ``text_colour`` is theirs when it
    is not the outline's (the route's order drawn in the route's colour over the fields'
    green), ``None`` the outline's. ``name`` is what ``ImageView.set_overlays_visible`` is
    given. ``colours`` belong to ``outlines`` alone too: one a shape, so that the field
    editor draws the current field, an overlapping one and one outside the allowed area each
    in its own colour on one renderer (m5 §36.2 D10); ``()`` draws every shape in ``colour``.
    """

    name: str
    kind: OverlayKind
    colour: str
    rings: tuple[tuple[tuple[float, float], ...], ...]
    texts: tuple[str, ...] = ()
    text_colour: str | None = None
    colours: tuple[str, ...] = ()


class ImageView:
    """A frame as the page and a notebook show it, with its boxes over it (m5 §24.3).

    ``figure``, ``source``, ``colour_source``, ``boxes_source``, ``scale_bar``, ``note_title`` and
    ``enlarge_toggle`` are public because the page's tests and ``/ui-check`` read them; the view
    is fed through ``show``, ``show_colour`` and ``clear`` only. Bokeh models are touched by the
    thread that owns the document: the page's callbacks, a notebook's cell.
    """

    figure: Any
    source: Any
    colour_source: Any
    boxes_source: Any
    spots_source: Any
    scale_bar: Any
    note_title: Any
    enlarge_toggle: pn.widgets.Toggle

    def __init__(
        self,
        *,
        height_px: int = 360,
        enlargeable: bool = False,
        title: str = "",
        fit_window_below_px: int | None = None,
        fit_window_max_px: int | None = None,
        range_padding: float | None = None,
        room_below_px: int = 0,
        toolbar_location: Literal["above", "below", "left", "right"] | None = "right",
        scale_bar: bool = True,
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
            fit_window_max_px: With ``fit_window_below_px``, the largest height the box
                takes, so that a picture under other controls stays small on a short window
                and no larger than it was on a tall one (the 40x editor's well picture,
                m5 §39 D2). ``None``: as high as the window leaves.
            range_padding: The padding of both ranges as a fraction of their span, set at
                construction (BokehJS restores the value it found then, not a later one, at
                every reset of the figure). ``None`` keeps Bokeh's 0.1, which leaves 5 % of
                the picture's span empty on each side: a picture bound by the height of a wide
                figure is then drawn 91 % of the figure's inner height (measured by
                ``/ui-check``, #947). The tool passes ``0.0`` so that the well's choice fills
                the free height (m5 §34 D9). **Both ranges, never one**: ``match_aspect`` fits
                the data's bounds to the frame's aspect and then pads each range on its own, so
                a padding on one range alone draws the picture stretched (measured: a round
                well 564 px wide and 620 px high).
            room_below_px: With ``fit_window_below_px``, how much shorter the box is while
                ``make_room_below(True)`` is on: the lines under a picture that are longer
                than the page reserved for (the shift view's legend and words, m5 §37 D9).
                ``0``: the view has no such state.
            toolbar_location: Where Bokeh draws the tools' icons (its default is ``"right"``);
                ``None`` hides them and keeps the tools, so the wheel still zooms (m5 §38
                D3.4: the 40x editor's picture shows no toolbar).
            scale_bar: Whether a picture with a known pixel size draws its scale bar.
                ``False`` for a picture small enough that the bar's box would cover part of
                it (m5 §39 D3: about 140 x 42 px on a 160 px high picture).

        Raises:
            ValueError: ``fit_window_max_px`` without ``fit_window_below_px``, or below
                ``height_px``: a largest height the fit rule could not keep.
        """
        if fit_window_max_px is not None:
            if fit_window_below_px is None:
                raise ValueError(
                    "fit_window_max_px is the largest height of a box that follows the "
                    "window: it needs fit_window_below_px"
                )
            if fit_window_max_px < height_px:
                raise ValueError(
                    f"fit_window_max_px ({fit_window_max_px}) is below the box's least "
                    f"height, height_px ({height_px})"
                )
        self._draws_scale_bar = scale_bar
        self._height_px = height_px
        self._fit = fit_window_below_px is not None
        self._room = False
        self._above_px = 0
        self._stylesheets = [_ENLARGED_CSS]
        if fit_window_below_px is not None:
            self._stylesheets.append(
                _fit_css(fit_window_below_px, height_px, fit_window_max_px)
            )
            if room_below_px > 0:
                self._stylesheets.append(_room_css(fit_window_below_px, room_below_px))
        self._root: pn.viewable.Viewable | None = None
        self._callbacks: list[Callable[[bool], None]] = []
        self._tap_callbacks: list[Callable[[float, float], None]] = []
        #: The extent (width, height in the figure's units) of the last picture drawn.
        self._extent: tuple[float, float] | None = None
        #: The figure's units a pixel of the last picture drawn (``set_boxes``).
        self._scale = 1.0
        self.source = ColumnDataSource(dict(_EMPTY_FRAME))
        self.colour_source = ColumnDataSource(dict(_EMPTY_FRAME))
        self.boxes_source = ColumnDataSource(dict(_EMPTY_BOXES))
        self.spots_source = ColumnDataSource(dict(_EMPTY_SPOTS))
        self.figure = figure(
            name=IMAGE_FIGURE_NAME,
            match_aspect=True,
            sizing_mode="stretch_both",
            title=title,
            tools="pan,wheel_zoom,box_zoom,reset,save",
            active_scroll="wheel_zoom",
            toolbar_location=toolbar_location,
        )
        # Row 0 on top without flipping the array (m5 §24.1): the glyph's first row is at
        # its ``y``, and the flipped range puts ``y = 0`` at the top.
        self.figure.y_range.flipped = True
        if range_padding is not None:
            self.figure.x_range.range_padding = range_padding
            self.figure.y_range.range_padding = range_padding
        self.figure.xaxis.visible = False
        self.figure.yaxis.visible = False
        self.figure.xgrid.visible = False
        self.figure.ygrid.visible = False
        # A colour picture (``show_colour``) has a renderer of its own, under the grey one: two
        # glyphs over two sources, only one holding data at a time. Built here with the others,
        # never added to a figure that is on a page (FM-174).
        self.figure.image_rgba(
            image="image", x=0, y=0, dw="dw", dh="dh", source=self.colour_source
        )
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
        for source in (self.source, self.colour_source):
            source.js_on_change(
                "data", CustomJS(args={"plot": self.figure}, code=_RESET_ON_REFRAME)
            )
        self._build_overlays()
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
                text_baseline=field("baseline"),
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
        # A second line under the title, in a title of its own: a newline in the figure's title
        # is not laid out again when the text changes after the first draw, and its first line
        # was drawn over the bar above the figure (measured in the tool's Well view, #1048). An
        # empty one takes no room.
        self.note_title = Title(text="")
        self.figure.add_layout(self.note_title, "above")
        self.figure.on_event(Tap, self._tapped)
        self.enlarge_toggle = pn.widgets.Toggle(
            label=ENLARGE_LABEL,
            value=False,
            visible=enlargeable,
            align="start",
        )
        self.enlarge_toggle.param.watch(self._enlarge_changed, "value")

    def _build_overlays(self) -> None:
        """The four overlay renderers, one a kind, empty and in the order they stack: the ring, the points, the outlines with their texts, the path (m5 §34.3).

        Built once in ``__init__`` and only ever fed: a renderer added or removed after the
        figure is on a page is a model change the browser must redo, and the ranges of a
        ``DataRange1d`` keep every bound they have had (FM-174). The colour is a property of the
        glyph, set by ``show`` from the overlay it is given (a ``Line`` has one colour).
        """
        self.overlay_sources: dict[str, Any] = {
            "ring": ColumnDataSource(dict(_EMPTY_LINES)),
            "points": ColumnDataSource(dict(_EMPTY_POINTS)),
            "outlines": ColumnDataSource(dict(_EMPTY_OUTLINES)),
            "outline_texts": ColumnDataSource(dict(_EMPTY_LABELS)),
            "path": ColumnDataSource(dict(_EMPTY_POINTS)),
        }
        sources = self.overlay_sources
        ring = self.figure.multi_polygons(
            xs="xs",
            ys="ys",
            source=sources["ring"],
            fill_alpha=RING_FILL_ALPHA,
            line_width=2,
            visible=False,
        )
        points = self.figure.scatter(
            x="x",
            y="y",
            source=sources["points"],
            marker="circle",
            size=OVERLAY_POINT_PX,
            line_alpha=0,
            visible=False,
        )
        # The outlines' line colour is a column, one a shape (``Overlay.colours``), filled with
        # the overlay's own colour when it names none: the glyph is never recoloured.
        outlines = self.figure.multi_line(
            xs="xs",
            ys="ys",
            source=sources["outlines"],
            line_width=2,
            line_color=field("colour"),
            visible=False,
        )
        texts = LabelSet(
            x="x",
            y="y",
            text="text",
            source=sources["outline_texts"],
            text_align="center",
            text_baseline="middle",
            text_font_size="11px",
            visible=False,
        )
        self.figure.add_layout(texts)
        path = self.figure.line(
            x="x", y="y", source=sources["path"], line_width=2, visible=False
        )
        #: The models each kind owns: shown or hidden together.
        self.overlay_renderers: dict[str, list[Any]] = {
            "ring": [ring],
            "points": [points],
            "outlines": [outlines, texts],
            "path": [path],
        }
        #: The name each kind carries now (``show``'s overlays), and the names the view was
        #: told to show (``set_overlays_visible``): ``None`` is every one.
        self._overlay_names: dict[str, str] = {}
        self._overlays_visible: frozenset[str] | None = None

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
        overlays: Sequence[Overlay] = (),
        note: str = "",
    ) -> None:
        """Draw ``image`` and ``boxes``, ``spots`` and ``overlays`` over it, and say in the title what the view could not.

        The extent drawn is the frame's own: ``width x pixel_size_um`` micrometres when
        the pixel size is known, the frame's pixels when it is not, whatever ``max_side_px``
        strides the picture to (FM-136). ``bit_depth`` ``0`` is "unknown", as ``Frame``
        says, and the picture is stretched as ``display_image`` does, unless ``stretch`` is
        ``False``: an 8-bit picture whose greys are its own (a well's mosaic, m5 §30.11) is
        drawn as it is. The title is ``title``, then ``NO_SCALE_TEXT`` when there is no
        scale, then how many boxes were not drawn, each after a ``"; "``. ``note`` is a second
        line under it (``note_title``), left empty by every ``show`` that gives none: a frame
        shown after a well carries nothing of the well's. The view is left
        as it was when the frame is refused. A spot that is not finite is left out, and
        each ``show`` draws only the spots it is given: a frame shown after a mosaic has none.

        ``overlays`` are layers in the picture's pixels, scaled by ``pixel_size_um`` as the boxes
        are (m5 §34.3). Each ``show`` **empties every overlay it is not given**: a frame, or
        another well, drawn after a choice carries no layer of it. Which of the given ones are
        visible is ``set_overlays_visible``'s, kept across ``show``.

        An operator's zoom stays across pictures of the same extent (new frames, a well being
        imaged) and is undone by one of another extent (a frame, a well, a field's frame):
        the figure is framed on it again, ``_RESET_ON_REFRAME``.

        Raises:
            ValueError: The frame is not 2-D ``uint8`` or ``uint16`` (``uint8`` with
                ``stretch=False``), from ``display_image``; or the overlays are not as
                ``Overlay`` says (two of one kind, a ring that is not two rings, texts that
                are not one a shape): nothing is drawn.
        """
        by_kind = _checked(overlays)
        shown = display_image(
            image, bit_depth=bit_depth, max_side_px=max_side_px, stretch=stretch
        )
        height, width = image.shape
        known, scale, extent, reframe = self._framing(height, width, pixel_size_um)
        drawn = [box for box in boxes if _encloses_an_area(box)]
        notes = [title] if title else []
        if not known:
            notes.append(NO_SCALE_TEXT)
        skipped = len(boxes) - len(drawn)
        if skipped:
            notes.append(f"{skipped} box{'' if skipped == 1 else 'es'} not drawn")
        # The boxes first, the picture last: the reframe (a ``CustomJS`` on the picture's data)
        # then reads the bounds of the boxes as they are now, not of the last picture's.
        self.boxes_source.data = _box_columns(drawn, scale, extent[1])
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
        self._draw_overlays(by_kind, scale)
        # One picture at a time: a colour one left behind would be drawn under this grey one.
        self.colour_source.data = dict(_EMPTY_FRAME)
        self.source.data = {
            "image": [np.ascontiguousarray(shown)],
            "dw": [extent[0]],
            "dh": [extent[1]],
            "reframe": [1 if reframe else 0],
        }
        self.scale_bar.visible = known and self._draws_scale_bar
        self.figure.title.text = "; ".join(notes)
        self.note_title.text = note

    def show_colour(
        self,
        image: npt.NDArray[np.uint8],
        *,
        pixel_size_um: float,
        title: str = "",
        note: str = "",
    ) -> None:
        """Draw an ``(h, w, 3)`` ``uint8`` colour picture as it is, row 0 on top, with the extent, the scale bar and the reframe of ``show`` (m5 §37 D8).

        The picture is the page's own (the shift's overlay, ``smc.ui.shift_overlay``): colours
        that mean something, so no stretch and no stride, and a side above
        ``STILL_MAX_SIDE_PX`` is refused rather than strided. It empties the grey picture, the
        boxes, the spots and the overlays: a colour picture carries none of them, and each
        ``show`` and ``clear`` empties this one in turn. Bokeh's ``image_rgba`` reads ``uint32``
        pixels, so the three channels and an opaque alpha are packed as ``r | g << 8 | b << 16 |
        255 << 24`` (red in the lowest byte: little-endian, every platform the project runs on,
        measured in Chromium on Bokeh 3.10).

        Raises:
            ValueError: The picture is not ``(h, w, 3)`` ``uint8`` with both sides at least 1
                and at most ``STILL_MAX_SIDE_PX``: nothing is drawn and the view is as it was.
        """
        if (
            image.ndim != 3
            or image.shape[2] != 3
            or image.dtype != np.uint8
            or min(image.shape[:2]) < 1
        ):
            raise ValueError(
                f"a colour picture must be (h, w, 3) uint8 with both sides at least 1, "
                f"got {image.shape} {image.dtype}"
            )
        height, width = int(image.shape[0]), int(image.shape[1])
        if max(height, width) > STILL_MAX_SIDE_PX:
            raise ValueError(
                f"a colour picture is drawn at its own pixels, {STILL_MAX_SIDE_PX} a side "
                f"at most, got {width} x {height}"
            )
        opaque = np.full((height, width, 1), 255, dtype=np.uint8)
        rgba = np.ascontiguousarray(np.concatenate((image, opaque), axis=2))
        packed = np.ascontiguousarray(rgba.view(np.uint32)[:, :, 0])
        known, _scale, extent, reframe = self._framing(height, width, pixel_size_um)
        notes = [title] if title else []
        if not known:
            notes.append(NO_SCALE_TEXT)
        # Everything else is emptied first and the picture is written last, as in ``show``.
        self.source.data = dict(_EMPTY_FRAME)
        self._empty_layers()
        self.colour_source.data = {
            "image": [packed],
            "dw": [extent[0]],
            "dh": [extent[1]],
            "reframe": [1 if reframe else 0],
        }
        self.scale_bar.visible = known and self._draws_scale_bar
        self.figure.title.text = "; ".join(notes)
        self.note_title.text = note

    def _framing(
        self, height: int, width: int, pixel_size_um: float
    ) -> tuple[bool, float, tuple[float, float], bool]:
        """Whether the pixel size is known, the scale (µm a pixel, or 1), the extent drawn, and whether it differs from the last picture's (the figure is then framed again); the extent is kept.

        Shared by the grey and the colour picture, so that a zoom is kept or undone by the
        same rule whichever was drawn before (FM-174).
        """
        known = math.isfinite(pixel_size_um) and pixel_size_um > 0.0
        scale = pixel_size_um if known else 1.0
        extent = (width * scale, height * scale)
        reframe = self._extent is not None and extent != self._extent
        self._extent = extent
        self._scale = scale
        return known, scale, extent, reframe

    def set_boxes(self, boxes: Sequence[Box]) -> None:
        """Draw ``boxes`` in place of the last ones, at the scale of the last ``show``, and nothing else.

        The classes of the cells come after the frame and change with a click (m5 §41 D9): the
        picture is not sent to the browser again, and its title and its zoom stay. A box that
        encloses no area is left out; the next ``show`` and ``clear`` take them away.
        """
        drawn = [box for box in boxes if _encloses_an_area(box)]
        height = 0.0 if self._extent is None else self._extent[1]
        self.boxes_source.data = _box_columns(drawn, self._scale, height)

    def _empty_layers(self) -> None:
        """No box, no spot and no overlay: what a picture that carries none of them leaves."""
        self.boxes_source.data = dict(_EMPTY_BOXES)
        self.spots_source.data = dict(_EMPTY_SPOTS)
        self._draw_overlays({}, 1.0)

    def clear(self, title: str) -> None:
        """Show no frame, no box, no spot and no overlay, with ``title`` saying why."""
        self.source.data = dict(_EMPTY_FRAME)
        self.colour_source.data = dict(_EMPTY_FRAME)
        self._empty_layers()
        self.scale_bar.visible = False
        self.figure.title.text = title
        self.note_title.text = ""

    def set_overlays_visible(self, names: Collection[str]) -> None:
        """Show the overlays whose name is in ``names`` and hide the others, now and across every later ``show``.

        The layers of a choice are toggled by the operator and the picture is drawn again at
        each change of the choice: the toggles are the view's, so a layer unticked stays
        hidden when the next choice arrives (m5 §34.2 D7). A name no overlay carries is
        ignored. Only the overlays' visibility changes: their data are not touched.
        """
        self._overlays_visible = frozenset(names)
        self._apply_overlay_visibility()

    def _apply_overlay_visibility(self) -> None:
        """Each kind's models are visible when the overlay it carries is named visible; a kind with none is hidden (and empty)."""
        wanted = self._overlays_visible
        for kind, models in self.overlay_renderers.items():
            name = self._overlay_names.get(kind)
            shown = name is not None and (wanted is None or name in wanted)
            for model in models:
                model.visible = shown

    def _draw_overlays(self, by_kind: dict[str, Overlay], scale: float) -> None:
        """Put the overlays in their kinds' sources, scaled, and empty the kinds that have none (m5 §34.3).

        A point that is not a number is left out, and so is a shape with one: a record gone
        wrong must not draw a ``nan`` into a figure whose ranges follow its data (FM-74).
        """
        sources = self.overlay_sources
        sources["ring"].data = _ring_data(by_kind.get("ring"), scale)
        sources["points"].data = _points_data(by_kind.get("points"), scale)
        lines, labels = _outlines_data(by_kind.get("outlines"), scale)
        sources["outlines"].data = lines
        sources["outline_texts"].data = labels
        sources["path"].data = _path_data(by_kind.get("path"), scale)
        self._overlay_names = {kind: overlay.name for kind, overlay in by_kind.items()}
        for kind, overlay in by_kind.items():
            self._colour_overlay(kind, overlay.colour, overlay.text_colour)
        self._apply_overlay_visibility()

    @property
    def overlay_names(self) -> frozenset[str]:
        """The names of the overlays the last ``show`` drew (none after ``clear``): what a view asks before it decides that a picture still carries its layers."""
        return frozenset(self._overlay_names.values())

    def _colour_overlay(
        self, kind: str, colour: str, text_colour: str | None = None
    ) -> None:
        """Set the colour of the models a kind owns: the glyph's line, a point's fill and a text's colour (``text_colour`` when the overlay names one)."""
        for model in self.overlay_renderers[kind]:
            if isinstance(model, LabelSet):
                model.text_color = colour if text_colour is None else text_colour
                continue
            if kind == "outlines":
                # Its colour is the source's column, one a shape (``_outlines_data``).
                continue
            glyph = model.glyph
            glyph.line_color = colour
            if kind in ("ring", "points"):
                glyph.fill_color = colour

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
                styles=self._above_styles() if self._above_px else {},
            )
        return self._root

    def _above_styles(self) -> dict[str, str]:
        """The root's inline styles that tell the box what the lines above it take."""
        return {_ABOVE_VAR: f"{self._above_px}px"}

    def _classes(self, enlarged: bool) -> list[str]:
        """The root's classes: the fit class whenever the view fits the window, the enlarged one while enlarged.

        Kept together: *Reduce* that dropped the fit class would let the box fall back to its
        least height (m5 §30.8.3).
        """
        return [
            *([_FIT_CLASS] if self._fit else []),
            *([_ROOM_CLASS] if self._fit and self._room else []),
            *([_ENLARGED_CLASS] if enlarged else []),
        ]

    def make_room_below(self, room: bool) -> None:
        """Make the box shorter, or as high as the page says again, so that the lines under the picture stay in the window (m5 §37 D9).

        Written only when it changes (FM-145): a tick that finds the view as it wants it
        touches nothing. A view built without ``fit_window_below_px`` or ``room_below_px``
        keeps its box and its classes.
        """
        if room == self._room:
            return
        self._room = room
        if self._root is not None:
            with pn.io.unlocked():
                self._root.css_classes = self._classes(bool(self.enlarge_toggle.value))

    def make_room_above(self, px: int) -> None:
        """Make the box ``px`` shorter while a line above the picture takes that much, so that what is under it stays in the window (#1169).

        The box is sized from the window's height (``fit_window_below_px``), which counts the
        rows the page always has above it: a line that appears later pushes the row under the
        picture out of the window. ``0`` gives the room back, and is written as ``0px``: a key
        removed from a model's styles stays set in the browser (measured). Written only when it
        changes (FM-145). A view built without ``fit_window_below_px`` keeps its box.
        """
        if px == self._above_px:
            return
        self._above_px = px
        if self._root is not None:
            with pn.io.unlocked():
                self._root.styles = self._above_styles()

    def _enlarge_changed(self, event: Any) -> None:
        """Set the class and the label, then tell the callbacks (the order D3 and the page rely on)."""
        enlarged = bool(event.new)
        with pn.io.unlocked():
            self.enlarge_toggle.label = REDUCE_LABEL if enlarged else ENLARGE_LABEL
            if self._root is not None:
                self._root.css_classes = self._classes(enlarged)
        for callback in self._callbacks:
            callback(enlarged)


def _checked(overlays: Sequence[Overlay]) -> dict[str, Overlay]:
    """The overlays by kind, or a ``ValueError`` naming the first fault, before anything is drawn (m5 §34.3).

    One renderer a kind, so two overlays of one kind cannot both be drawn: refused, never one
    dropped in silence. A ``ring`` is exactly two rings (the outer and the inner, which may be
    empty); ``points`` is one point a ring, ``path`` one ring, and ``texts`` are the outlines'
    alone, none or one a shape.
    """
    by_kind: dict[str, Overlay] = {}
    for overlay in overlays:
        name = f"overlay {overlay.name!r}"
        if overlay.kind not in _OVERLAY_KINDS:
            raise ValueError(f"{name}: {overlay.kind!r} is not a kind of overlay")
        if overlay.kind in by_kind:
            raise ValueError(
                f"{name}: {by_kind[overlay.kind].name!r} is already the one of kind "
                f"{overlay.kind!r}"
            )
        rings = overlay.rings
        if overlay.kind == "ring" and len(rings) != 2:
            raise ValueError(
                f"{name}: a ring is two rings (outer, inner), got {len(rings)}"
            )
        if overlay.kind == "path" and len(rings) != 1:
            raise ValueError(f"{name}: a path is one ring, got {len(rings)}")
        if overlay.kind == "points" and any(len(ring) != 1 for ring in rings):
            raise ValueError(f"{name}: a point layer is one point a ring")
        if overlay.texts and (
            overlay.kind != "outlines" or len(overlay.texts) != len(rings)
        ):
            raise ValueError(
                f"{name}: texts are the outlines' alone, one a shape "
                f"({len(overlay.texts)} for {len(rings)})"
            )
        if overlay.colours and (
            overlay.kind != "outlines" or len(overlay.colours) != len(rings)
        ):
            raise ValueError(
                f"{name}: colours are the outlines' alone, one a shape "
                f"({len(overlay.colours)} for {len(rings)})"
            )
        by_kind[overlay.kind] = overlay
    return by_kind


def _scaled(
    ring: Sequence[tuple[float, float]], scale: float
) -> tuple[list[float], list[float]] | None:
    """The ring's columns and rows times ``scale``, or ``None`` when one of its points is not a number."""
    if not all(math.isfinite(col) and math.isfinite(row) for col, row in ring):
        return None
    return [col * scale for col, _ in ring], [row * scale for _, row in ring]


def _points_data(overlay: Overlay | None, scale: float) -> dict[str, list[Any]]:
    data: dict[str, list[Any]] = {"x": [], "y": []}
    for ring in () if overlay is None else overlay.rings:
        scaled = _scaled(ring, scale)
        if scaled is not None:
            data["x"].append(scaled[0][0])
            data["y"].append(scaled[1][0])
    return data


def _path_data(overlay: Overlay | None, scale: float) -> dict[str, list[Any]]:
    """The one open line: its finite points, in order."""
    if overlay is None:
        return {"x": [], "y": []}
    xs: list[float] = []
    ys: list[float] = []
    for col, row in overlay.rings[0]:
        if math.isfinite(col) and math.isfinite(row):
            xs.append(col * scale)
            ys.append(row * scale)
    return {"x": xs, "y": ys}


def _outlines_data(
    overlay: Overlay | None, scale: float
) -> tuple[dict[str, list[Any]], dict[str, list[Any]]]:
    """The closed outlines, each with its colour, and, at each one's centre, its text (cut as a box's is, ``BOX_TEXT_CHARS``)."""
    lines: dict[str, list[Any]] = {"xs": [], "ys": [], "colour": []}
    labels: dict[str, list[Any]] = {"x": [], "y": [], "text": []}
    if overlay is None:
        return lines, labels
    for index, ring in enumerate(overlay.rings):
        scaled = _scaled(ring, scale)
        if scaled is None or not ring:
            continue
        xs, ys = scaled
        if ring[0] != ring[-1]:
            xs, ys = [*xs, xs[0]], [*ys, ys[0]]
        lines["xs"].append(xs)
        lines["ys"].append(ys)
        lines["colour"].append(
            overlay.colours[index] if overlay.colours else overlay.colour
        )
        text = overlay.texts[index] if overlay.texts else ""
        if text:
            # The centre of the corners, whether or not the ring was given closed.
            corners = ring[:-1] if ring[0] == ring[-1] and len(ring) > 1 else ring
            labels["x"].append(sum(c for c, _ in corners) / len(corners) * scale)
            labels["y"].append(sum(r for _, r in corners) / len(corners) * scale)
            labels["text"].append(text[:BOX_TEXT_CHARS])
    return lines, labels


def _ring_data(overlay: Overlay | None, scale: float) -> dict[str, list[Any]]:
    """The ring as one polygon with one hole: ``xs[shape][polygon][ring]`` (Bokeh's ``multi_polygons``).

    An outer ring with a point that is not a number draws nothing; an inner one, nothing but
    the hole. An inner ring that is empty is no hole (a band that leaves nothing).
    """
    if overlay is None:
        return {"xs": [], "ys": []}
    outer = _scaled(overlay.rings[0], scale)
    if outer is None or not overlay.rings[0]:
        return {"xs": [], "ys": []}
    inner = _scaled(overlay.rings[1], scale)
    holes = [] if inner is None or not overlay.rings[1] else [inner]
    return {
        "xs": [[[outer[0], *(hole[0] for hole in holes)]]],
        "ys": [[[outer[1], *(hole[1] for hole in holes)]]],
    }


def _box_columns(
    drawn: Sequence[Box], scale: float, height: float
) -> dict[str, list[Any]]:
    """The boxes' data source: their edges in the figure's units, ``scale`` a pixel, their colour and text.

    ``baseline`` is where a box's name stands on its top line: above it, but under it for a box
    near the picture's top, whose name would be cut off (``BOX_NAME_INSIDE_FRAC`` of ``height``,
    the picture's in the same units, ``0.0`` before the first picture).
    """
    inside = BOX_NAME_INSIDE_FRAC * height
    return {
        "left": [box.col0 * scale for box in drawn],
        "right": [box.col1 * scale for box in drawn],
        "top": [box.row0 * scale for box in drawn],
        "bottom": [box.row1 * scale for box in drawn],
        "colour": [box.colour for box in drawn],
        "text": [box.text[:BOX_TEXT_CHARS] for box in drawn],
        "baseline": ["top" if box.row0 * scale < inside else "bottom" for box in drawn],
    }


def _encloses_an_area(box: Box) -> bool:
    """A box with four finite edges and a positive width and height: anything else is data gone wrong (D6, FM-125)."""
    edges = (box.row0, box.col0, box.row1, box.col1)
    return all(math.isfinite(e) for e in edges) and (
        box.row1 > box.row0 and box.col1 > box.col0
    )
