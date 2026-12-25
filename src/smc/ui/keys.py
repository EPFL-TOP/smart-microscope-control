"""The tool's keys: a browser listener that sends the keys of a list to the server (m5 §36.2 D9).

One ``KeyListener`` per view (FM-151), placed in its layout. Its ESM adds a ``keydown``
listener on ``document`` and removes it when the component is removed, so a closed tab's
keys never reach a dead view. A key is sent only when it is in ``keys``, no ``Ctrl``,
``Alt`` or ``Meta`` is held, and the focus is not where the key belongs to the widget
(timelapse §4.6 D68): a field that takes text (an ``INPUT`` that is not a checkbox, a
``TEXTAREA``, an editable element) keeps every key; a focused ``SELECT`` keeps the keys whose
name is longer than one character (the arrows, ``Escape``, ``PageUp``, ``Delete``), which are
its own, and passes letters; a focused checkbox or button keeps none, so a click on a card's
box does not end the keyboard review. Bokeh's widgets live in shadow roots, so the element is
``composedPath()[0]``, not ``event.target`` (measured in Chromium, m5 §36.1). Letters are sent
in lower case, so ``Shift`` + ``z`` is ``z``. Only the arrows and ``PageUp``/``PageDown`` have
their default action prevented (the page would scroll under the editor), and a letter taken
from a ``SELECT``: the browser would jump to the option that starts with it (a plate of 384
wells has rows ``N`` and ``P``). That is every focused ``SELECT`` of the page (the recipe,
plate and condenser lists too) on every screen, one where the server does nothing with the key
included: typing a listed letter there no longer jumps to an option (D68 gives letters to smc;
the arrows and the open list still choose). A key held down sends once: its repeats
(``event.repeat``, the system's typematic rate, which a lagging remote desktop triggers on a
tap) would each delete, add or move again once the field before is shown.

The message is data from the browser and is validated before any callback sees it
(FM-125): a malformed one, or a key not in the list, is dropped.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import panel as pn
import param

__all__ = ["KeyListener", "KeyPress"]


#: The keys whose default action the browser would take under the editor (a scroll).
_PREVENTED = ("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "PageUp", "PageDown")

_ESM = """
const PREVENTED = new Set(__PREVENTED__);

export function render({ model, el }) {
  el.style.display = "none";
  function onKey(event) {
    if (event.ctrlKey || event.altKey || event.metaKey) {
      return;
    }
    const origin = event.composedPath()[0];
    const typed = origin && (origin.isContentEditable || origin.tagName === "TEXTAREA"
      || (origin.tagName === "INPUT" && origin.type !== "checkbox")
      || (origin.tagName === "SELECT" && event.key.length !== 1));
    if (typed) {
      return;
    }
    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    if (!model.keys.includes(key)) {
      return;
    }
    if (PREVENTED.has(key) || (origin && origin.tagName === "SELECT")) {
      event.preventDefault();
    }
    if (event.repeat) {
      return;
    }
    model.send_msg({ key: key, shift: event.shiftKey });
  }
  document.addEventListener("keydown", onKey);
  model.on("remove", () => document.removeEventListener("keydown", onKey));
}
""".replace("__PREVENTED__", json.dumps(list(_PREVENTED)))


@dataclass(frozen=True, slots=True)
class KeyPress:
    """One key the browser sent: its name (letters in lower case) and whether ``Shift`` was held."""

    key: str
    shift: bool


class KeyListener(pn.custom.JSComponent):  # type: ignore[misc]
    """A hidden component that sends the keys of ``keys`` pressed on the page (m5 §36.2 D9)."""

    keys = param.List(default=[], item_type=str, doc="The keys it sends.")

    _esm: ClassVar[str] = _ESM

    def __init__(self, **params: Any) -> None:
        super().__init__(**params)
        self._callbacks: list[Callable[[KeyPress], None]] = []

    def on_key(self, callback: Callable[[KeyPress], None]) -> None:
        """Call ``callback`` with each key of the list the browser sends."""
        self._callbacks.append(callback)

    def _handle_msg(self, msg: Any) -> None:
        """A message from the browser: ``{"key": str, "shift": bool}``, a key of the list; anything else dropped (FM-125)."""
        press = _press(msg, self.keys)
        if press is None:
            return
        for callback in tuple(self._callbacks):
            callback(press)


def _press(msg: object, keys: list[str]) -> KeyPress | None:
    """``msg`` as a ``KeyPress`` when it is one of ``keys``, else ``None``."""
    if not isinstance(msg, Mapping):
        return None
    key = msg.get("key")
    shift = msg.get("shift")
    if not isinstance(key, str) or not isinstance(shift, bool) or key not in keys:
        return None
    return KeyPress(key=key, shift=shift)
