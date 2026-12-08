"""The tool spike in NiceGUI: the plate screen and the registration screen over the bench's controller (#781, ADR-0012).

    python spikes/tool/nicegui_app.py [--port 5008]

The same screens, buttons and lines as ``panel_app.py``, in NiceGUI's defaults. The map is an
``interactive_image`` with an SVG overlay drawn by ``map_svg`` from the pure model (``PlateView``,
``MapWell``), and a click on it goes back to stage um through ``px_to_um``: NiceGUI has no
``PlateMap`` and no ``ImageView``, so this is the rewrite ADR-0012 names if it wins. The live frame
is a second ``interactive_image`` fed a JPEG data URL. It imports nothing of Panel or Bokeh.

Throwaway: deleted by #782's work once the owner has chosen.
"""

from __future__ import annotations

import argparse
import base64
import io
import logging
import math
import os
from collections.abc import Callable
from html import escape
from typing import Any

from common import (
    SPIKE_RECIPE,
    FrameMeter,
    make_page,
    next_label,
    recipe_text,
    registered_line,
    screen_now,
    strip_text,
    wells_text,
)
from nicegui import app, events, ui
from PIL import Image

from smc.ui.controller import PlatePage, PlateView, WellView
from smc.ui.frames import display_image
from smc.ui.plate_drawing import MapFlips, MapWell, map_frame

log = logging.getLogger("spike.tool")

PORT = 5008
TICK_S = 1.0
FRAME_TICK_S = 0.1
JPEG_QUALITY = 85
#: The big map of the plate screen and the small one beside the live frame, as (width, height) px.
BIG_MAP_PX = (840, 600)
SMALL_MAP_PX = (420, 300)
FRAME_PX = (560, 560)
A1_AT = "96-well, A1 at the back left"

PAGE: PlatePage | None = None
METER = FrameMeter(float(os.environ.get("SMC_SPIKE_METER_S", "10")))


# --- the map: pure functions of the view ----------------------------------------------------


def _map_well(well: WellView) -> MapWell:
    return MapWell(
        name=well.well,
        center_um=well.center_um,
        size_um=well.size_um,
        circular=well.circular,
        rotation_deg=well.rotation_deg,
        selected=well.selected,
    )


class MapTransform:
    """Stage um to the image's pixels and back, as the map faces the operator (``view.facing``).

    The frame is the wells' box grown by one pitch, kept in aspect and centred, as Bokeh's
    ``match_aspect`` does. A flipped axis runs the other way; Y grows upward on the screen unless
    it is flipped, and the SVG's own y grows downward.
    """

    def __init__(self, view: PlateView, size_px: tuple[int, int]) -> None:
        self.wells = tuple(_map_well(well) for well in view.wells)
        self.flips = view.facing or MapFlips()
        outlines = [well.outline() for well in self.wells]
        pitch_um = max(max(abs(o[2] - o[0]), abs(o[3] - o[1])) for o in outlines)
        pitch_um = _plate_pitch_um(view) or pitch_um
        (self.x0, self.x1), (self.y0, self.y1) = map_frame(outlines, pitch_um)
        width_px, height_px = size_px
        self.scale = min(
            width_px / (self.x1 - self.x0), height_px / (self.y1 - self.y0)
        )
        self.left_px = (width_px - self.scale * (self.x1 - self.x0)) / 2.0
        self.top_px = (height_px - self.scale * (self.y1 - self.y0)) / 2.0

    def to_px(self, x_um: float, y_um: float) -> tuple[float, float]:
        along_x = (self.x1 - x_um) if self.flips.x else (x_um - self.x0)
        along_y = (y_um - self.y0) if self.flips.y else (self.y1 - y_um)
        return (
            self.left_px + along_x * self.scale,
            self.top_px + along_y * self.scale,
        )

    def to_um(self, x_px: float, y_px: float) -> tuple[float, float]:
        along_x = (x_px - self.left_px) / self.scale
        along_y = (y_px - self.top_px) / self.scale
        x_um = (self.x1 - along_x) if self.flips.x else (self.x0 + along_x)
        y_um = (self.y0 + along_y) if self.flips.y else (self.y1 - along_y)
        return x_um, y_um


