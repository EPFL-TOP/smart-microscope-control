"""Install Micro-Manager's demo/test device adapters for CI, authenticated.

``mmcore install --test-adapters`` lists releases through the *unauthenticated*
GitHub API, which the shared CI runners exhaust (``HTTP 403: rate limit
exceeded`` — seen on macOS in PR #40). This performs the same three steps
with ``gh`` and the job's ``GH_TOKEN``: pick the newest release of
micro-manager/mm-test-adapters whose tag starts with this pymmcore's device
interface version, download the platform zip, unpack it where pymmcore-plus
looks (``find_micromanager``). A ``gh`` call that fails for a short GitHub or network
reason (a 5xx, a timeout, a reset) is tried again, three tries in all, and says so on
stderr; a 4xx is not (#690).

    GH_TOKEN=... python scripts/ci/install_mm_test_adapters.py [--dest DIR]
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = "micro-manager/mm-test-adapters"


def device_interface_version() -> str:
    try:
        from pymmcore_plus.install import PYMMCORE_DIV

        return str(PYMMCORE_DIV)
    except ImportError:  # older/newer layout: parse "12.5.0.75.0"
        import pymmcore

        return pymmcore.__version__.split(".")[3]


def platform_string() -> str:
    from pymmcore_plus.install import _get_platform_arch_string

    return str(_get_platform_arch_string())


# A GitHub hiccup must not turn a job red: a red job stops the merges (CLAUDE.md), and the
# Windows job of #665 went red on one `HTTP 503` of `gh api .../releases` and passed on a
# rerun. Three tries in all, the pauses between two tries (so none after the last).
PAUSES_S = (5, 15)
TRIES = len(PAUSES_S) + 1

# What `gh` prints for a short GitHub failure: the pattern of scripts/dev/lane.py
# (`_TRANSIENT`), copied because a CI script does not import `scripts/dev`. A 4xx (a missing
# release, a refused token, a rate limit) is no hiccup: asking again gives the same answer,
# so it is not listed. Measured: `gh api` prints `gh: Not Found (HTTP 404)` and `gh release
# download` of a missing tag prints `release not found`; neither matches.
_TRANSIENT = re.compile(
    r"HTTP 5\d\d|bad gateway|service unavailable|gateway time-?out|server error|"
    r"unexpected end of JSON input|unexpected EOF|: EOF\b|timed out|timeout|"
    r"deadline exceeded|connection reset|forcibly closed|connection attempt failed|"
    r"connection was aborted",
    re.IGNORECASE,
)
# A child sharing the console can change its code page (FM-22): no `gh` child gets one.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# The two things a test replaces, so that no real `gh` runs and no real pause is taken (FM-44).
_run = subprocess.run
_sleep = time.sleep


def is_transient(stderr: str) -> bool:
    """Whether a failed ``gh`` call's stderr is a short GitHub or network failure."""
    return _TRANSIENT.search(stderr) is not None


def _reason(stderr: str) -> str:
    """A few words for the log: ``HTTP 503``, else the first line of what ``gh`` said."""
    status = re.search(r"HTTP 5\d\d", stderr)
    if status:
        return status.group(0)
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[0][:80] if lines else "no message"


def gh(*args: str) -> str:
    """``gh``'s stdout; a short failure is tried again, any other one ends the run.

    The end is ``SystemExit`` with the last stderr in its message (exit status 1), so the
    log of a red job says what GitHub answered.
    """
    label = " ".join(args[:2])
    for attempt, pause in enumerate((*PAUSES_S, None), start=1):
        try:
            proc = _run(
                ["gh", *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
        except FileNotFoundError:
            raise SystemExit("gh is not installed or not on PATH") from None
        if proc.returncode == 0:
            return str(proc.stdout)
        stderr = str(proc.stderr).strip()
        if not is_transient(stderr):
            raise SystemExit(f"gh {label} failed ({proc.returncode}): {stderr}")
        if pause is None:
            raise SystemExit(f"gh {label} failed after {TRIES} tries: {stderr}")
        print(
            f"gh {label} failed ({_reason(stderr)}): try {attempt + 1} of {TRIES}"
            f" in {pause} s",
            file=sys.stderr,
        )
        _sleep(pause)
    raise AssertionError("unreachable: the last pause is None")  # pragma: no cover


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--dest", default=None, help="install directory (default: pymmcore-plus's)"
    )
    ns = ap.parse_args(argv)

    from pymmcore_plus.install import USER_DATA_MM_PATH

    dest_root = Path(ns.dest) if ns.dest else Path(USER_DATA_MM_PATH)
    div = device_interface_version()
    releases = json.loads(gh("api", f"repos/{REPO}/releases?per_page=100"))
    tags = sorted(
        (
            str(r["tag_name"])
            for r in releases
            if str(r["tag_name"]).startswith(f"{div}.")
        ),
        reverse=True,
    )
    if not tags:
        print(f"no {REPO} release for device interface {div}", file=sys.stderr)
        return 1
    tag = tags[0]
    dest = dest_root / f"Micro-Manager-{tag}"
    if dest.exists() and any(dest.iterdir()):
        print(f"already installed: {dest}")
        return 0

    filename = f"mm-test-adapters-{platform_string()}.zip"
    with tempfile.TemporaryDirectory() as tmp:
        gh(
            "release",
            "download",
            tag,
            "--repo",
            REPO,
            "--pattern",
            filename,
            "--dir",
            tmp,
            # `gh` creates the file when the body starts: a try that was cut leaves it, and
            # the next one stops with "already exists" (measured), which is not transient.
            # The directory is this run's own, so nothing is lost by overwriting.
            "--clobber",
        )
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(Path(tmp) / filename) as zf:
            zf.extractall(dest)
    if platform.system() == "Darwin":
        subprocess.run(
            ["xattr", "-r", "-d", "com.apple.quarantine", str(dest)], check=False
        )
    print(f"installed {tag} -> {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
