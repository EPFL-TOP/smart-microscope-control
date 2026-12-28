"""The image view as a component of its own (m5 §24.3, #631): no server, no stand.

``ImageView`` is built and driven the way a notebook drives it: its models are read
(``source.data``, ``figure.y_range``, ``scale_bar.visible``) and its toggle is set,
the way ``test_plate_page.py`` drives the page. What no test here does is open a
browser: the look of the enlarged view is ``/ui-check``'s ``enlarged`` state.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from bokeh.core.properties import field
from bokeh.events import Tap
from bokeh.models import LabelSet, MetricLength
from bokeh.palettes import Greys256

from smc.ui.frames import SPOT_RADIUS_PX, Spot
from smc.ui.frames import Box as FramesBox
from smc.ui.image_view import (
    BOX_TEXT_CHARS,
    ENLARGE_LABEL,
    LIVE_MAX_SIDE_PX,
    NO_SCALE_TEXT,
    OVERLAY_POINT_PX,
    REDUCE_LABEL,
    RING_FILL_ALPHA,
    SCALE_BAR_BACKGROUND_ALPHA,
    STILL_MAX_SIDE_PX,
    Box,
    ImageView,
    Overlay,
)
from smc.ui.marks import MARK_RADIUS_PX
from smc.ui.well_choice import BAND_ALPHA

pytestmark = pytest.mark.filterwarnings(
    "error::DeprecationWarning", "error::PendingDeprecationWarning"
)

GOLD = "#ffd700"


def _frame(rows: int, columns: int) -> np.ndarray:
    """``row * 1000 + column``: not symmetric, so a flip or a transposition shows."""
    grid = np.arange(rows)[:, None] * 1000 + np.arange(columns)[None, :]
    return grid.astype(np.uint16)


def _shown(view: ImageView, **kwargs: Any) -> ImageView:
    """A 300 x 400 frame at 0.5 µm, unless a test says otherwise."""
    arguments: dict[str, Any] = {"bit_depth": 16, "pixel_size_um": 0.5}
    arguments.update(kwargs)
    view.show(_frame(300, 400), **arguments)
    return view


def test_a_view_pads_its_ranges_as_bokeh_does_unless_told_to_leave_them_tight() -> None:
    # The padding is set on the model before the page is built: BokehJS restores the value
    # it found at construction at every reset of the figure (``DataRange1d.reset``), so a
    # padding changed later would be undone by the first reframe.
    default = ImageView()
    assert default.figure.x_range.range_padding == pytest.approx(0.1)
    assert default.figure.y_range.range_padding == pytest.approx(0.1)

    tight = ImageView(range_padding=0.0)
    # Both, or the picture is drawn stretched: ``match_aspect`` fits the bounds to the frame
    # and then pads each range on its own (measured: a round well 564 x 620 px).
    assert tight.figure.x_range.range_padding == 0.0
    assert tight.figure.y_range.range_padding == 0.0


def test_a_view_can_hide_bokehs_toolbar_and_keep_its_wheel_zoom() -> None:
    # m5 §38 D3.4 (#1072, F6): the editor's picture is a thumbnail of a well, and the toolbar's
    # nine icons beside it say nothing to the operator. Hidden, the tools stay: the wheel still
    # zooms, because the tool the wheel is bound to is the toolbar's, drawn or not.
    default = ImageView()
    assert default.figure.toolbar_location == "right"

    quiet = ImageView(toolbar_location=None)
    assert quiet.figure.toolbar_location is None
    assert type(quiet.figure.toolbar.active_scroll).__name__ == "WheelZoomTool"
    assert {type(tool).__name__ for tool in quiet.figure.tools} >= {
        "PanTool",
        "WheelZoomTool",
        "BoxZoomTool",
        "ResetTool",
    }


def test_the_box_is_the_one_of_the_frames_module() -> None:
    # One class, imported from either module: #677 adds `smc.ui.image_view` alone to its
    # allowed imports and still builds the page's boxes from `smc.ui.frames`.
    assert Box is FramesBox


def test_a_box_is_frozen_and_slotted_with_an_empty_text_by_default() -> None:
    # Plan step 1: a box is a value that is handed to a view and kept by the caller, so it
    # cannot change under the view, and it carries no `__dict__`.
    box = Box(1, 2, 3, 4, GOLD)
    assert box.text == ""
    with pytest.raises(dataclasses.FrozenInstanceError):
        box.row0 = 9.0  # type: ignore[misc]
    assert not hasattr(box, "__dict__")


def test_a_known_pixel_size_draws_micrometres_and_shows_the_scale_bar() -> None:
    view = ImageView()
    assert not view.scale_bar.visible
    _shown(view)
    # 400 columns of 0.5 µm and 300 rows of 0.5 µm: the view's coordinates are µm (D4).
    assert list(view.source.data["dw"]) == [200.0]
    assert list(view.source.data["dh"]) == [150.0]
    assert view.scale_bar.visible


def test_a_picture_shown_without_a_stretch_keeps_its_greys_and_its_extent() -> None:
    # A well's mosaic (m5 §30.11): its dark grey is the pixels no frame reached, and the view must
    # not stretch it again; its extent is still the picture's, whatever the stride.
    picture = np.full((60, 80), 40, dtype=np.uint8)
    picture[20:30, 30:50] = 200
    view = ImageView()

    view.show(picture, bit_depth=8, pixel_size_um=2.0, stretch=False, max_side_px=40)

    drawn = np.asarray(view.source.data["image"][0])
    assert np.array_equal(drawn, picture[::2, ::2])
    assert list(view.source.data["dw"]) == [160.0]
    assert list(view.source.data["dh"]) == [120.0]


@pytest.mark.parametrize("unknown", [0.0, float("nan"), -0.5, float("inf")])
def test_an_unknown_pixel_size_draws_pixels_and_says_there_is_no_scale_bar(
    unknown: float,
) -> None:
    view = ImageView()
    _shown(view, pixel_size_um=0.5)
    assert view.scale_bar.visible
    _shown(view, pixel_size_um=unknown, title="frame 3")
    # Unknown beats guessed: the pixels are the frame's own and nothing says a length.
    assert list(view.source.data["dw"]) == [400]
    assert list(view.source.data["dh"]) == [300]
    assert not view.scale_bar.visible
    assert view.figure.title.text == "frame 3; " + NO_SCALE_TEXT


def test_a_title_that_is_empty_is_not_started_by_a_semicolon() -> None:
    view = ImageView()
    _shown(view, pixel_size_um=0.0)
    assert view.figure.title.text == NO_SCALE_TEXT
    _shown(view, pixel_size_um=0.5)
    assert view.figure.title.text == ""


def test_boxes_are_scaled_from_the_frame_pixels() -> None:
    view = ImageView()
    _shown(view, boxes=[Box(100, 200, 150, 260, GOLD, "single 0.93")])
    data = view.boxes_source.data
    # (row0, col0, row1, col1) in the frame's pixels, drawn at 0.5 µm per pixel.
    assert list(data["left"]) == [100.0]
    assert list(data["right"]) == [130.0]
    assert list(data["top"]) == [50.0]
    assert list(data["bottom"]) == [75.0]
    assert list(data["colour"]) == [GOLD]
    assert list(data["text"]) == ["single 0.93"]


def test_boxes_are_in_pixels_when_the_pixel_size_is_unknown() -> None:
    view = ImageView()
    _shown(view, pixel_size_um=0.0, boxes=[Box(100, 200, 150, 260, GOLD)])
    data = view.boxes_source.data
    assert list(data["left"]) == [200.0]
    assert list(data["right"]) == [260.0]
    assert list(data["top"]) == [100.0]
    assert list(data["bottom"]) == [150.0]


def test_a_box_empty_or_not_finite_is_skipped_and_counted() -> None:
    view = ImageView()
    _shown(
        view,
        title="A1",
        boxes=[
            Box(10, 10, 20, 20, GOLD),
            Box(math.nan, 10, 20, 20, GOLD),
            Box(10, 30, 20, 30, GOLD),
        ],
    )
    # A cells file is data (FM-125): one bad cell never hides the field.
    assert len(view.boxes_source.data["left"]) == 1
    assert view.figure.title.text == "A1; 2 boxes not drawn"


@pytest.mark.parametrize(
    "bad",
    [
        Box(10, 10, 5, 20, GOLD),
        Box(10, 10, 20, 5, GOLD),
        Box(10, 10, 20, math.inf, GOLD),
        Box(10, -math.inf, 20, 20, GOLD),
        Box(10, 10, math.nan, 20, GOLD),
    ],
)
def test_a_box_that_does_not_enclose_an_area_is_not_drawn(bad: Box) -> None:
    view = ImageView()
    _shown(view, title="A1", boxes=[bad])
    assert len(view.boxes_source.data["left"]) == 0
    assert view.figure.title.text == "A1; 1 box not drawn"


def test_the_two_notes_of_a_title_come_in_a_fixed_order() -> None:
    view = ImageView()
    _shown(view, pixel_size_um=0.0, title="A1", boxes=[Box(1, 1, 1, 1, GOLD)])
    assert view.figure.title.text == f"A1; {NO_SCALE_TEXT}; 1 box not drawn"


def test_a_box_text_is_cut_at_box_text_chars() -> None:
    view = ImageView()
    _shown(view, boxes=[Box(10, 10, 20, 20, GOLD, "x" * 200)])
    assert list(view.boxes_source.data["text"]) == ["x" * BOX_TEXT_CHARS]
    assert BOX_TEXT_CHARS == 60


def test_a_box_text_is_kept_as_typed_for_the_canvas() -> None:
    # Canvas text, never markup (FM-139): nothing is escaped or interpreted on the way, and
    # the text is drawn by a LabelSet (Bokeh's canvas text), never by a pane or a tooltip.
    view = ImageView()
    text = "<b>single</b> & *0.9* [x]"
    _shown(view, boxes=[Box(10, 10, 20, 20, GOLD, text)])
    assert list(view.boxes_source.data["text"]) == [text]
    (labels,) = [
        o
        for o in view.figure.center
        if isinstance(o, LabelSet) and o.source is view.boxes_source
    ]
    assert labels.source is view.boxes_source
    assert labels.text == "text"


def test_a_live_frame_is_strided_to_1024_and_a_still_one_is_not() -> None:
    assert (LIVE_MAX_SIDE_PX, STILL_MAX_SIDE_PX) == (1024, 2048)
    frame = _frame(1200, 1200)
    view = ImageView()
    view.show(
        frame,
        bit_depth=16,
        pixel_size_um=0.0,
        max_side_px=STILL_MAX_SIDE_PX,
    )
    assert view.source.data["image"][0].shape == (1200, 1200)
    view.show(frame, bit_depth=16, pixel_size_um=0.0, max_side_px=LIVE_MAX_SIDE_PX)
    # A stride of 2: 600 pixels shown, and the frame's own extent drawn (FM-136).
    assert view.source.data["image"][0].shape == (600, 600)
    assert list(view.source.data["dw"]) == [1200]
    assert list(view.source.data["dh"]) == [1200]


def test_the_default_is_a_still_frames_stride() -> None:
    view = ImageView()
    view.show(_frame(1200, 1200), bit_depth=16, pixel_size_um=0.0)
    assert view.source.data["image"][0].shape == (1200, 1200)


def test_row_zero_is_drawn_on_top_by_the_range_not_by_the_array() -> None:
    frame = np.zeros((6, 10), dtype=np.uint16)
    frame[0, :] = 4000
    view = ImageView()
    view.show(frame, bit_depth=12, pixel_size_um=0.0)
    assert view.figure.y_range.flipped is True
    # Bokeh draws an image's first row at its y, which the flipped range puts on top: the
    # array is the frame's own, row 0 first.
    shown = view.source.data["image"][0]
    assert (shown[0] == 255).all()
    assert (shown[1:] == 0).all()


def test_the_figure_has_no_axes_and_keeps_its_tools() -> None:
    view = ImageView()
    assert not any(axis.visible for axis in view.figure.axis)
    assert not any(grid.visible for grid in view.figure.grid)
    tools = {type(tool).__name__ for tool in view.figure.toolbar.tools}
    assert {"PanTool", "WheelZoomTool", "BoxZoomTool", "ResetTool", "SaveTool"} <= tools
    assert view.figure.sizing_mode == "stretch_both"


@pytest.mark.parametrize(
    "bad",
    [
        np.zeros((4, 5, 3), dtype=np.uint8),
        np.zeros((4, 5), dtype=np.float32),
        np.zeros(7, dtype=np.uint16),
    ],
)
def test_a_frame_that_is_not_two_d_uint_raises(bad: np.ndarray) -> None:
    view = ImageView()
    _shown(view, title="before", boxes=[Box(1, 1, 2, 2, GOLD)])
    with pytest.raises(ValueError, match="is not shown"):
        view.show(bad, bit_depth=8, pixel_size_um=1.0, title="after")
    # The view still shows the frame it had: a refused frame changes nothing.
    assert view.figure.title.text == "before"
    assert len(view.boxes_source.data["left"]) == 1
    assert list(view.source.data["dw"]) == [200.0]


def test_clear_empties_the_frame_and_the_boxes() -> None:
    view = ImageView()
    _shown(view, boxes=[Box(10, 10, 20, 20, GOLD, "cell")])
    assert view.scale_bar.visible
    view.clear("no frame yet")
    assert len(view.source.data["image"]) == 0
    assert len(view.source.data["dw"]) == 0
    assert len(view.boxes_source.data["left"]) == 0
    assert not view.scale_bar.visible
    assert view.figure.title.text == "no frame yet"


def test_set_boxes_leaves_the_picture_alone() -> None:
    # m5 §41 D9 (#1075): the classes of the cells come after the frame and change with a click;
    # sending a 1412 x 1412 picture again for them would be slow and would reset nothing.
    view = ImageView()
    _shown(view, boxes=[Box(10, 10, 20, 20, GOLD, "old")], title="B2_r000")
    sent: list[str] = []
    view.source.on_change("data", lambda attr, old, new: sent.append("picture"))

    view.set_boxes(
        [Box(2, 4, 8, 10, GOLD, "single 0.93"), Box(5, 5, 5, 9, GOLD, "flat")]
    )

    assert sent == []
    assert view.figure.title.text == "B2_r000"
    # At the last show's scale (0.5 um a pixel); a box of no area is left out.
    assert list(view.boxes_source.data["left"]) == [2.0]
    assert list(view.boxes_source.data["right"]) == [5.0]
    assert list(view.boxes_source.data["top"]) == [1.0]
    assert list(view.boxes_source.data["bottom"]) == [4.0]
    assert list(view.boxes_source.data["text"]) == ["single 0.93"]

    view.set_boxes([])
    assert list(view.boxes_source.data["left"]) == []

    _shown(view, pixel_size_um=0.0)
    view.set_boxes([Box(2, 4, 8, 10, GOLD)])
    assert list(view.boxes_source.data["left"]) == [4.0]


@pytest.mark.parametrize("pixel_size_um", [0.0, 0.5])
def test_a_box_at_the_top_edge_draws_its_name_inside(pixel_size_um: float) -> None:
    # A frame 100 px high (m5 §43 D5): a name above a box at the top edge is cut off by the
    # picture's edge, so within 5 % of the height it hangs under the box's top line, and it
    # stands above the line elsewhere. The share is of the figure's units, so a pixel size
    # changes none of it.
    boxes = [
        Box(top, 10, top + 20, 30, GOLD, "single 0.93") for top in (0.0, 4.9, 5.1, 50.0)
    ]
    expected = ["top", "top", "bottom", "bottom"]
    view = ImageView()
    # The labels read the column from the start, with no box yet and after a clear.
    assert list(view.boxes_source.data["baseline"]) == []

    view.show(_frame(100, 200), bit_depth=16, pixel_size_um=pixel_size_um, boxes=boxes)
    assert list(view.boxes_source.data["baseline"]) == expected

    view.set_boxes([])
    assert list(view.boxes_source.data["baseline"]) == []
    view.set_boxes(boxes)
    assert list(view.boxes_source.data["baseline"]) == expected
    view.clear("nothing")
    assert list(view.boxes_source.data["baseline"]) == []


def _reframe(view: ImageView) -> list[int]:
    return [int(flag) for flag in view.source.data["reframe"]]


def test_a_picture_of_another_extent_reframes_the_figure_and_one_of_the_same_does_not() -> (
    None
):
    # m5 §30.11 (#927): an operator's wheel zoom on a 512 px frame is kept across new frames, and
    # the well's picture of several millimetres must not be shown through it (its top left corner,
    # dark grey, was all `/ui-check` saw): a picture of another extent frames the figure again.
    view = ImageView()
    assert _reframe(_shown(view)) == [
        0
    ]  # the first picture: the automatic frame is right
    assert _reframe(_shown(view)) == [
        0
    ]  # a new frame of the same extent keeps the zoom
    big = np.full((200, 200), 90, dtype=np.uint8)
    view.show(big, bit_depth=8, pixel_size_um=3.0, stretch=False)
    assert _reframe(view) == [1]
    view.show(big, bit_depth=8, pixel_size_um=3.0, stretch=False)
    assert _reframe(view) == [0]  # a well being imaged is drawn again at its extent
    view.clear("no picture")
    view.show(big, bit_depth=8, pixel_size_um=3.0, stretch=False)
    assert _reframe(view) == [
        0
    ]  # a clear between two pictures of one extent keeps the zoom
    _shown(view)
    assert _reframe(view) == [1]  # back to the frame
    # Pixels are an extent too: a frame whose size became unknown is another picture.
    _shown(view, pixel_size_um=0.0)
    assert _reframe(view) == [1]


def test_a_frame_that_is_refused_does_not_move_the_extent() -> None:
    view = _shown(ImageView())
    with pytest.raises(ValueError, match="float32"):
        view.show(np.zeros((5, 5), dtype=np.float32), bit_depth=8, pixel_size_um=1.0)  # type: ignore[arg-type]
    assert _reframe(_shown(view)) == [0]


def test_the_reframe_is_a_reset_of_the_plot_on_the_pictures_data() -> None:
    view = ImageView()
    callbacks = view.source.js_property_callbacks["change:data"]
    assert len(callbacks) == 1
    assert callbacks[0].args == {"plot": view.figure}
    assert "plot.reset.emit()" in callbacks[0].code
    assert "reframe" in callbacks[0].code


def test_the_boxes_are_written_before_the_picture_that_reframes_the_figure() -> None:
    # The reframe reads the figure's bounds when the picture's data changes: the boxes of the
    # last picture, still in them, would widen the frame of the new one (a well's boxes in
    # millimetres over a frame of a few hundred micrometres).
    view = ImageView()
    order: list[str] = []
    view.boxes_source.on_change("data", lambda attr, old, new: order.append("boxes"))
    view.source.on_change("data", lambda attr, old, new: order.append("picture"))

    _shown(view, boxes=[Box(10, 10, 20, 20, GOLD, "cell")])

    assert order == ["boxes", "picture"]


def test_the_title_given_at_construction_is_the_figures() -> None:
    assert ImageView(title="no frame yet").figure.title.text == "no frame yet"


def test_a_note_is_a_title_of_its_own_under_the_figures_and_is_empty_until_one_is_given() -> (
    None
):
    # A newline in the figure's own title is not laid out again when it changes after the
    # first draw (measured in the tool's Well view, #1048): the note is a second title.
    view = ImageView()
    assert view.note_title in view.figure.above
    assert view.note_title.text == ""
    _shown(view, title="B2: 4 of 4 fields", note="Camera 2.5° off the stage's axes")
    assert view.figure.title.text == "B2: 4 of 4 fields"
    assert view.note_title.text == "Camera 2.5° off the stage's axes"


def test_a_frame_shown_without_a_note_and_a_clear_leave_no_note_behind() -> None:
    view = ImageView()
    _shown(view, note="Camera 2.5° off the stage's axes")
    _shown(view, title="a frame")
    assert view.note_title.text == ""
    _shown(view, note="Camera 2.5° off the stage's axes")
    view.clear("no frame yet")
    assert view.note_title.text == ""


def test_a_frame_that_is_refused_keeps_the_note_it_had() -> None:
    view = ImageView()
    _shown(view, note="Camera 2.5° off the stage's axes")
    with pytest.raises(ValueError, match="is not shown"):
        view.show(
            np.zeros((3, 3, 3), dtype=np.uint8),
            bit_depth=8,
            pixel_size_um=1.0,
            note="another",
        )
    assert view.note_title.text == "Camera 2.5° off the stage's axes"


def test_enlarge_sets_the_class_relabels_and_calls_back() -> None:
    view = ImageView(enlargeable=True)
    asked: list[bool] = []
    view.on_enlarge(asked.append)
    root = view.panel()
    assert list(root.css_classes) == []
    assert view.enlarge_toggle.label == ENLARGE_LABEL
    view.enlarge_toggle.value = True
    assert list(root.css_classes) == ["smc-image-enlarged"]
    assert view.enlarge_toggle.label == REDUCE_LABEL
    assert asked == [True]
    view.enlarge_toggle.value = False
    assert list(root.css_classes) == []
    assert view.enlarge_toggle.label == ENLARGE_LABEL
    assert asked == [True, False]


def test_a_callback_runs_after_the_class_is_set() -> None:
    view = ImageView(enlargeable=True)
    root = view.panel()
    seen: list[list[str]] = []
    view.on_enlarge(lambda enlarged: seen.append(list(root.css_classes)))
    view.enlarge_toggle.value = True
    assert seen == [["smc-image-enlarged"]]


def test_every_callback_of_the_view_is_called_in_the_order_it_was_given() -> None:
    view = ImageView(enlargeable=True)
    order: list[str] = []
    view.on_enlarge(lambda enlarged: order.append("first"))
    view.on_enlarge(lambda enlarged: order.append("second"))
    view.panel()
    view.enlarge_toggle.value = True
    assert order == ["first", "second"]


def test_a_tap_hands_its_data_point_to_each_callback() -> None:
    # The mosaic's tool turns the point back into a picture pixel (m5 §30.11 D43): it gets the
    # data coordinates the view drew, as floats, in the order the callbacks were given.
    view = _shown(ImageView())
    seen: list[tuple[str, float, float]] = []
    view.on_tap(lambda x, y: seen.append(("first", x, y)))
    view.on_tap(lambda x, y: seen.append(("second", x, y)))

    view.figure._trigger_event(Tap(view.figure, x=12, y=34.5, sx=0, sy=0))

    assert seen == [("first", 12.0, 34.5), ("second", 12.0, 34.5)]
    assert all(isinstance(v, float) for _, x, y in seen for v in (x, y))


def test_the_enlarge_toggle_is_hidden_unless_enlargeable() -> None:
    assert not ImageView().enlarge_toggle.visible
    assert ImageView(enlargeable=True).enlarge_toggle.visible


def test_the_toggle_is_a_light_button_with_a_label_the_page_can_find() -> None:
    # `/ui-check` finds the toggle by its text and waits for its `bk-active` class.
    toggle = ImageView(enlargeable=True).enlarge_toggle
    assert isinstance(toggle, pn.widgets.Toggle)
    assert toggle.label == "Enlarge"
    assert REDUCE_LABEL == "Reduce"


def test_panel_builds_with_no_server_and_returns_one_root() -> None:
    view = _shown(ImageView(enlargeable=True, title="no frame yet"))
    root = view.panel()
    # What a notebook does: no document, no server.
    model = root.get_root()
    assert model is not None
    assert view.panel() is root
    # The second call ignores its arguments, as the docstring says: one root per view.
    assert view.panel(toolbar=[pn.widgets.Button(label="late")]) is root


def test_panel_places_the_toolbar_the_figure_and_what_is_below() -> None:
    view = ImageView(enlargeable=True)
    first = pn.widgets.Button(label="Snap")
    below = pn.widgets.Button(label="Drive")
    root = view.panel(toolbar=[first], below=[below])
    placed = {id(o) for o in root.select()}
    assert {id(first), id(view.enlarge_toggle), id(below)} <= placed
    assert any(
        getattr(o, "object", None) is view.figure for o in root.select(pn.pane.Bokeh)
    )
    # The toolbar's own widgets come before the toggle, then the figure, then `below`.
    objects = [id(o) for o in root.select()]
    assert objects.index(id(first)) < objects.index(id(view.enlarge_toggle))
    assert objects.index(id(view.enlarge_toggle)) < objects.index(id(below))


def test_the_figures_box_has_the_class_the_enlarged_rule_names() -> None:
    root = ImageView(height_px=360).panel()
    boxes = [o for o in root.select(pn.Column) if "smc-image-box" in o.css_classes]
    assert len(boxes) == 1
    assert boxes[0].height == 360
    # The rule that gives the box the window's height is in the root's stylesheet and
    # names the same class, so that renaming one without the other is seen here.
    stylesheet = "".join(str(s) for s in root.stylesheets)
    assert ".smc-image-box" in stylesheet
    assert ":host(.smc-image-enlarged)" in stylesheet


def test_a_box_that_fits_the_window_keeps_its_class_when_enlarged_and_reduced() -> None:
    # The operator's tool (m5 §30.8 D14): the box follows the window's height. *Reduce* that
    # dropped the fit class would let the box fall back to its least height.
    view = ImageView(height_px=360, enlargeable=True, fit_window_below_px=170)
    root = view.panel()
    assert list(root.css_classes) == ["smc-image-fit"]
    view.enlarge_toggle.value = True
    assert list(root.css_classes) == ["smc-image-fit", "smc-image-enlarged"]
    view.enlarge_toggle.value = False
    assert list(root.css_classes) == ["smc-image-fit"]
    stylesheet = "".join(str(s) for s in root.stylesheets)
    # The rule measured in Chromium (§30.8.1), and not while enlarged (the overlay's rule).
    assert ":host(.smc-image-fit:not(.smc-image-enlarged)) .smc-image-box" in stylesheet
    assert (
        "height: calc(100vh - 170px - var(--smc-image-above, 0px)) !important"
        in stylesheet
    )
    assert "flex: 0 0 auto" in stylesheet
    assert "min-height: 360px" in stylesheet
    # The overlay's rule is kept beside it.
    assert ":host(.smc-image-enlarged)" in stylesheet


def test_a_view_makes_room_below_its_box_by_a_class_that_the_fit_rule_does_not_name() -> (
    None
):
    # m5 §37 D9: the shift view's lines under the picture are longer than the page reserved for,
    # so its box is `room_below_px` shorter while the class is on, and not while enlarged.
    view = ImageView(
        height_px=360, enlargeable=True, fit_window_below_px=150, room_below_px=60
    )
    root = view.panel()
    assert list(root.css_classes) == ["smc-image-fit"]

    view.make_room_below(True)

    assert list(root.css_classes) == ["smc-image-fit", "smc-image-room"]
    view.enlarge_toggle.value = True
    assert list(root.css_classes) == [
        "smc-image-fit",
        "smc-image-room",
        "smc-image-enlarged",
    ]
    view.enlarge_toggle.value = False
    view.make_room_below(False)
    assert list(root.css_classes) == ["smc-image-fit"]
    stylesheet = "".join(str(s) for s in root.stylesheets)
    # It names every class of the fit rule and one more, so that it wins whatever the order.
    assert (
        ":host(.smc-image-fit.smc-image-room:not(.smc-image-enlarged)) .smc-image-box"
        in stylesheet
    )
    assert "height: calc(100vh - 210px - var(" in stylesheet
    # The fit rule is the one it was.
    assert "height: calc(100vh - 150px - var(" in stylesheet


def test_the_room_asked_before_the_root_is_built_is_there_when_it_is_and_is_written_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = ImageView(height_px=360, fit_window_below_px=150, room_below_px=60)
    view.make_room_below(True)

    root = view.panel()

    assert list(root.css_classes) == ["smc-image-fit", "smc-image-room"]
    # A call that changes nothing writes nothing (FM-145): the classes are not worked out and
    # set again at every tick of the page.
    written: list[bool] = []
    original = view._classes
    monkeypatch.setattr(
        view,
        "_classes",
        lambda enlarged: written.append(enlarged) or original(enlarged),
    )
    view.make_room_below(True)
    assert written == []
    view.make_room_below(False)
    assert written == [False]
    assert list(root.css_classes) == ["smc-image-fit"]


def test_a_line_above_the_picture_makes_its_box_that_much_shorter_and_none_gives_it_back() -> (
    None
):
    # #1169: a warning line above the picture pushed the row under it out of the window. The
    # box subtracts what the lines take, and the fit and room rules both read it.
    view = ImageView(
        height_px=360, enlargeable=True, fit_window_below_px=150, room_below_px=60
    )
    # Asked before the root is built, it is there when it is.
    view.make_room_above(27)
    root = view.panel()

    assert dict(root.styles) == {"--smc-image-above": "27px"}
    stylesheet = "".join(str(s) for s in root.stylesheets)
    assert (
        "height: calc(100vh - 150px - var(--smc-image-above, 0px)) !important"
        in stylesheet
    )
    assert (
        "height: calc(100vh - 210px - var(--smc-image-above, 0px)) !important"
        in stylesheet
    )

    view.make_room_above(44)
    assert dict(root.styles) == {"--smc-image-above": "44px"}
    # None is written as `0px`: a key removed from a model's styles stays set in the browser.
    view.make_room_above(0)
    assert dict(root.styles) == {"--smc-image-above": "0px"}

    # A call that changes nothing writes nothing (FM-145).
    written: list[object] = []
    root.param.watch(written.append, "styles", onlychanged=False)
    view.make_room_above(0)
    assert written == []


def test_a_view_that_never_had_a_line_above_writes_no_style() -> None:
    view = ImageView(height_px=360, fit_window_below_px=150)

    assert dict(view.panel().styles or {}) == {}


def test_a_view_with_no_room_to_make_or_no_fit_keeps_its_box_and_its_classes() -> None:
    # No `room_below_px`: no rule is written, and the bench's view (no fit) has no class either.
    plain = ImageView(height_px=360, fit_window_below_px=150)
    plain_root = plain.panel()
    assert "smc-image-room" not in "".join(str(s) for s in plain_root.stylesheets)
    bench = ImageView(height_px=360, room_below_px=60)
    bench_root = bench.panel()
    bench.make_room_below(True)
    assert list(bench_root.css_classes) == []
    assert "calc(100vh" not in "".join(str(s) for s in bench_root.stylesheets)


def test_a_view_that_does_not_fit_the_window_has_no_fit_class() -> None:
    # The bench and a notebook: the fixed box, as before.
    view = ImageView(height_px=360, enlargeable=True)
    root = view.panel()
    assert list(root.css_classes) == []
    view.enlarge_toggle.value = True
    assert list(root.css_classes) == ["smc-image-enlarged"]
    stylesheet = "".join(str(s) for s in root.stylesheets)
    assert "smc-image-fit" not in stylesheet
    assert "calc(100vh" not in stylesheet


def test_the_enlarged_rule_covers_the_window_over_the_pages_sticky_header() -> None:
    # The browser is what shows the look (`/ui-check`'s `enlarged` state), but two words of the
    # rule are a promise the tests can keep: the overlay is fixed over the window, and it is
    # above the page's header, whose z-index the page states (`_STICKY_STRIP`, m5 §24, risk 2).
    from smc.ui.plate_page import _STICKY_STRIP

    stylesheet = "".join(str(s) for s in ImageView().panel().stylesheets)
    assert "position: fixed" in stylesheet
    assert "flex: 1 1 auto" in stylesheet
    z_index = re.search(r"z-index:\s*(\d+)", stylesheet)
    assert z_index is not None
    assert int(z_index.group(1)) > int(_STICKY_STRIP["z-index"])


def test_the_figure_is_drawn_as_the_design_says() -> None:
    # What a browser draws is read from the models: every one of these was a mutant that no
    # other test noticed (a bar in metres, boxes filled over the cells, a picture whitewashed,
    # a frame stretched out of square). `/ui-check` photographs the picture, not these fields.
    view = ImageView()
    renderers = {type(r.glyph).__name__: r for r in view.figure.renderers}
    image = renderers["Image"]
    assert image.data_source is view.source
    glyph = image.glyph
    assert (glyph.image, glyph.dw, glyph.dh) == ("image", "dw", "dh")
    assert (glyph.x, glyph.y) == (0, 0)
    mapper = glyph.color_mapper
    assert (mapper.low, mapper.high) == (0, 255)
    assert list(mapper.palette) == list(Greys256)
    quad = renderers["Quad"]
    assert quad.data_source is view.boxes_source
    glyph = quad.glyph
    assert (glyph.left, glyph.right, glyph.top, glyph.bottom) == (
        "left",
        "right",
        "top",
        "bottom",
    )
    # An outline, never a fill: a filled box would hide the cell it names.
    assert glyph.fill_alpha == 0
    assert glyph.line_color == "colour"
    (labels,) = [
        o
        for o in view.figure.center
        if isinstance(o, LabelSet) and o.source is view.boxes_source
    ]
    assert (labels.x, labels.y) == ("left", "top")
    assert labels.text_color == "colour"
    assert labels.text_baseline == field("baseline")
    bar = view.scale_bar
    assert bar.unit == "µm"
    assert bar.range is view.figure.x_range
    assert isinstance(bar.dimensional, MetricLength)
    assert bar.location == "bottom_right"
    # Bokeh's own box is nearly opaque white and hides about 5 % of a frame at the
    # page's size (#631's follow-up): its default is not 0.6.
    assert bar.background_fill_alpha == SCALE_BAR_BACKGROUND_ALPHA
    assert pytest.approx(0.6) == SCALE_BAR_BACKGROUND_ALPHA
    assert view.figure.match_aspect is True


def _tree_ids(view: ImageView) -> set[str]:
    return {model.id for model in view.panel().get_root().references()}


def test_enlarging_never_takes_the_figure_out_of_the_model_tree() -> None:
    # FM-174: a figure that leaves the model tree has its view destroyed in the browser, and
    # a DataRange1d keeps the bounds of every view it has had. *Enlarge* is a class on the root
    # and nothing else: the figure, its pane and its box are the very objects they were.
    view = _shown(ImageView(enlargeable=True))
    root = view.panel()
    pane = next(o for o in root.select(pn.pane.Bokeh) if o.object is view.figure)
    box = next(o for o in root.select(pn.Column) if "smc-image-box" in o.css_classes)
    assert view.figure.id in _tree_ids(view)
    for enlarged in (True, False, True, False):
        view.enlarge_toggle.value = enlarged
        assert view.figure.id in _tree_ids(view)
        assert pane in root.select(pn.pane.Bokeh)
        assert box in root.select(pn.Column)
        assert [o.object for o in box.objects] == [view.figure]
        # A frame drawn while enlarged lands in the same figure.
        _shown(view, title=f"enlarged {enlarged}")
        assert view.figure.title.text == f"enlarged {enlarged}"


_SRC = Path(__file__).resolve().parents[2] / "src" / "smc" / "ui" / "image_view.py"


def _smc_imports(path: Path) -> list[str]:
    """Every module of smc that ``path`` imports, with a relative import refused (as `test_kit_imports.py`)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(a.name for a in node.names if a.name.split(".")[0] == "smc")
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                found.append("." * node.level + (node.module or ""))
            elif (node.module or "").split(".")[0] == "smc":
                found.append(node.module or "")
                found.extend(f"{node.module}.{a.name}" for a in node.names)
    return found


