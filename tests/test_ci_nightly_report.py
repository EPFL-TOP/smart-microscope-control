"""scripts/ci/nightly_report.py: the nightly's one issue (ADR-0009).

The report opens an issue when the full matrix fails, adds a line when the
next run is red too, and closes it on a green run. Every call to GitHub goes
through an injected ``gh``, so these tests never touch the network.
"""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"

TODAY = "2026-11-05"
RUN_URL = "https://github.com/EPFL-TOP/smart-microscope-control/actions/runs/123"

# The variables the CI sets on every step (FM-84): removed before main() reads them.
_CI_VARIABLES = (
    "GITHUB_REPOSITORY",
    "GITHUB_RUN_ID",
    "GITHUB_SERVER_URL",
    "GITHUB_REF_NAME",
    "GITHUB_SHA",
    "GITHUB_ACTIONS",
    "LINT_RESULT",
    "TEST_RESULT",
    "JUNIT_DIR",
)


@pytest.fixture(scope="module")
def rep():
    spec = importlib.util.spec_from_file_location(
        "nightly_report", ROOT / "scripts" / "ci" / "nightly_report.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FakeGh:
    """Records every call and answers the few the report makes."""

    def __init__(self, issues=None, jobs=None) -> None:
        self.calls: list[tuple[list[str], str | None]] = []
        self.issues = issues if issues is not None else []
        self.jobs = jobs if jobs is not None else []

    def __call__(self, args: list[str], stdin: str | None = None) -> str:
        self.calls.append((list(args), stdin))
        if args[:2] == ["issue", "list"]:
            return json.dumps(self.issues)
        if args[0] == "api":
            return json.dumps({"total_count": len(self.jobs), "jobs": self.jobs})
        if args[:2] == ["issue", "create"]:
            return "https://github.com/EPFL-TOP/smart-microscope-control/issues/999\n"
        return ""

    def verbs(self) -> list[str]:
        """The writes: ``issue create``, ``issue edit`` ... (reads are not listed)."""
        return [
            " ".join(a[:2]) for a, _ in self.calls if a[0] == "issue" and a[1] != "list"
        ]


def _write_junit(directory: Path, artifact: str, xml: str) -> Path:
    folder = directory / artifact
    folder.mkdir(parents=True)
    path = folder / "junit.xml"
    path.write_text(xml, encoding="utf-8")
    return path


def _suite(*cases: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">'
        + "".join(cases)
        + "</testsuite></testsuites>"
    )


PASS = '<testcase classname="tests.unit.test_a" name="test_fine" time="0.01"/>'
FAIL = (
    '<testcase classname="tests.unit.test_b" name="test_breaks[case-1]" time="0.02">'
    '<failure message="assert 1 == 2">trace</failure></testcase>'
)
ERROR = (
    '<testcase classname="tests.test_c" name="test_setup_dies" time="0">'
    '<error message="fixture failed">trace</error></testcase>'
)
SKIP = (
    '<testcase classname="tests.test_d" name="test_skipped" time="0">'
    '<skipped type="pytest.skip" message="no mm"/></testcase>'
)


# --- the state of the run -----------------------------------------------


@pytest.mark.parametrize(
    ("lint", "test"),
    [
        ("failure", "success"),
        ("success", "failure"),
        ("failure", "skipped"),
        ("failure", "failure"),
    ],
)
def test_a_failed_job_makes_the_nightly_red(rep, lint, test) -> None:
    assert rep.state(lint, test) == "red"


@pytest.mark.parametrize(
    ("lint", "test"),
    [
        ("cancelled", "skipped"),
        ("success", "cancelled"),
        ("success", "skipped"),
        ("skipped", "skipped"),
        ("", ""),
        ("success", "something-new"),
        (
            "success",
            "abandoned",
        ),  # a matrix entry that never got a runner (measured, #353)
    ],
)
def test_a_cancelled_or_skipped_run_is_neither_red_nor_green(rep, lint, test) -> None:
    # A run cut short says nothing about the code: it must neither open nor close the issue.
    assert rep.state(lint, test) == "unknown"


def test_a_green_run_is_green_only_when_lint_and_tests_both_succeeded(rep) -> None:
    assert rep.state("success", "success") == "green"
    assert rep.state("success", "skipped") != "green"
    assert rep.state("skipped", "success") != "green"
    assert rep.state("cancelled", "success") != "green"


def test_a_cancelled_test_job_does_not_hide_a_red_lint(rep) -> None:
    # Both hold: lint failed and the tests were then cancelled. Red wins over unknown.
    assert rep.state("failure", "cancelled") == "red"


def test_the_nightly_of_main_has_the_plain_title_and_a_branch_its_own(rep) -> None:
    assert rep.issue_title("main") == "CI nightly red"
    assert rep.issue_title("chore/x") == "CI nightly red (chore/x)"
    assert rep.TITLE == "CI nightly red"


def test_the_issue_is_found_by_its_exact_title(rep) -> None:
    issues = [
        {"number": 7, "title": "CI nightly red (chore/x)"},
        {"number": 9, "title": "CI nightly red"},
        {"number": 4, "title": "CI nightly red"},
        {"number": 3, "title": "CI nightly red, again"},
    ]
    assert (
        rep.find_issue(issues, "CI nightly red") == 4
    )  # the first it finds: the oldest
    assert rep.find_issue(issues, "CI nightly red (chore/x)") == 7
    assert rep.find_issue(issues, "CI nightly red (other)") is None
    assert rep.find_issue([], "CI nightly red") is None


# --- what is done to the issue ---------------------------------------------


def test_red_with_no_open_issue_creates_one(rep) -> None:
    gh = FakeGh()
    rep.act("red", "CI nightly red", None, "THE BODY", RUN_URL, gh, today=TODAY)
    assert gh.verbs() == ["issue create"]
    args, stdin = next((a, s) for a, s in gh.calls if a[:2] == ["issue", "create"])
    assert args[args.index("--title") + 1] == "CI nightly red"
    assert args[args.index("--label") + 1] == "area: ci"
    assert "--body-file" in args
    assert stdin == "THE BODY"


def test_red_with_an_open_issue_updates_it_and_adds_one_line(rep) -> None:
    gh = FakeGh()
    rep.act("red", "CI nightly red", 42, "NEW BODY", RUN_URL, gh, today=TODAY)
    assert gh.verbs() == ["issue edit", "issue comment"]
    edit, comment = (a for a, _ in gh.calls)
    assert edit[2] == "42"
    assert "--body-file" in edit
    assert gh.calls[0][1] == "NEW BODY"  # the body goes in on stdin
    assert comment[2] == "42"
    text = comment[comment.index("--body") + 1]
    assert text.startswith(f"## CI nightly (workflow, {TODAY})")
    assert "Still red" in text
    assert RUN_URL in text


def test_green_with_an_open_issue_closes_it(rep) -> None:
    gh = FakeGh()
    rep.act("green", "CI nightly red", 42, "ignored", RUN_URL, gh, today=TODAY)
    assert gh.verbs() == ["issue close"]
    args = gh.calls[0][0]
    assert args[2] == "42"
    text = args[args.index("--comment") + 1]
    assert text.startswith(f"## CI nightly (workflow, {TODAY})")
    assert "Green again" in text
    assert RUN_URL in text


def test_green_with_no_open_issue_does_nothing(rep) -> None:
    gh = FakeGh()
    rep.act("green", "CI nightly red", None, "ignored", RUN_URL, gh, today=TODAY)
    assert gh.calls == []


@pytest.mark.parametrize("existing", [None, 42])
def test_an_unknown_state_touches_no_issue(rep, existing) -> None:
    gh = FakeGh()
    rep.act("unknown", "CI nightly red", existing, "ignored", RUN_URL, gh, today=TODAY)
    assert gh.calls == []


# --- the failing tests ----------------------------------------------------


def test_failed_tests_come_from_the_failure_and_error_elements_of_the_junit_files(
    rep, tmp_path
) -> None:
    _write_junit(tmp_path, "junit-ubuntu-latest-py3.13", _suite(PASS, FAIL, SKIP))
    _write_junit(tmp_path, "junit-macos-latest-py3.13", _suite(PASS, ERROR, FAIL))

    found = rep.failed_tests(tmp_path)

    assert found.by_job["ubuntu-latest-py3.13"] == [
        "tests.unit.test_b::test_breaks[case-1]"
    ]
    assert sorted(found.by_job["macos-latest-py3.13"]) == [
        "tests.test_c::test_setup_dies",
        "tests.unit.test_b::test_breaks[case-1]",
    ]
    assert found.unreadable == []
    # a pass and a skip are not failures
    everything = [t for tests in found.by_job.values() for t in tests]
    assert not any("test_fine" in t or "test_skipped" in t for t in everything)


def test_a_green_job_has_no_entry_and_a_missing_directory_is_no_failure(
    rep, tmp_path
) -> None:
    _write_junit(tmp_path, "junit-ubuntu-latest-py3.13", _suite(PASS))
    assert rep.failed_tests(tmp_path).by_job == {}
    assert rep.failed_tests(tmp_path / "never-downloaded").by_job == {}


def test_a_testcase_with_no_classname_is_named_by_its_name(rep, tmp_path) -> None:
    # A collection error has no class: pytest writes the module as the name.
    case = (
        '<testcase classname="" name="tests.test_broken_import" time="0">'
        '<error message="ImportError">trace</error></testcase>'
    )
    _write_junit(tmp_path, "junit-ubuntu-latest-py3.13", _suite(case))
    found = rep.failed_tests(tmp_path)
    assert found.by_job["ubuntu-latest-py3.13"] == ["tests.test_broken_import"]


def test_a_truncated_junit_file_does_not_hide_the_failure(rep, tmp_path) -> None:
    # The job was killed while the file was written: what was read before the cut counts,
    # and the file is named as unreadable so that nobody reads the list as complete.
    cut = (
        _suite(FAIL, PASS)[: -len("</testsuite></testsuites>")] + "<testcase classname="
    )
    path = _write_junit(tmp_path, "junit-windows-latest-py3.14", cut)
    assert path.read_text(encoding="utf-8").endswith("<testcase classname=")

    found = rep.failed_tests(tmp_path)

    assert found.by_job["windows-latest-py3.14"] == [
        "tests.unit.test_b::test_breaks[case-1]"
    ]
    assert found.unreadable == ["windows-latest-py3.14"]


def test_a_syntax_error_after_a_failure_does_not_hide_it_either(rep, tmp_path) -> None:
    # Not a cut but garbage in the middle: the failure recorded before it still counts.
    broken = _suite(FAIL)[: -len("</testsuite></testsuites>")] + "<<<garbage>>>"
    _write_junit(tmp_path, "junit-macos-latest-py3.13", broken)

    found = rep.failed_tests(tmp_path)

    assert found.by_job["macos-latest-py3.13"] == [
        "tests.unit.test_b::test_breaks[case-1]"
    ]
    assert found.unreadable == ["macos-latest-py3.13"]


def test_a_junit_file_that_is_not_xml_is_skipped_with_a_line_saying_so(
    rep, tmp_path
) -> None:
    _write_junit(tmp_path, "junit-ubuntu-latest-py3.13", "not xml at all")
    found = rep.failed_tests(tmp_path)
    assert found.by_job == {}
    assert found.unreadable == ["ubuntu-latest-py3.13"]
    text = rep.body(
        TODAY,
        "main",
        "abcdef1234567",
        RUN_URL,
        [("tests (ubuntu-latest, py3.13)", "failure")],
        found,
    )
    assert "ubuntu-latest-py3.13" in text
    assert "could not be read" in text


def test_a_failed_job_without_a_junit_file_is_named_with_its_conclusion(
    rep, tmp_path
) -> None:
    # FM-179: a macOS process abort leaves no JUnit file; the job's own conclusion still names it.
    _write_junit(tmp_path, "junit-ubuntu-latest-py3.13", _suite(PASS))
    found = rep.failed_tests(tmp_path)
    jobs = [
        ("lint & types", "success"),
        ("tests (ubuntu-latest, py3.13)", "success"),
        ("tests (macos-latest, py3.13)", "failure"),
        ("nightly report", None),
    ]
    text = rep.body(TODAY, "main", "abcdef1234567", RUN_URL, jobs, found)
    assert "`tests (macos-latest, py3.13)`: failure" in text
    assert "no JUnit file" in text
    assert (
        "nightly report" not in text
    )  # the report job is still running: no conclusion yet
    assert "lint & types" not in text  # a job that succeeded is not listed


def test_a_job_that_timed_out_or_was_cancelled_is_listed_too(rep, tmp_path) -> None:
    found = rep.failed_tests(tmp_path)
    jobs = [
        ("tests (windows-latest, py3.11)", "timed_out"),
        ("tests (ubuntu-latest, py3.10)", "cancelled"),
        ("tests (ubuntu-latest, py3.13)", "skipped"),
    ]
    text = rep.body(TODAY, "main", "abcdef1234567", RUN_URL, jobs, found)
    assert "`tests (windows-latest, py3.11)`: timed_out" in text
    assert "`tests (ubuntu-latest, py3.10)`: cancelled" in text
    assert "py3.13" not in text


def test_a_long_list_of_failures_is_cut_and_says_how_many_more(rep, tmp_path) -> None:
    cases = [
        f'<testcase classname="tests.test_many" name="test_{i:03d}" time="0">'
        f'<failure message="x">t</failure></testcase>'
        for i in range(55)
    ]
    _write_junit(tmp_path, "junit-ubuntu-latest-py3.13", _suite(*cases))
    found = rep.failed_tests(tmp_path)
    text = rep.body(
        TODAY,
        "main",
        "abcdef1234567",
        RUN_URL,
        [("tests (ubuntu-latest, py3.13)", "failure")],
        found,
    )
    listed = re.findall(r"tests\.test_many::test_\d{3}", text)
    assert len(listed) == 40
    assert "and 15 more" in text


def test_a_test_that_failed_on_three_systems_is_listed_once_with_its_systems(
    rep, tmp_path
) -> None:
    for artifact in (
        "junit-ubuntu-latest-py3.13",
        "junit-windows-latest-py3.14",
        "junit-macos-latest-py3.13",
    ):
        _write_junit(tmp_path, artifact, _suite(FAIL))
    found = rep.failed_tests(tmp_path)
    text = rep.body(TODAY, "main", "abcdef1234567", RUN_URL, [], found)
    assert text.count("tests.unit.test_b::test_breaks[case-1]") == 1
    for system in (
        "ubuntu-latest-py3.13",
        "windows-latest-py3.14",
        "macos-latest-py3.13",
    ):
        assert system in text


# --- the body ---------------------------------------------------------------


def test_the_body_starts_with_the_header_that_point_reads(rep, tmp_path) -> None:
    found = rep.failed_tests(tmp_path)
    text = rep.body(
        TODAY, "main", "abcdef1234567", RUN_URL, [("lint & types", "failure")], found
    )
    assert text.startswith(f"## CI nightly (workflow, {TODAY})\n")
    assert rep.HEADER.format(date=TODAY) == f"## CI nightly (workflow, {TODAY})"
    assert RUN_URL in text
    assert "`main`" in text
    assert "abcdef1" in text
    assert "abcdef1234567" not in text  # the short sha
    assert "Fixed before the next merge of the code it names (ADR-0009)." in text


def test_the_body_names_the_ref_it_ran_on(rep, tmp_path) -> None:
    found = rep.failed_tests(tmp_path)
    text = rep.body(TODAY, "chore/x", "abcdef1234567", RUN_URL, [], found)
    assert "`chore/x`" in text


# --- main: the report job end to end ------------------------------------------


@pytest.fixture
def ci_env(monkeypatch, tmp_path):
    for name in _CI_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    junit = tmp_path / "junit"
    monkeypatch.setenv("GITHUB_REPOSITORY", "EPFL-TOP/smart-microscope-control")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    monkeypatch.setenv("GITHUB_SHA", "abcdef1234567890")
    monkeypatch.setenv("JUNIT_DIR", str(junit))
    return junit


def test_main_opens_an_issue_for_a_red_run_with_the_failing_test(
    rep, monkeypatch, ci_env
) -> None:
    _write_junit(ci_env, "junit-macos-latest-py3.13", _suite(FAIL))
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "failure")
    gh = FakeGh(
        jobs=[{"name": "tests (macos-latest, py3.13)", "conclusion": "failure"}]
    )

    assert rep.main(gh=gh, today=TODAY) == 0

    assert gh.verbs() == ["issue create"]
    listing = next(a for a, _ in gh.calls if a[:2] == ["issue", "list"])
    assert listing[listing.index("--label") + 1] == "area: ci"
    assert "open" in listing
    api = next(a for a, _ in gh.calls if a[0] == "api")
    assert "repos/EPFL-TOP/smart-microscope-control/actions/runs/123/jobs" in api
    assert "--paginate" in api
    _, body = next((a, s) for a, s in gh.calls if a[:2] == ["issue", "create"])
    assert body is not None
    assert body.startswith(f"## CI nightly (workflow, {TODAY})")
    assert "tests.unit.test_b::test_breaks[case-1]" in body
    assert "/actions/runs/123" in body


