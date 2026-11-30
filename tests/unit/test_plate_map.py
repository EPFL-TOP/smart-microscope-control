"""The plate map as a component of its own (m5 §24.5, #680): no server, no stand.

``PlateMap`` is built and driven the way a notebook drives it: a drawing is given, its
sources are read, its events are raised with ``figure._trigger_event`` (as a session
raises them) and its button is clicked. What no test here does is open a browser: the
reset the ``CustomJS`` asks for, and the double-click as Chromium delivers it, are
``/ui-check``'s ``well-framed`` state.
"""

from __future__ import annotations

import ast
import contextlib
import json
import math
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from bokeh.events import DoubleTap, Tap
from bokeh.models import Circle, CustomJS, Rect

from smc.ui.plate_drawing import (
    FieldShape,
    MapField,
    MapSide,
    MapStop,
    MapWell,
    PlateDrawing,
    plate_frame,
    well_frame,
)
from smc.ui.plate_map import MAP_FIGURE_NAME, WHOLE_PLATE_LABEL, PlateMap

pytestmark = pytest.mark.filterwarnings(
    "error::DeprecationWarning", "error::PendingDeprecationWarning"
)

PITCH = 9000.0
SHAPE = FieldShape(400.0, 300.0, 30.0)


def _well(name: str, x: float, y: float, **kwargs: Any) -> MapWell:
    return MapWell(name, (x, y), (6400.0, 6400.0), True, 0.0, **kwargs)


A1 = _well("A1", 0.0, 0.0, selected=True, value=2.5, tip="A1 tip")
A2 = _well("A2", PITCH, 0.0)
B1 = _well("B1", 0.0, -PITCH)


def _drawing(**kwargs: Any) -> PlateDrawing:
    base: dict[str, Any] = {
        "wells": (A1, A2, B1),
        "pitch_um": PITCH,
        "fields": (MapField(10.0, 20.0, SHAPE, well="A1", name="A1_0000"),),
        "imaged": (
            MapField(11.0, 21.0, SHAPE, well="A1", name="A1_0000", frame=0),
            MapField(PITCH, 0.0, SHAPE, well="A2", name="A2_0000"),
        ),
        "route": (MapStop(0, "A1", 5.0, 6.0, tip="A1_r000 (visit 1)"),),
        "sides": (MapSide(4500.0, 6000.0, "back of the stand", 0.0),),
        "title": "96-well: the registered plate",
        "colour_title": "single per mm²",
    }
    base.update(kwargs)
    return PlateDrawing(**base)


def _frame(plate_map: PlateMap) -> tuple[tuple[float, float], tuple[float, float]]:
    data = plate_map.frame_source.data
    return ((data["x"][0], data["x"][1]), (data["y"][0], data["y"][1]))


def _ask(plate_map: PlateMap) -> int:
    asks = set(plate_map.frame_source.data["ask"])
    assert len(asks) == 1
    return int(asks.pop())


def _double(plate_map: PlateMap, x: float, y: float) -> None:
    """A double-click as Bokeh delivers it: one ``Tap``, then one ``DoubleTap`` (§24.5, measured)."""
    figure = plate_map.figure
    figure._trigger_event(Tap(figure, x=x, y=y, sx=0, sy=0))
    figure._trigger_event(DoubleTap(figure, x=x, y=y, sx=0, sy=0))


