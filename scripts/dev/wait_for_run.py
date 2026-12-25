"""Wait for a GitHub Actions run, or for a suite's or a ui-check's log, to finish, quietly.

``gh run watch`` and ``gh pr checks --watch`` reprint the whole job tree on
every refresh (about 60 KB of context for one wait, #353), and a worktree's
sandbox refuses the ``until`` loop with ``$(...)`` that the develop skill
used instead (#342, #380). This script polls ``gh run view --json status``
and prints one line at the end.

A run on GitHub::

    python scripts/dev/wait_for_run.py <run-id> [--every 60] [--timeout 3600]

The output of a suite that runs in the background (``pytest -n auto -q >
pytest-run.txt``), which it follows until pytest's own summary line is the last
line of the file, instead of a ``tail`` call every few seconds (about a hundred
of them for one seven-minute suite, #988)::

    python scripts/dev/wait_for_run.py --log pytest-run.txt [--every 5] [--timeout 100]

The same call follows the ``progress.log`` that ``ui_snap.py`` writes into its ``--out``
(a line per state as it ends), until its last line, ``ui-check: exit <code>``::

    python scripts/dev/wait_for_run.py --log <out>/progress.log [--every 5] [--timeout 100]

A log that Windows PowerShell 5.1 wrote with ``>`` is UTF-16 with a byte-order mark, and is
read as UTF-16.

**A call of this script in the foreground ends by itself under the limit of the
harness**: a Bash call with no ``timeout`` is moved to the background at 120 s and one
with an explicit ``timeout`` at 180 s (measured 2026-12-17), and a subagent is not woken
when a background command ends. ``--every 30 --timeout 100`` (``--every 5`` for a
log) is the call that fits under both: it ends at 100 s whatever the run is doing, and
is started again while it says ``still``. The last sleep is what is left of the
timeout: ``--every 60 --timeout 130`` ended at 180 s when it slept 60 s a third time
(#977's Report). A top-level session can use the default timeout in a background call
instead, and is woken when it ends.

Exit code: 0 when the run's conclusion is ``success`` (or the log's summary has no
failure and no error, or its ``ui-check`` ended with exit 0), 1 for any other conclusion,
2 on a timeout (the line on stderr starts ``run ...: still`` or ``log ...: still``) or a
``gh`` error (``wait_for_run:``). A log that keeps its size is not by itself a run that
died: the end of a suite can be silent for minutes, and ``/develop`` step 10 says how to
tell the two apart.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

# How much of the end of a log is read at each poll: a suite's summary is its last
# line, and a run that printed megabytes is not read whole every few seconds.
_TAIL_BYTES = 16384
# One `gh` call is given at most this long, and at most what is left of the timeout, but
# never less than `_GH_FLOOR_S`: a call of `--timeout 100` ends within a few seconds of it,
# under the 120 s of a foreground call.
_GH_TIMEOUT_S = 30.0
_GH_FLOOR_S = 5.0
_LAST_LINE_CHARS = 120
# pytest's last line: `16152 passed, 154 skipped, 2 xfailed in 478.90s (0:07:58)`, with
# an `=` rule around it when the run is not `-q`, or `no tests ran in 0.01s`.
_SUMMARY = re.compile(
    r"^=*\s*(?P<counts>\d+ [a-z]+(?:, \d+ [a-z]+)*|no tests ran) in \d+(?:\.\d+)?s"
    r"(?: \(\d+:\d{2}:\d{2}\))?\s*=*$"
)
_COUNT = re.compile(r"(\d+) ([a-z]+)")
# `xfailed` is a pass and `failed` is not: the words are compared whole.
_BAD = {"failed", "error", "errors"}
# `ui_snap.py`'s last line in its `progress.log` (`ui_snap.END_LINE`): the end of a run of about
# twelve minutes whose PNGs and `summary.txt` are read after it (#1025, #1067, #1113).
_UI_CHECK_END = re.compile(r"^ui-check: exit (?P<code>\d+)$")
_UI_CHECK = "ui-check:"
# A log that PowerShell 5.1 wrote with `>` starts with a byte-order mark and is UTF-16: read as
# UTF-8 it is a NUL between every two letters, and no line of it is ever a summary (#1113).
_UTF16_BOMS = {b"\xff\xfe": "utf-16-le", b"\xfe\xff": "utf-16-be"}


def _view(run_id: str, timeout: float = _GH_TIMEOUT_S) -> dict[str, str]:
    """``gh run view``'s answer; ``RuntimeError`` when ``gh`` does not run, hangs or fails.

    A child with a timeout (FM-31): the docstring's promise that a call ends at its
    ``--timeout`` holds only if a ``gh`` that stalls cannot hold the call past it, and
    a ``gh`` that is not installed is an error of the wait (exit 2), not a traceback
    with exit 1, which a caller reads as a run that failed.
    """
    try:
        proc = subprocess.run(
            ["gh", "run", "view", run_id, "--json", "status,conclusion,url"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"gh did not answer in {timeout:.0f} s") from None
    except OSError as exc:
        raise RuntimeError(f"gh did not run: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    data: dict[str, str] = json.loads(proc.stdout)
    return data


def summary_verdict(last_line: str) -> bool | None:
    """Whether pytest's summary line ``last_line`` is a clean run; ``None`` if it is not a summary.

    A progress line (``....  [ 97%]``) and a line of a test's own output are not the
    end of the run: only the line pytest prints last, with its counts and its time.
    """
    match = _SUMMARY.match(last_line.strip())
    if match is None:
        return None
    words = {word for _, word in _COUNT.findall(match.group("counts"))}
    return not (words & _BAD) and match.group("counts") != "no tests ran"


def log_verdict(last_line: str) -> bool | None:
    """Whether the run whose log ends with ``last_line`` was clean; ``None`` while it goes on.

    ``ui-check``'s own last line, or else pytest's summary. Its exit 3 ("read the output") is
    not a clean run: the wait ends 1 and the line it prints says which code it was.
    """
    match = _UI_CHECK_END.match(last_line.strip())
    if match is not None:
        return match.group("code") == "0"
    return summary_verdict(last_line)


def _tail(path: Path) -> tuple[str, int] | None:
    """The end of ``path`` as text and the file's size, or ``None`` when it is not there or not readable yet.

    Decoded leniently: a console that writes cp1252 must not end the wait, and the
    summary is ASCII; a UTF-8 BOM (an editor's, a PowerShell 7 ``Out-File``) is not
    part of the first line, and a UTF-16 one says how the whole file is read, from an even
    byte of it so that no code unit is cut in two. A Windows sharing violation on a log
    that the redirecting program has just created is ``PermissionError``, a wait like a
    file not there yet; any other ``OSError`` is the caller's.
    """
    try:
        with path.open("rb") as handle:
            codec = _UTF16_BOMS.get(handle.read(2))
            handle.seek(0, 2)
            size = handle.tell()
            start = max(0, size - _TAIL_BYTES)
            if codec is not None:
                start += start % 2
            handle.seek(start)
            data = handle.read()
    except (FileNotFoundError, PermissionError):
        return None
    if codec is None:
        return data.decode("utf-8-sig", errors="replace"), size
    return data.decode(codec, errors="replace").removeprefix(chr(0xFEFF)), size


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _last_line(text: str) -> str:
    lines = _lines(text)
    return lines[-1] if lines else ""


def _nap(every: float, deadline: float) -> None:
    """Sleep ``every`` seconds, or what is left before ``deadline`` if that is less."""
    time.sleep(max(0.0, min(every, deadline - time.monotonic())))


def wait_run(run_id: str, every: float, timeout: float) -> int:
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        try:
            data = _view(run_id, max(_GH_FLOOR_S, min(_GH_TIMEOUT_S, left)))
        except (RuntimeError, json.JSONDecodeError) as exc:
            print(f"wait_for_run: {exc}", file=sys.stderr)
            return 2
        if data.get("status") == "completed":
            conclusion = data.get("conclusion") or "unknown"
            print(f"run {run_id}: {conclusion} {data.get('url', '')}")
            return 0 if conclusion == "success" else 1
        if time.monotonic() >= deadline:
            print(
                f"run {run_id}: still {data.get('status')} after {timeout:.0f} s",
                file=sys.stderr,
            )
            return 2
        _nap(every, deadline)


def wait_log(path: Path, every: float, timeout: float) -> int:
    deadline = time.monotonic() + timeout
    while True:
        try:
            tail = _tail(path)
        except OSError as exc:
            print(f"wait_for_run: {exc}", file=sys.stderr)
            return 2
        if tail is not None:
            line = _last_line(tail[0])
            verdict = log_verdict(line)
            if verdict is not None:
                # What a ui-check reached, the line before its end: read before the PNGs.
                before = _lines(tail[0])[-2:-1]
                if (
                    _UI_CHECK_END.match(line)
                    and before
                    and before[0].startswith(_UI_CHECK)
                ):
                    print(f"log {path}: {before[0]}")
                print(f"log {path}: {line}")
                return 0 if verdict else 1
        if time.monotonic() >= deadline:
            if tail is None:
                print(
                    f"log {path}: still not there or not readable after {timeout:.0f} s",
                    file=sys.stderr,
                )
            else:
                shown = _last_line(tail[0])[:_LAST_LINE_CHARS]
                print(
                    f"log {path}: still running after {timeout:.0f} s, {tail[1]} bytes,"
                    f" last line: {shown}",
                    file=sys.stderr,
                )
            return 2
        _nap(every, deadline)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument(
        "run_id",
        nargs="?",
        help="the run id, as `gh pr checks` or `gh run list` prints it",
    )
    ap.add_argument(
        "--log",
        type=Path,
        metavar="PATH",
        help="wait for the summary line of the pytest output in this file instead",
    )
    ap.add_argument(
        "--every",
        type=float,
        default=None,
        help="seconds between reads (default: 60 for a run, 5 for a log)",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=3600.0,
        help="seconds before giving up (100 for a call in the foreground)",
    )
    ns = ap.parse_args(argv)
    if (ns.run_id is None) == (ns.log is None):
        ap.error("give a run id or --log PATH, not both and not neither")
    if ns.log is not None:
        return wait_log(ns.log, 5.0 if ns.every is None else ns.every, ns.timeout)
    return wait_run(ns.run_id, 60.0 if ns.every is None else ns.every, ns.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
