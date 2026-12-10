"""Run a nightly again once when a job of it never had a runner (ADR-0009).

On 2026-12-10 the macOS job of the nightly sat 15 minutes in the queue, was cancelled
with ``runner_id`` 0 and no step, and made the whole run ``failure`` while none of its
tests had run: nobody could tell from the run list that the code was fine. This script is
run by ``.github/workflows/rerun-starved.yml`` after ``CI`` completes:

    RUN_ID=<run> GITHUB_REPOSITORY=<owner/repo> python3 scripts/ci/rerun_starved.py

and runs ``gh run rerun <id> --failed`` (the jobs that did not succeed, nothing else) when,
and only when:

- the run is a ``schedule`` or a ``workflow_dispatch`` (the run of a push or of a pull
  request that ``concurrency`` cancelled looks the same: ``runner_id`` 0, no step, and is
  no failure of ours);
- it is the first attempt (once: a second starved job is the owner's to see);
- every job that did not succeed is starved (``nightly_report.starved_only``). A job
  that ran and failed is never run again, which would hide a flake (FM-318): it is the
  report's, and the owner's.

The predicate is ``nightly_report``'s, loaded by path and never copied: the report, this
script and ``scripts/dev/point.py`` must agree on what a starved job is (FM-193).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any


def _load_report() -> Any:
    """``nightly_report.py`` loaded once, by path (``scripts/ci`` is no package)."""
    name = "smc_ci_nightly_report"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).resolve().parent / "nightly_report.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


report = _load_report()
# ``gh`` takes the arguments after the program name and the text for its standard input.
Gh = Callable[[list[str], str | None], str]

# The runs that are the full matrix, never cancelled by a newer commit (ci.yml's group).
_EVENTS = ("schedule", "workflow_dispatch")


def decide(
    run: Mapping[str, object], jobs: Sequence[Mapping[str, object]]
) -> tuple[bool, str]:
    """Whether to run ``run`` again, and the one line that says why, in every case."""
    event = run.get("event")
    if event not in _EVENTS:
        return False, (
            f"not run again: the event is {event!r}, only a schedule or a dispatch is"
            " (a push or a pull request cancelled by concurrency looks the same)"
        )
    if run.get("run_attempt") != 1:
        return False, (
            f"not run again: this is attempt {run.get('run_attempt')!r}, a run is run"
            " again once"
        )
    if run.get("conclusion") != "failure":
        return (
            False,
            f"not run again: the run's conclusion is {run.get('conclusion')!r}",
        )
    starved = report.starved_only(jobs)
    if starved:
        return True, (
            "run again: "
            + ", ".join(f"`{name}`" for name in starved)
            + " cancelled before a runner took it"
        )
    if not any(report.is_starved(job) for job in jobs):
        return False, "not run again: no job was cancelled before a runner took it"
    return False, (
        "not run again: a job that had a runner did not succeed beside the starved one,"
        " and a job that ran is never run again (it would hide a flake)"
    )


def main(gh: Gh | None = None) -> int:
    """Read the run and its first attempt's jobs, and run it again when ``decide`` says so.

    Every ``gh`` child has a timeout (``report.run_gh``, FM-31). A call that fails, or an
    answer that is not what the API documents, ends the job red with a line saying which:
    a re-run that did not happen must not read as one that was not needed.
    """
    gh = gh or report.run_gh
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("RUN_ID", "")
    if not repo or not run_id:
        print("::error::RUN_ID and GITHUB_REPOSITORY must both be set")
        return 1
    try:
        run = json.loads(gh(["api", f"repos/{repo}/actions/runs/{run_id}"], None))
        if not isinstance(run, dict):
            raise ValueError(f"run {run_id}: the API did not answer with an object")
        listing = gh(
            [
                "api",
                f"repos/{repo}/actions/runs/{run_id}/attempts/1/jobs",
                "--paginate",
            ],
            None,
        )
        jobs = [
            job
            for page in report._json_documents(listing)
            if isinstance(page, dict)
            for job in page.get("jobs", [])
            if isinstance(job, dict)
        ]
        again, why = decide(run, jobs)
        if again:
            gh(["run", "rerun", run_id, "--failed"], None)
    except (report.GhError, ValueError) as error:
        print(f"::error::{error}")
        return 1
    print(why)
    return 0


if __name__ == "__main__":
    sys.exit(main())
