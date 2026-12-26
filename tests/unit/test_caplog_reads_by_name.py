"""No test reads every record of ``caplog`` for an exact or a positional claim (FM-359, #1083).

``caplog.messages`` and ``caplog.records`` hold the records of every logger of the phase
being run, and the root sits at DEBUG once a core was opened in the process: a line of
another test's server or of a library falls into a list that a test compares whole, or
reads at ``[0]`` or ``[-1]``, now and then. Two tests failed on a nightly because of it
(#1053, #1083) with the code right. The reads that a stray record cannot change are left:
a membership (``"x" in caplog.messages``), an iteration that filters
(``[m for m in caplog.messages if m.startswith(...)]``), the relative order of two known
lines (``caplog.messages.index(a) < caplog.messages.index(b)``) and an ``assert``'s message.

Two shapes are found. A **direct read** (``caplog.messages == [...]``, ``[0]``, ``len(...)``, an
unpacking). And a **comprehension over the records that picks no line** and whose result is
**kept** (#1157). A condition picks a line when it reads the logger's name or the line's text:
a level does not, since a library's warning is a warning (``[r for r in caplog.records if
r.levelno >= logging.WARNING] == []`` fails on one). Kept is compared, indexed, counted,
unpacked, tested for being empty, given to ``all``, ``sum``, ``next``, ``list``, ``tuple``,
``set``, ``frozenset``, ``sorted`` or a negated ``any``, assigned or returned; a membership and
an ``any`` that is not negated are left. ``any`` and ``sum`` ask their question of the element,
so a name or a text read there picks a line too. The scan does not follow a name to its uses, so
a list that is kept for a membership only is reported too. A ``for`` loop, and a helper that
returns ``caplog`` itself, are not seen.
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
ATTRIBUTES = ("messages", "records", "record_tuples")

#: ``"<path under tests/>::<the statement's source>"`` to the reason a read is left as it
#: is. Empty: every read of #1083's and #1157's lists was converted (``tests/log_lines.py``).
EXEMPT: dict[str, str] = {}

#: What tells one line from another in a condition: the logger's name, or the text.
LINE_TELLS = ("name", "getMessage", "message", "msg")


def _is_read(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr in ATTRIBUTES
        and isinstance(node.value, ast.Name)
        and node.value.id == "caplog"
    )


def _used_exactly(node: ast.AST, parent: ast.AST) -> bool:
    """Whether a list is compared whole, indexed, counted, unpacked or tested for being empty."""
    if isinstance(parent, ast.Compare):
        return not all(isinstance(op, (ast.In, ast.NotIn)) for op in parent.ops)
    return (
        (isinstance(parent, ast.Subscript) and parent.value is node)
        or (
            isinstance(parent, ast.Call)
            and isinstance(parent.func, ast.Name)
            and parent.func.id == "len"
        )
        or (isinstance(parent, ast.Assign) and isinstance(parent.targets[0], ast.List))
        or (isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not))
        or (isinstance(parent, ast.Assert) and parent.test is node)
    )


def _picks_a_line(
    node: ast.ListComp | ast.SetComp | ast.GeneratorExp, *, element: bool
) -> bool:
    """Whether a condition of the comprehension reads a line's logger name or its text.

    With ``element``, what the comprehension gives is read too: the question of ``any`` and
    of ``sum`` is there.
    """
    # Over ``caplog.messages`` the loop's name is the text itself.
    text: set[str] = set()
    asked: list[ast.expr] = [node.elt] if element else []
    for generator in node.generators:
        if ast.unparse(generator.iter) == "caplog.messages":
            text |= {
                n.id for n in ast.walk(generator.target) if isinstance(n, ast.Name)
            }
        asked.extend(generator.ifs)
    return any(
        (isinstance(part, ast.Attribute) and part.attr in LINE_TELLS)
        or (isinstance(part, ast.Name) and part.id in text)
        for expression in asked
        for part in ast.walk(expression)
    )


def _called(node: ast.AST) -> str:
    """The name of the function a call is made of (``""``: not a call of a plain name)."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id
    return ""


def _kept(node: ast.AST, parent: ast.AST, above: ast.AST) -> bool:
    """Whether what a comprehension gives is used so that a stray line changes the verdict."""
    if _called(parent) == "any":
        return isinstance(above, ast.UnaryOp) and isinstance(above.op, ast.Not)
    if _used_exactly(node, parent):
        return True
    if isinstance(parent, (ast.Assign, ast.AnnAssign, ast.Return)):
        return True
    if isinstance(parent, ast.Attribute):
        return parent.attr == "count"
    return _called(parent) in (
        "all",
        "frozenset",
        "list",
        "next",
        "set",
        "sorted",
        "sum",
        "tuple",
    )


