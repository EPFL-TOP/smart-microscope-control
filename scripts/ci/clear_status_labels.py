"""Remove the ``status:`` labels of an issue that was just closed.

Nothing removed ``status: in-review`` when a merge closed its issue, and three Points in a
row took it off by hand, five, six and seven issues at a time (#690). The workflow of the same
name runs this when an issue is closed, so nobody has to remember.

    GH_TOKEN=... GITHUB_REPOSITORY=owner/repo python scripts/ci/clear_status_labels.py ISSUE

The labels are read from the issue as it is now (not from the event, which may be older) and
deleted one by one through the REST route: ``gh issue edit`` reads the issue's project cards
through GraphQL, which the workflow's token is refused. A label already gone is no failure
(someone removed it in between). Exit 0 when the issue holds no status label at the end, 1
when a call failed (the message says which); a label left on a closed issue is what happens
today, so a failure costs nothing more than the hand it replaces.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from urllib.parse import quote

STATUS_PREFIX = "status:"

# What a test replaces, so that no real `gh` runs.
_run = subprocess.run
# A child sharing the console can change its code page (FM-22): no `gh` child gets one.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def status_labels(names: list[str]) -> list[str]:
    """The labels that say where an issue stands in the loop (``status: in-review`` ...)."""
    return [name for name in names if name.startswith(STATUS_PREFIX)]


def _gh(*args: str) -> tuple[int, str, str]:
    proc = _run(
        ["gh", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        creationflags=_NO_WINDOW,
    )
    return int(proc.returncode), str(proc.stdout), str(proc.stderr).strip()


def _positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError(f"{text} is not an issue number")
    return number


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("issue", type=_positive, help="the number of the closed issue")
    ns = ap.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        raise SystemExit("GITHUB_REPOSITORY is not set: say which repository")
    number = ns.issue
    base = f"repos/{repo}/issues/{number}/labels"

    try:
        code, out, err = _gh("api", base, "--paginate", "--jq", ".[].name")
        if code != 0:
            print(f"could not read the labels of #{number}: {err}", file=sys.stderr)
            return 1
        found = status_labels([line.strip() for line in out.splitlines()])
        if not found:
            print(f"no status label on #{number}")
            return 0
        failed = 0
        for name in found:
            # safe="": a slash in a name is part of the name, not a step of the path.
            code, _, err = _gh("api", "-X", "DELETE", f"{base}/{quote(name, safe='')}")
            if code == 0:
                print(f"removed {name} from #{number}")
            elif "HTTP 404" in err:
                print(f"already gone: {name}")
            else:
                failed += 1
                print(f"could not remove {name} from #{number}: {err}", file=sys.stderr)
    except FileNotFoundError:
        print("gh is not installed or not on PATH", file=sys.stderr)
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
