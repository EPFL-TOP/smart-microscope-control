"""Read a hardware-session checklist and test what is deterministic in it (#1071).

``/hardware-session <stand> rehearse`` walks a visit's checklist on the stand's rough
demo before the visit. A checklist is written for ``cmd`` on a Windows PC; turning a
line into one that runs on the laptop is a judgement (which value, which label, which
path), so this script **reads and checks, and never runs**: the session maps and runs,
and says what it mapped. What a script can say without a stand is whether a line names
what the tool at the commit lacks (a command, an option, a plugin parameter, a step, a
screen, a variable that no line sets). Session 6's ``%W1%`` and ``smc -p nikon-ti2
doctor`` were two of them, both found at the stand.

Four subcommands, each called as ``.venv/bin/python scripts/dev/rehearse.py <sub>`` from
the worktree, so that the code of the worktree is the code checked::

    rehearse.py rough STAND            the rough profile of a microscope; exit 3 if none
    rehearse.py fetch STAND [--issue N] [--out FILE]   the newest prep note of its issue
    rehearse.py lines FILE             what was read, as JSON
    rehearse.py check FILE             the findings; exit 1 when there are any

``FILE`` ``-`` is stdin. Exit codes: 0 ok, 1 a finding (``fetch``: no prep note), 2 a
bad call or a file that is not there, 3 no rough stand. The output of ``check`` and
``lines`` is ASCII (a ``cp1252`` console cannot print ``\\u00b5`` or ``\\u2717``, FM-20,
FM-42), a file is read as UTF-8 and split with ``splitlines()`` (a checklist pasted
through a Remote Desktop has CRLF, FM-101).

Stdlib at import, Python 3.10: ``smc`` is imported inside the functions that need the
CLI's tree, the plugin registry, the tool's screens, the recipes or a profile.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

#: The stand's session issue, where ``/hardware-session before`` posts its notes (measured
#: 2026-12-21: #198 holds 13 prep notes, #27 holds two). ``--issue N`` overrides.
TRACKING_ISSUES: dict[str, int] = {"nikon-ti2": 198, "zeiss-observer7": 27}
NOTE_HEADER = "## Note (hardware session prep"

COMMANDS = ("rough", "fetch", "lines", "check")

# -- what a first word is ---------------------------------------------------------

#: A word the session translates for the laptop: it has no verdict of its own (D10).
PLUMBING = frozenset(
    (
        *("set", "cd", "title", "chcp", "mkdir", "md", "copy", "move", "del"),
        *("type", "dir", "if", "echo", "rem", "cls", "pause", "call"),
    )
)
#: A command that reads or changes the stand's PC or its vendor software: "needs the stand".
PC = frozenset(
    (
        *("ver", "tasklist", "taskkill", "findstr", "git", "pip", "certutil"),
        *("dotnet", "powershell", "pwsh", "ssh", "scp", "ipconfig", "ping"),
        *("netstat", "wmic", "systeminfo", "reg", "sc", "net", "start", "where"),
        *("hostname", "whoami", "icacls", "robocopy", "xcopy"),
    )
)
#: ``Get-Service``, ``Stop-Service``, ``Set-NetFirewallRule``: PowerShell's verb-noun.
_VERB_NOUN = re.compile(r"^[A-Za-z]+-[A-Za-z]+$")
_ELLIPSES = ("...", "\N{HORIZONTAL ELLIPSIS}")

#: Fenced languages whose lines are commands; any other language is output (D5).
COMMAND_LANGS = frozenset(
    (
        *("", "bat", "batch", "cmd", "powershell", "pwsh", "ps1"),
        *("sh", "bash", "console", "shell"),
    )
)

#: cmd's own variables: set by the shell, never by a line of the checklist.
CMD_VARIABLES = frozenset(
    [
        "USERPROFILE",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "APPDATA",
        "LOCALAPPDATA",
        "TEMP",
        "TMP",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "HOMEDRIVE",
        "HOMEPATH",
        "USERNAME",
        "COMPUTERNAME",
        "PATH",
        "CD",
        "DATE",
        "TIME",
        "ERRORLEVEL",
        "RANDOM",
        "WINDIR",
        "COMSPEC",
        "ALLUSERSPROFILE",
        "USERDOMAIN",
        "OS",
        "PUBLIC",
        "PROCESSOR_ARCHITECTURE",
        "PATHEXT",
        "PROGRAMW6432",
        "COMMONPROGRAMFILES",
        "ONEDRIVE",
        "ONEDRIVECOMMERCIAL",
        "ONEDRIVECONSUMER",
    ]
)


@dataclass(frozen=True)
class Line:
    """One statement of the checklist that the session may have to run.

    ``id`` is ``L<number>`` (``L<number>.2`` for the second statement of a chained
    line): the name a verdict gives it. ``number`` is the line of the checklist,
    from 1; ``source`` is ``fence`` or ``inline``.
    """

    id: str
    number: int
    section: str
    text: str
    kind: str
    source: str
    #: The statement with its redirections, for the ``%NAME%`` check: cmd expands a variable
    #: in the file a redirection names too. Not part of ``lines``'s output.
    whole: str = ""


@dataclass(frozen=True)
class Finding:
    """A line of the checklist that names what the tool lacks, and why."""

    number: int
    text: str
    problem: str


class NoPluginError(LookupError):
    """``smc run <name>`` names a plugin that is not there or does not load."""


# -- reading a checklist ------------------------------------------------------

# A fence opens and closes on a line that is, after an optional indentation and an optional
# list marker, three backticks and a language. Measured: Ti2-E session 10's note opens one
# as `  3. ```bat` (its line 316), and a reader that wants the backticks alone on the line
# reads every bullet after it as a command.
_FENCE = re.compile(
    r"^\s*(?:(?:\d+[.)]|[-*+])\s+)?(?P<ticks>`{3,}|~{3,})\s*(?P<lang>[\w+#.-]*)\s*(?P<rest>.*)$"
)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(?P<title>.+?)\s*#*\s*$")
# A bold sub-step label: `**3.2 Focus by eye.**`, `**6a. A calibration on the larvae**`.
_SUBSTEP = re.compile(
    r"^\s*(?:(?:\d+[.)]|[-*+])\s+)?\*\*(?P<label>\d+(?:\.\d+)*[a-z]?\.?\s+[^*]+?)\*\*"
)
_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_CMD_WRAPPER = re.compile(
    r"^\s*cmd(?:\.exe)?(?:\s+/[A-Za-z][\w:]*)*?\s+/[ck]\s+(?P<inner>.*)$", re.IGNORECASE
)
_REDIRECT = re.compile(r"\d?>|<")
#: A ``<name>`` of a command to fill in (``search_well=<W1>``, ``<the well>``): no space just
#: inside the brackets, which is what tells it from a redirection glued to its file.
_PLACEHOLDER = re.compile(r"<[^\s<>](?:[^<>]*[^\s<>])?>")
#: A shell's prompt pasted in front of a command, ``C:\smc>`` or ``(venv) PS D:\x y>``: a drive
#: path and a ``>`` with no blank before it. A program's own path before a redirection is not
#: one, told by its ``.exe``, ``.bat`` or ``.cmd`` (``C:\tools\x.exe>log.txt``) or by a file
#: after the ``>`` (``...\Scripts\smc doctor>nul``); nor is a path with ``&``, ``|`` or ``"``.
_REDIRECTED_TO = r"(?:txt|log|csv|json)"
_PROMPT = re.compile(
    r"^\s*(?:\([\w.-]+\)\s*)?(?:PS\s+)?"
    r"(?![^>]*\.(?:exe|bat|cmd)[\s>])"
    r'[A-Za-z]:\\[^&|"<>]*(?<!\s)>'
    rf'(?!>?\s*(?:nul|"[^"]*\.{_REDIRECTED_TO}"|[^\s"<>&|]*\.{_REDIRECTED_TO})(?![\w.]))'
    r"\s*",
    re.IGNORECASE,
)
#: A word of a statement as cmd splits it, its quotes kept.
_WORD = re.compile(r'(?:"[^"]*"?|[^\s"])+')
#: ``if`` conditions of one word of their own, and the comparisons ``a OP b``.
_IF_TESTS = frozenset(("exist", "defined", "errorlevel", "cmdextversion"))
_IF_COMPARISONS = frozenset(("equ", "neq", "lss", "leq", "gtr", "geq"))


def classify(first_word: str) -> str:
    """The kind of a statement from its first word: ``cli``, ``python``, ``plumbing``, ``pc``, ``unknown``.

    The session classifies an ``unknown`` one; the sets are module constants, never a
    table in the skill that would drift from them (D5).
    """
    word = first_word.lstrip("@").lower()
    for exe in (".exe", ".bat", ".cmd"):
        word = word.removesuffix(exe)
    if word == "smc":
        return "cli"
    if word in ("python", "python3"):
        return "python"
    if word in PLUMBING or word.startswith(("::", "#")):
        return "plumbing"
    if word in PC or _VERB_NOUN.match(first_word) or first_word.startswith("["):
        return "pc"
    return "unknown"


def _split(command: str) -> list[str]:
    """``command`` split on ``&&``, ``&``, ``|`` outside double quotes (cmd toggles on every quote)."""
    parts: list[str] = []
    buf: list[str] = []
    in_quotes = False
    i = 0
    while i < len(command):
        char = command[i]
        if char == "^" and not in_quotes and i + 1 < len(command):
            buf.append(command[i : i + 2])  # ^& is a literal &
            i += 2
            continue
        if char == '"':
            in_quotes = not in_quotes
        # the `&` of `2>&1` is a handle, not a separator
        handle = char == "&" and bool(buf) and buf[-1][-1:] in ("<", ">")
        if not in_quotes and char in "&|" and not handle:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(char)
        i += 1
    parts.append("".join(buf))
    return [part.strip() for part in parts if part.strip()]


def _raw_statements(command: str) -> list[str]:
    """The statements of ``command``, a ``cmd /c "..."`` wrapper read again from inside.

    A prompt pasted with the command is not part of it: its ``>`` would read as a redirection.
    """
    out: list[str] = []
    for part in _split(_PROMPT.sub("", command, count=1)):
        wrapped = _CMD_WRAPPER.match(part)
        if wrapped is None:
            out.append(part)
            continue
        inner = wrapped["inner"].strip()
        if len(inner) >= 2 and inner.startswith('"') and inner.endswith('"'):
            inner = inner[1:-1]
        out.extend(_raw_statements(inner))
    return out


def _cut_redirection(statement: str) -> str:
    """``statement`` without its redirections (``>``, ``>>``, ``2>``, ``<``), the rest kept.

    cmd takes a redirection and the word of its file out of a line and gives the program the
    rest, so ``smc doctor a->b --bogus`` runs ``smc doctor a- --bogus``: an option written
    after it is still checked. A ``<`` or ``>`` glued to a word is one too, unless ``^``
    escapes it or it opens a ``<name>`` to fill in (``--param search_well=<W1>`` is one value),
    and a digit glued to a word is the word's (``doctor2>log``). A token that **starts** with
    a ``<name>`` ends the statement: what follows is prose (``stage move <x> <y>``).
    """
    in_quotes = False
    i = 0
    while i < len(statement):
        char = statement[i]
        if char == '"':
            in_quotes = not in_quotes
        elif not in_quotes:
            mark = None  # the index of the redirection's ``<`` or ``>``
            if not i or statement[i - 1].isspace():
                if _PLACEHOLDER.match(statement, i):
                    return statement[:i].rstrip()
                found = _REDIRECT.match(statement, i)
                mark = found.end() - 1 if found else None
            elif char in "<>" and not _escaped(statement, i):
                placeholder = _PLACEHOLDER.match(statement, i)
                if placeholder is not None:
                    i = placeholder.end()
                    continue
                mark = i
            if mark is not None:
                head = statement[:i].rstrip()
                tail = statement[_past_redirection(statement, mark) :].lstrip()
                statement = " ".join(part for part in (head, tail) if part)
                i = len(head)  # read on from the joint
                continue
        i += 1
    return statement


def _past_redirection(statement: str, mark: int) -> int:
    """The index after the redirection whose ``>`` or ``<`` is at ``statement[mark]``.

    ``>``, ``>>`` or ``<``; then a handle (``&1``), or the blanks and the word of the file,
    its quoted parts and any ``<name>`` in it included. A ``)`` that no ``(`` of that word
    opened closes a block of ``cmd`` and ends the word (``(smc doctor >log.txt) else ...``).
    """
    i = mark + 1
    if statement[mark] == ">" and statement[i : i + 1] == ">":
        i += 1
    if statement[i : i + 1] == "&":
        i += 1
        while i < len(statement) and statement[i].isdigit():
            i += 1
        return i
    while i < len(statement) and statement[i].isspace():
        i += 1
    in_quotes = False
    opened = 0  # the parentheses of the file's own name: ``run(2).log``
    while i < len(statement):
        char = statement[i]
        if char == '"':
            in_quotes = not in_quotes
        elif not in_quotes:
            if char == "^":
                i += 2  # an escaped character is the file's
                continue
            placeholder = _PLACEHOLDER.match(statement, i)
            if placeholder:
                i = placeholder.end()
                continue
            if char.isspace() or char in "<>" or (char == ")" and not opened):
                break
            opened += 1 if char == "(" else -1 if char == ")" else 0
        i += 1
    return i


def _escaped(statement: str, i: int) -> bool:
    """Whether an odd number of ``^`` stands before ``statement[i]``: cmd reads it as a letter."""
    carets = len(statement[:i]) - len(statement[:i].rstrip("^"))
    return carets % 2 == 1


def _condition_end(words: Sequence[str]) -> int | None:
    """The index of the first word after an ``if``'s condition (``words[0]`` is ``if``), or ``None``.

    ``[/i] [not]``, then ``exist X`` and its like, ``a==b`` (spaced or not) or ``a equ b``.
    """
    i = 1
    for flag in ("/i", "not"):
        if i < len(words) and words[i].lower() == flag:
            i += 1
    if i >= len(words):
        return None
    if words[i].lower() in _IF_TESTS:
        return i + 2
    bare = re.sub(r'"[^"]*"?', "q", words[i])
    if "==" in bare:
        return i + 2 if bare.endswith("==") else i + 1
    following = words[i + 1] if i + 1 < len(words) else ""
    if following.startswith("=="):
        return i + 2 if len(following) > 2 else i + 3
    return i + 3 if following.lower() in _IF_COMPARISONS else None


def _run_by(statement: str) -> str:
    """The command ``statement`` runs: after a ``call`` or an ``if`` condition, else the statement.

    A leading ``(`` of a block is dropped and the text cut at its first unquoted ``)``. The
    branch of an ``else`` is not read.
    """
    text = statement.strip()
    if text.startswith("("):
        text = text[1:]
        in_quotes = False
        for i, char in enumerate(text):
            if char == '"':
                in_quotes = not in_quotes
            elif char == ")" and not in_quotes:
                text = text[:i]
                break
        return _run_by(text)
    found = list(_WORD.finditer(text))
    words = [word[0] for word in found]
    head = words[0].lstrip("@").lower() if words else ""
    if head == "call":
        start = 1
    elif head == "if":
        end = _condition_end(words)
        start = len(words) if end is None else end
    else:
        return text
    return _run_by(text[found[start].start() :]) if start < len(found) else text


def _tokens(statement: str) -> list[str]:
    """The arguments of ``statement`` as the C runtime of a Windows program reads them.

    ``"wells=[\\"B2\\"]"`` is one token, ``wells=["B2"]``: checklists write JSON
    inside ``--param`` with ``\\"``.
    """
    tokens: list[str] = []
    cur: list[str] = []
    has_token = False
    in_quotes = False
    i = 0
    while i < len(statement):
        char = statement[i]
        if char == "\\":
            j = i
            while j < len(statement) and statement[j] == "\\":
                j += 1
            n = j - i
            if j < len(statement) and statement[j] == '"':
                cur.append("\\" * (n // 2))
                has_token = True
                if n % 2:
                    cur.append('"')
                    i = j + 1
                else:
                    i = j
                continue
            cur.append("\\" * n)
            has_token = True
            i = j
            continue
        if char == '"':
            in_quotes = not in_quotes
            has_token = True
        elif char.isspace() and not in_quotes:
            if has_token:
                tokens.append("".join(cur))
                cur = []
                has_token = False
        else:
            cur.append(char)
            has_token = True
        i += 1
    if has_token:
        tokens.append("".join(cur))
    return tokens


def _is_placeholder(tokens: Sequence[str]) -> bool:
    """An inline ``smc run ...`` or ``smc stage move <x> <y>`` is prose, not a command."""
    return any(t in _ELLIPSES or t.startswith("<") for t in tokens[1:])


def _make_lines(
    number: int, section: str, statements: Sequence[tuple[str, str]], source: str
) -> list[Line]:
    """One ``Line`` per statement, each given as (its redirections taken out, as written)."""
    out: list[Line] = []
    for k, (statement, whole) in enumerate(statements, start=1):
        tokens = _tokens(statement)
        if not tokens:
            continue
        # ``call smc ...`` and ``if exist x smc ...`` run smc, and are checked as it (the
        # text stays whole: the ``%NAME%`` check reads the condition too).
        run = _tokens(_run_by(statement))
        out.append(
            Line(
                id=f"L{number}" if k == 1 else f"L{number}.{k}",
                number=number,
                section=section,
                text=statement,
                kind="cli"
                if run and classify(run[0]) == "cli"
                else classify(tokens[0]),
                source=source,
                whole=whole,
            )
        )
    return out


def _fence_lines(command: str, number: int, section: str) -> list[Line]:
    statements = [(_cut_redirection(s), s) for s in _raw_statements(command)]
    return _make_lines(number, section, [s for s in statements if s[0]], "fence")


def _inline_lines(span: str, number: int, section: str) -> list[Line]:
    """The ``smc`` statements of an inline code span, after an optional ``set X=Y&&`` prefix."""
    statements = _raw_statements(span)
    while (
        statements
        and _tokens(statements[0])[:1]
        and (_tokens(statements[0])[0].lower() == "set")
    ):
        statements = statements[1:]
    if not statements or _tokens(statements[0])[:1] != ["smc"]:
        return []
    kept = []
    for statement in statements:
        tokens = _tokens(statement)
        if tokens[:1] == ["smc"] and (len(tokens) == 1 or _is_placeholder(tokens)):
            continue  # `smc` alone, `smc ...`, `smc run ...`
        kept.append((_cut_redirection(statement), statement))
    return _make_lines(number, section, kept, "inline")


@dataclass(frozen=True)
class _Scan:
    lines: list[Line]
    prose: list[tuple[int, str]]  # (number, text) of every line outside a fence
    # (number, NAME) of a variable that an inline span tells the operator to set: it is
    # no Line (D5 drops a `set X=Y&&` prefix) but it is set for the lines after it
    inline_sets: list[tuple[int, str]]
    # (number, language) of every fence read as output, so that a checklist whose
    # commands are in a fence of a language that is not listed is not read as clean
    skipped: list[tuple[int, str]]


def _scan(text: str) -> _Scan:
    lines: list[Line] = []
    prose: list[tuple[int, str]] = []
    inline_sets: list[tuple[int, str]] = []
    skipped: list[tuple[int, str]] = []
    section = ""
    fence: tuple[str, int, bool] | None = None  # (character, length, holds commands)
    carry: tuple[int, str] | None = (
        None  # a cmd line that ends in `^` goes on in the next
    )

    def flush() -> None:
        nonlocal carry
        if carry is not None:
            lines.extend(_fence_lines(carry[1], carry[0], section))
            carry = None

    for number, raw in enumerate(text.splitlines(), start=1):
        found = _FENCE.match(raw)
        if found is not None and "`" in found["rest"]:
            found = None  # three backticks in the middle of a sentence
        if fence is None:
            if found is not None:
                ticks = found["ticks"]
                language = found["lang"].lower()
                fence = (ticks[0], len(ticks), language in COMMAND_LANGS)
                if language not in COMMAND_LANGS:
                    skipped.append((number, language))
                continue
            heading = _HEADING.match(raw)
            if heading is not None:
                section = heading["title"].strip()
            elif (label := _SUBSTEP.match(raw)) is not None:
                section = label["label"].strip()
            prose.append((number, raw))
            for span in _SPAN.finditer(raw):
                body = span[2].strip()
                lines.extend(_inline_lines(body, number, section))
                if body.lower().startswith("set "):
                    inline_sets.extend(
                        (number, m[1].upper()) for m in _SET.finditer(body)
                    )
            continue
        char, size, commands = fence
        if (
            found is not None
            and not found["lang"]
            and not found["rest"]
            and found["ticks"][0] == char
            and len(found["ticks"]) >= size
        ):
            flush()
            fence = None
        elif commands and raw.strip():
            command = raw.strip()
            start = number
            if carry is not None:
                start, command = carry[0], f"{carry[1]} {command}"
                carry = None
            if command.endswith("^") and not command.endswith("^^"):
                carry = (start, command[:-1].rstrip())
            else:
                lines.extend(_fence_lines(command, start, section))
    flush()
    return _Scan(lines, prose, inline_sets, skipped)


def parse(text: str) -> list[Line]:
    """Every command of a checklist: the fenced ones as written, the inline ``smc`` ones.

    Commands are the non-blank lines of a fence whose language is a shell's (or none),
    and every inline code span that starts, after an optional ``set X=Y&&``, with
    ``smc``. A line is split on ``&&``, ``&`` and ``|`` outside double quotes, a
    ``cmd /c "..."`` wrapper is read again from inside and a redirection is taken out
    of its statement, what follows it kept (D5).
    """
    return _scan(text).lines


# -- checking a checklist ----------------------------------------------------

_VARIABLE = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)%")
_SET = re.compile(r"\bset\s+(?:/[aApP]\s+)?\"?([A-Za-z_][A-Za-z0-9_]*)=", re.IGNORECASE)
_SCREEN = (
    re.compile(r"`([A-Za-z][\w-]*)`\s+screen\b"),
    re.compile(r"\bscreen\s+`([A-Za-z][\w-]*)`"),
)
_STEP = re.compile(r"\bstep\s+(\d+)\s*\(\s*`([a-z][a-z0-9-]*)`", re.IGNORECASE)


def _is_comment(statement: str) -> bool:
    """Whether cmd reads ``statement`` as a comment: ``rem`` or ``::``, after an ``@``."""
    words = statement.split(maxsplit=1)
    head = words[0].lstrip("@").lower() if words else ""
    return head == "rem" or head.startswith("::")


def _is_number(token: str) -> bool:
    try:
        float(token)
    except ValueError:
        return False
    return True


def _options(command: Any) -> dict[str, int]:
    """``{option name: how many values it takes}`` of a click command, duck-typed.

    ``.params[*].opts / .secondary_opts / .is_flag`` only: no ``click`` import, because
    typer 0.28 vendors it and 0.12 does not (D6). A ``--x/--no-x`` flag is both names.
    """
    table: dict[str, int] = {"--help": 0}
    for param in getattr(command, "params", ()):
        flag = bool(getattr(param, "is_flag", False) or getattr(param, "count", False))
        takes = 0 if flag else max(1, int(getattr(param, "nargs", 1) or 1))
        for name in param.opts:
            if name.startswith("-"):
                table[name] = takes
        for name in getattr(param, "secondary_opts", ()):
            table[name] = 0
    return table


def _walk_options(
    tokens: Sequence[str], start: int, table: Mapping[str, int]
) -> tuple[str | None, list[str], list[str]]:
    """Read the options of a command from ``tokens[start:]``.

    Returns ``(problem, positionals, param values)``: what is wrong with the first
    option that is, the words that are not options, and the values of ``--param``.
    """
    positionals: list[str] = []
    params: list[str] = []
    i = start
    while i < len(tokens):
        token = tokens[i]
        if token == "--":
            positionals.extend(tokens[i + 1 :])
            return None, positionals, params
        if not token.startswith("-") or _is_number(token) or token == "-":
            positionals.append(token)
            i += 1
            continue
        name, equals, value = token.partition("=")
        takes = table.get(name)
        if takes is None and not token.startswith("--") and len(token) > 2:
            # `-pnikon-ti2`: a short option with its value attached
            takes = table.get(token[:2])
            if takes:
                name, equals, value = token[:2], "=", token[2:]
        if takes is None:
            return f"no option '{name}'", positionals, params
        i += 1
        values: list[str] = [value] if equals else []
        while len(values) < takes and i < len(tokens):
            values.append(tokens[i])
            i += 1
        if name == "--param":
            params.extend(values)
    return None, positionals, params


def _check_cli(
    args: Sequence[str],
    cli: Any,
    params_of: Callable[[str], frozenset[str]],
) -> str | None:
    """The first problem of one ``smc`` statement (``args`` is what follows ``smc``), or ``None``."""
    root = _options(cli)
    i = 0
    while i < len(args) and args[i].startswith("-") and not _is_number(args[i]):
        name = args[i].partition("=")[0]
        if name not in root:
            root_names = ", ".join(sorted(n for n in root if n != "--help"))
            return (
                f"'{name}' is not an option of smc itself (the root takes {root_names}); "
                "each command takes its own, written after its name"
            )
        i += 1 + (root[name] if "=" not in args[i] else 0)
    node = cli
    path: list[str] = []
    while getattr(node, "commands", None):
        if i >= len(args) or args[i] == "--help":
            return None  # a group alone prints its help
        word = args[i]
        sub = node.commands.get(word)
        if sub is None:
            return f"no command '{' '.join([*path, word])}'"
        path.append(word)
        node = sub
        i += 1
    problem, positionals, param_values = _walk_options(args, i, _options(node))
    if problem is not None:
        return f"{' '.join(path)}: {problem}"
    if path == ["run"] and positionals:
        return _check_run(positionals[0], param_values, params_of)
    return None


def _check_run(
    name: str, param_values: Sequence[str], params_of: Callable[[str], frozenset[str]]
) -> str | None:
    try:
        allowed = params_of(name)
    except NoPluginError as exc:
        return f"no plugin '{name}': {exc}"
    for value in param_values:
        key = value.partition("=")[0]
        if "=" not in value:
            return f"--param '{value}' is not key=value"
        if key not in allowed:
            return (
                f"plugin '{name}' has no param '{key}' "
                f"(it takes: {', '.join(sorted(allowed))})"
            )
    return None


def _check_prose(
    prose: Sequence[tuple[int, str]],
    screens: Sequence[str],
    recipe_steps: Mapping[str, Sequence[str]],
) -> list[Finding]:
    findings: list[Finding] = []
    known = {name.lower() for name in screens}
    for number, raw in prose:
        for pattern in _SCREEN:
            for found in pattern.finditer(raw):
                if found[1].lower() not in known:
                    findings.append(
                        Finding(
                            number,
                            found[0],
                            f"no screen '{found[1]}' in the tool (it has "
                            f"{', '.join(screens)})",
                        )
                    )
        for found in _STEP.finditer(raw):
            problem = _step_problem(int(found[1]), found[2], recipe_steps)
            if problem:
                findings.append(Finding(number, found[0], problem))
    return findings


def _step_problem(
    position: int, key: str, recipe_steps: Mapping[str, Sequence[str]]
) -> str | None:
    """Why ``step N (`key`)`` is not a step of any recipe, or ``None`` when one has it there."""
    where = {
        name: steps.index(key) + 1
        for name, steps in recipe_steps.items()
        if key in steps
    }
    if any(at == position for at in where.values()):
        return None
    if where:
        named = "; ".join(f"step {at} of {name}" for name, at in where.items())
        return f"'{key}' is {named}, not step {position}"
    holder = [
        f"step {position} is '{steps[position - 1]}' in {name}"
        for name, steps in recipe_steps.items()
        if 0 < position <= len(steps)
    ]
    if holder:
        return f"no recipe has a step '{key}' ({'; '.join(holder)})"
    return f"no recipe has a step {position} ('{key}')"


def check(
    text: str,
    *,
    cli: Any,
    plugin_params: Callable[[str], frozenset[str]],
    screens: Sequence[str],
    recipe_steps: Mapping[str, Sequence[str]],
) -> list[Finding]:
    """Every finding of a checklist: a command, option, plugin, parameter, screen, step or variable the tool lacks.

    Every argument is injected so that a test passes a toy tree (``cli_tree()``,
    ``plugin_params``, ``tool_screens()`` and ``recipe_steps()`` are the real ones).
    Every finding is reported, none ends the check (FM-98); the first problem of a
    statement is its finding and the rest of that statement is not read (D6). It
    does not read values, labels, expected outputs or a control's name.
    """
    scan = _scan(text)
    findings: list[Finding] = []
    cache: dict[str, frozenset[str] | NoPluginError] = {}

    def params_of(name: str) -> frozenset[str]:
        if name not in cache:
            try:
                cache[name] = plugin_params(name)
            except NoPluginError as exc:
                cache[name] = exc
        answer = cache[name]
        if isinstance(answer, NoPluginError):
            raise answer
        return answer

    # cmd expands %NAME% when it reads a line, before the line runs: a `set` on the same
    # line is not there yet, so a name is known from the next line on. The first line
    # that sets a name is a command's, or an inline span's that tells the operator to.
    first_set: dict[str, int] = {}
    for number, name in [
        *scan.inline_sets,
        *(
            (ln.number, m[1].upper())
            for ln in scan.lines
            for m in _SET.finditer(ln.text)
        ),
    ]:
        first_set[name] = min(number, first_set.get(name, number))
    builtin = {name.upper() for name in CMD_VARIABLES}
    for line in scan.lines:
        seen: set[str] = set()
        written = line.whole or line.text
        # a comment is not run: a `%NAME%` in it is passed to no program
        for found in [] if _is_comment(line.text) else _VARIABLE.finditer(written):
            name = found[1].upper()
            if (
                name not in builtin
                and first_set.get(name, line.number) >= line.number
                and name not in seen
            ):
                seen.add(name)
                findings.append(
                    Finding(
                        line.number,
                        written,
                        f"%{found[1]}% is used before any line sets it "
                        f"(write 'set {found[1]}=' first: cmd passes it as typed)",
                    )
                )
        if line.kind == "cli":
            problem = _check_cli(_tokens(_run_by(line.text))[1:], cli, params_of)
            if problem:
                findings.append(Finding(line.number, line.text, problem))
    findings.extend(_check_prose(scan.prose, screens, recipe_steps))
    findings.sort(key=lambda finding: finding.number)  # stable: the order of discovery
    return findings


# -- the real tool -----------------------------------------------------------


def cli_tree() -> Any:
    """smc's command tree, as ``click`` builds it from the typer app (the walk is duck-typed)."""
    import typer.main

    from smc.cli import app

    return typer.main.get_command(app)


def plugin_params(name: str) -> frozenset[str]:
    """The ``Params`` fields of a registered plugin.

    Raises:
        NoPluginError: no plugin has this name, or it does not load.
    """
    from smc.plugins import registry
    from smc.plugins.errors import PluginLoadError, PluginNotFoundError

    try:
        entry = registry.load(name)
    except (PluginNotFoundError, PluginLoadError) as exc:
        raise NoPluginError(str(exc)) from exc
    return frozenset(entry.plugin.Params.model_fields)


def tool_screens() -> tuple[str, ...]:
    """The screens of the operator's tool, read from the type that names them."""
    import typing

    from smc.ui.tool import ToolScreen

    return tuple(typing.get_args(ToolScreen))


def recipe_steps() -> dict[str, tuple[str, ...]]:
    """``{recipe name: its step keys in order}`` of every recipe the tool offers."""
    from smc.recipes import RECIPES

    return {recipe.name: tuple(step.key for step in recipe.steps) for recipe in RECIPES}


def check_real(text: str) -> list[Finding]:
    """``check`` against the command tree, registry, screens and recipes of this checkout."""
    return check(
        text,
        cli=cli_tree(),
        plugin_params=plugin_params,
        screens=tool_screens(),
        recipe_steps=recipe_steps(),
    )


# -- the rough stand and the note ---------------------------------------------


def rough_stand(stand: str, folder: Path) -> str | None:
    """The profile in ``folder`` whose ``[rough].like`` is ``stand``, by its file's name.

    ``demo-sample-rough`` has ``like = "nikon-ti2"`` and no other profile has a
    ``[rough]`` table (measured 2026-12-21). The Zeiss's stand, when it lands with
    ``like = "zeiss-observer7"``, is found with no edit here (D7). A profile that does
    not load is skipped: one broken file does not end the search (FM-98). The answer
    is the file's stem, which is what ``SMC_PROFILE`` and ``-p`` resolve (``<dir>/<name>.toml``),
    and not ``microscope.name``: the two are equal in every profile today, and the stem
    is the one the skill gives to ``SMC_PROFILE``.
    """
    from smc.hardware.profile import Profile, ProfileError

    for path in sorted(folder.glob("*.toml")):
        try:
            profile = Profile.load(path)
        except ProfileError:
            continue
        if profile.rough is not None and profile.rough.like == stand:
            return path.stem
    return None


def _when(comment: Mapping[str, Any]) -> datetime:
    stamp = str(comment.get("created_at") or "")
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def newest_checklist(comments: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The newest comment that starts ``## Note (hardware session prep``, by its date, or ``None``.

    By ``created_at``, never by position: a list read from the API is in the order of
    the pages, and a write-up or a design note newer than the prep is not the checklist
    (FM-220).
    """
    preps = [
        c
        for c in comments
        if str(c.get("body") or "")
        .lstrip("\N{ZERO WIDTH NO-BREAK SPACE} \t\r\n")
        .startswith(NOTE_HEADER)
    ]
    return max(preps, key=_when, default=None)


def _load_script(name: str, path: Path) -> Any:
    """``path`` loaded once under ``name``: one reading of a page of comments, not a copy."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def fetch(
    stand_or_issue: str | int, gh_json: Callable[..., Any]
) -> Mapping[str, Any] | None:
    """The checklist of a stand: its newest prep note, read from every page of its issue.

    ``stand_or_issue`` is an issue number or a stand of ``TRACKING_ISSUES``. The whole
    list is read with ``gh api --paginate`` (a part is not the whole, FM-256), through
    ``point.py``'s ``paginated``.

    Raises:
        ValueError: a stand with no known session issue.
    """
    if isinstance(stand_or_issue, int):
        issue = stand_or_issue
    elif stand_or_issue in TRACKING_ISSUES:
        issue = TRACKING_ISSUES[stand_or_issue]
    else:
        raise ValueError(
            f"no session issue known for '{stand_or_issue}': pass --issue N"
        )
    point = _load_script("smc_dev_point", HERE / "point.py")
    comments = point.paginated(
        f"repos/{{owner}}/{{repo}}/issues/{issue}/comments", gh_json
    )
    return newest_checklist(comments)


# -- the command line ---------------------------------------------------------


def _say(text: str, stream: Any = None) -> None:
    """``text`` as ASCII (a ``cp1252`` console cannot print what a checklist holds)."""
    out = stream if stream is not None else sys.stdout
    out.write(text.encode("ascii", "backslashreplace").decode("ascii") + "\n")


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.buffer.read().decode("utf-8-sig")
    return Path(path).read_text(encoding="utf-8-sig")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rehearse.py",
        description="Read a hardware-session checklist and test what is deterministic in it.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    rough = sub.add_parser(
        "rough", help="the rough profile of a microscope (exit 3: none)"
    )
    rough.add_argument("stand")
    get = sub.add_parser("fetch", help="the newest prep note of the stand's issue")
    get.add_argument("stand")
    get.add_argument("--issue", type=int, help="read this issue instead of the stand's")
    get.add_argument("--out", help="write the note's text here (UTF-8), not to stdout")
    lines = sub.add_parser("lines", help="what was read, as JSON")
    lines.add_argument("file", help="the checklist; - is stdin")
    chk = sub.add_parser("check", help="the findings (exit 1 when there are any)")
    chk.add_argument("file", help="the checklist; - is stdin")
    return parser


