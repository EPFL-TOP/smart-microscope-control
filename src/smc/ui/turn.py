"""Your turn, heard: the tab's title, two notes and a notification when smc stops working (m5 §40 D7).

One ``TurnNotice`` per view (FM-151), a hidden component placed in its layout as
``smc.ui.keys.KeyListener`` is. The server writes two things: ``page_title``, the chip's state as
the tab's title, at every draw, and ``turn``, ``[identity, title, body]``, at a turn only
(``smc.ui.tool_page``, D6). The browser does the rest, because only it can:

* a sound and the question for a notification's permission need the operator's gesture, so the
  first click on the page opens the audio and asks, when it was never asked; refused or not
  there, the title and the sound stay and nothing is said;
* two tabs of one page are one operator, so the sound and the notification are each claimed once
  per turn in ``localStorage``, under ``navigator.locks`` where the browser has them, and a tab
  that cannot play claims nothing. The claim is the browser's and not the server's: a closed
  tab's session lives on for a while on the server and would claim a sound nobody hears.

The page is served on ``localhost``, which is a secure context: ``Notification`` and
``navigator.locks`` are there (measured, m5 §40.1).
"""

from __future__ import annotations

from typing import ClassVar

import panel as pn
import param

__all__ = ["TurnNotice"]


_ESM = """
export function render({ model, el }) {
  el.style.display = "none";
  let audio = null;
  // A turn already there when the component is drawn is not a new one.
  let seen = model.turn[0] || "";

  function setTitle() {
    document.title = model.page_title;
  }

  function onFirstClick() {
    document.removeEventListener("click", onFirstClick, true);
    const Context = window.AudioContext || window.webkitAudioContext;
    if (Context) {
      try {
        audio = new Context();
        audio.resume().catch(() => {});
      } catch (error) {
        audio = null;
      }
    }
    if ("Notification" in window && Notification.permission === "default") {
      Promise.resolve(Notification.requestPermission()).catch(() => {});
    }
  }

  // One tab takes each of the sound and the notification for one turn: the identity is the same
  // in every tab, and the first to write it is the one that plays.
  function claim(kind, identity) {
    const key = `smc-turn-${kind}`;
    const take = () => {
      try {
        if (localStorage.getItem(key) === identity) {
          return false;
        }
        localStorage.setItem(key, identity);
      } catch (error) {
        return true;  // no storage: heard twice rather than not at all
      }
      return true;
    };
    if (navigator.locks) {
      return navigator.locks.request(key, async () => take());
    }
    return Promise.resolve(take());
  }

  // Two short notes, 660 then 880 Hz, 0.3 s in all, made here: no file.
  function chime() {
    const now = audio.currentTime;
    [660, 880].forEach((frequency, index) => {
      const start = now + index * 0.15;
      const tone = audio.createOscillator();
      const gain = audio.createGain();
      tone.frequency.value = frequency;
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(0.2, start + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.15);
      tone.connect(gain).connect(audio.destination);
      tone.start(start);
      tone.stop(start + 0.15);
    });
  }

  function onTurn() {
    const [identity, heading, body] = model.turn;
    if (!identity || identity === seen) {
      return;
    }
    seen = identity;
    if (audio && audio.state === "running") {
      claim("sound", identity).then((mine) => { if (mine) chime(); });
    }
    if ("Notification" in window && Notification.permission === "granted") {
      claim("notification", identity).then((mine) => {
        if (!mine) {
          return;
        }
        try {
          // One tag, so that a later one takes the place of the last; renotify, so that it
          // alerts again while the last is still there (the Notifications spec's default is not).
          new Notification(heading, { body: body, tag: "smc-turn", renotify: true });
        } catch (error) {
          // a browser that only notifies from a service worker: the title and the sound stay
        }
      });
    }
  }

  setTitle();
  model.on("page_title", setTitle);
  model.on("turn", onTurn);
  document.addEventListener("click", onFirstClick, true);
  model.on("remove", () => document.removeEventListener("click", onFirstClick, true));
}
"""


class TurnNotice(pn.custom.JSComponent):  # type: ignore[misc]
    """The browser's half of *your turn* (m5 §40 D7): the tab's title, the sound, the notification."""

    page_title = param.String(default="smc", doc="The tab's title.")
    turn = param.List(
        default=[],
        item_type=str,
        doc="``[]``, or ``[identity, title, body]`` of the latest turn.",
    )

    _esm: ClassVar[str] = _ESM
