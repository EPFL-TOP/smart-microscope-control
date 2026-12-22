"""The page's text pane: what a browser is sent for a text, and that every pane of the page is one (FM-271, #657).

Panel builds a ``pn.pane.Str`` as ``'<pre>' + str(obj) + '</pre>'`` and the browser parses it,
so a ``<b>`` in a text is an element, ``from_run_doc=<its run document>`` loses its words and an
``<img src=x onerror=...>`` is live (read in Chromium, #625; the one-off look of #657 on the
served page: ``The last calibration failed: ... (nothing moves) BOLD``, three elements in the
``<pre>`` and the ``onerror`` run). That is Panel 1.9.5, 1.10.0 and 1.11.1; Panel 1.9.6, 1.10.2
and 1.11.2 escape the text themselves (a security release, GHSA-fwj9-wv8q-h7x9), and a page
that escaped it as well showed ``&lt;b&gt;`` to the operator (#740). ``TextPane`` escapes the
text where Panel builds the ``<pre>`` **when Panel's ``Str`` does not**, which it measures,
and every test here reads what the browser is sent through ``browser_text``
(``tests/conftest.py``): the Bokeh model of the pane, unescaped once and parsed, never the
pane's type and never ``.object``, which keeps the raw text. The fixture ``panels_str_escapes``
runs a test under both behaviours of ``Str`` on whichever Panel is installed.

``_transform_object`` is a private method of Panel's ``Str``. The render path was measured at
the Bokeh model on Panel 1.9.5, 1.9.6 (what a py3.10 resolve of ``panel>=1.9,<2`` installs),
1.10.0, 1.10.1, 1.10.2, 1.11.0, 1.11.1 and 1.11.2, this module and the page's tests that read
``browser_text`` on each; a browser was looked at on 1.10.0 and 1.11.2 (Chromium 1255, #740)
and on 1.11.1 (Chromium 159). A Panel that renames the
method fails ``test_a_text_pane_needs_the_method_of_panels_str_it_overrides`` first, with its
version in the message.

Panel's warnings are errors here (FM-147).
"""

from __future__ import annotations

import ast
import html
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from bokeh.document import Document

import smc.ui
from smc.ui.plate_page import (
    _STR_PROBE,
    TextPane,
    _panel_escapes_str,
    _str_sends,
    _wrapped_text,
)

pytestmark = pytest.mark.filterwarnings(
    "error::DeprecationWarning", "error::PendingDeprecationWarning"
)

UI_FOLDER = Path(smc.ui.__file__).parent

#: Texts the page can be handed: a stand's label, a tool's words with a placeholder, a path.
TEXTS = [
    pytest.param("<b>x</b><img src=x onerror=alert(1)>", id="element-and-onerror"),
    pytest.param(
        "reuse that calibration with from_run_doc=<its run document> (nothing moves)",
        id="placeholder-in-angle-brackets",
    ),
    pytest.param("a & b \"q\" 'q' > 3 < 4", id="ampersand-quotes-and-comparison"),
    # A text that already looks escaped is shown as itself, not unescaped on the way.
    pytest.param("&amp; &lt;b&gt; &#60;", id="already-looks-escaped"),
    pytest.param("</pre><script>alert(1)</script>", id="closes-the-pre"),
    pytest.param("<!-- c -->", id="comment"),
    pytest.param("line one\nline two  indented", id="lines-and-spaces"),
    pytest.param(
        "Objective: 40\N{MULTIPLICATION SIGN} \N{MICRO SIGN}m", id="non-ascii"
    ),
]


@pytest.mark.parametrize("text", TEXTS)
def test_a_text_pane_sends_the_browser_one_pre_element_whatever_the_text_holds(
    text: str, browser_text: Callable[[Any], str]
) -> None:
    """The text is the reader's text, at construction and after an update; ``.object`` stays raw."""
    pane = TextPane(text)
    assert browser_text(pane) == text
    assert pane.object == text

    pane.object = "first"
    assert browser_text(pane) == "first"
    pane.object = text
    assert browser_text(pane) == text
    assert pane.object == text