def test_main_closes_the_issue_on_a_green_run(rep, monkeypatch, ci_env) -> None:
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "success")
    gh = FakeGh(issues=[{"number": 42, "title": "CI nightly red"}])
    assert rep.main(gh=gh, today=TODAY) == 0
    assert gh.verbs() == ["issue close"]
    # a green run does not read the jobs or the JUnit files
    assert not any(a[0] == "api" for a, _ in gh.calls)


def test_main_leaves_the_issue_alone_for_a_cancelled_run(
    rep, monkeypatch, ci_env
) -> None:
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "cancelled")
    gh = FakeGh(issues=[{"number": 42, "title": "CI nightly red"}])
    assert rep.main(gh=gh, today=TODAY) == 0
    assert gh.verbs() == []


def test_a_matrix_abandoned_by_a_starved_runner_is_red_when_a_job_failed(
    rep, monkeypatch, ci_env
) -> None:
    # Measured on the demo dispatch of #353: four test jobs failed, the macOS job never got a
    # runner (cancelled, no steps), and `needs.test.result` was `abandoned`, not `failure`.
    # The first version read that as unknown and opened no issue.
    _write_junit(ci_env, "junit-ubuntu-latest-py3.13", _suite(FAIL))
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "abandoned")
    gh = FakeGh(
        jobs=[
            {"name": "lint & types", "conclusion": "success"},
            {"name": "tests (ubuntu-latest, py3.13)", "conclusion": "failure"},
            {"name": "tests (windows-latest, py3.14)", "conclusion": "failure"},
            {"name": "tests (macos-latest, py3.13)", "conclusion": "cancelled"},
            {"name": "nightly report", "conclusion": None},
        ]
    )

    assert rep.main(gh=gh, today=TODAY) == 0

    assert gh.verbs() == ["issue create"]
    _, text = next((a, s) for a, s in gh.calls if a[:2] == ["issue", "create"])
    assert text is not None
    assert "`tests (ubuntu-latest, py3.13)`: failure" in text
    assert "`tests (macos-latest, py3.13)`: cancelled" in text
    assert "tests.unit.test_b::test_breaks[case-1]" in text


