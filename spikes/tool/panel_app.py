"""The tool spike in Panel: the plate screen and the registration screen over the bench's controller (#781, ADR-0012).

    python spikes/tool/panel_app.py [--port 5007]

One ``PlatePage`` for the process (``make_page``), built before ``pn.serve``; each tab gets a
``ToolView`` over it with its own two periodic callbacks (FM-146, FM-151). The map is the bench's
``PlateMap`` drawn with ``plate_drawing``, the live frame its ``ImageView``: Panel starts with both,
which is the head start ADR-0012 names. Bokeh models are written only from the callbacks and the
guarded handlers, as the bench writes them (FM-171).

Throwaway: deleted by #782's work once the owner has chosen.
"""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Callable
from typing import Any

import panel as pn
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

from smc.ui.controller import PlatePage, PlateView
from smc.ui.image_view import LIVE_MAX_SIDE_PX, ImageView
from smc.ui.plate_map import PlateMap
from smc.ui.plate_page import plate_drawing

log = logging.getLogger("spike.tool")

PORT = 5007
TICK_MS = 1000
FRAME_TICK_MS = 100
BIG_MAP_PX = 560
SMALL_MAP_PX = 300
FRAME_PX = 560
DONE_MAP_WIDTH_PX = 640
A1_AT = "96-well, A1 at the back left"
METER = FrameMeter(float(os.environ.get("SMC_SPIKE_METER_S", "10")))
#: Panel's ``Str`` pane is a ``pre``, which does not wrap: the bench wraps it with the same rule.
WRAP_SHEET = "pre { white-space: pre-wrap; overflow-wrap: anywhere; }"


def text(value: str, **kwargs: Any) -> pn.pane.Str:
    """A line of text that wraps at the window's width."""
    return pn.pane.Str(value, stylesheets=[WRAP_SHEET], **kwargs)