def _plate_pitch_um(view: PlateView) -> float:
    """The plate's larger well spacing, from ``useq`` as the page's drawing takes it."""
    import useq

    return max(useq.WellPlate.from_str(view.plate).well_spacing) * 1000.0


def px_to_um(
    view: PlateView, x_px: float, y_px: float, size_px: tuple[int, int]
) -> tuple[float, float]:
    """The stage um under a pixel of the map: the inverse of ``map_svg``'s transform."""
    return MapTransform(view, size_px).to_um(x_px, y_px)


def map_svg(
    view: PlateView,
    cross_xy_um: tuple[float, float] | None,
    size_px: tuple[int, int],
) -> str:
    """The map as an SVG overlay: the wells (selected ones filled), their names, the sides, and the stage's cross.

    Each well carries ``data-well`` so that a browser script finds it. Round wells are circles;
    a square one is a polygon of its four corners through the same transform, so that a
    flip or a turn needs no special case.
    """
    frame = MapTransform(view, size_px)
    parts: list[str] = []
    for well in frame.wells:
        fill = "#9ecae1" if well.selected else "#f4f4f4"
        stroke = "#1f77b4" if well.selected else "#888888"
        width = 3 if well.selected else 1
        look = f'fill="{fill}" stroke="{stroke}" stroke-width="{width}"'
        if well.circular:
            cx, cy = frame.to_px(*well.center_um)
            radius = well.size_um[0] / 2.0 * frame.scale
            parts.append(
                f'<circle data-well="{escape(well.name)}" cx="{cx:.1f}" cy="{cy:.1f}" '
                f'r="{radius:.1f}" {look}/>'
            )
        else:
            points = " ".join(
                "{:.1f},{:.1f}".format(*frame.to_px(x, y)) for x, y in _corners(well)
            )
            parts.append(
                f'<polygon data-well="{escape(well.name)}" points="{points}" {look}/>'
            )
    for well in frame.wells:
        cx, cy = frame.to_px(*well.center_um)
        weight = "bold" if well.name == "A1" else "normal"
        parts.append(
            f'<text x="{cx:.1f}" y="{cy + 4:.1f}" text-anchor="middle" font-size="11" '
            f'font-weight="{weight}" fill="#333333" pointer-events="none">'
            f"{escape(well.name)}</text>"
        )
    for side in view.sides:
        sx, sy = frame.to_px(side.x_um, side.y_um)
        parts.append(
            f'<text x="{sx:.1f}" y="{sy:.1f}" text-anchor="middle" font-size="12" '
            f'fill="#555555" transform="rotate({-side.angle_deg:.0f} {sx:.1f} {sy:.1f})">'
            f"{escape(side.text)}</text>"
        )
    if cross_xy_um is not None:
        px, py = frame.to_px(*cross_xy_um)
        parts.append(
            f'<path d="M{px - 9:.1f},{py:.1f}H{px + 9:.1f}M{px:.1f},{py - 9:.1f}'
            f'V{py + 9:.1f}" stroke="#d62728" stroke-width="3" fill="none"/>'
        )
    return "".join(parts)


