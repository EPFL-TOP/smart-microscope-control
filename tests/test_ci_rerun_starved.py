"""scripts/ci/rerun_starved.py: a run whose job no runner took is run again once (#974).

On 2026-12-10 the macOS job of the nightly was cancelled with ``runner_id`` 0 and no
steps, and the run read ``failure`` while no test of it had run; the same happened to pull
requests, one of which stopped a lane (#1205). The script decides from two API answers (the
run, the jobs of its first attempt), for a pull request from a third (the runs of its
branch), and calls ``gh run rerun --failed`` or does not. Every call goes through an
injected ``gh``: no network here.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

REPO = "EPFL-TOP/smart-microscope-control"
RUN_ID = "48598047960"
MACOS = "tests (macos-latest, py3.13)"
NUMBER = 1577
WORKFLOW_ID = 364379266
BRANCH = "chore/1154-editor-shift-leftovers"


@pytest.fixture(scope="module")
def rs():
    spec = importlib.util.spec_from_file_location(
        "rerun_starved", ROOT / "scripts" / "ci" / "rerun_starved.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _job(
    name: str, conclusion: str | None, runner_id: int, steps: int
) -> dict[str, object]:
    return {
        "name": name,
        "conclusion": conclusion,
        "runner_id": runner_id,
        "steps": [{"name": f"step {n}", "number": n} for n in range(1, steps + 1)],
    }


def _starved_nightly() -> list[dict[str, object]]:
    # The job records of run 48598047960, attempt 1 (see test_ci_nightly_report.py).
    return [
        _job("lint & types", "success", 1000006592, 11),
        _job("tests (ubuntu-latest, py3.10)", "success", 1000006594, 13),
        _job("tests (windows-latest, py3.11)", "success", 1000006595, 13),
        _job("tests (ubuntu-latest, py3.13)", "success", 1000006596, 13),
        _job(MACOS, "cancelled", 0, 0),
        _job("tests (windows-latest, py3.14)", "success", 1000006597, 13),
        _job("nightly report", "success", 1000006605, 6),
    ]


def _run(**fields: object) -> dict[str, object]:
    return {
        "id": int(RUN_ID),
        "event": "schedule",
        "run_attempt": 1,
        "conclusion": "failure",
        "run_number": NUMBER,
        "workflow_id": WORKFLOW_ID,
        "head_branch": BRANCH,
        "head_repository": {"full_name": REPO},
        **fields,
    }


def _listed(number: int, repository: str = REPO) -> dict[str, object]:
    return {"run_number": number, "head_repository": {"full_name": repository}}


class FakeGh:
    """Answers the reads of the script and records every call."""

    def __init__(
        self,
        run,
        jobs,
        pages: int = 1,
        down: tuple[str, ...] = (),
        branch_runs: list[dict[str, object]] | None = None,
    ) -> None:
        self.run = run
        self.jobs = jobs
        self.pages = pages
        self.down = down
        # The runs of the pull request's branch, newest first; by default only its own.
        self.branch_runs = [_listed(NUMBER)] if branch_runs is None else branch_runs
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], stdin: str | None = None) -> str:
        self.calls.append(list(args))
        if args[:2] == ["run", "rerun"] and "rerun" in self.down:
            raise _gh_error("gh run rerun failed: HTTP 403")
        if args[:3] == ["api", "-X", "GET"]:
            if "listing" in self.down:
                raise _gh_error("gh api repos failed: HTTP 502")
            return json.dumps({"workflow_runs": self.branch_runs})
        if args[0] == "api" and args[1] == f"repos/{REPO}/actions/runs/{RUN_ID}":
            if "run" in self.down:
                raise _gh_error("gh api repos failed: HTTP 502")
            return json.dumps(self.run)
        if args[0] == "api" and args[1].endswith("/attempts/1/jobs"):
            size = max(1, -(-len(self.jobs) // self.pages))
            chunks = [self.jobs[i : i + size] for i in range(0, len(self.jobs), size)]
            chunks = chunks or [[]]
            return "\n".join(
                json.dumps({"total_count": len(self.jobs), "jobs": chunk})
                for chunk in chunks
            )
        return ""

    def reruns(self) -> list[list[str]]:
        return [c for c in self.calls if c[:2] == ["run", "rerun"]]


def _gh_error(message: str) -> Exception:
    return sys.modules["rerun_starved"].report.GhError(message)


@pytest.fixture
def ci_env(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("RUN_ID", RUN_ID)


def test_the_starved_nightly_of_2026_12_10_is_run_again(rs, ci_env, capsys) -> None:
    gh = FakeGh(_run(), _starved_nightly())

    assert rs.main(gh=gh) == 0

    assert gh.reruns() == [["run", "rerun", RUN_ID, "--failed"]]
    # the jobs of the first attempt, every page
    jobs_call = next(c for c in gh.calls if c[1].endswith("/jobs"))
    assert jobs_call[1] == f"repos/{REPO}/actions/runs/{RUN_ID}/attempts/1/jobs"
    assert "--paginate" in jobs_call
    line = capsys.readouterr().out.strip()
    assert line.startswith("run again:")
    assert f"`{MACOS}`" in line


def test_the_jobs_of_every_page_are_read_before_deciding(rs, ci_env) -> None:
    # The starved job is on the last page; the first pages show jobs that succeeded.
    gh = FakeGh(_run(), _starved_nightly(), pages=4)
    assert rs.main(gh=gh) == 0
    assert gh.reruns() == [["run", "rerun", RUN_ID, "--failed"]]


def test_a_dispatch_is_run_again_too(rs, ci_env) -> None:
    gh = FakeGh(_run(event="workflow_dispatch"), _starved_nightly())
    assert rs.main(gh=gh) == 0
    assert len(gh.reruns()) == 1


def test_a_second_attempt_is_never_run_again(rs, ci_env, capsys) -> None:
    # Once: the second attempt starved too is the owner's to see, not a loop.
    gh = FakeGh(_run(run_attempt=2), _starved_nightly())
    assert rs.main(gh=gh) == 0
    assert gh.reruns() == []
    assert "not run again" in capsys.readouterr().out


def test_the_reason_is_one_line_in_every_case(rs) -> None:
    failed = _starved_nightly()
    failed[1] = _job("tests (ubuntu-latest, py3.10)", "failure", 1000006594, 13)
    cases = [
        (_run(), _starved_nightly()),
        (_run(event="pull_request"), _starved_nightly()),
        (_run(event="push"), _starved_nightly()),
        (_run(run_attempt=2), _starved_nightly()),
        (_run(conclusion="success"), _starved_nightly()),
        (_run(), failed),
        (_run(), []),
    ]
    for run, jobs in cases:
        why = rs.decide(run, jobs)[1]
        assert why
        assert "\n" not in why


@pytest.mark.parametrize("event", ["push", None])
def test_a_push_run_is_never_run_again(rs, ci_env, capsys, event) -> None:
    gh = FakeGh(_run(event=event), _starved_nightly())
    assert rs.main(gh=gh) == 0
    assert gh.reruns() == []
    assert "not run again" in capsys.readouterr().out


def _starved_pull_request() -> list[dict[str, object]]:
    # The job records of run 51802772516, attempt 1: the macOS job of #1154's pull request.
    return [
        _job("lint & types", "success", 1000008101, 11),
        _job("tests (ubuntu-latest, py3.13)", "success", 1000008102, 13),
        _job("tests (windows-latest, py3.14)", "success", 1000008103, 13),
        _job(MACOS, "cancelled", 0, 0),
        _job("nightly report", "skipped", 0, 0),
    ]


def test_a_starved_pull_request_run_is_run_again(rs, ci_env, capsys) -> None:
    gh = FakeGh(_run(event="pull_request"), _starved_pull_request())

    assert rs.main(gh=gh) == 0

    assert gh.reruns() == [["run", "rerun", RUN_ID, "--failed"]]
    # The branch's runs are read of the same workflow, and just before the re-run.
    listing = gh.calls[-2]
    assert listing[:4] == [
        "api",
        "-X",
        "GET",
        f"repos/{REPO}/actions/workflows/{WORKFLOW_ID}/runs",
    ]
    assert listing[4:] == [
        "-f",
        "event=pull_request",
        "-f",
        f"branch={BRANCH}",
        "-f",
        "per_page=100",
    ]
    assert capsys.readouterr().out.startswith(f"run again: `{MACOS}`")


def test_a_pull_request_run_that_concurrency_cancelled_is_never_run_again(
    rs, ci_env, capsys
) -> None:
    # A newer push cancels the older run: its conclusion is `cancelled`, and the jobs that
    # had not started look starved (run 51656233005's matrix placeholder: no runner, no
    # step). Only the run's conclusion tells them apart.
    jobs = [
        _job("lint & types", "success", 1000008087, 11),
        {
            "name": "tests (ubuntu-latest, py3.13)",
            "conclusion": "cancelled",
            "runner_id": None,
            "steps": [],
        },
    ]
    assert rs.report.starved_only(jobs)  # positive control: they do look starved
    gh = FakeGh(_run(event="pull_request", conclusion="cancelled"), jobs)

    assert rs.main(gh=gh) == 0

    assert gh.reruns() == []
    assert "conclusion is 'cancelled'" in capsys.readouterr().out


def test_a_pull_request_run_with_a_newer_run_of_its_branch_is_not_run_again(
    rs, ci_env, capsys
) -> None:
    # The re-run would join the pull request's concurrency group, which cancels the run in
    # progress: the newer one.
    gh = FakeGh(
        _run(event="pull_request"),
        _starved_pull_request(),
        branch_runs=[_listed(NUMBER + 3), _listed(NUMBER + 1), _listed(NUMBER)],
    )

    assert rs.main(gh=gh) == 0

    assert gh.reruns() == []
    line = capsys.readouterr().out.strip()
    assert line.startswith("not run again:")
    assert f"run number {NUMBER + 3} " in line
    assert "\n" not in line


def test_a_newer_run_of_a_fork_s_branch_of_the_same_name_does_not_count(
    rs, ci_env
) -> None:
    gh = FakeGh(
        _run(event="pull_request"),
        _starved_pull_request(),
        branch_runs=[_listed(NUMBER + 1, "someone/a-fork"), _listed(NUMBER)],
    )
    assert rs.main(gh=gh) == 0
    assert len(gh.reruns()) == 1


def test_an_older_run_of_the_branch_does_not_count(rs, ci_env) -> None:
    gh = FakeGh(
        _run(event="pull_request"),
        _starved_pull_request(),
        branch_runs=[_listed(NUMBER), _listed(NUMBER - 1)],
    )
    assert rs.main(gh=gh) == 0
    assert len(gh.reruns()) == 1


def test_a_pull_request_run_that_is_refused_asks_for_no_listing(
    rs, ci_env, capsys
) -> None:
    # A job that ran and failed decides it: a newer run must not replace that reason
    # (FM-263), and a listing that cannot be read must not turn the job red.
    jobs = _starved_pull_request()
    jobs[1] = _job("tests (ubuntu-latest, py3.13)", "failure", 1000008102, 13)
    gh = FakeGh(
        _run(event="pull_request"),
        jobs,
        down=("listing",),
        branch_runs=[_listed(NUMBER + 1), _listed(NUMBER)],
    )

    assert rs.main(gh=gh) == 0

    assert [c for c in gh.calls if c[:2] == ["api", "-X"]] == []
    assert gh.reruns() == []
    assert "never run again" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("run_fields", "branch_runs"),
    [
        ({}, []),
        ({}, [_listed(NUMBER - 1)]),
        ({}, [_listed(NUMBER, "someone/a-fork")]),
        ({"run_number": None}, None),
        ({"head_repository": None}, None),
        ({"head_branch": None}, None),
        ({"workflow_id": None}, None),
    ],
    ids=[
        "no-run",
        "not-this-one",
        "only-a-fork-s",
        "no-number",
        "no-repository",
        "no-branch",
        "no-workflow",
    ],
)
def test_a_listing_that_does_not_hold_the_run_is_an_error_and_nothing_is_run(
    rs, ci_env, capsys, run_fields, branch_runs
) -> None:
    # "No newer run" is read from an absence, which means something only in a listing that
    # shows the run itself (FM-256): else the answer is unknown, and unknown is no re-run.
    gh = FakeGh(
        _run(event="pull_request", **run_fields),
        _starved_pull_request(),
        branch_runs=branch_runs,
    )

    assert rs.main(gh=gh) == 1

    assert gh.reruns() == []
    assert capsys.readouterr().out.startswith("::error::")


@pytest.mark.parametrize("answer", ["[]", "{}", '{"workflow_runs": 3}', "not json"])
def test_a_listing_that_is_not_the_api_s_is_an_error_and_nothing_is_run(
    rs, ci_env, capsys, answer
) -> None:
    fake = FakeGh(_run(event="pull_request"), _starved_pull_request())

    def gh(args: list[str], stdin: str | None = None) -> str:
        if args[:3] == ["api", "-X", "GET"]:
            return answer
        return fake(args, stdin)

    assert rs.main(gh=gh) == 1

    assert fake.reruns() == []
    assert capsys.readouterr().out.startswith("::error::")


def test_a_nightly_asks_for_no_listing(rs, ci_env) -> None:
    # A dispatch or a schedule is never cancelled by a newer one (ci.yml's group).
    gh = FakeGh(_run(), _starved_nightly())
    assert rs.main(gh=gh) == 0
    assert [c for c in gh.calls if c[:2] == ["api", "-X"]] == []
    assert len(gh.reruns()) == 1


def test_a_run_with_a_failed_job_is_not_run_again(rs, ci_env, capsys) -> None:
    # A job that ran and failed is a verdict, and a retry would only hide a flake (FM-318):
    # each kind of ending, beside the starved job, stops the re-run. Positive control first.
    assert rs.decide(_run(), _starved_nightly())[0] is True
    for conclusion in ("failure", "timed_out", "startup_failure"):
        jobs = _starved_nightly()
        jobs[1] = _job("tests (ubuntu-latest, py3.10)", conclusion, 1000006594, 13)
        gh = FakeGh(_run(), jobs)
        assert rs.main(gh=gh) == 0
        assert gh.reruns() == [], conclusion
    assert "never run again" in capsys.readouterr().out


def test_a_run_with_no_starved_job_is_not_run_again(rs, ci_env, capsys) -> None:
    only_failed = [
        _job("lint & types", "success", 1000006592, 11),
        _job("tests (ubuntu-latest, py3.13)", "failure", 1000006596, 13),
    ]
    cancelled_while_running = [
        _job("lint & types", "success", 1000006592, 11),
        _job(MACOS, "cancelled", 1000006606, 12),
    ]
    for jobs in (only_failed, cancelled_while_running, []):
        gh = FakeGh(_run(), jobs)
        assert rs.main(gh=gh) == 0
        assert gh.reruns() == []
    assert "no job was cancelled before a runner took it" in capsys.readouterr().out


def test_a_run_that_did_not_fail_is_not_run_again(rs, ci_env) -> None:
    for conclusion in ("success", "cancelled", None):
        gh = FakeGh(_run(conclusion=conclusion), _starved_nightly())
        assert rs.main(gh=gh) == 0
        assert gh.reruns() == []


def test_the_decision_reads_the_predicate_of_the_report_not_a_copy(
    rs, monkeypatch
) -> None:
    # `starved_only` is the report's, loaded by path: changing it changes the decision.
    assert rs.report.__spec__.origin == str(
        ROOT / "scripts" / "ci" / "nightly_report.py"
    )
    monkeypatch.setattr(rs.report, "starved_only", lambda jobs: [])
    assert rs.decide(_run(), _starved_nightly())[0] is False


def test_a_gh_error_says_so_and_exits_1(rs, ci_env, capsys) -> None:
    # A re-run that did not happen must not read as one that was not needed.
    for down, event in (
        (("run",), "schedule"),
        (("rerun",), "schedule"),
        (("listing",), "pull_request"),
        (("rerun",), "pull_request"),
    ):
        gh = FakeGh(_run(event=event), _starved_nightly(), down=down)
        assert rs.main(gh=gh) == 1
        out = capsys.readouterr().out
        assert out.startswith("::error::")
        assert "HTTP" in out


def test_an_answer_that_is_not_the_api_s_ends_in_an_error_not_a_crash(
    rs, ci_env, capsys
) -> None:
    for answer in ("[]", "not json"):

        def gh(args: list[str], stdin: str | None = None, _answer: str = answer) -> str:
            return _answer

        assert rs.main(gh=gh) == 1
        assert capsys.readouterr().out.startswith("::error::")


def test_a_missing_run_id_or_repository_is_an_error(rs, monkeypatch, capsys) -> None:
    monkeypatch.delenv("RUN_ID", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    gh = FakeGh(_run(), _starved_nightly())
    assert rs.main(gh=gh) == 1
    assert gh.calls == []
    assert capsys.readouterr().out.startswith("::error::")


def _code(path: Path) -> str:
    """A workflow's text without its comment lines: a word in a comment proves nothing."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#")) + "\n"