def test_the_image_view_imports_nothing_of_the_hardware_or_the_page() -> None:
    # The only module of smc it reads is the frames' (numpy only): a `from smc.ui import x`
    # would be read as `smc.ui.x`, and `from smc import x` as `smc.x`, which is refused.
    found = _smc_imports(_SRC)
    allowed = {
        "smc.ui.frames",
        "smc.ui.frames.Box",
        "smc.ui.frames.SPOT_RADIUS_PX",
        "smc.ui.frames.Spot",
        "smc.ui.frames.display_image",
    }
    assert set(found) <= allowed, found
    assert "smc.ui.frames" in found


def test_the_import_walk_sees_a_relative_a_nested_and_a_from_import(
    tmp_path: Path,
) -> None:
    # The walk is the only thing that fails the test above if it is blind.
    sources = {
        "relative.py": "from . import frames\n",
        "nested.py": "def f():\n    from smc.ui.controller import PlatePage\n",
        "package.py": "from smc.ui import plate_page\n",
        "plain.py": "import smc.hardware\n",
        "clean.py": "import numpy\nfrom bokeh.models import Plot\n",
    }
    seen: dict[str, list[str]] = {}
    for name, text in sources.items():
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        seen[name] = _smc_imports(path)
    assert seen["relative.py"] == ["."]
    assert "smc.ui.controller" in seen["nested.py"]
    assert "smc.ui.plate_page" in seen["package.py"]
    assert seen["plain.py"] == ["smc.hardware"]
    assert seen["clean.py"] == []