def test_draw_fills_every_source_from_the_drawing() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    wells = plate_map.wells_source.data
    assert wells["name"] == ["A1", "A2", "B1"]
    assert wells["x"] == [0.0, PITCH, 0.0]
    assert wells["r"] == [3200.0] * 3
    assert wells["tip"] == ["A1 tip", "", ""]
    assert wells["outline_width"] == [3, 1, 1]
    assert wells["value"][0] == 2.5
    assert math.isnan(wells["value"][1])
    # Every column has the wells' length: a source whose columns differ stops the map.
    assert {len(column) for column in wells.values()} == {3}
    assert plate_map.mapper.high == 2.5
    fields = plate_map.fields_source.data
    assert fields == {
        "x": [10.0],
        "y": [20.0],
        "w": [400.0],
        "h": [300.0],
        "angle": [pytest.approx(math.radians(30.0))],
    }
    imaged = plate_map.imaged_source.data
    assert imaged["frame"] == [0, -1]
    assert imaged["well"] == ["A1", "A2"]
    assert imaged["name"] == ["A1_0000", "A2_0000"]
    assert imaged["angle"] == [pytest.approx(math.radians(30.0))] * 2
    assert plate_map.route_source.data == {
        "x": [5.0],
        "y": [6.0],
        "order": [0],
        "well": ["A1"],
        "tip": ["A1_r000 (visit 1)"],
    }
    assert plate_map.side_source.data["text"] == ["back of the stand"]
    assert plate_map.a1_source.data == {"x": [0.0], "y": [0.0], "text": ["A1"]}
    assert plate_map.figure.title.text == "96-well: the registered plate"
    assert plate_map.colour_bar.title == "single per mm²"
    # The frame is D16's: every well, a pitch around, with no reset.
    assert _frame(plate_map) == plate_frame(_drawing())
    assert _ask(plate_map) == 0
    # Names are the drawing's to show or hide; no colour title is none.
    plate_map.draw(_drawing(names_visible=False, colour_title=""))
    assert plate_map.names.visible is False
    assert plate_map.colour_bar.title is None


def test_the_wells_glyph_follows_the_plates_shape() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    assert isinstance(plate_map.wells_renderer.glyph, Circle)
    assert plate_map.hover.renderers == [
        plate_map.wells_renderer,
        plate_map.route_points,
    ]
    square = MapWell("A1", (0.0, 0.0), (3000.0, 3000.0), False, 7.0)
    plate_map.draw(_drawing(wells=(square,)))
    assert isinstance(plate_map.wells_renderer.glyph, Rect)
    assert plate_map.wells_renderer.level == "underlay"
    assert plate_map.wells_source.data["angle"] == [pytest.approx(math.radians(7.0))]
    # One wells renderer in the figure, the old one gone; the frame's is in no hover's list.
    wells = [
        r
        for r in plate_map.figure.renderers
        if getattr(r, "data_source", None) is plate_map.wells_source
        and not hasattr(r.glyph, "text")
    ]
    assert wells == [plate_map.wells_renderer]
    assert plate_map.frame_renderer not in plate_map.hover.renderers


def test_framing_a_well_writes_its_frame_with_a_reset_ask() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    plate_map.frame_well("A2")
    assert plate_map.framed_well == "A2"
    assert _frame(plate_map) == well_frame(A2)
    first = _ask(plate_map)
    assert first > 0
    plate_map.frame_well("B1")
    assert _frame(plate_map) == well_frame(B1)
    assert _ask(plate_map) > first


def test_whole_plate_asks_a_reset_even_when_the_frame_is_unchanged() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    assert plate_map.whole_plate_button.label == WHOLE_PLATE_LABEL
    plate_map.whole_plate_button.clicks += 1
    assert plate_map.framed_well is None
    assert _frame(plate_map) == plate_frame(_drawing())
    first = _ask(plate_map)
    assert first > 0
    # The same two points again: written all the same, with a new ask, so that the
    # browser resets an operator's wheel zoom a second time.
    plate_map.whole_plate_button.clicks += 1
    assert _frame(plate_map) == plate_frame(_drawing())
    assert _ask(plate_map) > first


def test_a_change_of_screen_writes_the_frame_with_no_reset() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    plate_map.set_frame_wells(["A2"])
    assert _frame(plate_map) == plate_frame(_drawing(frame_wells=("A2",)))
    assert _ask(plate_map) == 0
    # The same wells again: nothing is written (a marker stays).
    marker = {"x": [1.0, 2.0], "y": [3.0, 4.0], "ask": [0, 0]}
    plate_map.frame_source.data = marker
    plate_map.set_frame_wells(["A2"])
    assert dict(plate_map.frame_source.data) == marker


