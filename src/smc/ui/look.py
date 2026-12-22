"""The one look of the operator's tool: the sizes, colours and words-in-colour its pages share (m5 §38 D1).

The two recipes' screens are one tool, so what they share is named once here instead of being
typed again in each module that draws a line. Pure constants, no Panel and no Bokeh (a test loads
it with both barred): a colour is a string a ``styles`` dict carries, a size an em.

The walk of #1072 found no screen where a colour or a font was missing. It found screens where
the next action, the place in the recipe or the edge of the window was missing. This module
therefore adds no colour and no font: it names what was already in use, and the five rules of
m5 §38 D1 hold for every screen of the tool:

1. **Type.** The browser's sans-serif everywhere, monospace nowhere (the strip included), and
   only the four sizes below.
2. **Colour.** One action colour, Panel's ``primary``, for the one action of a screen. The four
   mode colours say a state. ``WARNING`` marks a refused press and STOP, ``QUIET`` marks the
   secondary words. A picture's layer colours are data and keep their legends.
3. **Motion.** The chip, the card's border and the rail's current step change colour with
   ``TRANSITION``. Nothing else animates and nothing blinks: what moves on a screen is true.
4. **One next action.** Exactly one ``color="primary"`` button shows on a screen, drawn up to
   ``ACTION_MAX_PX`` wide under the card, on the left.
5. **The window.** No screen is wider than its window at 1280 x 800 and at 1280 x 620.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from smc.ui.tool import ToolMode

__all__ = [
    "ACTION_MAX_PX",
    "HEADLINE_EM",
    "LEAD_EM",
    "MODE_LOOK",
    "NEUTRAL",
    "QUIET",
    "RAIL_LEFT",
    "RAIL_PX",
    "SMALL_EM",
    "STEP_EM",
    "TRANSITION",
    "WARNING",
]

#: The card's headline.
HEADLINE_EM: Final = "1.3em"
#: The working panel's line, the ended screen's lead, the rail's words.
LEAD_EM: Final = "1.15em"
#: The card's steps.
STEP_EM: Final = "1.1em"
#: Why, hints, the strip, measures.
SMALL_EM: Final = "0.9em"
#: Secondary words.
QUIET: Final = "#444444"
#: A refused press (the folder's line, the outcome line).
WARNING: Final = "#b71c1c"
#: The page's own text colour, said out: a line that is red at one moment and plain at the next
#: must *set* its colour each time. A browser applies a changed ``styles`` dict key by key and
#: keeps an inline colour whose key was dropped, so the success line that followed a refusal was
#: drawn red (``/ui-check``, ``tool-folder-used`` after ``tool-folder-refused``; FM-161).
NEUTRAL: Final = "inherit"

#: What each mode looks like (m5 §30.15 D98): the chip's background, the chip's text, and the
#: tint of the panel that says the state. The colour never carries the state alone, the chip's
#: words do; each text on its background is 4.5:1 or better.
MODE_LOOK: Final[Mapping[ToolMode, tuple[str, str, str]]] = {
    "working": ("#1565c0", "#ffffff", "#e8f0fb"),
    "waiting": ("#ffb300", "#2b1d00", "#fff6dc"),
    "stopped": ("#c62828", "#ffffff", "#fdeaea"),
    "done": ("#2e7d32", "#ffffff", "#e9f5ea"),
}

#: A step of the rail not reached yet.
RAIL_LEFT: Final = "#dddddd"
#: The widest the one action button is drawn: a button the window's full width reads as a banner.
ACTION_MAX_PX: Final = 480
#: The rail's width in the header row.
RAIL_PX: Final = 420
#: How a colour that changes is drawn: a change of state fades in, it never jumps or blinks.
TRANSITION: Final = "background-color 150ms ease-out, border-color 150ms ease-out"