_NEVER_LOADED = [
    "smc.hardware",
    "smc.plugins",
    "smc.data",
    "smc.ui.controller",
    "smc.ui.guide",
    "smc.ui.plate_page",
    "pymmcore_plus",
    "pymmcore",
]


def test_importing_the_image_view_loads_none_of_the_hardware_the_registry_or_the_page(
    tmp_path: Path,
) -> None:
    # Measured while planning: `smc.ui.frames` with Panel and Bokeh loads `smc`, `smc.plates`,
    # `smc.ui` and itself. `smc.analysis` imports this module (analysis.md §2.8), and a
    # collaborator's laptop has no Micro-Manager.
    code = (
        "import json, sys\n"
        "import smc.ui.image_view\n"
        f"bad = {_NEVER_LOADED!r}\n"
        "print(json.dumps(sorted(m for m in sys.modules "
        "if any(m == b or m.startswith(b + '.') for b in bad))))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=tmp_path,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == []


# --- spots (timelapse D27, #990) ---------------------------------------------------------


def test_a_spot_is_drawn_at_its_point_times_the_pixel_size_as_a_ring_of_fixed_screen_size() -> (
    None
):
    # A mark's circle on a well's mosaic: at the point the click placed it, and as large on
    # the screen at every zoom (a scatter's size is screen pixels), so that the ring is the
    # reach of a click on it.
    view = _shown(ImageView(), spots=[Spot(10.0, 20.0, GOLD, "B4_1")])
    assert view.spots_source.data["x"] == [10.0]
    assert view.spots_source.data["y"] == [5.0]
    assert view.spots_source.data["text"] == ["B4_1"]
    (ring,) = [r for r in view.figure.renderers if r.data_source is view.spots_source]
    assert ring.glyph.size == 2 * SPOT_RADIUS_PX
    assert ring.glyph.fill_alpha == 0
    assert SPOT_RADIUS_PX == MARK_RADIUS_PX


def test_a_spot_that_is_not_finite_is_not_drawn_and_a_new_picture_drops_the_spots() -> (
    None
):
    view = _shown(
        ImageView(),
        spots=[Spot(math.nan, 1.0, GOLD, "x"), Spot(2.0, 4.0, GOLD, "B4_2")],
    )
    assert view.spots_source.data["text"] == ["B4_2"]
    _shown(view)
    assert view.spots_source.data["text"] == []
    _shown(view, spots=[Spot(2.0, 4.0, GOLD, "B4_2")])
    view.clear("nothing")
    assert view.spots_source.data["text"] == []


# --- overlays (m5 §34.3, #947) -----------------------------------------------------------

SQUARE = ((0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0), (0.0, 0.0))
INNER = ((10.0, 10.0), (30.0, 10.0), (30.0, 20.0), (10.0, 20.0), (10.0, 10.0))


def _layers() -> list[Overlay]:
    """One overlay of each kind, with the names the tool gives them."""
    return [
        Overlay("Band", "ring", "#ff9800", (SQUARE, INNER)),
        Overlay("Cells", "points", "#00e5ff", (((10.0, 20.0),), ((3.0, 4.0),))),
        Overlay(
            "Fields",
            "outlines",
            "#76ff03",
            (((1.0, 1.0), (5.0, 1.0), (5.0, 5.0), (1.0, 5.0)),),
            texts=("12",),
        ),
        Overlay("Route", "path", "#ffd54f", (((1.0, 1.0), (3.0, 3.0), (9.0, 2.0)),)),
    ]


def _renderers_visible(view: ImageView) -> dict[str, list[bool]]:
    return {
        kind: [bool(model.visible) for model in models]
        for kind, models in view.overlay_renderers.items()
    }


def test_overlays_are_drawn_scaled_by_the_pixel_size() -> None:
    view = _shown(ImageView(), pixel_size_um=7.9, overlays=_layers())

    # A point at (col 10, row 20) of the picture is at (79, 158) um: the boxes' rule.
    points = view.overlay_sources["points"].data
    assert points["x"] == pytest.approx([79.0, 23.7])
    assert points["y"] == pytest.approx([158.0, 31.6])
    # A ring is one polygon with one hole, each ring closed and scaled.
    ring = view.overlay_sources["ring"].data
    assert ring["xs"][0][0][0] == pytest.approx([x * 7.9 for x, _ in SQUARE])
    assert ring["ys"][0][0][1] == pytest.approx([y * 7.9 for _, y in INNER])
    assert len(ring["xs"][0][0]) == 2
    # An outline is closed by the view when it was given open, its text at its centre.
    outlines = view.overlay_sources["outlines"].data
    assert outlines["xs"][0] == pytest.approx([x * 7.9 for x in (1, 5, 5, 1, 1)])
    texts = view.overlay_sources["outline_texts"].data
    assert texts["text"] == ["12"]
    assert (texts["x"][0], texts["y"][0]) == pytest.approx((3.0 * 7.9, 3.0 * 7.9))
    path = view.overlay_sources["path"].data
    assert path["x"] == pytest.approx([7.9, 23.7, 71.1])
    assert path["y"] == pytest.approx([7.9, 23.7, 15.8])


def test_overlays_are_in_pixels_when_the_pixel_size_is_unknown() -> None:
    view = _shown(ImageView(), pixel_size_um=0.0, overlays=_layers())

    assert view.overlay_sources["points"].data["x"] == [10.0, 3.0]


def test_the_layers_are_drawn_in_their_colours_the_ring_tinted_and_the_points_small() -> (
    None
):
    view = _shown(ImageView(), overlays=_layers())

    ring = view.overlay_renderers["ring"][0].glyph
    assert (ring.fill_color, ring.line_color) == ("#ff9800", "#ff9800")
    assert ring.fill_alpha == RING_FILL_ALPHA == 0.3
    points = view.overlay_renderers["points"][0].glyph
    assert (points.fill_color, points.size) == ("#00e5ff", OVERLAY_POINT_PX)
    _, texts = view.overlay_renderers["outlines"]
    assert view.overlay_sources["outlines"].data["colour"] == ["#76ff03"]
    assert isinstance(texts, LabelSet)
    assert texts.text_color == "#76ff03"
    assert view.overlay_renderers["path"][0].glyph.line_color == "#ffd54f"
    # The tool's band is tinted as the view tints a ring (the pure module may not import this one).
    assert BAND_ALPHA == RING_FILL_ALPHA


def test_an_outlines_texts_take_their_own_colour_when_the_overlay_names_one() -> None:
    # The order numbers are the route's yellow over the fields' green outlines (m5 §34.2 D7).
    layers = _layers()
    fields = layers[2]
    layers[2] = Overlay(
        fields.name,
        fields.kind,
        fields.colour,
        fields.rings,
        texts=fields.texts,
        text_colour="#ffd54f",
    )
    view = _shown(ImageView(), overlays=layers)

    _, texts = view.overlay_renderers["outlines"]
    assert view.overlay_sources["outlines"].data["colour"] == ["#76ff03"]
    assert texts.text_color == "#ffd54f"
    # A later overlay with none goes back to the outline's colour, not the last one's.
    _shown(view, overlays=_layers())
    assert texts.text_color == "#76ff03"


def test_outlines_are_drawn_one_colour_a_shape() -> None:
    # The field editor's map (m5 §36.2 D10): the current field white, an overlap red, the
    # others green, on one renderer whose line colour is the source's column.
    shapes = (
        ((1.0, 1.0), (5.0, 1.0), (5.0, 5.0), (1.0, 5.0)),
        ((6.0, 1.0), (9.0, 1.0), (9.0, 5.0), (6.0, 5.0)),
        # A shape with a point that is not a number is left out, and its colour with it.
        ((math.nan, 1.0), (2.0, 1.0), (2.0, 2.0)),
        ((1.0, 6.0), (5.0, 6.0), (5.0, 9.0), (1.0, 9.0)),
    )
    fields = Overlay(
        "Fields",
        "outlines",
        "#76ff03",
        shapes,
        colours=("#ffffff", "#ff1744", "#000000", "#76ff03"),
    )
    view = _shown(ImageView(), overlays=[fields])

    data = view.overlay_sources["outlines"].data
    assert data["colour"] == ["#ffffff", "#ff1744", "#76ff03"]
    assert len(data["xs"]) == len(data["colour"]) == 3
    glyph = view.overlay_renderers["outlines"][0].glyph
    assert glyph.line_color == field("colour")
    # No colours: every shape in the overlay's colour.
    _shown(view, overlays=_layers())
    assert view.overlay_sources["outlines"].data["colour"] == ["#76ff03"]


def test_colours_off_outlines_or_not_one_a_shape_are_refused() -> None:
    view = ImageView()
    two = (
        ((1.0, 1.0), (5.0, 1.0), (5.0, 5.0)),
        ((6.0, 1.0), (9.0, 1.0), (9.0, 5.0)),
    )
    with pytest.raises(ValueError, match="colours are the outlines' alone"):
        _shown(
            view, overlays=[Overlay("F", "outlines", "#fff", two, colours=("#000",))]
        )
    with pytest.raises(ValueError, match="colours are the outlines' alone"):
        _shown(
            view,
            overlays=[
                Overlay(
                    "R", "path", "#fff", (((1.0, 1.0), (2.0, 2.0)),), colours=("#0",)
                )
            ],
        )


def test_overlay_names_are_those_of_the_last_show_and_none_after_a_clear() -> None:
    view = ImageView()
    assert view.overlay_names == frozenset()

    _shown(view, overlays=_layers())
    assert view.overlay_names == {"Band", "Cells", "Fields", "Route"}

    _shown(view, overlays=_layers()[:2])
    assert view.overlay_names == {"Band", "Cells"}
    _shown(view)
    assert view.overlay_names == frozenset()
    _shown(view, overlays=_layers())
    view.clear("nothing")
    assert view.overlay_names == frozenset()


def test_the_overlays_stack_ring_points_outlines_path_over_the_picture_under_the_boxes() -> (
    None
):
    view = ImageView()
    order = [r for r in view.figure.renderers]
    image = next(i for i, r in enumerate(order) if type(r.glyph).__name__ == "Image")
    ring = order.index(view.overlay_renderers["ring"][0])
    points = order.index(view.overlay_renderers["points"][0])
    outlines = order.index(view.overlay_renderers["outlines"][0])
    path = order.index(view.overlay_renderers["path"][0])
    quad = next(i for i, r in enumerate(order) if type(r.glyph).__name__ == "Quad")
    assert image < ring < points < outlines < path < quad


def test_a_show_with_no_overlay_empties_the_last_ones() -> None:
    view = _shown(ImageView(), overlays=_layers())
    assert view.overlay_sources["points"].data["x"]

    # A frame, or another well, drawn after a choice carries no layer of it (m5 §34.3).
    _shown(view)
    for name, source in view.overlay_sources.items():
        assert all(len(column) == 0 for column in source.data.values()), name
    assert _renderers_visible(view) == {
        "ring": [False],
        "points": [False],
        "outlines": [False, False],
        "path": [False],
    }
    # And a clear does too.
    _shown(view, overlays=_layers())
    view.clear("nothing")
    assert view.overlay_sources["ring"].data["xs"] == []
    assert view.overlay_sources["points"].data["x"] == []


def test_set_overlays_visible_hides_the_others() -> None:
    view = _shown(ImageView(), overlays=_layers())
    # Until told, every overlay given is visible.
    assert all(all(models) for models in _renderers_visible(view).values())

    view.set_overlays_visible({"Cells", "Route"})

    assert _renderers_visible(view) == {
        "ring": [False],
        "points": [True],
        "outlines": [False, False],
        "path": [True],
    }
    # The data are not touched: only what is seen.
    assert view.overlay_sources["ring"].data["xs"]
    # The next picture of the same choice keeps what the operator unticked.
    _shown(view, overlays=_layers(), title="again")
    assert _renderers_visible(view)["ring"] == [False]
    assert _renderers_visible(view)["points"] == [True]
    # A name no overlay carries is ignored; an empty set hides all.
    view.set_overlays_visible({"Nothing of that name"})
    assert not any(any(models) for models in _renderers_visible(view).values())
    view.set_overlays_visible({"Band", "Cells", "Fields", "Route"})
    assert all(all(models) for models in _renderers_visible(view).values())


def test_two_overlays_of_one_kind_and_a_ring_of_one_ring_are_refused() -> None:
    view = _shown(ImageView(), overlays=_layers(), title="before")
    before = {k: dict(s.data) for k, s in view.overlay_sources.items()}
    layers = _layers()
    refused = {
        "two of one kind": [
            *layers,
            Overlay("More", "points", "#fff", (((1.0, 1.0),),)),
        ],
        "a ring of one ring": [Overlay("Band", "ring", "#f00", (SQUARE,))],
        "a ring of three": [Overlay("Band", "ring", "#f00", (SQUARE, INNER, INNER))],
        "texts not one a shape": [
            Overlay("Fields", "outlines", "#0f0", (SQUARE, INNER), texts=("1",))
        ],
        "texts on a path": [
            Overlay("Route", "path", "#0f0", (((1.0, 1.0), (2.0, 2.0)),), texts=("x",))
        ],
        "a path of two rings": [Overlay("Route", "path", "#0f0", (INNER, INNER))],
        "a point layer with a ring of two points": [
            Overlay("Cells", "points", "#0f0", (((1.0, 1.0), (2.0, 2.0)),))
        ],
    }
    for why, overlays in refused.items():
        with pytest.raises(ValueError, match="overlay"):
            _shown(view, overlays=overlays, title=why)
    # Nothing was drawn by any of them: not the layers, not the title.
    assert {k: dict(s.data) for k, s in view.overlay_sources.items()} == before
    assert view.figure.title.text == "before"


def test_a_point_that_is_not_a_number_is_left_out_of_its_layer_and_a_shape_with_one_is_not_drawn() -> (
    None
):
    nan = math.nan
    view = _shown(
        ImageView(),
        overlays=[
            Overlay("Cells", "points", "#0ff", (((nan, 1.0),), ((2.0, 4.0),))),
            Overlay(
                "Fields",
                "outlines",
                "#0f0",
                (
                    ((1.0, 1.0), (nan, 2.0), (3.0, 3.0)),
                    ((1.0, 1.0), (5.0, 1.0), (5.0, 5.0)),
                ),
                texts=("1", "2"),
            ),
            Overlay("Route", "path", "#ff0", (((1.0, 1.0), (nan, nan), (3.0, 3.0)),)),
            Overlay("Band", "ring", "#f90", (((nan, 0.0), (1.0, 1.0)), INNER)),
        ],
    )

    assert view.overlay_sources["points"].data["x"] == [1.0]
    assert len(view.overlay_sources["outlines"].data["xs"]) == 1
    assert view.overlay_sources["outline_texts"].data["text"] == ["2"]
    assert view.overlay_sources["path"].data["x"] == [0.5, 1.5]
    assert view.overlay_sources["ring"].data["xs"] == []


def test_a_ring_with_an_empty_inner_ring_has_no_hole() -> None:
    # A band that leaves nothing of the well: the whole well is band, with no hole.
    view = _shown(ImageView(), overlays=[Overlay("Band", "ring", "#f90", (SQUARE, ()))])

    (polygon,) = view.overlay_sources["ring"].data["xs"][0]
    assert len(polygon) == 1


def test_an_outline_text_is_cut_at_box_text_chars() -> None:
    view = _shown(
        ImageView(),
        overlays=[Overlay("Fields", "outlines", "#0f0", (SQUARE,), texts=("x" * 200,))],
    )

    assert view.overlay_sources["outline_texts"].data["text"] == ["x" * BOX_TEXT_CHARS]


# ----------------------------------------------------------------- a colour picture (m5 §37 D8)


def _colours(rows: int = 3, columns: int = 4) -> np.ndarray:
    """An ``(h, w, 3)`` picture whose three channels differ everywhere, so a swapped channel or axis shows."""
    picture = np.zeros((rows, columns, 3), dtype=np.uint8)
    picture[..., 0] = np.arange(rows)[:, None] * 40 + 5
    picture[..., 1] = np.arange(columns)[None, :] * 50 + 7
    picture[..., 2] = 200 - np.arange(rows)[:, None] * 10 - np.arange(columns)[None, :]
    return picture


def _coloured(view: ImageView, **kwargs: Any) -> ImageView:
    arguments: dict[str, Any] = {"pixel_size_um": 0.5}
    arguments.update(kwargs)
    view.show_colour(_colours(300, 400), **arguments)
    return view


def test_a_colour_picture_is_packed_with_red_in_the_lowest_byte() -> None:
    # Bokeh's `image_rgba` reads one uint32 a pixel: red in the lowest byte, written out here
    # as `r | g << 8 | b << 16 | 255 << 24`, so a packing that put blue first fails.
    picture = np.array(
        [[[255, 0, 0], [0, 255, 0]], [[0, 0, 255], [10, 20, 30]]], dtype=np.uint8
    )
    view = ImageView()

    view.show_colour(picture, pixel_size_um=2.0)

    (packed,) = view.colour_source.data["image"]
    assert packed.dtype == np.uint32
    assert packed.shape == (2, 2)
    assert packed.tolist() == [
        [0xFF0000FF, 0xFF00FF00],
        [0xFFFF0000, 255 << 24 | 30 << 16 | 20 << 8 | 10],
    ]
    # Row 0 is on top as drawn, with no flip of the array: the first row is the first.
    expected = (
        picture[..., 0].astype(np.uint32)
        | picture[..., 1].astype(np.uint32) << 8
        | picture[..., 2].astype(np.uint32) << 16
        | np.uint32(255) << 24
    )
    assert np.array_equal(packed, expected)
    assert packed.flags["C_CONTIGUOUS"]


def test_a_colour_picture_empties_the_grey_one_and_a_grey_picture_the_colour_one() -> (
    None
):
    view = _shown(ImageView())
    assert len(view.source.data["image"]) == 1

    _coloured(view)

    assert len(view.source.data["image"]) == 0
    assert len(view.source.data["dw"]) == 0
    assert len(view.colour_source.data["image"]) == 1

    _shown(view)

    assert len(view.colour_source.data["image"]) == 0
    assert len(view.colour_source.data["dw"]) == 0
    assert len(view.source.data["image"]) == 1


def test_clear_empties_the_colour_picture_too() -> None:
    view = _coloured(ImageView())
    assert view.scale_bar.visible

    view.clear("no picture")

    assert len(view.colour_source.data["image"]) == 0
    assert len(view.colour_source.data["dw"]) == 0
    assert len(view.source.data["image"]) == 0
    assert not view.scale_bar.visible
    assert view.figure.title.text == "no picture"
    assert view.note_title.text == ""


def test_a_colour_picture_has_the_extent_the_scale_and_the_reframe_of_a_grey_one() -> (
    None
):
    view = ImageView()

    # 300 rows x 400 columns at 0.5 µm: 200 x 150 µm, with a scale bar and no note about it.
    _coloured(view, title="B2, +Y wall", note="the legend")
    assert list(view.colour_source.data["dw"]) == [200.0]
    assert list(view.colour_source.data["dh"]) == [150.0]
    assert view.scale_bar.visible
    assert view.figure.title.text == "B2, +Y wall"
    assert view.note_title.text == "the legend"
    assert [int(f) for f in view.colour_source.data["reframe"]] == [0]
    # The same extent again keeps an operator's zoom; another extent frames the figure again.
    _coloured(view)
    assert [int(f) for f in view.colour_source.data["reframe"]] == [0]
    view.show_colour(_colours(100, 100), pixel_size_um=0.5)
    assert [int(f) for f in view.colour_source.data["reframe"]] == [1]
    # And the rule is the view's, not a picture's: a grey frame of the extent the colour one
    # had keeps the zoom, one of another extent does not, whichever was drawn before.
    view.show(
        np.zeros((100, 100), dtype=np.uint8),
        bit_depth=8,
        pixel_size_um=0.5,
        stretch=False,
    )
    assert _reframe(view) == [0]
    view.show_colour(_colours(100, 100), pixel_size_um=0.5)
    assert [int(f) for f in view.colour_source.data["reframe"]] == [0]
    view.show(_frame(300, 400), bit_depth=16, pixel_size_um=0.5)
    assert _reframe(view) == [1]
    # An unknown pixel size is pixels, with no scale bar and the title saying so.
    view.show_colour(_colours(30, 40), pixel_size_um=0.0, title="a picture")
    assert list(view.colour_source.data["dw"]) == [40.0]
    assert list(view.colour_source.data["dh"]) == [30.0]
    assert not view.scale_bar.visible
    assert view.figure.title.text == f"a picture; {NO_SCALE_TEXT}"


def test_the_colour_source_resets_the_plot_as_the_grey_one_does() -> None:
    view = ImageView()

    callbacks = view.colour_source.js_property_callbacks["change:data"]

    assert len(callbacks) == 1
    assert callbacks[0].args == {"plot": view.figure}
    assert "plot.reset.emit()" in callbacks[0].code
    assert "reframe" in callbacks[0].code
    # The colour renderer reads the same columns of its own source, over the same extent.
    (rgba,) = [
        r for r in view.figure.renderers if type(r.glyph).__name__ == "ImageRGBA"
    ]
    assert rgba.data_source is view.colour_source
    glyph = rgba.glyph
    assert (glyph.image, glyph.dw, glyph.dh) == ("image", "dw", "dh")
    assert (glyph.x, glyph.y) == (0, 0)
    # Under the grey picture, as both under the boxes and the layers.
    order = list(view.figure.renderers)
    grey = next(r for r in order if type(r.glyph).__name__ == "Image")
    assert order.index(rgba) < order.index(grey)
    assert order.index(grey) < order.index(view.overlay_renderers["ring"][0])


@pytest.mark.parametrize(
    "bad",
    [
        np.zeros((4, 4), dtype=np.uint8),
        np.zeros((4, 4, 4), dtype=np.uint8),
        np.zeros((4, 4, 3), dtype=np.uint16),
        np.zeros((4, 4, 3), dtype=np.float64),
        np.zeros((0, 4, 3), dtype=np.uint8),
        np.zeros((4, 0, 3), dtype=np.uint8),
        np.zeros((STILL_MAX_SIDE_PX + 1, 4, 3), dtype=np.uint8),
        np.zeros((4, STILL_MAX_SIDE_PX + 1, 3), dtype=np.uint8),
    ],
)
def test_a_colour_picture_that_is_not_h_w_3_uint8_or_too_wide_is_refused_and_leaves_the_view(
    bad: np.ndarray,
) -> None:
    view = _coloured(ImageView(), title="before", note="a note")
    before = view.colour_source.data["image"][0].copy()
    # The extent the refused picture would have set must not be kept either.
    extent = view._extent

    with pytest.raises(ValueError, match="colour picture"):
        view.show_colour(bad, pixel_size_um=3.0, title="after", note="another")

    assert view.figure.title.text == "before"
    assert view.note_title.text == "a note"
    assert np.array_equal(view.colour_source.data["image"][0], before)
    assert list(view.colour_source.data["dw"]) == [200.0]
    assert view._extent == extent
    assert view.scale_bar.visible


def test_the_widest_colour_picture_is_drawn_and_not_strided() -> None:
    view = ImageView()
    side = STILL_MAX_SIDE_PX

    view.show_colour(np.zeros((2, side, 3), dtype=np.uint8), pixel_size_um=1.0)

    assert view.colour_source.data["image"][0].shape == (2, side)
    assert list(view.colour_source.data["dw"]) == [float(side)]


def test_a_colour_picture_carries_no_box_spot_or_overlay() -> None:
    view = _shown(
        ImageView(),
        boxes=[Box(10, 10, 20, 20, GOLD, "cell")],
        spots=[Spot(30.0, 40.0, GOLD, "a")],
        overlays=[Overlay("Route", "path", "#ff0", (((1.0, 1.0), (2.0, 2.0)),))],
    )
    assert len(view.boxes_source.data["left"]) == 1
    assert view.overlay_names == frozenset({"Route"})

    _coloured(view)

    assert len(view.boxes_source.data["left"]) == 0
    assert len(view.spots_source.data["x"]) == 0
    assert view.overlay_names == frozenset()
    assert view.overlay_sources["path"].data["x"] == []
    assert not any(any(models) for models in _renderers_visible(view).values())


def test_the_other_pictures_are_emptied_before_the_colour_one_is_written() -> None:
    # The reframe reads the figure's bounds when the picture's data changes: whatever else the
    # figure held, still in it, would widen the frame of the new picture.
    view = _shown(ImageView(), boxes=[Box(10, 10, 20, 20, GOLD, "cell")])
    order: list[str] = []
    view.boxes_source.on_change("data", lambda attr, old, new: order.append("boxes"))
    view.source.on_change("data", lambda attr, old, new: order.append("grey"))
    view.colour_source.on_change("data", lambda attr, old, new: order.append("colour"))

    _coloured(view)

    assert order == ["grey", "boxes", "colour"]


# ------------------------------------------- a box with a largest height, no scale bar (m5 §39)


def test_a_box_that_fits_the_window_is_no_taller_than_its_max() -> None:
    # m5 §39 D2 (#1150): the editor's picture follows the window between two heights, so that
    # it is small at 620 px and no larger than it was from 800 px up.
    view = ImageView(height_px=150, fit_window_below_px=460, fit_window_max_px=340)
    root = view.panel()
    stylesheet = "".join(str(s) for s in root.stylesheets)
    assert ":host(.smc-image-fit:not(.smc-image-enlarged)) .smc-image-box" in stylesheet
    assert "height: calc(100vh - 460px - var(" in stylesheet
    assert "min-height: 150px" in stylesheet
    assert "max-height: 340px" in stylesheet
    # With no max the box grows with the window, as the frame's does.
    unbounded = ImageView(height_px=150, fit_window_below_px=460).panel()
    assert "max-height" not in "".join(str(s) for s in unbounded.stylesheets)


def test_a_max_without_a_fit_or_below_the_least_height_is_refused() -> None:
    # A largest height the fit rule cannot use would be dropped in silence: a box of one
    # height has no rule, and a max under the least height would win it in the browser.
    with pytest.raises(ValueError, match="fit_window_max_px"):
        ImageView(height_px=360, fit_window_max_px=400)
    with pytest.raises(ValueError, match="fit_window_max_px"):
        ImageView(height_px=360, fit_window_below_px=150, fit_window_max_px=340)
    # The least height itself is a box of one height, and it is not refused.
    ImageView(height_px=340, fit_window_below_px=150, fit_window_max_px=340)


def test_a_view_with_no_scale_bar_shows_none_after_a_frame() -> None:
    # m5 §39 D3 (#1150): the editor's picture is about 140 x 42 px of scale bar away from
    # being covered; a grey and a colour frame with a pixel size still draw none.
    quiet = ImageView(scale_bar=False)
    _shown(quiet)
    assert not quiet.scale_bar.visible
    _coloured(quiet)
    assert not quiet.scale_bar.visible

    default = ImageView()
    _shown(default)
    assert default.scale_bar.visible
    _coloured(default)
    assert default.scale_bar.visible
