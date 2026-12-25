"""The tool's key listener: the keys of its list reach the callbacks, nothing else does (m5 §36.2 D9, FM-125)."""

from __future__ import annotations

from typing import Any

import pytest

from smc.ui.field_editor import EDIT_KEYS
from smc.ui.keys import KeyListener, KeyPress


def _listener() -> tuple[KeyListener, list[KeyPress]]:
    listener = KeyListener(keys=list(EDIT_KEYS))
    heard: list[KeyPress] = []
    listener.on_key(heard.append)
    return listener, heard


def test_a_key_of_the_list_reaches_the_callbacks() -> None:
    listener, heard = _listener()
    also: list[KeyPress] = []
    listener.on_key(also.append)

    listener._handle_msg({"key": "n", "shift": False})
    listener._handle_msg({"key": "ArrowLeft", "shift": True})
    # The cells' two keys (m5 §41 D4) are of the list the tool listens to.
    listener._handle_msg({"key": "c", "shift": False})
    listener._handle_msg({"key": "v", "shift": False})

    expected = [
        KeyPress("n", False),
        KeyPress("ArrowLeft", True),
        KeyPress("c", False),
        KeyPress("v", False),
    ]
    assert heard == expected
    assert also == expected


@pytest.mark.parametrize(
    "msg",
    [
        {"key": "q", "shift": False},  # not in the list
        {"key": "N", "shift": True},  # the browser sends letters in lower case
        {"key": " ", "shift": False},  # Space: a focused button takes it
        {"key": "Enter", "shift": False},
        {"key": "n"},
        {"key": "n", "shift": "yes"},
        {"key": 3, "shift": False},
        ["n", False],
        "n",
        None,
    ],
)
def test_a_key_not_in_the_list_and_a_malformed_message_are_dropped(msg: Any) -> None:
    listener, heard = _listener()

    listener._handle_msg(msg)

    assert heard == []


def test_the_browser_side_filters_typing_modifiers_and_removes_its_listener() -> None:
    esm = KeyListener._esm
    assert "composedPath()[0]" in esm
    assert "ctrlKey" in esm
    assert "altKey" in esm
    assert "metaKey" in esm
    assert "isContentEditable" in esm
    # The elements that keep their keys, and no others (timelapse §4.6 D68): a text field (an
    # input that is not a checkbox, a textarea) keeps every key, a focused select its named
    # keys only, and a focused checkbox or button none, which is what lets the arrows nudge
    # after the editor's step is picked from its buttons (m5 §39 D5) and `n` go to the server
    # after a click on a card's box.
    typed = esm.split("const typed = origin && (")[1].split(");")[0]
    assert 'origin.tagName === "TEXTAREA"' in typed
    assert 'origin.tagName === "INPUT" && origin.type !== "checkbox"' in typed
    assert 'origin.tagName === "SELECT" && event.key.length !== 1' in typed
    assert "BUTTON" not in typed
    assert 'model.on("remove"' in esm
    assert "removeEventListener" in esm
    # A held key sends once: its repeats are dropped after the scroll is prevented.
    assert esm.index("event.preventDefault()") < esm.index("if (event.repeat)")
    assert esm.index("if (event.repeat)") < esm.index("model.send_msg")
    # Only the scrolling keys lose their default action, and a letter taken from a select (its
    # typeahead would pick another option, for a plate of 384 wells rows N and P).
    assert '"PageDown"' in esm
    assert '"Escape"' not in esm.split("PREVENTED = new Set(")[1].split(")")[0]
    assert 'PREVENTED.has(key) || (origin && origin.tagName === "SELECT")' in esm
