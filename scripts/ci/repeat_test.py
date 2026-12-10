"""Run one test N times where it fails, and count the failures (#974).

A fix for a test that failed on a loaded Windows runner proved nothing on the machine
it was written on (#898 and #954 each said so under *Not verified*, and both tests failed
again on 2026-12-10): ``.github/workflows/repeat-test.yml`` runs this on the runner and the
Python of the failing job, and the count of failures goes in the Report.

    python scripts/ci/repeat_test.py --test tests/test_x.py::test_y --count 50 --mode parallel

(or ``REPEAT_TEST``, ``REPEAT_COUNT`` and ``REPEAT_MODE`` in the environment, which is
how the workflow passes its inputs: never through a shell line). It needs
``pytest-repeat==0.9.4``, which the workflow installs and ``pyproject.toml`` does not
list: no test of the suite uses it.

Two measured facts shape it (pytest 9.2.0, pytest-repeat 0.9.4, pytest-xdist 3.8.0):

- pytest runs a repeated node id once, ``--keep-duplicates`` too: the repeat is
  ``--count N``;
- under ``--count N`` (N of 2 or more) the ids change: a plain test is
  ``test_a[1-N]`` ... ``test_a[N-N]``, a parametrized case ``test_p[a-1-N]`` ... and the
  id ``test_p[a]`` selects nothing ("no tests ran"). The ids are therefore given
  explicitly, and a typo does not pass as a test that failed 0 times: a run that
  selected fewer tests than asked is a failure (FM-193, FM-43).
"""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MIN_COUNT = 1
MAX_COUNT = 500
MODES = ("parallel", "serial")
# Windows refuses a command line of more than 32767 characters; the ids are on it.
MAX_COMMAND_CHARS = 30_000
# More failed ids than this are cut: the summary is a count, not the log.
MAX_LISTED = 20
JUNIT = Path("junit-repeat.xml")


def repeat_ids(node: str, count: int) -> list[str]:
    """The ids of ``node`` under ``--count``: ``path::name[i-N]`` or ``path::name[p-i-N]``.

    One test, never a file: a count of failures is about one test, so a node with no
    ``::`` raises. ``--count 1`` makes pytest-repeat parametrize nothing, so the id stays
    the node itself (measured).
    """
    if "::" not in node:
        raise ValueError(
            f"{node!r} is not one test: give path::name (a file or a -k would repeat"
            " several tests and count their failures together)"
        )
    if not MIN_COUNT <= count <= MAX_COUNT:
        raise ValueError(f"count {count} is out of range {MIN_COUNT} to {MAX_COUNT}")
    if count == 1:
        return [node]
    if node.endswith("]"):
        head = node[:-1]
        return [f"{head}-{i}-{count}]" for i in range(1, count + 1)]
    return [f"{node}[{i}-{count}]" for i in range(1, count + 1)]


def command(node: str, count: int, mode: str, junit: Path) -> list[str]:
    """The pytest command line: ``parallel`` as the suite's ``-n auto`` step, ``serial`` in order.

    ``parallel`` puts copies of the test on every worker at once (the load under which
    the failures were seen); ``serial`` is the wall-clock step's mode. The explicit
    ``-m "not hardware"`` replaces the one of ``addopts``: a hardware test selected by
    its id matches nothing and is never repeated here (FM-192).
    """
    if mode not in MODES:
        raise ValueError(f"mode {mode!r} is not one of {', '.join(MODES)}")
    ids = repeat_ids(node, count)
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "--count",
        str(count),
        "-m",
        "not hardware",
        "--junitxml",
        str(junit),
        *(["-n", "auto"] if mode == "parallel" else []),
        *ids,
    ]
    if sum(len(part) + 1 for part in cmd) > MAX_COMMAND_CHARS:
        raise ValueError(
            f"{count} ids of {node!r} do not fit on a command line (Windows takes 32767"
            " characters): lower the count"
        )
    return cmd


@dataclass
class Tally:
    """What the JUnit file says: tests that ran, the failed ones by name, the skipped.

    A skipped test did not run: it is counted apart, and is not one of ``ran``, so a
    test that skips every time cannot read as 0 failures of N.
    """

    ran: int = 0
    failed: list[str] = field(default_factory=list)
    skipped: int = 0


