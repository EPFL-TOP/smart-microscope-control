"""The browser's half of *your turn*, read from its ESM's text (m5 §40 D7, #1143).

The default suite opens no browser: that the sound plays once for two tabs is shown by a Playwright
probe of the develop session (its numbers are in the Report). These hold the order the ESM must
keep: claim before it plays, and nothing left listening when the component goes.
"""

from __future__ import annotations

import re

import pytest

from smc.ui.turn import TurnNotice


def test_the_component_holds_no_turn_until_one_is_written() -> None:
    notice = TurnNotice()

    assert notice.turn == []
    assert notice.page_title == "smc"
    # A turn is words for the browser: a list of text, nothing else (FM-125).
    with pytest.raises(TypeError):
        notice.turn = [1, 2, 3]


def test_the_browser_side_claims_before_it_plays_and_removes_its_listener() -> None:
    esm = TurnNotice._esm

    # One tab takes each: the claim is made, then the sound or the notification.
    assert esm.index('claim("sound", identity)') < esm.index("if (mine) chime()")
    assert esm.index('claim("notification", identity)') < esm.index("new Notification(")
    assert "localStorage.getItem(key) === identity" in esm
    assert "localStorage.setItem(key, identity)" in esm
    assert "navigator.locks.request(key" in esm
    # A tab that cannot play does not claim: the guards come before the claims.
    assert esm.index('audio.state === "running"') < esm.index('claim("sound"')
    assert esm.index('Notification.permission === "granted"') < esm.index(
        'claim("notification"'
    )
    # An identity seen is not heard again (a list rewritten fires the browser's event again).
    assert "identity === seen" in esm
    # The permission is asked only when it was never answered, at the first click.
    assert 'Notification.permission === "default"' in esm
    assert 'document.addEventListener("click", onFirstClick, true)' in esm
    assert 'model.on("remove"' in esm
    assert esm.index('model.on("remove"') < esm.rindex(
        'document.removeEventListener("click", onFirstClick, true)'
    )
    # The two notes, the one tag that makes a later notification take the place of the last,
    # which alerts again only when it is told to.
    assert "[660, 880]" in esm
    assert 'tag: "smc-turn", renotify: true' in esm
    assert "document.title = model.page_title" in esm
    # What the server writes is listened to, or nothing is heard and the title stays.
    assert 'model.on("turn", onTurn)' in esm
    assert 'model.on("page_title", setTitle)' in esm
    # A claim already made is refused: the second tab says no.
    assert re.search(r"getItem\(key\) === identity\) \{\s*return false;", esm)