def test_the_workflow_runs_after_ci_with_actions_write_only() -> None:
    text = _code(WORKFLOWS / "rerun-starved.yml")
    assert text.startswith("name: re-run a starved job\n")
    assert (
        "\non:\n  workflow_run:\n    workflows: [CI]\n    types: [completed]\n" in text
    )
    # The one write permission, in the permissions block and not in a comment.
    assert "\npermissions:\n  contents: read\n  actions: write\n\njobs:" in text
    assert text.count("write") == 1
    assert "    name: re-run the jobs no runner took\n" in text
    assert "    timeout-minutes: 10\n" in text
    # A failed run of a pull request, a nightly or a dispatch; a push is never re-run.
    condition = next(
        line for line in text.splitlines() if line.strip().startswith("if:")
    )
    # The whole line: how the parts are joined matters (`&&` between two events would start
    # the job on no run at all, `||` before the parenthesis on every failed one).
    assert condition == (
        "    if: ${{ github.event.workflow_run.conclusion == 'failure'"
        " && (github.event.workflow_run.event == 'pull_request'"
        " || github.event.workflow_run.event == 'schedule'"
        " || github.event.workflow_run.event == 'workflow_dispatch') }}"
    )
    assert "run: python3 scripts/ci/rerun_starved.py\n" in text
    assert "RUN_ID: ${{ github.event.workflow_run.id }}\n" in text
    assert "GH_TOKEN: ${{ github.token }}\n" in text
    assert "GH_REPO: ${{ github.repository }}\n" in text
    # `workflow_run` runs from `main`; no code of a pull request is checked out here.
    assert "ref:" not in text
    assert "pull_request_target" not in text


def test_the_trigger_names_the_workflow_ci_is_called() -> None:
    # `workflows: [CI]` matches the `name:` of ci.yml: a rename there would silence this.
    assert (WORKFLOWS / "ci.yml").read_text(encoding="utf-8").startswith("name: CI\n")