def _cmd_rough(args: argparse.Namespace) -> int:
    name = rough_stand(args.stand, ROOT / "profiles")
    if name is None:
        _say(f"no rough stand for {args.stand}")
        return 3
    _say(name)
    return 0


def _cmd_fetch(args: argparse.Namespace) -> int:
    point = _load_script("smc_dev_point", HERE / "point.py")
    target: str | int = args.issue if args.issue is not None else args.stand
    try:
        note = fetch(target, point.gh_json)
    except ValueError as exc:
        _say(str(exc), sys.stderr)
        return 2
    if note is None:
        _say(f"no '{NOTE_HEADER}' note on {target}", sys.stderr)
        return 1
    body = str(note.get("body") or "")
    _say(f"note: {note.get('html_url', '')} ({note.get('created_at', '')})", sys.stderr)
    if args.out:
        # bytes, not write_text: on Windows text mode turns each \n into \r\n, so a note
        # that already has CRLF would come back with \r\r\n and every line twice (FM-101)
        Path(args.out).write_bytes(body.encode("utf-8"))
    else:
        sys.stdout.buffer.write(body.encode("utf-8"))
        sys.stdout.buffer.flush()
    return 0


def _cmd_lines(args: argparse.Namespace) -> int:
    text = _read(args.file)
    lines = parse(text)
    kinds: dict[str, int] = {}
    for line in lines:
        kinds[line.kind] = kinds.get(line.kind, 0) + 1
    document = {
        "count": len(lines),
        "kinds": kinds,
        "fences_read_as_output": _skipped_counts(_scan(text)),
        "lines": [
            {key: value for key, value in vars(line).items() if key != "whole"}
            for line in lines
        ],
    }
    _say(json.dumps(document, indent=1, ensure_ascii=True))
    return 0