def test_an_abandoned_matrix_with_no_failed_job_touches_no_issue(
    rep, monkeypatch, ci_env
) -> None:
    # A starved runner alone says nothing about the code: no issue opens, none closes.
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "abandoned")
    jobs = [
        {"name": "tests (ubuntu-latest, py3.13)", "conclusion": "success"},
        {"name": "tests (macos-latest, py3.13)", "conclusion": "cancelled"},
    ]
    gh = FakeGh(issues=[{"number": 42, "title": "CI nightly red"}], jobs=jobs)
    assert rep.main(gh=gh, today=TODAY) == 0
    assert gh.verbs() == []
    gh = FakeGh(jobs=jobs)
    assert rep.main(gh=gh, today=TODAY) == 0
    assert gh.verbs() == []


def test_an_unknown_run_whose_jobs_cannot_be_listed_touches_no_issue(
    rep, monkeypatch, ci_env
) -> None:
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "abandoned")
    gh = FakeGh()
    inner = gh.__call__

    def flaky(args: list[str], stdin: str | None = None) -> str:
        if args[0] == "api":
            raise rep.GhError("HTTP 502")
        return inner(args, stdin)

    assert rep.main(gh=flaky, today=TODAY) == 0
    assert gh.verbs() == []


def _warnings(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith("::warning::")]