class ToolView:
    """One tab's screens over the server's one ``PlatePage``: it holds view state only (FM-146, FM-151)."""

    def __init__(self, page: PlatePage, meter: FrameMeter) -> None:
        self.page = page
        self.meter = meter
        self.view: PlateView | None = None
        self.seen_state: object = None
        self.seen_frame: int | None = None
        self.screen = screen_now(page)
        self.strip = text("stand closed")
        self.stop_button = pn.widgets.Button(label="STOP", color="danger")
        self.recipe_line = text("")
        self.next_button = pn.widgets.Button(
            label=next_label(page) or "", color="primary"
        )
        self.message = text("", styles={"color": "#b71c1c"})
        self.big_map = PlateMap(height_px=BIG_MAP_PX)
        self.wells_line = text(wells_text(page))
        self.image_view = ImageView(height_px=FRAME_PX)
        self.frame_text = text("frame -")
        self.live_button = pn.widgets.Button(label="Live")
        self.end_live_button = pn.widgets.Button(label="End Live")
        self.z_buttons = {
            step: pn.widgets.Button(label=f"Z {step:+d}") for step in (10, 1, -1, -10)
        }
        self.lock_button = pn.widgets.Button(label="Lock the autofocus")
        self.small_map = PlateMap(height_px=SMALL_MAP_PX)
        self.done_text = text("")
        self.done_map = PlateMap(height_px=SMALL_MAP_PX)

        self.big_map.on_tap(self.handler(self.on_tap))
        self.stop_button.on_click(self.handler(lambda event: page.stop()))
        self.next_button.on_click(self.handler(self.on_next))
        self.live_button.on_click(self.handler(lambda event: page.live(True)))
        self.end_live_button.on_click(self.handler(lambda event: page.live(False)))
        for step, button in self.z_buttons.items():
            button.on_click(self.handler(lambda event, dz=step: page.jog_z(float(dz))))
        self.lock_button.on_click(self.handler(lambda event: page.autofocus(True)))

        self.plate_screen = pn.Column(
            text(A1_AT),
            self.big_map.panel(),
            self.wells_line,
            sizing_mode="stretch_width",
        )
        self.registration_screen = pn.Row(
            self.image_view.panel(
                below=[
                    self.frame_text,
                    pn.Row(
                        self.live_button,
                        self.end_live_button,
                        *self.z_buttons.values(),
                        self.lock_button,
                    ),
                ]
            ),
            self.small_map.panel(),
            sizing_mode="stretch_width",
            visible=False,
        )
        # The bench's map stretches to the width it is given: with match_aspect a 1200 px wide
        # frame shows the plate as a strip in a wide plane, so the done screen gives it a width.
        self.done_screen = pn.Column(
            self.done_text,
            pn.Row(self.done_map.panel(), width=DONE_MAP_WIDTH_PX),
            visible=False,
        )
        self.layout = pn.Column(
            pn.Row(self.strip, self.stop_button),
            self.recipe_line,
            self.next_button,
            self.message,
            self.plate_screen,
            self.registration_screen,
            self.done_screen,
            sizing_mode="stretch_width",
        )

    def handler(self, action: Callable[[Any], object]) -> Callable[[Any], None]:
        """``action`` as Panel should call it: under the document lock, and what it raises becomes its text (FM-98, FM-171)."""

        def run(event: Any) -> None:
            try:
                with pn.io.unlocked():
                    action(event)
            except Exception as exc:
                log.exception("a handler of the tool failed")
                self.message.object = f"that action failed: {type(exc).__name__}: {exc}"
            else:
                self.message.object = ""

        return run

    def on_next(self, event: Any) -> None:
        self.page.run_recipe(SPIKE_RECIPE)

    def on_tap(self, event: Any) -> None:
        """A tap on the big map: the well under it is toggled."""
        well = self.big_map.well_at(float(event.x), float(event.y))
        if well is not None:
            self.page.toggle(well.name)
        self.refresh()

    def state(self) -> tuple[object, ...]:
        page = self.page
        return (page.selection, page.activities_ended, page.connected, page.plate)

    def refresh(self) -> None:
        """Read the view again and draw the screens: when the shared state changed, never at each tick (FM-145)."""
        page = self.page
        self.seen_state = self.state()
        self.view = page.view()
        changed = screen_now(page) != self.screen
        self.screen = screen_now(page)
        self.plate_screen.visible = self.screen == "plate"
        self.registration_screen.visible = self.screen == "registration"
        self.done_screen.visible = self.screen == "done"
        label = next_label(page)
        self.next_button.visible = label is not None
        self.next_button.label = label or ""
        self.wells_line.object = wells_text(page)
        if self.screen == "done":
            self.done_text.object = registered_line(page)
        drawing = plate_drawing(self.view, label=None, frame_wells=())
        shown = {
            "plate": self.big_map,
            "registration": self.small_map,
            "done": self.done_map,
        }[self.screen]
        shown.draw(drawing)
        if changed:
            # A map drawn while its screen was hidden is never framed (Bokeh: "could not set
            # initial ranges"): the bench resets it on show, and so does this.
            shown.frame_well(None)

    def tick(self) -> None:
        """Each second: the strip, the recipe's line, the buttons' state, the cross, and the maps when something changed."""
        status = self.page.status()
        self.strip.object = strip_text(status)
        self.recipe_line.object = recipe_text(status)
        self.next_button.disabled = status.running is not None
        if self.view is None or self.state() != self.seen_state:
            self.refresh()
        for each in (self.big_map, self.small_map, self.done_map):
            each.draw_cross(status.xy_um)

    def frame_tick(self) -> None:
        """Ten times a second: the controller's frame when it is new, in the image view, and its number beside it."""
        frame = self.page.frame()
        if (
            frame is None
            or frame.number == self.seen_frame
            or self.screen != "registration"
        ):
            return
        self.seen_frame = frame.number
        self.image_view.show(
            frame.image,
            bit_depth=frame.bit_depth,
            pixel_size_um=frame.pixel_size_um,
            title=frame.summary,
            max_side_px=LIVE_MAX_SIDE_PX,
        )
        self.frame_text.object = f"frame {frame.number}"
        self.meter.pushed(frame.number)


def build(page: PlatePage) -> Any:
    """One tab's layout over the one page, with its own periodic callbacks (Panel stops them with the session)."""
    view = ToolView(page, METER)
    view.tick()
    pn.state.add_periodic_callback(view.tick, period=TICK_MS)
    pn.state.add_periodic_callback(view.frame_tick, period=FRAME_TICK_MS)
    return view.layout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s"
    )
    logging.getLogger("bokeh").setLevel(logging.WARNING)
    page = make_page(None)
    try:
        print(
            f"serving the plate page on http://localhost:{args.port}/ - Ctrl-C stops it",
            flush=True,
        )
        pn.serve(
            {"": lambda: build(page)},
            address="localhost",
            port=args.port,
            show=False,
            verbose=False,
        )
    finally:
        page.close()
        page.release()


if __name__ == "__main__":
    main()