def test_a_redraw_keeps_the_framed_well() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    plate_map.frame_well("A2")
    asked = dict(plate_map.frame_source.data)
    plate_map.draw(_drawing(title="again"))
    plate_map.set_frame_wells(["B1"])
    assert plate_map.framed_well == "A2"
    # The frame did not change, so nothing was written: the reset is not asked again.
    assert dict(plate_map.frame_source.data) == asked


def test_a_framed_well_not_in_the_drawing_falls_back_to_the_screens_frame() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    plate_map.set_frame_wells(["A1"])
    plate_map.frame_well("A2")
    other = _well("C3", 50_000.0, 50_000.0)
    plate_map.draw(_drawing(wells=(A1, other), frame_wells=("A1",)))
    assert plate_map.framed_well is None
    assert _frame(plate_map) == plate_frame(
        _drawing(wells=(A1, other), frame_wells=("A1",))
    )
    assert _ask(plate_map) == 0
    # A well the drawing does not have is D16's frame too.
    plate_map.frame_well("H12")
    assert plate_map.framed_well is None


def test_the_maps_own_frame_writes_run_inside_panels_unlocked_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-171: *Whole plate*'s click and a double-tap write the frame from the map's own
    # handlers, which no page guard wraps; Panel may run them outside the document lock.
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    inside = [False]
    seen: list[bool] = []

    @contextlib.contextmanager
    def unlocked() -> Iterator[None]:
        inside[0] = True
        try:
            yield
        finally:
            inside[0] = False

    real = plate_map._write_frame

    def spy(**kwargs: Any) -> None:
        seen.append(inside[0])
        real(**kwargs)

    monkeypatch.setattr(pn.io, "unlocked", unlocked)
    monkeypatch.setattr(plate_map, "_write_frame", spy)
    plate_map.whole_plate_button.clicks += 1
    _double(plate_map, PITCH, 0.0)
    assert seen == [True, True]


def test_the_reset_is_a_customjs_on_the_frame_sources_data() -> None:
    plate_map = PlateMap()
    callbacks = plate_map.frame_source.js_property_callbacks["change:data"]
    (callback,) = callbacks
    assert isinstance(callback, CustomJS)
    assert callback.args["plot"] is plate_map.figure
    assert "ask[0] > 0" in callback.code
    assert "reset.emit()" in callback.code
    # The ranges follow the frame renderer alone, set once (D16).
    assert plate_map.figure.x_range.renderers == [plate_map.frame_renderer]
    assert plate_map.figure.y_range.renderers == [plate_map.frame_renderer]
    assert plate_map.figure.match_aspect is True


def test_field_at_is_the_nearest_imaged_field_with_a_frame_never_a_planned_one() -> (
    None
):
    square = FieldShape(400.0, 400.0, 0.0)
    near = MapField(0.0, 0.0, square, well="A1", name="A1_0000", frame=3)
    far = MapField(300.0, 0.0, square, well="A1", name="A1_0001", frame=4)
    planned = MapField(0.0, 0.0, square, well="A1", name="A1_0000")
    plate_map = PlateMap()
    plate_map.draw(_drawing(fields=(planned,), imaged=(near, far)))
    # (100, 0) is in both: the nearer centre wins.
    assert plate_map.field_at(100.0, 0.0) == near
    assert plate_map.field_at(200.0, 0.0) == far
    # A tie is the later field, drawn on top.
    assert plate_map.field_at(150.0, 0.0) == far
    # Outside every imaged field: none, though a planned one may be there.
    assert plate_map.field_at(-300.0, 0.0) is None
    plate_map.draw(_drawing(fields=(planned,), imaged=()))
    assert plate_map.field_at(0.0, 0.0) is None


def test_field_at_ignores_a_field_drawn_from_the_progress() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    assert plate_map.field_at(11.0, 21.0) is not None
    plate_map.draw_imaged([MapField(11.0, 21.0, SHAPE, well="A1", name="A1_0000")])
    assert plate_map.imaged_source.data["frame"] == [-1]
    assert plate_map.field_at(11.0, 21.0) is None