def _corners(well: MapWell) -> list[tuple[float, float]]:
    """A square well's four corners in stage um, turned with the plate."""
    angle = math.radians(well.rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    half_u, half_v = well.size_um[0] / 2.0, well.size_um[1] / 2.0
    x_um, y_um = well.center_um
    return [
        (x_um + cos * u - sin * v, y_um + sin * u + cos * v)
        for u, v in (
            (-half_u, -half_v),
            (half_u, -half_v),
            (half_u, half_v),
            (-half_u, half_v),
        )
    ]


def well_under(
    view: PlateView, x_px: float, y_px: float, size_px: tuple[int, int]
) -> str | None:
    """The name of the well under a pixel of the map, ``None`` on none: ``MapWell.contains`` on the stage um."""
    frame = MapTransform(view, size_px)
    x_um, y_um = frame.to_um(x_px, y_px)
    for well in frame.wells:
        if well.contains(x_um, y_um):
            return well.name
    return None


def sized_image(size_px: tuple[int, int], **kwargs: Any) -> ui.interactive_image:
    """An empty ``interactive_image`` of ``size_px``: the component is 100 % of its parent's width, which collapses to 28 px in a column."""
    return ui.interactive_image(size=size_px, **kwargs).style(f"width: {size_px[0]}px")


def jpeg_data_url(image: Any, bit_depth: int) -> str:
    """The frame as 8-bit grey (``display_image``) and a JPEG data URL at quality 85."""
    shown = display_image(image, bit_depth=bit_depth)
    buffer = io.BytesIO()
    Image.fromarray(shown).save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode(
        "ascii"
    )


# --- the view: one for each client over the one page ----------------------------------------


class ToolView:
    """One client's screens over the server's one ``PlatePage``: it holds view state only (FM-146, FM-151)."""

    def __init__(self, page: PlatePage, meter: FrameMeter) -> None:
        self.page = page
        self.meter = meter
        self.view: PlateView | None = None
        self.cross: tuple[float, float] | None = None
        self.seen_state: object = None
        self.seen_frame: int | None = None
        self.drawn_cross: object = None
        self.screen = screen_now(page)
        with ui.row().classes("w-full items-center gap-4"):
            self.strip = ui.label("stand closed")
            ui.space()
            ui.button("STOP", color="red", on_click=self.guarded(page.stop)).mark(
                "stop"
            )
        self.recipe_line = ui.label("")
        self.next_button = ui.button(
            next_label(page) or "", on_click=self.guarded(self.on_next)
        ).mark("next")
        self.message = ui.label("").classes("text-red-700")
        with ui.column().classes("w-full") as self.plate_screen:
            ui.label(A1_AT)
            self.big_map = sized_image(BIG_MAP_PX, on_mouse=self.on_map_click).mark(
                "map"
            )
            self.wells_line = ui.label(wells_text(page)).mark("wells")
        with (
            ui.column().classes("w-full") as self.registration_screen,
            ui.row().classes("items-start gap-4"),
        ):
            with ui.column():
                self.image = sized_image(FRAME_PX).mark("frame")
                self.frame_text = ui.label("frame -").mark("frame-number")
                with ui.row():
                    ui.button(
                        "Live", on_click=self.guarded(lambda: page.live(True))
                    ).mark("live")
                    ui.button(
                        "End Live", on_click=self.guarded(lambda: page.live(False))
                    ).mark("end-live")
                    for step in (10, 1, -1, -10):
                        ui.button(
                            f"Z {step:+d}",
                            on_click=self.guarded(
                                lambda dz=step: page.jog_z(float(dz))
                            ),
                        ).mark(f"z{step}")
                    ui.button(
                        "Lock the autofocus",
                        on_click=self.guarded(lambda: page.autofocus(True)),
                    ).mark("lock")
            self.small_map = sized_image(SMALL_MAP_PX).mark("small-map")
        with ui.column().classes("w-full") as self.done_screen:
            self.done_text = ui.label("").style("white-space: pre-line")
            self.done_map = sized_image(SMALL_MAP_PX).mark("done-map")
        ui.timer(TICK_S, self.guarded(self.tick))
        ui.timer(FRAME_TICK_S, self.guarded(self.frame_tick))
        self.tick()

    def guarded(self, action: Callable[[], object]) -> Callable[..., None]:
        """``action`` as a handler: what it raises becomes its text on the page, and is kept nowhere (FM-98)."""

        def run(*_args: object) -> None:
            try:
                action()
            except Exception as exc:
                log.exception("a handler of the tool failed")
                self.message.set_text(
                    f"that action failed: {type(exc).__name__}: {exc}"
                )
            else:
                self.message.set_text("")

        return run

    def on_next(self) -> None:
        self.page.run_recipe(SPIKE_RECIPE)

    def on_map_click(self, event: events.MouseEventArguments) -> None:
        """A click on the big map: the well under it is toggled."""
        if event.type != "click" or self.view is None:
            return
        name = well_under(self.view, event.image_x, event.image_y, BIG_MAP_PX)
        if name is not None:
            self.guarded(lambda: self.page.toggle(name))()
        self.refresh()

    def refresh(self) -> None:
        """Read the view again and draw the screens: when the shared state changed, never at each tick (FM-145)."""
        page = self.page
        self.seen_state = self.state()
        self.view = page.view()
        self.screen = screen_now(page)
        self.plate_screen.visible = self.screen == "plate"
        self.registration_screen.visible = self.screen == "registration"
        self.done_screen.visible = self.screen == "done"
        label = next_label(page)
        self.next_button.visible = label is not None
        self.next_button.text = label or ""
        self.wells_line.set_text(wells_text(page))
        if self.screen == "done":
            self.done_text.set_text(registered_line(page))
        self.draw_maps()

    def state(self) -> tuple[object, ...]:
        page = self.page
        return (page.selection, page.activities_ended, page.connected, page.plate)

    def draw_maps(self) -> None:
        """The map of the screen shown, from the last view and the stage's cross: the whole SVG is sent again."""
        if self.view is None:
            return
        image, size = {
            "plate": (self.big_map, BIG_MAP_PX),
            "registration": (self.small_map, SMALL_MAP_PX),
            "done": (self.done_map, SMALL_MAP_PX),
        }[self.screen]
        image.set_content(map_svg(self.view, self.cross, size))

    def tick(self) -> None:
        """Each second: the strip, the recipe's line, the buttons' state, and the maps when something changed."""
        page = self.page
        status = page.status()
        self.strip.set_text(strip_text(status))
        self.recipe_line.set_text(recipe_text(status))
        self.next_button.set_enabled(status.running is None)
        cross = (
            None
            if status.xy_um is None
            else (round(status.xy_um[0]), round(status.xy_um[1]))
        )
        moved = cross != self.drawn_cross
        self.cross = status.xy_um
        if self.view is None or self.state() != self.seen_state:
            self.refresh()
        elif moved:
            self.draw_maps()
        self.drawn_cross = cross

    def frame_tick(self) -> None:
        """Ten times a second: the controller's frame when it is new, as a JPEG, and its number beside it."""
        frame = self.page.frame()
        if (
            frame is None
            or frame.number == self.seen_frame
            or self.screen != "registration"
        ):
            return
        self.seen_frame = frame.number
        self.image.set_source(jpeg_data_url(frame.image, frame.bit_depth))
        self.frame_text.set_text(f"frame {frame.number}")
        self.meter.pushed(frame.number)


@ui.page("/")
def index() -> None:
    """One view for each client, all over the one page the process holds."""
    assert PAGE is not None, "the page is made when the file runs as the main one"
    # NiceGUI's default gap between the page's rows is 1 rem: the registration screen's buttons
    # then fall under the fold of a 1280 x 800 window, where Panel's fit.
    ui.query(".nicegui-content").classes("gap-2")
    ToolView(PAGE, METER)


def shutdown() -> None:
    """The run is told to stop before the server is touched, then the stand is released (Ctrl-C reaches here)."""
    if PAGE is not None:
        PAGE.close()
        PAGE.release()


if __name__ in {"__main__", "__mp_main__"}:
    # ``parse_known_args``: the ``user`` fixture runs this file under pytest's own argv.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    args, _unknown = parser.parse_known_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s"
    )
    PAGE = make_page(None)
    app.on_shutdown(shutdown)
    print(
        f"serving the plate page on http://localhost:{args.port}/ - Ctrl-C stops it",
        flush=True,
    )
    try:
        ui.run(
            host="127.0.0.1",
            port=args.port,
            reload=False,
            show=False,
            title="smc tool spike",
            show_welcome_message=False,
        )
    except KeyboardInterrupt:
        # On Python 3.13 ``ui.run`` re-raises Ctrl-C after uvicorn's graceful stop (asyncio's
        # runner does): it is the operator's, so the command ends clean, as the bench's does.
        shutdown()
    except BaseException:
        # ``ui.run`` returns at once under the ``user`` fixture, so the stand is released by
        # ``app.on_shutdown`` and, here, only when the server could not start.
        shutdown()
        raise