def unnamed_reads(source: str) -> list[tuple[int, str]]:
    """The ``(line, source)`` of every read of ``caplog`` that a stray record can change."""
    tree = ast.parse(source)
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        # A comprehension over the records that picks no line, and whose result is kept.
        if (
            isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp))
            and any(_is_read(g.iter) for g in node.generators)
            and _kept(node, parents[id(node)], parents[id(parents[id(node)])])
            and not _picks_a_line(
                node, element=_called(parents[id(node)]) in ("any", "sum")
            )
        ):
            found.append((node.lineno, ast.unparse(parents[id(node)])))
            continue
        if not _is_read(node):
            continue
        parent = parents[id(node)]
        # Iterated: the loop picks the lines it means, and a comprehension is judged above.
        if isinstance(parent, (ast.comprehension, ast.For)) and parent.iter is node:
            continue
        # A membership: a stray line is not the one looked for.
        if (
            isinstance(parent, ast.Compare)
            and node in parent.comparators
            and all(isinstance(op, (ast.In, ast.NotIn)) for op in parent.ops)
        ):
            continue
        # The place of a known line: strays move it, never its order against another.
        if isinstance(parent, ast.Attribute) and parent.attr == "index":
            continue
        # The text a failed assertion prints.
        if isinstance(parent, ast.Assert) and parent.msg is node:
            continue
        found.append((node.lineno, ast.unparse(parent)))
    return sorted(found)


def unnamed_in(root: Path, exempt: dict[str, str]) -> tuple[list[str], list[str]]:
    """The reads under ``root`` that nothing exempts (``path:line: source``), and the exemptions that match no read."""
    unnamed: list[str] = []
    seen: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        for line, text in unnamed_reads(path.read_text(encoding="utf-8")):
            key = f"{relative}::{text}"
            seen.add(key)
            if key not in exempt:
                unnamed.append(f"tests/{relative}:{line}: {text}")
    return unnamed, sorted(set(exempt) - seen)


def test_the_scan_finds_each_shape_it_claims_to() -> None:
    shapes = {
        "a whole comparison": "assert caplog.messages == ['a']",
        "a comparison with nothing": "assert caplog.records == []",
        "the first line": "assert caplog.messages[0] == 'a'",
        "the last line": "assert caplog.messages[-1] == 'a'",
        "a slice": "assert caplog.messages[:4] == ['a']",
        "a count": "assert len(caplog.records) == 2",
        "a count of one line": "assert caplog.messages.count('a') == 1",
        "an unpacking": "[warning] = caplog.records",
        "a truth value": "assert not caplog.records",
        "a bare assertion": "assert caplog.records",
        "the tuples": "assert caplog.record_tuples == []",
        "a list made of it": "lines = list(caplog.messages)",
        "a comprehension with no filter, compared": (
            "assert [r.getMessage() for r in caplog.records] == ['a']"
        ),
        "a comprehension with no filter, compared with nothing": (
            "assert [r.levelname for r in caplog.records] == []"
        ),
        "a comprehension with no filter, indexed": "x = [r for r in caplog.records][0]",
        "a comprehension with no filter, unpacked": "[one] = [r for r in caplog.records]",
        "a comprehension with no filter, counted": "assert len([r for r in caplog.records]) == 1",
        "a comprehension with no filter, assigned": "lines = [r.name for r in caplog.records]",
        "a comprehension filtered by level, compared": (
            "assert [r for r in caplog.records if r.levelno == 30] == []"
        ),
        "a comprehension filtered by level, tested for being empty": (
            "assert not [r for r in caplog.records if r.levelno >= 30]"
        ),
        "a comprehension filtered by level, unpacked": (
            "[one] = [r for r in caplog.records if r.levelname == 'ERROR']"
        ),
        "a comprehension filtered by level, assigned": (
            "said = [r.getMessage() for r in caplog.records if r.levelno >= 30]"
        ),
        "a comprehension filtered by level, returned": (
            "def said(caplog):\n    return [r for r in caplog.records if r.levelno == 30]"
        ),
        "a count in a comprehension": (
            "assert [r.exc_info is not None for r in caplog.records].count(True) == 2"
        ),
        "a claim about every record": "assert all(r.exc_info is None for r in caplog.records)",
        "the first of the records at a level": (
            "first = next(r for r in caplog.records if r.levelno == 30)"
        ),
        "the records at a level, sorted": (
            "assert sorted(r.name for r in caplog.records if r.levelno == 30) == []"
        ),
        "a comprehension filtered by something else than the line": (
            "assert not [a for r in caplog.records for a in r.args if isinstance(a, int)]"
        ),
        "a comprehension at a level, a bare assertion": (
            "assert [r for r in caplog.records if r.levelno == 30]"
        ),
        "a comprehension at a level, assigned with its type": (
            "x: list[int] = [r.levelno for r in caplog.records if r.levelno == 30]"
        ),
        "the records at a level, made a list": (
            "assert list(r.levelno for r in caplog.records if r.levelno == 30)"
        ),
        "the records at a level, made a tuple": (
            "assert tuple(r.levelno for r in caplog.records if r.levelno == 30)"
        ),
        "a set of names": "assert {r.name for r in caplog.records} == {'a'}",
        "a set of levels": (
            "assert {r.levelname for r in caplog.records if r.levelno >= 30} == set()"
        ),
        "a set made of the levels": "assert set(r.levelno for r in caplog.records) == {20}",
        "a set frozen": "assert frozenset(r.levelno for r in caplog.records) == {20}",
        "no record at a level": "assert not any(r.levelno >= 30 for r in caplog.records)",
        "a count of the records at a level": (
            "assert sum(1 for r in caplog.records if r.levelno >= 30) == 0"
        ),
    }
    for name, source in shapes.items():
        assert len(unnamed_reads(source)) == 1, name