def test_an_unknown_run_whose_jobs_cannot_be_listed_names_the_run_in_a_warning(
    rep, monkeypatch, ci_env, capsys
) -> None:
    # First silent path of #358: no verdict from the aggregate and no job list to upgrade
    # it. It may be a red run, so the log must say which run it was.
    # The two results differ, so that a swapped or a missing one shows.
    monkeypatch.setenv("LINT_RESULT", "cancelled")
    monkeypatch.setenv("TEST_RESULT", "abandoned")
    gh = FakeGh(issues=[{"number": 42, "title": "CI nightly red"}])
    inner = gh.__call__

    def flaky(args: list[str], stdin: str | None = None) -> str:
        if args[0] == "api":
            raise rep.GhError("HTTP 502")
        return inner(args, stdin)

    assert rep.main(gh=flaky, today=TODAY) == 0

    assert gh.verbs() == []
    named = [w for w in _warnings(capsys.readouterr().out) if "/actions/runs/123" in w]
    assert len(named) == 1
    assert "could not be listed" in named[0]
    assert "lint=cancelled, tests=abandoned" in named[0]
    assert "no issue was touched" in named[0]


def test_the_unknown_warning_says_a_result_that_was_not_set(rep) -> None:
    text = rep.unknown_warning(RUN_URL, "", "", None)
    assert "lint=unset, tests=unset" in text


