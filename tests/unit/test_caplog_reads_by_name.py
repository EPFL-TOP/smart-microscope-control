"""No test reads every record of ``caplog`` for an exact or a positional claim (FM-359, #1083).

``caplog.messages`` and ``caplog.records`` hold the records of every logger of the phase
being run, and the root sits at DEBUG once a core was opened in the process: a line of
another test's server or of a library falls into a list that a test compares whole, or
reads at ``[0]`` or ``[-1]``, now and then. Two tests failed on a nightly because of it
(#1053, #1083) with the code right. The reads that a stray record cannot change are left:
a membership (``"x" in caplog.messages``), an iteration that filters
(``[m for m in caplog.messages if m.startswith(...)]``), the relative order of two known
lines (``caplog.messages.index(a) < caplog.messages.index(b)``) and an ``assert``'s message.

The scan sees the direct reads, and not a comprehension that does not filter (``[r for r
in caplog.records]``) nor an alias (``records = caplog.records``): FM-359's check says so.
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
ATTRIBUTES = ("messages", "records", "record_tuples")

#: ``"<path under tests/>::<the statement's source>"`` to the reason a read is left as it
#: is. Empty: every read of #1083's list was converted (``tests/log_lines.py``).
EXEMPT: dict[str, str] = {}


def _is_read(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr in ATTRIBUTES
        and isinstance(node.value, ast.Name)
        and node.value.id == "caplog"
    )


def unnamed_reads(source: str) -> list[tuple[int, str]]:
    """The ``(line, source)`` of every direct read of ``caplog`` that a stray record can change."""
    tree = ast.parse(source)
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not _is_read(node):
            continue
        parent = parents[id(node)]
        # Iterated: the loop or the comprehension picks the lines it means.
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


def test_the_scan_finds_each_shape_it_claims_to() -> None:
    shapes = {
        "a whole comparison": "assert caplog.messages == ['a']",
        "a comparison with nothing": "assert caplog.records == []",
        "the first line": "assert caplog.messages[0] == 'a'",
        "the last line": "assert caplog.messages[-1] == 'a'",
        "a slice": "assert caplog.messages[:4] == ['a']",
        "a count": "assert len(caplog.records) == 2",
        "an unpacking": "[warning] = caplog.records",
        "a truth value": "assert not caplog.records",
        "the tuples": "assert caplog.record_tuples == []",
        "a list made of it": "lines = list(caplog.messages)",
    }
    for name, source in shapes.items():
        assert len(unnamed_reads(source)) == 1, name


def test_the_scan_leaves_the_reads_that_a_stray_record_cannot_change() -> None:
    left = {
        "a membership": "assert 'a' in caplog.messages",
        "a missing line": "assert 'a' not in caplog.messages",
        "a comprehension": "x = [m for m in caplog.messages if m.startswith('a')]",
        "a generator": "assert any('a' in m for m in caplog.messages)",
        "a loop": "for record in caplog.records:\n    print(record)",
        "an order": "assert caplog.messages.index('a') < caplog.messages.index('b')",
        "an assert's message": "assert x, caplog.messages",
        "a read by name": "assert said(caplog, 'smc.hardware') == ['a']",
        "another object": "assert other.messages == ['a']",
    }
    for name, source in left.items():
        assert unnamed_reads(source) == [], name


def test_the_scan_names_the_line_and_the_statement() -> None:
    source = "x = 1\nassert caplog.messages[-1] == 'a'\n"
    assert unnamed_reads(source) == [(2, "caplog.messages[-1]")]


def test_no_test_reads_every_record_of_caplog_for_an_exact_or_positional_claim() -> (
    None
):
    unnamed: list[str] = []
    seen: set[str] = set()
    for path in sorted(TESTS.rglob("*.py")):
        relative = path.relative_to(TESTS).as_posix()
        for line, text in unnamed_reads(path.read_text(encoding="utf-8")):
            key = f"{relative}::{text}"
            seen.add(key)
            if key not in EXEMPT:
                unnamed.append(f"tests/{relative}:{line}: {text}")
    assert unnamed == [], (
        "these read every record of every logger (FM-359): read the lines of the "
        "logger the claim is about, `said(caplog, name)` of tests/log_lines.py"
    )
    assert sorted(set(EXEMPT) - seen) == [], "an exemption of a read that is gone"
