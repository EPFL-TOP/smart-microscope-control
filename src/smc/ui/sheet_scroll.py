"""The sheet brings the current card into view (timelapse §4.8 D80, #1185).

The sheet of cards scrolls on its own, so that forty-eight do not push the page down (D64), and the
server cannot scroll it: nothing in Panel says where a card is. One ``SheetScroll`` per view
(FM-151), a hidden component placed in its layout as ``smc.ui.turn.TurnNotice`` is. The server
writes three things: ``box``, the CSS class of the box that scrolls; ``target``, the class of the
current card (``mark_card_class``; ``""`` when no mark is current); and ``presses``, one more at each
press of *Next* or *Previous*, so that a press that changes nothing (an end of the list, a drive
that goes) brings the card back when the operator scrolled away from it. A tick changes neither:
the operator's own scroll stays.

The cards are built by the browser after the server's answer, and they sit in shadow roots, so the
browser looks for the card every 50 ms until it has a height and its place and the box's read the
same twice running. It then scrolls the box alone: ``scrollIntoView`` would scroll the window too
and move the mosaic under the operator's eyes.
"""

from __future__ import annotations

from typing import ClassVar

import panel as pn
import param

__all__ = ["SheetScroll", "mark_card_class"]


def mark_card_class(name: str) -> str:
    """The CSS class of the card of the mark ``name``: what ``SheetScroll.target`` names."""
    return f"smc-mark-{name}"


_ESM = """
export function render({ model, el }) {
  el.style.display = "none";
  let timer = null;

  function cancel() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  // The cards and the box sit in shadow roots (Panel draws each component in its own).
  function find(root, selector) {
    const hit = root.querySelector(selector);
    if (hit) {
      return hit;
    }
    for (const element of root.querySelectorAll("*")) {
      if (element.shadowRoot) {
        const inner = find(element.shadowRoot, selector);
        if (inner) {
          return inner;
        }
      }
    }
    return null;
  }

  // The part of the box the window shows, else the whole box when the card would not fit there.
  function place(box, card, frame) {
    let top = Math.max(frame.top, 0);
    let bottom = Math.min(frame.bottom, window.innerHeight);
    if (bottom - top < card.height) {
      top = frame.top;
      bottom = frame.bottom;
    }
    if (card.bottom > bottom) {
      box.scrollTop += Math.min(card.bottom - bottom, card.top - top);
    } else if (card.top < top) {
      box.scrollTop += card.top - top;
    }
  }

  function ask() {
    cancel();
    const target = model.target;
    if (!target) {
      return;
    }
    let tries = 0;
    let last = null;
    const look = () => {
      timer = null;
      tries += 1;
      const box = find(document, `.${model.box}`);
      const found = box && find(box.shadowRoot || box, `.${target}`);
      if (found) {
        const card = found.getBoundingClientRect();
        const frame = box.getBoundingClientRect();
        const read = [card.top, card.bottom, frame.top, frame.bottom];
        if (card.height > 0 && last && read.every((value, i) => value === last[i])) {
          place(box, card, frame);
          return;
        }
        last = card.height > 0 ? read : null;
      } else {
        last = null;
      }
      if (tries < 60) {
        timer = setTimeout(look, 50);
      }
    };
    timer = setTimeout(look, 50);
  }

  model.on("target", ask);
  model.on("presses", ask);
  model.on("remove", cancel);
  ask();
}
"""


class SheetScroll(pn.custom.JSComponent):  # type: ignore[misc]
    """The browser's half of the sheet's scroll: the current card brought into view (timelapse §4.8 D80)."""

    box = param.String(default="", doc="The CSS class of the box that scrolls.")
    target = param.String(
        default="", doc="The CSS class of the card to bring into view, '' for none."
    )
    presses = param.Integer(
        default=0, doc="One more at each press of Next or Previous: ask again."
    )

    _esm: ClassVar[str] = _ESM