def test_an_unknown_run_with_no_failed_job_names_the_run_and_its_jobs_in_a_warning(
    rep, monkeypatch, ci_env, capsys
) -> None:
    # Second silent path: the jobs are listed and none failed or timed out. A job that
    # ended `startup_failure` or `action_required` never ran its tests.
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "abandoned")
    gh = FakeGh(
        issues=[{"number": 42, "title": "CI nightly red"}],
        jobs=[
            {"name": "lint & types", "conclusion": "success"},
            {"name": "tests (ubuntu-latest, py3.13)", "conclusion": "success"},
            {"name": "tests (macos-latest, py3.13)", "conclusion": "startup_failure"},
            {"name": "tests (windows-latest, py3.14)", "conclusion": "action_required"},
            {"name": "nightly report", "conclusion": None},
        ],
    )

    assert rep.main(gh=gh, today=TODAY) == 0

    assert gh.verbs() == []
    warnings = _warnings(capsys.readouterr().out)
    assert len(warnings) == 1
    text = warnings[0]
    assert "/actions/runs/123" in text
    assert "`tests (macos-latest, py3.13)`: startup_failure" in text
    assert "`tests (windows-latest, py3.14)`: action_required" in text
    assert "lint & types" not in text
    assert "py3.13)`: success" not in text
    assert "nightly report" not in text
    assert "no issue was touched" in text


def test_an_unknown_run_with_every_job_listed_as_fine_still_names_the_run(
    rep, monkeypatch, ci_env, capsys
) -> None:
    # The aggregate says no verdict and the jobs show nothing wrong: still a line, so a
    # reader of the log is never left to guess what the report did.
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "cancelled")
    gh = FakeGh(jobs=[{"name": "lint & types", "conclusion": "success"}])
    assert rep.main(gh=gh, today=TODAY) == 0
    (text,) = _warnings(capsys.readouterr().out)
    assert "/actions/runs/123" in text
    assert "no job failed" in text


def test_the_unknown_warning_is_one_line_that_a_workflow_command_can_carry(
    rep,
) -> None:
    # A workflow command ends at the end of its line: a newline in a job's name would cut
    # the message, and what follows would be a stray line of the log.
    text = rep.unknown_warning(
        RUN_URL,
        "success",
        "abandoned",
        [("tests (a,\nb)", "startup_failure"), ("tests (c, py1)", "cancelled")],
    )
    assert text.startswith("::warning::")
    assert "\n" not in text
    assert "\r" not in text
    assert RUN_URL in text
    assert "startup_failure" in text
    assert "cancelled" in text


def test_a_red_or_green_run_writes_no_unknown_warning(
    rep, monkeypatch, ci_env, capsys
) -> None:
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "failure")
    gh = FakeGh(jobs=[{"name": "tests (a, py1)", "conclusion": "failure"}])
    assert rep.main(gh=gh, today=TODAY) == 0
    assert gh.verbs() == ["issue create"]
    # an abandoned matrix that the jobs show to be red is red, not unknown
    monkeypatch.setenv("TEST_RESULT", "abandoned")
    assert rep.main(gh=gh, today=TODAY) == 0
    monkeypatch.setenv("TEST_RESULT", "success")
    assert rep.main(gh=FakeGh(), today=TODAY) == 0
    assert _warnings(capsys.readouterr().out) == []


def test_main_lets_an_unexpected_error_fail_the_job(rep, monkeypatch, ci_env) -> None:
    # A crash (a listing that is not JSON) is not turned into a quiet exit 0: the job
    # goes red, and a red run with no issue is what `point.py` reads (#358).
    monkeypatch.setenv("LINT_RESULT", "failure")
    monkeypatch.setenv("TEST_RESULT", "success")

    def garbled(args: list[str], stdin: str | None = None) -> str:
        return "this is not json"

    with pytest.raises(json.JSONDecodeError):
        rep.main(gh=garbled, today=TODAY)


def _completed(
    returncode: int, stdout: str | bytes = b"", stderr: str | bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    # `run_gh` reads bytes (no text mode), so the fake hands bytes back.
    def raw(value: str | bytes) -> bytes:
        return value.encode("utf-8") if isinstance(value, str) else value

    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=raw(stdout), stderr=raw(stderr)
    )


def test_run_gh_sends_the_text_on_stdin_and_returns_what_gh_printed(
    rep, monkeypatch
) -> None:
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"], seen["kwargs"] = cmd, kwargs
        return _completed(0, "printed")

    monkeypatch.setattr(rep.subprocess, "run", fake_run)

    assert rep.run_gh(["issue", "create", "--body-file", "-"], "THE BODY") == "printed"

    assert seen["cmd"] == ["gh", "issue", "create", "--body-file", "-"]
    # `--body-file -` reads the standard input: without it the issue has an empty body
    assert seen["kwargs"]["input"] == b"THE BODY"
    # a hung gh must not hold the report job for ever
    assert 0 < seen["kwargs"]["timeout"] <= 600


def test_run_gh_sends_stdin_as_utf_8_bytes_with_unix_line_ends(
    rep, monkeypatch
) -> None:
    # Text mode would hand the string to a TextIOWrapper that writes "\n" as os.linesep:
    # on Windows the body of the issue would carry CRLF. Bytes bypass that layer, so no
    # system rewrites them, and nothing on macOS or Linux could show the difference but
    # this look at what reaches `subprocess.run`.
    seen: list[dict] = []

    def fake_run(cmd, **kwargs):
        seen.append(kwargs)
        return _completed(0, "")

    monkeypatch.setattr(rep.subprocess, "run", fake_run)

    rep.run_gh(
        ["issue", "create", "--body-file", "-"],
        "a\nb \N{LATIN SMALL LETTER E WITH ACUTE}\n",
    )
    rep.run_gh(["issue", "list"], None)

    assert seen[0]["input"] == b"a\nb \xc3\xa9\n"
    assert isinstance(seen[0]["input"], bytes)
    assert not seen[0].get("text")
    assert not seen[0].get("universal_newlines")
    assert seen[1]["input"] is None