def _skipped_counts(scan: _Scan) -> dict[str, int]:
    """``{language: how many fences}`` read as output, not as commands (D5)."""
    counts: dict[str, int] = {}
    for _, language in scan.skipped:
        counts[language] = counts.get(language, 0) + 1
    return counts


def _cmd_check(args: argparse.Namespace) -> int:
    text = _read(args.file)
    findings = check_real(text)
    scan = _scan(text)
    # A fence in a language that is not a shell's is output, and a checklist whose commands
    # are all in one (```pwsh) reads clean: the line says what was not read (FM-98).
    skipped = _skipped_counts(scan)
    skipped_note = (
        "; fences read as output: "
        + ", ".join(
            f"{name or 'no language'} x{n}" for name, n in sorted(skipped.items())
        )
        if skipped
        else ""
    )
    if not findings:
        smc = sum(1 for line in scan.lines if line.kind == "cli")
        empty = "; nothing was read: is this a checklist?" if not scan.lines else ""
        _say(
            f"ok: {len(scan.lines)} statements read, {smc} of smc, no finding"
            f"{skipped_note}{empty}"
        )
        return 0
    for finding in findings:
        _say(f"L{finding.number}: {finding.text}")
        _say(f"    {finding.problem}")
    _say(f"{len(findings)} finding(s){skipped_note}")
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "rough":
            return _cmd_rough(args)
        if args.command == "fetch":
            return _cmd_fetch(args)
        if args.command == "lines":
            return _cmd_lines(args)
        return _cmd_check(args)
    except (FileNotFoundError, IsADirectoryError, PermissionError) as exc:
        _say(f"rehearse.py: {exc.filename or exc}: {exc.strerror or exc}", sys.stderr)
        return 2
    except UnicodeDecodeError as exc:
        # a note saved as "ANSI" (cp1252) or redirected through PowerShell 5.1 (UTF-16):
        # a bad file is exit 2, and exit 1 stays what it says, a finding
        _say(
            f"rehearse.py: the file is not UTF-8 ({exc.reason}): use fetch --out",
            sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