def tally(junit: Path) -> Tally:
    """Count the testcases of a JUnit file; a missing or unparsable file is ``ran=0``.

    A ``failure`` or an ``error`` child is a failure (a fixture that fails is one too),
    named ``classname::name`` as the nightly's report names it.
    """
    found = Tally()
    try:
        root = ET.parse(junit).getroot()
    except (ET.ParseError, OSError):
        return found
    for case in root.iter("testcase"):
        if case.find("skipped") is not None:
            found.skipped += 1
            continue
        found.ran += 1
        if case.find("failure") is not None or case.find("error") is not None:
            name = case.get("name", "")
            classname = case.get("classname", "")
            found.failed.append(f"{classname}::{name}" if classname else name)
    return found


def verdict(node: str, count: int, mode: str, where: str, t: Tally) -> tuple[str, int]:
    """The text for the Report and the exit code: 0 only when ``count`` tests ran and passed.

    ``0 failed of 0`` is not a count: a typo, a hardware test or a parametrized id that
    was not given as the failure names it selects nothing, and the line says so and
    exits 1. Fewer runs than asked says so too (a worker that died, a collection error).
    """
    head = f"`{node}` x{count}, {mode}, {where}: {len(t.failed)} failed of {t.ran}"
    notes: list[str] = []
    if t.skipped:
        notes.append(f"{t.skipped} skipped (a skip is not a run)")
    if t.ran == 0:
        notes.append(
            "matched no test (a typo, a hardware test, or a parametrized id: give it"
            " as the failure names it)"
        )
    elif t.ran != count:
        notes.append(f"{t.ran} ran, {count} were asked: the count above is not N")
    line = head + (" - " + "; ".join(notes) if notes else "")
    lines = [line]
    lines += [f"- {name}" for name in t.failed[:MAX_LISTED]]
    if len(t.failed) > MAX_LISTED:
        lines.append(f"- and {len(t.failed) - MAX_LISTED} more")
    ok = t.ran == count and not t.failed
    return "\n".join(lines), 0 if ok else 1


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--test", default=os.environ.get("REPEAT_TEST", ""))
    parser.add_argument("--count", default=os.environ.get("REPEAT_COUNT", "50"))
    parser.add_argument("--mode", default=os.environ.get("REPEAT_MODE", "parallel"))
    return parser.parse_args(argv)


def main(
    argv: list[str] | None = None, run: Callable[..., Any] = subprocess.run
) -> int:
    """Run pytest on the repeated ids, print the verdict and add it to the step summary.

    pytest is started without a shell and without capturing, so that the log shows it as
    it goes; the job's own timeout bounds it. A pytest that ended with a code that the
    tally does not explain (a crash, a collection error) fails the run whatever the
    JUnit file says.
    """
    args = _arguments(argv)
    # The test id is typed by whoever dispatches the run and is printed back in the
    # verdict: a redirected stdout on Windows is cp1252 and strict (FM-20), and an
    # UnicodeEncodeError there would end the step before the summary is written.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")
    try:
        count = int(args.count)
        cmd = command(args.test, count, args.mode, JUNIT)
    except ValueError as error:
        print(f"::error::{error}")
        return 2
    # A file left by an earlier run must not be read as this run's.
    JUNIT.unlink(missing_ok=True)
    done = run(cmd, check=False)
    code = int(getattr(done, "returncode", 0) or 0)
    where = f"{platform.system()} py{platform.python_version()}"
    found = tally(JUNIT)
    text, status = verdict(args.test, count, args.mode, where, found)
    # Code 1 is "some test failed", which the tally shows; any other non-zero code, or a 1
    # with no failed test in the file, is something the count does not explain.
    if code != 0 and not (code == 1 and found.failed):
        text += f"\npytest exited with code {code}, which the count does not explain"
        status = 1
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        # utf-8 and "\n": the default of a Windows runner is cp1252 and CRLF.
        with Path(summary).open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"### repeat a test\n\n{text}\n")
    return status


if __name__ == "__main__":
    sys.exit(main())