# What `gh` is to this test: a child that prints the bytes it was sent as hex. Hex, not
# the bytes themselves: a text-mode reader of the child's output folds "\r\n" into "\n"
# and would hide the very CRLF the test looks for (found in the review of #358).
_ECHO_STDIN_AS_HEX = "import sys; sys.stdout.write(sys.stdin.buffer.read().hex())"


def test_run_gh_leaves_no_carriage_return_in_what_a_child_reads(
    rep, monkeypatch
) -> None:
    # The real subprocess, with `gh` swapped for a Python child. On macOS and Linux it
    # cannot see text mode's newline translation (it is not there); on Windows a text-mode
    # stdin would hand the child "0d0a" and fail here. The test above fails everywhere.
    real_run = subprocess.run

    def run_the_child(cmd, **kwargs):
        child = [sys.executable, "-I", "-c", _ECHO_STDIN_AS_HEX, *cmd[1:]]
        return real_run(child, **kwargs)

    monkeypatch.setattr(rep.subprocess, "run", run_the_child)

    sent = "line one\nline two \N{LATIN SMALL LETTER E WITH ACUTE}\n"
    got = rep.run_gh(["issue", "create", "--body-file", "-"], sent)
    assert got == sent.encode("utf-8").hex()


def test_run_gh_raises_with_what_gh_said_when_it_fails(rep, monkeypatch) -> None:
    # A failed `issue list` returning "" would read as "no open issue" and open a second one.
    monkeypatch.setattr(
        rep.subprocess, "run", lambda *a, **k: _completed(1, "", "HTTP 403: forbidden")
    )
    with pytest.raises(rep.GhError, match=r"issue list.*HTTP 403"):
        rep.run_gh(["issue", "list"], None)


def test_a_message_of_gh_that_is_not_utf_8_is_still_a_gh_error(
    rep, monkeypatch
) -> None:
    # Without text mode the bytes are decoded here: a stray byte in a vendor message must
    # not turn the diagnosis into a UnicodeDecodeError that names nothing.
    monkeypatch.setattr(
        rep.subprocess,
        "run",
        lambda *a, **k: _completed(1, b"", b"HTTP 403 \xff forbidden"),
    )
    with pytest.raises(rep.GhError, match=r"issue list.*HTTP 403"):
        rep.run_gh(["issue", "list"], None)
    monkeypatch.setattr(
        rep.subprocess, "run", lambda *a, **k: _completed(0, b"caf\xe9", b"")
    )
    assert "caf" in rep.run_gh(["issue", "list"], None)


def test_run_gh_raises_when_gh_is_missing_or_hangs(rep, monkeypatch) -> None:
    def missing(*a, **k):
        raise FileNotFoundError("gh")

    def hangs(*a, **k):
        raise subprocess.TimeoutExpired(cmd="gh", timeout=1)

    monkeypatch.setattr(rep.subprocess, "run", missing)
    with pytest.raises(rep.GhError):
        rep.run_gh(["issue", "list"], None)
    monkeypatch.setattr(rep.subprocess, "run", hangs)
    with pytest.raises(rep.GhError):
        rep.run_gh(["issue", "list"], None)


def test_run_gh_points_gh_at_the_repository_without_a_checkout(
    rep, monkeypatch
) -> None:
    seen: list[dict] = []

    def fake_run(cmd, **kwargs):
        seen.append(kwargs["env"])
        return _completed(0, "")

    monkeypatch.setattr(rep.subprocess, "run", fake_run)
    monkeypatch.delenv("GH_REPO", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "EPFL-TOP/smart-microscope-control")
    rep.run_gh(["issue", "list"], None)
    assert seen[-1]["GH_REPO"] == "EPFL-TOP/smart-microscope-control"
    # an explicit GH_REPO of the caller is kept
    monkeypatch.setenv("GH_REPO", "someone/else")
    rep.run_gh(["issue", "list"], None)
    assert seen[-1]["GH_REPO"] == "someone/else"


def test_the_jobs_of_every_page_are_read(rep) -> None:
    # `gh api --paginate` prints one JSON document per page, one after another.
    page1 = {"total_count": 3, "jobs": [{"name": "a", "conclusion": "success"}]}
    page2 = {"total_count": 3, "jobs": [{"name": "b", "conclusion": "failure"}]}
    page3 = {"total_count": 3, "jobs": [{"name": "c", "conclusion": None}]}

    def gh(args: list[str], stdin: str | None = None) -> str:
        assert args[0] == "api"
        assert "repos/EPFL-TOP/x/actions/runs/9/jobs" in args
        assert "--paginate" in args
        return json.dumps(page1) + json.dumps(page2) + "\n" + json.dumps(page3) + "\n"

    assert rep.list_jobs(gh, "EPFL-TOP/x", "9") == [
        ("a", "success"),
        ("b", "failure"),
        ("c", None),
    ]