def test_the_scan_leaves_the_reads_that_a_stray_record_cannot_change() -> None:
    left = {
        "a membership": "assert 'a' in caplog.messages",
        "a missing line": "assert 'a' not in caplog.messages",
        "a comprehension": "x = [m for m in caplog.messages if m.startswith('a')]",
        "a comprehension filtered by name": (
            "assert [r.getMessage() for r in caplog.records if r.name == 'x'] == ['a']"
        ),
        "a membership over the records at a level": (
            "assert 'a' in [r.getMessage() for r in caplog.records if r.levelno == 30]"
        ),
        "a comprehension over the messages filtered by their text": (
            "x = [m for m in caplog.messages if m in ('a', 'b')]"
        ),
        "any record at a level": "assert any(r.levelno == 30 for r in caplog.records)",
        "a generator": "assert any('a' in m for m in caplog.messages)",
        "a loop": "for record in caplog.records:\n    print(record)",
        "an order": "assert caplog.messages.index('a') < caplog.messages.index('b')",
        "an assert's message": "assert x, caplog.messages",
        "a read by name": "assert said(caplog, 'smc.hardware') == ['a']",
        "a comprehension over a read by name": (
            "assert [r.name for r in records_of(caplog, 'smc')] == ['a']"
        ),
        "a membership in a set": "assert 'a' in {r.name for r in caplog.records}",
        "a membership in a comprehension": "assert 'a' in [m for m in caplog.messages]",
        "a comprehension filtered by getMessage": (
            "x = [r for r in caplog.records if r.getMessage() == 'a']"
        ),
        "a comprehension filtered by message": (
            "x = [r for r in caplog.records if r.message == 'a']"
        ),
        "a comprehension filtered by msg": "x = [r for r in caplog.records if r.msg == 'a']",
        "no line of a text": "assert not any('a' in m for m in caplog.messages)",
        "no record of a logger at a level": (
            "assert not any(r.name == 'x' and r.levelno >= 30 for r in caplog.records)"
        ),
        "a count of one logger's records": (
            "assert sum(r.name == 'x' for r in caplog.records) == 0"
        ),
        "another object": "assert other.messages == ['a']",
    }
    for name, source in left.items():
        assert unnamed_reads(source) == [], name


def test_the_scan_names_the_line_and_the_statement() -> None:
    source = "x = 1\nassert caplog.messages[-1] == 'a'\n"
    assert unnamed_reads(source) == [(2, "caplog.messages[-1]")]


def test_a_read_that_is_exempt_is_not_reported_and_a_stale_exemption_is(
    tmp_path: Path,
) -> None:
    (tmp_path / "unit").mkdir()
    (tmp_path / "unit" / "test_a.py").write_text(
        "def test_a(caplog):\n    assert caplog.messages == ['a']\n", encoding="utf-8"
    )
    key = "unit/test_a.py::caplog.messages == ['a']"
    assert unnamed_in(tmp_path, {}) == (
        ["tests/unit/test_a.py:2: caplog.messages == ['a']"],
        [],
    )
    assert unnamed_in(tmp_path, {key: "a reason"}) == ([], [])
    assert unnamed_in(tmp_path, {key: "a reason", "unit/test_gone.py::x": "stale"}) == (
        [],
        ["unit/test_gone.py::x"],
    )


def test_the_directory_scan_reaches_the_subfolders_of_tests() -> None:
    # Fifteen of the modules this scan protects are under tests/unit/: a scan of the top
    # folder only would pass every time.
    assert (TESTS / "unit" / "test_refused_stop.py").is_file()
    unnamed, _ = unnamed_in(TESTS, EXEMPT)
    assert all(
        not line.startswith("tests/unit/test_refused_stop.py") for line in unnamed
    )
    sources = [p for p in TESTS.rglob("*.py") if p.parent.name == "unit"]
    assert len(sources) > 100


def test_no_test_reads_every_record_of_caplog_for_an_exact_or_positional_claim() -> (
    None
):
    unnamed, stale = unnamed_in(TESTS, EXEMPT)
    assert unnamed == [], (
        "these read every record of every logger (FM-359), and a level is not a logger: "
        "read the lines of the logger the claim is about, `said(caplog, name)` or "
        "`records_of(caplog, name)` of tests/log_lines.py"
    )
    assert stale == [], "an exemption of a read that is gone"