def test_a_double_tap_frames_the_well_under_it_then_calls_back() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    seen: list[tuple[str, Any]] = []
    plate_map.on_tap(lambda event: seen.append(("tap", plate_map.framed_well)))
    plate_map.on_double_tap(
        lambda event: seen.append(("double", plate_map.framed_well))
    )
    _double(plate_map, PITCH + 100.0, 50.0)
    # The tap first, before any framing; the double-tap's callback after the map framed A2.
    assert seen == [("tap", None), ("double", "A2")]
    assert _frame(plate_map) == well_frame(A2)
    assert _ask(plate_map) > 0


def test_a_double_tap_on_no_well_frames_nothing_and_calls_nothing() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    before = dict(plate_map.frame_source.data)
    called: list[Any] = []
    plate_map.on_double_tap(called.append)
    _double(plate_map, PITCH / 2, PITCH / 2)
    assert called == []
    assert plate_map.framed_well is None
    assert dict(plate_map.frame_source.data) == before


def test_the_cross_label_faces_the_middle_of_the_framed_well() -> None:
    plate_map = PlateMap()
    plate_map.draw(_drawing())
    label = plate_map.cross_label
    # On the plate's frame, A2's centre is right of the middle: the label goes left.
    plate_map.draw_cross((PITCH, 0.0), "over A2")
    assert (label.text_align, label.x_offset) == ("right", -12)
    assert plate_map.stage_source.data == {
        "x": [PITCH],
        "y": [0.0],
        "text": ["over A2"],
    }
    # Framed on A2, a point a little left of its centre is left of the frame's middle.
    plate_map.frame_well("A2")
    plate_map.draw_cross((PITCH - 100.0, 0.0), "over A2")
    assert (label.text_align, label.x_offset) == ("left", 12)
    # No position: three empty columns, and the alignment stays.
    plate_map.draw_cross(None)
    assert plate_map.stage_source.data == {"x": [], "y": [], "text": []}
    assert label.text_align == "left"


def test_panel_is_built_once_and_get_root_needs_no_document() -> None:
    plate_map = PlateMap(height_px=300, title_visible=False)
    assert plate_map.figure.name == MAP_FIGURE_NAME
    assert plate_map.figure.height == 300
    assert plate_map.figure.title.visible is False
    extra = pn.widgets.Button(label="extra")
    root = plate_map.panel(toolbar=[extra], above=[pn.pane.Markdown("title")])
    assert plate_map.panel() is root
    bar = root.objects[0]
    assert list(bar.objects) == [extra, plate_map.whole_plate_button]
    figures = [o for o in root.objects if isinstance(o, pn.pane.Bokeh)]
    assert [f.object for f in figures] == [plate_map.figure]
    assert root.get_root() is not None


_SRC = Path(__file__).resolve().parents[2] / "src" / "smc" / "ui" / "plate_map.py"


def _smc_imports(path: Path) -> list[str]:
    """Every module of smc that ``path`` imports, a relative import refused (as ``test_image_view.py``)."""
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
    return found


def test_plate_map_imports_of_smc_only_its_model() -> None:
    found = _smc_imports(_SRC)
    assert set(found) == {"smc.ui.plate_drawing"}, found


_NEVER_LOADED = [
    "smc.hardware",
    "smc.plugins",
    "smc.data",
    "smc.ui.controller",
    "smc.ui.guide",
    "smc.ui.plate_page",
    "smc.ui.scan_drawing",
    "pymmcore_plus",
    "pymmcore",
]


def test_importing_plate_map_loads_no_stand_module(tmp_path: Path) -> None:
    # `smc.analysis` may import the map as it imports the image view, on a laptop with no
    # Micro-Manager: the map's own import must stay as light as its model.
    code = (
        "import json, sys\n"
        "import smc.ui.plate_map\n"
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