def test_the_issue_listing_is_long_enough_for_every_open_ci_issue(
    rep, monkeypatch, ci_env
) -> None:
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "success")
    gh = FakeGh()
    assert rep.main(gh=gh, today=TODAY) == 0
    listing = next(a for a, _ in gh.calls if a[:2] == ["issue", "list"])
    assert int(listing[listing.index("--limit") + 1]) >= 100
    assert listing[listing.index("--state") + 1] == "open"


def test_a_timed_out_job_failed_and_a_cancelled_one_did_not(rep) -> None:
    assert rep.has_failed_job([("tests (a, py1)", "timed_out")])
    assert rep.has_failed_job([("tests (a, py1)", "failure")])
    assert not rep.has_failed_job([("tests (a, py1)", "cancelled")])
    assert not rep.has_failed_job(
        [("tests (a, py1)", "skipped"), ("lint & types", None)]
    )
    # the report's own job is left out even if it ever had a conclusion
    assert not rep.has_failed_job([("nightly report", "failure")])
    assert not rep.has_failed_job([])


def test_main_names_a_branch_in_the_title_of_a_dispatch_on_it(
    rep, monkeypatch, ci_env
) -> None:
    monkeypatch.setenv("GITHUB_REF_NAME", "chore/353-nightly-demo")
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "failure")
    gh = FakeGh(
        issues=[{"number": 5, "title": "CI nightly red"}]
    )  # main's, not this branch's
    assert rep.main(gh=gh, today=TODAY) == 0
    create = next(a for a, _ in gh.calls if a[:2] == ["issue", "create"])
    assert (
        create[create.index("--title") + 1] == "CI nightly red (chore/353-nightly-demo)"
    )


def test_main_fails_visibly_when_github_cannot_be_asked(
    rep, monkeypatch, ci_env, capsys
) -> None:
    monkeypatch.setenv("LINT_RESULT", "failure")
    monkeypatch.setenv("TEST_RESULT", "skipped")

    def broken(args: list[str], stdin: str | None = None) -> str:
        raise rep.GhError("HTTP 403")

    assert rep.main(gh=broken, today=TODAY) == 1
    assert "::error::" in capsys.readouterr().out


def test_main_survives_a_jobs_listing_that_fails_and_still_reports(
    rep, monkeypatch, ci_env
) -> None:
    # The issue matters more than its detail: no job list, but the issue is still opened.
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "failure")
    gh = FakeGh()
    inner = gh.__call__

    def flaky(args: list[str], stdin: str | None = None) -> str:
        if args[0] == "api":
            raise rep.GhError("HTTP 502")
        return inner(args, stdin)

    assert rep.main(gh=flaky, today=TODAY) == 0
    assert gh.verbs() == ["issue create"]
    body = gh.calls[-1][1]
    assert body is not None
    assert "could not be listed" in body


# --- a job that no runner took ------------------------------------------------

MACOS = "tests (macos-latest, py3.13)"


def _steps(count: int) -> list[dict[str, object]]:
    return [
        {
            "name": f"step {n}",
            "status": "completed",
            "conclusion": "success",
            "number": n,
        }
        for n in range(1, count + 1)
    ]


def _job(
    name: str, conclusion: str | None, runner_id: int, steps: int
) -> dict[str, object]:
    return {
        "name": name,
        "conclusion": conclusion,
        "status": "completed" if conclusion else "in_progress",
        "runner_id": runner_id,
        "runner_name": f"GitHub Actions {runner_id}" if runner_id else "",
        "steps": _steps(steps),
    }


def _starved_nightly() -> list[dict[str, object]]:
    # The seven job records of run 48598047960, attempt 1 (the nightly of 2026-12-10), as
    # the API gave them: the macOS job cancelled with runner_id 0 and no steps after 15
    # minutes in the queue, the report job still running when it listed them.
    return [
        _job("lint & types", "success", 1000006592, 11),
        _job("tests (ubuntu-latest, py3.10)", "success", 1000006594, 13),
        _job("tests (windows-latest, py3.11)", "success", 1000006595, 13),
        _job("tests (ubuntu-latest, py3.13)", "success", 1000006596, 13),
        _job(MACOS, "cancelled", 0, 0),
        _job("tests (windows-latest, py3.14)", "success", 1000006597, 13),
        _job("nightly report", None, 1000006605, 3),
    ]


def test_a_job_cancelled_before_a_runner_took_it_is_starved(rep) -> None:
    jobs = _starved_nightly()
    assert [j["name"] for j in jobs if rep.is_starved(j)] == [MACOS]
    # a runner that is not named and no step: the same
    assert rep.is_starved({"conclusion": "cancelled", "runner_id": None, "steps": None})


def test_a_job_cancelled_after_a_runner_took_it_is_not_starved(rep) -> None:
    # Cancelled by a person or by `concurrency` while it ran: it has a runner and its steps.
    assert not rep.is_starved(_job(MACOS, "cancelled", 1000006606, 12))
    # Either sign of a taken job is enough: a runner with no step recorded yet, or steps
    # with no runner named. The two extremes alone would not tell `and` from `or`.
    assert not rep.is_starved(_job(MACOS, "cancelled", 1000006606, 0))
    assert not rep.is_starved(_job(MACOS, "cancelled", 0, 12))
    # and one that ran and failed is a verdict, whatever its runner
    assert not rep.is_starved(_job(MACOS, "failure", 0, 0))


def test_a_cancelled_job_without_runner_fields_is_not_starved(rep) -> None:
    # Unknown beats guessed (FM-193): the fakes of the tests above carry no such keys, and
    # a trimmed listing must not be read as "no runner took it".
    assert not rep.is_starved({"name": MACOS, "conclusion": "cancelled"})
    assert not rep.is_starved({"conclusion": "cancelled", "runner_id": 0})
    assert not rep.is_starved({"conclusion": "cancelled", "steps": []})


