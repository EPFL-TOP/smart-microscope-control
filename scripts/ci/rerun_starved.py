"""Run a CI run again once when a job of it never had a runner (ADR-0009).

On 2026-12-10 the macOS job of the nightly sat 15 minutes in the queue, was cancelled
with ``runner_id`` 0 and no step, and made the whole run ``failure`` while none of its
tests had run: nobody could tell from the run list that the code was fine. Pull requests
met it too, and one stood red for a night and stopped its lane (#1205). This script is run
by ``.github/workflows/rerun-starved.yml`` after ``CI`` completes:

    RUN_ID=<run> GITHUB_REPOSITORY=<owner/repo> python3 scripts/ci/rerun_starved.py

and runs ``gh run rerun <id> --failed`` (the jobs that did not succeed, nothing else) when,
and only when:

- the run is a ``pull_request``, a ``schedule`` or a ``workflow_dispatch`` (a push to
  ``main`` is not: nobody asked);
- its conclusion is ``failure``. A run that ``concurrency`` cancelled ends ``cancelled``,
  and the jobs it had not started look starved (``runner_id`` empty, no step), so this rule
  is what keeps it out;
- it is the first attempt (once: a second starved job is the owner's to see);
- every job that did not succeed is starved (``nightly_report.starved_only``). A job
  that ran and failed is never run again, which would hide a flake (FM-318): it is the
  report's, and the owner's;
- for a pull request, no newer run of its branch exists. A re-run joins the concurrency
  group of its pull request, which cancels the run in progress: the newer one, whose jobs
  are the ones the pull request shows. A push that arrives between this read and the
  re-run, about a second, is not covered.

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

# A push to ``main`` is left out: its red stops the merges, which the lead reads.
_EVENTS = ("pull_request", "schedule", "workflow_dispatch")


def decide(
    run: Mapping[str, object], jobs: Sequence[Mapping[str, object]]
) -> tuple[bool, str]:
    """Whether ``run`` and its jobs call for a re-run, and the one line that says why.

    For a pull request the answer is not the last word: ``superseded_by`` asks the API
    whether a newer run exists.
    """
    event = run.get("event")
    if event not in _EVENTS:
        return False, (
            f"not run again: the event is {event!r}, only a pull request, a schedule or"
            " a dispatch is"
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


def _repository(run: Mapping[str, object]) -> str | None:
    """The repository a run's head branch is in: a fork may use our branch names."""
    repository = run.get("head_repository")
    if not isinstance(repository, Mapping):
        return None
    name = repository.get("full_name")
    return name if isinstance(name, str) else None


def superseded_by(
    run: Mapping[str, object], listing: Sequence[Mapping[str, object]]
) -> int | None:
    """The ``run_number`` of a newer run of ``run``'s own branch, or ``None``.

    ``listing`` is the runs of the same workflow for the same branch name, newest first.
    "None newer" is read from an absence, so the listing must show ``run`` itself to mean
    something (FM-256): one that does not raises ``ValueError``, and nothing is run again.
    """
    number = run.get("run_number")
    repository = _repository(run)
    if not isinstance(number, int) or repository is None:
        raise ValueError("the run has no run_number or no head repository")
    numbers = [
        n
        for other in listing
        if _repository(other) == repository
        and isinstance(n := other.get("run_number"), int)
    ]
    newer = max((n for n in numbers if n > number), default=None)
    if newer is None and number not in numbers:
        raise ValueError(f"the branch's runs do not hold run number {number}")
    return newer


def _branch_runs(
    gh: Gh, repo: str, run: Mapping[str, object]
) -> list[Mapping[str, object]]:
    """The newest runs of this run's workflow for its branch, pull requests only."""
    workflow, branch = run.get("workflow_id"), run.get("head_branch")
    if not workflow or not branch:
        raise ValueError("the run has no workflow_id or no head_branch")
    # One page is enough: the listing is newest first, and a newer run is what is asked.
    answer = json.loads(
        gh(
            [
                "api",
                "-X",
                "GET",
                f"repos/{repo}/actions/workflows/{workflow}/runs",
                "-f",
                "event=pull_request",
                "-f",
                f"branch={branch}",
                "-f",
                "per_page=100",
            ],
            None,
        )
    )
    runs = answer.get("workflow_runs") if isinstance(answer, dict) else None
    if not isinstance(runs, list):
        raise ValueError(f"branch {branch}: the API did not answer with a run list")
    return [r for r in runs if isinstance(r, dict)]


def main(gh: Gh | None = None) -> int:
    """Read the run and its first attempt's jobs, and run it again when it is called for.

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
        # Read last, just before the re-run: the time a newer push could fall into.
        if again and run.get("event") == "pull_request":
            newer = superseded_by(run, _branch_runs(gh, repo, run))
            if newer is not None:
                again = False
                why = (
                    f"not run again: run number {newer} of the same branch is newer,"
                    " and a re-run would cancel it (one concurrency group a pull"
                    " request)"
                )
        if again:
            gh(["run", "rerun", run_id, "--failed"], None)
    except (report.GhError, ValueError) as error:
        print(f"::error::{error}")
        return 1
    print(why)
    return 0


if __name__ == "__main__":
    sys.exit(main())