def _fake_str_with(
    treat: Callable[[str], str],
) -> Callable[[Any, Any], dict[str, Any]]:
    """``Str._transform_object`` with ``treat`` for what Panel does to the text between the ``<pre>`` tags.

    Written from Panel's source: the ``<pre>`` wrapper, the text treated, and the transport
    escape of the whole. ``Str`` of 1.10 and later also keeps ``_raw_html`` for its streaming
    reads: nothing here reads it.
    """

    def transform(self: Any, obj: Any) -> dict[str, Any]:
        if obj is None or (isinstance(obj, str) and obj == ""):
            text = "<pre> </pre>"
        else:
            text = "<pre>" + treat(str(obj)) + "</pre>"
        return {"object": html.escape(text)}

    return transform


def _fake_str_transform(escaping: bool) -> Callable[[Any, Any], dict[str, Any]]:
    """``Str._transform_object`` as Panel 1.9.6, 1.10.2 and 1.11.2 write it (``escaping``) and as the other releases do."""
    return _fake_str_with(html.escape if escaping else (lambda body: body))


def _escapes_all_but(kept: str) -> Callable[[str], str]:
    """``html.escape`` of the five characters, but for ``kept``: an escape that is neither raw nor Panel's."""
    entities = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;"}

    def treat(body: str) -> str:
        for char, entity in entities.items():  # `&` first, as html.escape does
            if char != kept:
                body = body.replace(char, entity)
        return body

    return treat


#: Ways a Panel's ``Str`` could treat its text that are neither the text as it is nor
#: ``html.escape``'s: a character it forgets, or tags it takes out. ``as_typed`` is whether the
#: page's own escape, made first, still reads as the text typed after the Panel has treated it
#: (the Panel's treatment leaves an escaped text alone); where it is not, entities show, the
#: safe side that ``_panel_escapes_str`` documents.
THIRD_SHAPES = [
    pytest.param(_escapes_all_but("<"), False, id="forgets-the-opening-bracket"),
    pytest.param(_escapes_all_but(">"), False, id="forgets-the-closing-bracket"),
    pytest.param(_escapes_all_but("&"), True, id="forgets-the-ampersand"),
    pytest.param(_escapes_all_but('"'), False, id="forgets-the-double-quote"),
    pytest.param(_escapes_all_but("'"), False, id="forgets-the-single-quote"),
    pytest.param(
        lambda body: re.sub(r"<[^>]*>", "", body), True, id="takes-the-tags-out"
    ),
]