@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "startup_failure"])
def test_starved_only_names_nothing_when_another_job_failed(rep, conclusion) -> None:
    jobs = _starved_nightly()
    # positive control: as it stands, the starved job is the only thing that went wrong
    assert rep.starved_only(jobs) == [MACOS]
    jobs[1] = _job("tests (ubuntu-latest, py3.10)", conclusion, 1000006594, 13)
    assert rep.starved_only(jobs) == []


def test_starved_only_names_nothing_when_no_job_is_starved(rep) -> None:
    jobs = [j for j in _starved_nightly() if j["name"] != MACOS]
    assert rep.starved_only(jobs) == []
    # a job cancelled after a runner took it is not starved either
    jobs.append(_job(MACOS, "cancelled", 1000006606, 12))
    assert rep.starved_only(jobs) == []
    assert rep.starved_only([]) == []


def test_starved_only_leaves_the_report_job_out(rep) -> None:
    # The report job runs while the jobs are listed: no conclusion, then perhaps a
    # failure of its own. Neither makes the starved job anything but the only odd one.
    jobs = _starved_nightly()
    assert rep.starved_only(jobs) == [MACOS]
    jobs[-1] = _job("nightly report", "failure", 1000006605, 6)
    assert rep.starved_only(jobs) == [MACOS]


def test_the_warning_of_a_run_with_a_starved_job_names_it_and_the_rerun(rep) -> None:
    pairs = rep.job_pairs(_starved_nightly())
    text = rep.unknown_warning(RUN_URL, "success", "cancelled", pairs, [MACOS])
    assert (
        f"`{MACOS}`: cancelled before a runner took it"
        " (rerun-starved runs it again once)" in text
    )
    assert text.count(f"`{MACOS}`") == 1
    assert "\n" not in text
    # a job that is only listed as cancelled keeps today's wording
    plain = rep.unknown_warning(RUN_URL, "success", "cancelled", pairs, [])
    assert f"`{MACOS}`: cancelled" in plain
    assert "before a runner" not in plain


def test_the_body_says_a_starved_job_had_no_runner_not_that_its_process_aborted(
    rep, tmp_path
) -> None:
    found = rep.failed_tests(tmp_path)
    pairs = rep.job_pairs(_starved_nightly())
    text = rep.body(TODAY, "main", "abcdef1234567", RUN_URL, pairs, found, [MACOS])
    assert (
        f"- `{MACOS}`: cancelled before a runner took it (no verdict on the code)"
        in text
    )
    assert "no JUnit file" not in text
    # positive control: the same job not known to be starved is a possible abort (FM-179)
    unknown = rep.body(TODAY, "main", "abcdef1234567", RUN_URL, pairs, found)
    assert f"`{MACOS}`: cancelled (no JUnit file" in unknown


def test_main_on_the_starved_nightly_of_2026_12_10_touches_no_issue_and_warns(
    rep, monkeypatch, ci_env, capsys
) -> None:
    # `needs.test.result` of that run was `cancelled`: no verdict, so no issue opens, and
    # an open one is not closed by it. The log names the job and the re-run.
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "cancelled")
    gh = FakeGh(
        issues=[{"number": 42, "title": "CI nightly red"}], jobs=_starved_nightly()
    )

    assert rep.main(gh=gh, today=TODAY) == 0

    assert gh.verbs() == []
    (text,) = _warnings(capsys.readouterr().out)
    assert "/actions/runs/123" in text
    assert f"`{MACOS}`: cancelled before a runner took it" in text
    assert "rerun-starved" in text
    assert "no issue was touched" in text


def test_a_red_run_with_a_starved_job_lists_it_as_no_verdict(
    rep, monkeypatch, ci_env
) -> None:
    # A job that failed makes the run red; the starved one beside it is still named for
    # what it is, and carries no "process aborted" note.
    monkeypatch.setenv("LINT_RESULT", "success")
    monkeypatch.setenv("TEST_RESULT", "abandoned")
    jobs = _starved_nightly()
    jobs[1] = _job("tests (ubuntu-latest, py3.10)", "failure", 1000006594, 13)
    gh = FakeGh(jobs=jobs)

    assert rep.main(gh=gh, today=TODAY) == 0

    assert gh.verbs() == ["issue create"]
    _, text = next((a, s) for a, s in gh.calls if a[:2] == ["issue", "create"])
    assert text is not None
    assert "`tests (ubuntu-latest, py3.10)`: failure" in text
    assert f"`{MACOS}`: cancelled before a runner took it" in text
    assert "no JUnit file: the process may have aborted" not in text.split(MACOS)[1]


# --- the job in ci.yml ----------------------------------------------------


def test_the_workflow_reports_the_nightly_with_the_permissions_it_needs() -> None:
    text = CI_YML.read_text(encoding="utf-8")
    job = text[text.index("  nightly-report:") :]
    assert "name: nightly report" in job
    assert "needs: [lint, test]" in job
    assert "always()" in job
    assert "github.event_name == 'schedule'" in job
    assert "github.event_name == 'workflow_dispatch'" in job
    assert "issues: write" in job
    assert "actions: read" in job
    assert "scripts/ci/nightly_report.py" in job
    assert (
        "continue-on-error: true" in job
    )  # no artifact is not a reason to skip the report
    assert "needs.lint.result" in job
    assert "needs.test.result" in job
    # no other job may write issues
    assert text.count("issues: write") == 1
