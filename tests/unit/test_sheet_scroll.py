"""The browser's half of the sheet's scroll, read from its ESM's text (timelapse §4.8, #1185).

The default suite opens no browser: that the current card is inside the box after a press is read
by ``/ui-check``'s ``tool-mark-keys``. These hold what the ESM must keep: it looks again until the
cards are built and still, it never scrolls the window under the mosaic, and it asks again at
each change of the two things the server writes.
"""

from __future__ import annotations

from smc.ui.sheet_scroll import SheetScroll, mark_card_class


def test_the_component_holds_no_card_until_one_is_written() -> None:
    scroll = SheetScroll()

    assert (scroll.box, scroll.target, scroll.presses) == ("", "", 0)
    assert mark_card_class("B2_1") == "smc-mark-B2_1"


def test_the_browser_side_places_the_card_once_its_box_is_still_and_scrolls_no_window() -> (
    None
):
    esm = SheetScroll._esm

    # What the server writes is listened to, and the first ask is made when it is drawn.
    assert 'model.on("target", ask)' in esm
    assert 'model.on("presses", ask)' in esm
    assert "\n  ask();" in esm
    # Hidden: it takes no room in the layout.
    assert 'el.style.display = "none"' in esm
    # A later ask cancels an earlier one, and so does the component's removal.
    assert 'model.on("remove", cancel)' in esm
    assert "clearTimeout(timer)" in esm
    assert esm.index("function ask()") < esm.index("cancel();\n    const target")
    # Nothing to do with no current card.
    assert "if (!target) {\n      return;\n    }" in esm
    # The cards are built asynchronously: the box is found through the shadow roots, looked at
    # every 50 ms at most 60 times, until the card has a height and reads the same twice.
    assert "shadowRoot" in esm
    assert "setTimeout(look, 50)" in esm
    assert "tries < 60" in esm
    assert "card.height > 0" in esm
    assert "every((value, i) => value === last[i])" in esm
    # Once built and still, the card is placed, once.
    assert "place(box, card, frame);\n          return;" in esm
    # The box scrolls, never the window: scrollIntoView would move the mosaic too. Down when the
    # card is under the part the window shows, up when it is over it.
    assert (
        "if (card.bottom > bottom) {\n"
        "      box.scrollTop += Math.min(card.bottom - bottom, card.top - top);" in esm
    )
    assert "} else if (card.top < top) {\n      box.scrollTop += card.top - top;" in esm
    assert "scrollIntoView" not in esm
    assert "window.scroll" not in esm
    assert "window.innerHeight" in esm