@pytest.fixture(
    params=[False, True],
    ids=["panels-str-leaves-the-text", "panels-str-escapes-the-text"],
)
def panels_str_escapes(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> bool:
    """Both behaviours of Panel's ``Str`` on any one installed Panel (#740): a test that uses it runs twice.

    The two behaviours are two ranges of releases, with the unpatched ones still allowed by
    ``panel>=1.9,<2``, and a venv holds one release. The method is replaced on the class, as
    Panel defines it there, and put back when the test ends.
    """
    escapes: bool = request.param
    monkeypatch.setattr(pn.pane.Str, "_transform_object", _fake_str_transform(escapes))
    return escapes


@pytest.mark.parametrize("text", TEXTS)
def test_a_text_pane_escapes_once_whether_or_not_panels_str_does(
    text: str, panels_str_escapes: bool, browser_text: Callable[[Any], str]
) -> None:
    """A text escaped twice shows ``&lt;b&gt;`` to the operator, and one escaped never runs (Panel 1.11.2, #740).

    Read in Chromium on 1.11.2: ``note: &lt;b&gt;[red]x&lt;/b&gt;``. The text is the reader's
    text under both behaviours of ``Str``, at construction and after an update.
    """
    pane = TextPane(text)
    assert browser_text(pane) == text
    assert pane.object == text

    pane.object = "first"
    assert browser_text(pane) == "first"
    pane.object = text
    assert browser_text(pane) == text


def test_a_text_pane_for_nothing_and_for_an_object_is_right_whether_or_not_panels_str_escapes(
    panels_str_escapes: bool, browser_text: Callable[[Any], str]
) -> None:
    """The blank ``<pre> </pre>`` and ``str(obj)`` hold under both behaviours of ``Str``."""
    assert browser_text(TextPane(None)) == " "
    assert browser_text(TextPane("")) == " "
    assert browser_text(TextPane(_Repr())) == "<b>x</b> & <its run document>"
    pane = TextPane("some text")
    pane.object = 3.5
    assert browser_text(pane) == "3.5"


def test_the_page_asks_the_method_it_is_given_whether_panels_str_escapes(
    panels_str_escapes: bool,
) -> None:
    """The answer follows the installed ``Str``, whichever one it is: it is never cached across a replaced method."""
    assert _panel_escapes_str() is panels_str_escapes


def test_panels_own_str_escapes_in_a_way_the_page_knows() -> None:
    """The installed Panel's ``Str`` sends the probe raw or escaped by ``html.escape``, nothing in between.

    A third shape (some characters only) is answered ``False``, so the page escapes again and
    shows entities for the others: this test is what says so, with the version.
    """
    sent = _str_sends(pn.pane.Str._transform_object)
    raw = "<pre>" + _STR_PROBE + "</pre>"
    escaped = "<pre>" + html.escape(_STR_PROBE) + "</pre>"
    assert sent in (raw, escaped), (
        f"Panel {pn.__version__}'s Str sends {sent!r} for {_STR_PROBE!r}: neither the "
        f"text as it is nor html.escape's (FM-283)"
    )
    assert _panel_escapes_str() is (sent == escaped)


@pytest.mark.parametrize(("treat", "as_typed"), THIRD_SHAPES)
def test_a_str_that_treats_its_text_in_a_way_the_page_does_not_know_is_not_taken_for_one_that_escapes(
    treat: Callable[[str], str],
    as_typed: bool,
    monkeypatch: pytest.MonkeyPatch,
    browser_text: Callable[[Any], str],
) -> None:
    """Only ``html.escape``'s own shape is taken for an escape: the probe holds the five characters, one by one.

    A Panel that forgot one character, or took the tags out, taken for an escaping one would
    leave that character live in a text of the stand's. Answered ``False``, the page escapes
    first and the pane is one ``pre`` with no element whatever the Panel does after it: the
    text as typed where its treatment leaves an escaped text alone, entities where it does
    not (``as_typed`` says which). Each of the five characters has its own Panel here, so a
    probe that leaves one out is found by the Panel that forgets exactly that one.
    """
    monkeypatch.setattr(pn.pane.Str, "_transform_object", _fake_str_with(treat))
    assert _panel_escapes_str() is False

    text = "<b>x</b><img src=x onerror=alert(1)> a & b \"q\" 'q'"
    shown = browser_text(TextPane(text))  # one `pre` and no element, or it raises
    if as_typed:
        assert shown == text


@pytest.mark.parametrize("blank", ["", None])
def test_a_text_pane_for_no_text_sends_panels_blank_pre(
    blank: str | None, browser_text: Callable[[Any], str]
) -> None:
    """Panel's ``<pre> </pre>`` keeps the blank line's height; nothing is escaped into it."""
    assert browser_text(TextPane(blank)) == " "
    pane = TextPane("some text")
    pane.object = blank
    assert browser_text(pane) == " "


class _Repr:
    """An object whose ``str`` holds markup: Panel's ``Str`` shows the text of any object."""

    def __str__(self) -> str:
        return "<b>x</b> & <its run document>"


def test_a_text_pane_escapes_the_text_of_an_object_that_is_not_a_string(
    browser_text: Callable[[Any], str],
) -> None:
    """``Str`` shows ``str(obj)``; an escape of strings only would leave an object's ``<...>`` live."""
    pane = TextPane(_Repr())
    assert browser_text(pane) == "<b>x</b> & <its run document>"
    pane.object = 3.5
    assert browser_text(pane) == "3.5"


@pytest.mark.parametrize("text", [None, "", "plain", "\\(x\\) and \\(y\\)", "$$a<b$$"])
def test_a_text_pane_leaves_no_text_to_the_browsers_math_renderer(
    text: str | None,
) -> None:
    """Bokeh's text models hand their text to MathJax unless ``disable_math`` is set (#657, Chromium 159).

    Panel's ``Str`` never sets it, and with MathJax loaded (the CDN, when the PC is online) a
    Windows path with ``\\(x)\\`` and a later ``\\)`` lost the words between them
    (``folder C:\\data\\(x)\\ and \\(y\\) end`` showed as ``folder C:\\data end``), a ``$$``
    pair was set as a formula and ``\\[z\\]`` vanished: the defect of #625 again, through the
    renderer and not the parser. The property is read from the model the browser is sent: on a
    clone, and on the live pane's own model through an update.
    """
    assert TextPane(text).clone().get_root(Document()).disable_math is True
    pane = TextPane("first")
    model = pane.get_root(Document())
    pane.object = text
    assert model.disable_math is True
    pane.object = "second"
    assert model.disable_math is True


@pytest.mark.parametrize("text", ["plain text 40x", "two\nlines", "", None])
def test_a_text_pane_sends_what_panels_str_sends_for_a_text_with_nothing_to_escape(
    text: str | None,
) -> None:
    """Panel's ``<pre>`` wrapper and its own transport escape are kept, not rebuilt."""

    def sent(pane: Any) -> str:
        return str(pane.clone().get_root(Document()).text)

    assert sent(TextPane(text)) == sent(pn.pane.Str(text))


def test_a_text_pane_is_never_chosen_by_panel_for_an_object_nobody_claims() -> None:
    """A subclass with ``Str``'s priority would take ``pn.panel(obj)`` from ``Str`` (equal priorities go to the newest).

    ``priority = -1`` keeps ``Str`` in front, and a text given to ``pn.panel`` is still Markdown.
    """
    assert type(pn.panel(object())) is pn.pane.Str
    assert type(pn.panel("text")) is pn.pane.Markdown


def test_a_text_pane_needs_the_method_of_panels_str_it_overrides() -> None:
    """The escape is in a private method of Panel: a Panel that renames it must fail here, naming itself."""
    assert hasattr(pn.pane.Str, "_transform_object"), (
        f"Panel {pn.__version__} has no pn.pane.Str._transform_object: TextPane would "
        "escape nothing (FM-271)"
    )
    assert "_transform_object" in vars(TextPane)
    for measured in (
        "1.9.5",
        "1.9.6",
        "1.10.0",
        "1.10.1",
        "1.10.2",
        "1.11.0",
        "1.11.1",
        "1.11.2",
    ):
        assert measured in (__doc__ or "")


def test_browser_text_refuses_a_pane_that_holds_markup(
    browser_text: Callable[[Any], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The helper can fail: a pane that is not text gives its elements, whatever Panel does with a ``Str``.

    The ``Str`` case is a ``Str`` that leaves its text as it is, which Panel's own is not on
    1.9.6, 1.10.2 and 1.11.2 (#740): the method is replaced for it, so that the case is the
    same on every Panel.
    """
    with pytest.raises(AssertionError, match="div"):
        browser_text(pn.pane.HTML("<div>x</div>"))
    with monkeypatch.context() as leaking:  # its own undo: the fixtures' patches stay
        leaking.setattr(pn.pane.Str, "_transform_object", _fake_str_transform(False))
        with pytest.raises(AssertionError, match="img"):
            browser_text(pn.pane.Str("<img src=x onerror=1>"))
    # One `pre` is not enough: a comment hides its words from the reader, and a declaration
    # or a processing instruction is markup too.
    with pytest.raises(AssertionError, match="comment"):
        browser_text(pn.pane.HTML("<pre><!-- hidden -->x</pre>"))
    with pytest.raises(AssertionError, match="processing instruction"):
        browser_text(pn.pane.HTML("<pre><?php x ?>x</pre>"))
    with pytest.raises(AssertionError, match="declaration"):
        browser_text(pn.pane.HTML("<pre><!DOCTYPE html>x</pre>"))


def test_a_wrapped_text_is_a_text_pane() -> None:
    """The one helper that makes 91 of the page's panes makes the escaping kind."""
    assert type(_wrapped_text("a <b> text")) is TextPane


def _dotted(node: ast.AST) -> str | None:
    """``a.b.c`` for a chain of attributes on a name, else ``None``."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id, *reversed(parts)])
    return None


def _pane_uses(tree: ast.AST) -> list[tuple[str, ast.AST | None]]:
    """Every use of ``pn.pane`` in ``tree``, as its whole dotted name and the node that holds it.

    A call, a base class, a bare ``pn.pane`` kept in a variable and ``pn.pane.markup.Str`` are
    all one entry each, whatever they are then used for.
    """
    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    uses: list[tuple[str, ast.AST | None]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        parent = parents.get(node)
        if isinstance(parent, ast.Attribute) and parent.value is node:
            continue  # not the outermost attribute of its chain
        dotted = _dotted(node)
        if dotted is not None and dotted.startswith("pn.pane"):
            uses.append((dotted, parent))
    return uses


def test_the_page_builds_its_panes_from_text_pane_bokeh_and_the_one_html_pane() -> None:
    """A ``Str`` built anywhere in the UI package would leak: only the figures and the file links are not text.

    ``plate_page.py`` imports Panel (as ``pn``); what it takes from ``pn.pane`` is exactly
    ``files_text`` (the one HTML pane, m5 §17.12 D21, whose every text ``files_html`` escapes)
    and ``Str`` as the base class of ``TextPane``, and ``Str._transform_object`` read as a value
    (``_panel_escapes_str`` asks it what Panel's ``Str`` sends: it builds no pane).
    ``image_view.py`` (m5 §24.3, #631) and
    ``plate_map.py`` (m5 §24.5, #680) are the two other modules that import Panel, and what each
    takes is its own Bokeh figure: neither builds a text pane (a box's text and the map's labels
    are canvas text, FM-139). ``tool_page.py`` (m5 §30, #782) builds four HTML panes, its
    links (the bench's, the ended screen's and the NIS list's), each from a constant or from
    ``files_html``, and the rail's (m5 §38 D2, #1072: a ``<span>`` for each step and the words,
    each text through ``html.escape``), and one PNG pane a card (a crop of a well's picture,
    #1068), and every one of its lines is a ``TextPane``. Any other use of
    ``pn.pane`` (a variable, ``getattr``, ``pn.pane.markup``) is a different list, no module of
    the package imports a Panel name another way (``from panel.pane import Str``, ``import panel
    as p``), ``Str`` is not a name anywhere else, and none builds a ``StaticText`` widget (Panel
    renders that one's value as HTML too).
    """
    modules = sorted(UI_FOLDER.glob("*.py"))
    assert UI_FOLDER / "plate_page.py" in modules
    assert UI_FOLDER / "image_view.py" in modules
    assert UI_FOLDER / "plate_map.py" in modules
    assert UI_FOLDER / "tool_page.py" in modules
    allowed = {
        # `pn.pane.Str._transform_object` is the one read of Panel's `Str` that builds no pane:
        # `_panel_escapes_str` asks that method what it sends (FM-283, #740).
        "plate_page.py": [
            "pn.pane.HTML",
            "pn.pane.Str",
            "pn.pane.Str._transform_object",
        ],
        "image_view.py": ["pn.pane.Bokeh"],
        "plate_map.py": ["pn.pane.Bokeh"],
        # The operator's tool (m5 §30, #782): its lines are ``TextPane``s, and its HTML panes
        # are its three links, built from a constant and from ``files_html`` (FM-271), and the
        # rail (m5 §38 D2, #1072), whose words go through ``html.escape`` (a test holds it). The
        # one PNG pane is a card's thumbnail (timelapse §4.4 D53, #1068): bytes of a picture cut
        # from the well's own, no text.
        "tool_page.py": [
            "pn.pane.HTML",
            "pn.pane.HTML",
            "pn.pane.HTML",
            "pn.pane.HTML",
            "pn.pane.PNG",
        ],
    }
    for module in modules:
        source = module.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(module))
        uses = _pane_uses(tree)
        if module.name in allowed:
            assert sorted(name for name, _ in uses) == allowed[module.name], (
                f"{module.name} uses pn.pane as {[name for name, _ in uses]}: a text goes "
                "in TextPane, which escapes it (FM-271)"
            )
        else:
            assert not uses, f"{module.name} uses {[name for name, _ in uses]}"
        if module.name == "plate_page.py":
            (base,) = [parent for name, parent in uses if name == "pn.pane.Str"]
            assert isinstance(base, ast.ClassDef)
            assert base.name == "TextPane"
        panel_imports = [
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
            if alias.name.split(".")[0] == "panel" and alias.asname != "pn"
        ]
        panel_imports += [
            node.module or ""
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and (node.module or "").split(".")[0] == "panel"
        ]
        assert not panel_imports, f"{module.name} imports {panel_imports}"
        spelled = [
            node
            for node in ast.walk(tree)
            if (isinstance(node, ast.Name) and node.id == "Str")
            or (isinstance(node, ast.Constant) and node.value == "Str")
        ]
        assert not spelled, f"{module.name} names Str on line {spelled[0].lineno}"
        assert "StaticText" not in source, f"{module.name} builds a StaticText"
