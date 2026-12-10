"""scripts/ci/repeat_test.py: one test, run N times where it fails (#974).

The ids and the verdict are pure and tested here; the pytest child is a fake. The
facts about pytest-repeat that the ids rest on were measured (pytest 9.2.0,
pytest-repeat 0.9.4): under ``--count N`` a plain test is ``test_a[1-N]``, a
parametrized case ``test_p[a-1-N]``, and ``test_p[a]`` alone selects nothing.
"""

import importlib.util
import io
import subprocess
import sys
from pathlib import Path

import pytest
from _pytest.mark.expression import Expression

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "repeat-test.yml"

NODE = "tests/test_x.py::test_y"


@pytest.fixture(scope="module")
def rt():
    spec = importlib.util.spec_from_file_location(
        "repeat_test", ROOT / "scripts" / "ci" / "repeat_test.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- the ids ---------------------------------------------------------------


def test_a_plain_test_is_repeated_under_its_count_ids(rt) -> None:
    # Also the default node of the smoke run of repeat-test.yml (see the workflow).
    assert rt.repeat_ids(NODE, 3) == [
        "tests/test_x.py::test_y[1-3]",
        "tests/test_x.py::test_y[2-3]",
        "tests/test_x.py::test_y[3-3]",
    ]
    # a test of a class: the suffix is on the whole id
    assert rt.repeat_ids("tests/test_x.py::TestK::test_m", 2) == [
        "tests/test_x.py::TestK::test_m[1-2]",
        "tests/test_x.py::TestK::test_m[2-2]",
    ]


def test_a_count_of_one_leaves_the_id_as_it_is(rt) -> None:
    # pytest-repeat parametrizes nothing under --count 1 (measured): `test_y[1-1]` would
    # select nothing and read as "matched no test".
    assert rt.repeat_ids(NODE, 1) == [NODE]
    assert rt.repeat_ids("tests/t.py::test_p[a]", 1) == ["tests/t.py::test_p[a]"]


def test_a_parametrized_case_is_repeated_under_its_own_ids(rt) -> None:
    assert rt.repeat_ids("tests/t.py::test_p[a]", 3) == [
        "tests/t.py::test_p[a-1-3]",
        "tests/t.py::test_p[a-2-3]",
        "tests/t.py::test_p[a-3-3]",
    ]
    # a case id with a dash of its own keeps it
    assert rt.repeat_ids("tests/t.py::test_p[a-b]", 2) == [
        "tests/t.py::test_p[a-b-1-2]",
        "tests/t.py::test_p[a-b-2-2]",
    ]


def test_a_node_that_is_not_one_test_or_a_count_out_of_range_is_refused(rt) -> None:
    for node in ("tests/test_x.py", "", "test_y", "tests/"):
        with pytest.raises(ValueError, match="not one test"):
            rt.repeat_ids(node, 3)
    for count in (0, -1, 501, 10_000):
        with pytest.raises(ValueError, match="out of range"):
            rt.repeat_ids(NODE, count)
    # the bounds themselves are allowed
    assert len(rt.repeat_ids(NODE, 500)) == 500
    assert len(rt.repeat_ids(NODE, 1)) == 1


# --- the command -------------------------------------------------------------


def test_the_parallel_mode_runs_under_xdist_and_the_serial_mode_does_not(rt) -> None:
    junit = Path("junit-repeat.xml")
    parallel = rt.command(NODE, 3, "parallel", junit)
    serial = rt.command(NODE, 3, "serial", junit)
    assert parallel[:3] == [sys.executable, "-m", "pytest"]
    i = parallel.index("-n")
    assert parallel[i : i + 2] == ["-n", "auto"]
    assert "-n" not in serial
    assert "auto" not in serial
    # everything else is the same, and the ids come last, whole
    assert [a for a in parallel if a not in ("-n", "auto")] == serial
    assert serial[-3:] == rt.repeat_ids(NODE, 3)
    assert serial[serial.index("--count") + 1] == "3"
    assert serial[serial.index("--junitxml") + 1] == str(junit)
    with pytest.raises(ValueError, match="mode"):
        rt.command(NODE, 3, "both", junit)


def test_the_command_never_selects_a_hardware_test(rt) -> None:
    cmd = rt.command(NODE, 3, "parallel", Path("junit-repeat.xml"))
    # the first `-m` is `python -m pytest`; the marker expression is the one after it
    expression = cmd[cmd.index("-m", cmd.index("pytest")) + 1]

    def selected(expr: str, markers: set[str]) -> bool:
        return Expression.compile(expr).evaluate(lambda name, **kw: name in markers)

    assert not selected(expression, {"hardware"})
    assert not selected(expression, {"hardware", "wallclock"})
    assert selected(expression, set())
    assert selected(expression, {"wallclock"})
    # the positive control (FM-43): a bare "wallclock" WOULD select a hardware test, so
    # the check above can fail
    assert selected("wallclock", {"hardware", "wallclock"})


def test_a_command_too_long_for_windows_is_refused(rt) -> None:
    # 32767 characters is the limit of a Windows command line, and the ids are on it.
    long_node = "tests/test_some_module.py::test_" + "a_long_name_" * 8
    with pytest.raises(ValueError, match="command line"):
        rt.command(long_node, 500, "serial", Path("junit-repeat.xml"))
    assert rt.command(long_node, 50, "serial", Path("junit-repeat.xml"))


# --- the tally and the verdict -----------------------------------------------


def _suite(*cases: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">'
        + "".join(cases)
        + "</testsuite></testsuites>"
    )


PASS = '<testcase classname="tests.test_x" name="test_y[1-3]" time="0.01"/>'
FAIL = (
    '<testcase classname="tests.test_x" name="test_y[2-3]" time="0.02">'
    '<failure message="assert 1 == 2">trace</failure></testcase>'
)
ERROR = (
    '<testcase classname="tests.test_x" name="test_y[3-3]" time="0">'
    '<error message="fixture failed">trace</error></testcase>'
)
SKIP = (
    '<testcase classname="tests.test_x" name="test_y[4-3]" time="0">'
    '<skipped type="pytest.skip" message="no mm"/></testcase>'
)


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "junit-repeat.xml"
    path.write_text(text, encoding="utf-8")
    return path


def test_failures_and_errors_both_count_and_skips_do_not(rt, tmp_path) -> None:
    found = rt.tally(_write(tmp_path, _suite(PASS, FAIL, ERROR, SKIP)))
    assert found.failed == ["tests.test_x::test_y[2-3]", "tests.test_x::test_y[3-3]"]
    # a skip did not run: it is counted apart and is not one of the runs
    assert found.skipped == 1
    assert found.ran == 3


def test_a_missing_or_unparsable_file_is_no_run_at_all(rt, tmp_path) -> None:
    for found in (
        rt.tally(tmp_path / "never-written.xml"),
        rt.tally(_write(tmp_path, "not xml at all")),
        rt.tally(_write(tmp_path, "")),
    ):
        assert (found.ran, found.failed, found.skipped) == (0, [], 0)


def test_a_clean_run_of_n_exits_0_and_says_the_count(rt) -> None:
    text, code = rt.verdict(NODE, 5, "parallel", "Windows py3.14.0", rt.Tally(ran=5))
    assert code == 0
    assert text == f"`{NODE}` x5, parallel, Windows py3.14.0: 0 failed of 5"


def test_failed_runs_exit_1_and_name_the_failed_ids_up_to_twenty(rt) -> None:
    failed = [f"tests.test_x::test_y[{i}-30]" for i in range(1, 26)]
    text, code = rt.verdict(NODE, 30, "serial", "Linux py3.13.0", rt.Tally(30, failed))
    assert code == 1
    lines = text.splitlines()
    assert lines[0] == f"`{NODE}` x30, serial, Linux py3.13.0: 25 failed of 30"
    assert lines[1] == "- tests.test_x::test_y[1-30]"
    assert len(lines) == 1 + 20 + 1
    assert lines[-1] == "- and 5 more"


def test_a_run_that_matched_no_test_fails_and_says_why(rt) -> None:
    # 0 failed of 0 is not a count: a typo, a hardware test, or `test_p[a]` given as it
    # is written (under --count it selects nothing).
    text, code = rt.verdict(NODE, 50, "parallel", "Windows py3.14.0", rt.Tally())
    assert code == 1
    assert "0 failed of 0" in text
    assert "matched no test" in text
    assert "parametrized id" in text


def test_fewer_runs_than_asked_fails_and_says_so(rt) -> None:
    text, code = rt.verdict(NODE, 50, "parallel", "Linux py3.13.0", rt.Tally(ran=38))
    assert code == 1
    assert "0 failed of 38" in text
    assert "38 ran, 50 were asked" in text
    # more than asked is not N either
    assert rt.verdict(NODE, 3, "serial", "x", rt.Tally(ran=4))[1] == 1


def test_a_test_that_only_skips_is_not_a_clean_run(rt) -> None:
    text, code = rt.verdict(NODE, 3, "serial", "Linux py3.13.0", rt.Tally(skipped=3))
    assert code == 1
    assert "3 skipped" in text


# --- main ----------------------------------------------------------------------


class FakePytest:
    """Stands for the pytest child: records the command, writes a JUnit file."""

    def __init__(self, xml: str | None, returncode: int = 0) -> None:
        self.xml = xml
        self.returncode = returncode
        self.commands: list[list[str]] = []
        self.kwargs: list[dict] = []

    def __call__(self, cmd, **kwargs):
        self.commands.append(list(cmd))
        self.kwargs.append(kwargs)
        if self.xml is not None:
            Path(cmd[cmd.index("--junitxml") + 1]).write_text(
                self.xml, encoding="utf-8"
            )
        return subprocess.CompletedProcess(cmd, self.returncode)


@pytest.fixture
def workdir(monkeypatch, tmp_path):
    for name in ("REPEAT_TEST", "REPEAT_COUNT", "REPEAT_MODE", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_main_runs_the_command_and_appends_the_verdict_to_the_step_summary(
    rt, workdir, monkeypatch, capsys
) -> None:
    summary = workdir / "summary.md"
    summary.write_text("# earlier step\n", encoding="utf-8", newline="\n")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("REPEAT_TEST", NODE)
    monkeypatch.setenv("REPEAT_COUNT", "3")
    monkeypatch.setenv("REPEAT_MODE", "serial")
    fake = FakePytest(_suite(PASS, PASS, PASS))

    assert rt.main([], run=fake) == 0

    (cmd,) = fake.commands
    assert cmd == rt.command(NODE, 3, "serial", Path("junit-repeat.xml"))
    # no shell, and nothing captured: the log shows pytest as it goes
    assert not fake.kwargs[0].get("shell")
    assert "capture_output" not in fake.kwargs[0]
    assert "stdout" not in fake.kwargs[0]
    printed = capsys.readouterr().out
    assert f"`{NODE}` x3, serial, " in printed
    assert ": 0 failed of 3" in printed
    # the summary keeps what was there, adds the verdict, and has no CRLF and no BOM
    raw = summary.read_bytes()
    assert raw.startswith(b"# earlier step\n")
    assert b"\r" not in raw
    assert not raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8")
    assert ": 0 failed of 3" in text


def test_main_takes_its_arguments_from_the_command_line_before_the_environment(
    rt, workdir, monkeypatch
) -> None:
    monkeypatch.setenv("REPEAT_TEST", "tests/other.py::test_z")
    fake = FakePytest(_suite(PASS, PASS))
    argv = ["--test", NODE, "--count", "2", "--mode", "parallel"]
    assert rt.main(argv, run=fake) == 0
    assert fake.commands[0] == rt.command(NODE, 2, "parallel", Path("junit-repeat.xml"))


def test_main_exits_1_on_a_failed_run_and_lists_it(rt, workdir, capsys) -> None:
    fake = FakePytest(_suite(PASS, FAIL, ERROR), returncode=1)
    assert rt.main(["--test", NODE, "--count", "3"], run=fake) == 1
    out = capsys.readouterr().out
    assert "2 failed of 3" in out
    assert "- tests.test_x::test_y[2-3]" in out
    assert "does not explain" not in out


def test_main_fails_a_pytest_that_did_not_run_and_says_its_code(
    rt, workdir, capsys
) -> None:
    # pytest-repeat missing makes pytest end with a usage error (code 4) and no file.
    fake = FakePytest(None, returncode=4)
    assert rt.main(["--test", NODE, "--count", "3"], run=fake) == 1
    out = capsys.readouterr().out
    assert "matched no test" in out
    assert "exited with code 4" in out


@pytest.mark.parametrize("code", [1, 2, 3, 4])
def test_main_fails_a_pytest_that_ended_badly_whatever_a_clean_file_says(
    rt, workdir, capsys, code
) -> None:
    # A crash, an interrupted session or a worker that died after the file looks complete:
    # all N ran and none failed, and the run is still not a count (code 1 with no failed
    # test in the file is "something failed that the count does not show").
    fake = FakePytest(_suite(PASS, PASS, PASS), returncode=code)
    assert rt.main(["--test", NODE, "--count", "3"], run=fake) == 1
    out = capsys.readouterr().out
    assert "0 failed of 3" in out
    assert f"exited with code {code}" in out
    # the control: the same file with a pytest that exited 0 is a clean count
    clean = FakePytest(_suite(PASS, PASS, PASS), returncode=0)
    assert rt.main(["--test", NODE, "--count", "3"], run=clean) == 0


def test_main_prints_and_summarises_a_test_id_that_stdout_cannot_encode(
    rt, workdir, monkeypatch
) -> None:
    # The id is typed by whoever dispatches the run. A redirected stdout of a Windows
    # runner is cp1252 and strict (FM-20): the print must not end the step before the
    # summary is written, and the summary is UTF-8 whatever the locale.
    node = "tests/test_x.py::test_y[\N{GREEK SMALL LETTER ALPHA}]"
    summary = workdir / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    raw = io.BytesIO()
    monkeypatch.setattr(
        sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    )

    assert rt.main(["--test", node, "--count", "2"], run=FakePytest(_suite())) == 1

    sys.stdout.flush()
    assert b"?" in raw.getvalue()
    assert "\N{GREEK SMALL LETTER ALPHA}" in summary.read_bytes().decode("utf-8")


def test_main_never_reads_a_file_an_earlier_run_left(rt, workdir, capsys) -> None:
    (workdir / "junit-repeat.xml").write_text(
        _suite(PASS, PASS, PASS), encoding="utf-8"
    )
    fake = FakePytest(None, returncode=0)
    assert rt.main(["--test", NODE, "--count", "3"], run=fake) == 1
    assert "0 failed of 0" in capsys.readouterr().out


def test_main_says_what_is_wrong_with_an_argument_and_runs_nothing(
    rt, workdir, capsys
) -> None:
    fake = FakePytest(_suite(PASS))
    for argv in (
        [],
        ["--test", "tests/test_x.py", "--count", "3"],
        ["--test", NODE, "--count", "0"],
        ["--test", NODE, "--count", "many"],
        ["--test", NODE, "--count", "3", "--mode", "both"],
    ):
        assert rt.main(argv, run=fake) == 2
        assert capsys.readouterr().out.startswith("::error::")
    assert fake.commands == []


# --- the workflow --------------------------------------------------------------


def _code() -> str:
    """The workflow's text without its comment lines: a word in a comment proves nothing."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#")) + "\n"


def test_the_workflow_passes_its_inputs_through_the_environment_only() -> None:
    text = _code()
    assert text.startswith("name: repeat a test\n")
    # No input is read by a shell: not one `run:` line names an `inputs.` or an `github.event.`
    runs = [
        line
        for line in text.splitlines()
        if line.lstrip().removeprefix("- ").startswith("run:")
    ]
    assert len(runs) == 3
    for line in runs:
        assert "${{" not in line
    assert "run: python scripts/ci/repeat_test.py\n" in text
    for line in (
        "REPEAT_TEST: ${{ inputs.test || 'tests/test_ci_repeat_test.py::"
        "test_a_plain_test_is_repeated_under_its_count_ids' }}\n",
        "REPEAT_COUNT: ${{ inputs.count || 3 }}\n",
        "REPEAT_MODE: ${{ inputs.mode || 'parallel' }}\n",
    ):
        assert line in text
    # the five inputs of a dispatch
    for name in ("test", "count", "os", "python", "mode"):
        assert f"\n      {name}:\n" in text
    assert "        options: [windows-latest, ubuntu-latest, macos-latest]\n" in text
    assert '        options: ["3.14", "3.13", "3.12", "3.11", "3.10"]\n' in text
    assert "        options: [parallel, serial]\n" in text
    assert "        default: windows-latest\n" in text
    assert '        default: "3.14"\n' in text
    assert "        default: 50\n" in text
    # the smoke: a pull request that touches the workflow or its script
    assert (
        "  pull_request:\n    paths:\n      - .github/workflows/repeat-test.yml\n"
        "      - scripts/ci/repeat_test.py\n"
    ) in text
    # the runner and the Python are the dispatch's, with a default for the smoke
    assert "runs-on: ${{ inputs.os || 'windows-latest' }}\n" in text
    assert "python-version: ${{ inputs.python || '3.14' }}\n" in text
    assert "timeout-minutes: 300\n" in text
    # pytest-repeat is pinned in the install line of this workflow and nowhere else
    assert 'python -m pip install -e ".[dev,ui]" "pytest-repeat==0.9.4"\n' in text
    assert "pytest-repeat" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    # read only, and the result file is kept when the run fails but not when cancelled
    assert "\npermissions:\n  contents: read\n\njobs:" in text
    assert "write" not in text
    assert "if: ${{ !cancelled() }}\n" in text
    assert "path: junit-repeat.xml\n" in text
    assert "if-no-files-found: ignore\n" in text
    assert "retention-days: 7\n" in text
    assert 'SMC_REQUIRE_MM: "1"\n' in text
    assert 'SMC_REQUIRE_UI: "1"\n' in text


def test_the_smoke_default_is_a_test_that_exists_in_this_module(rt) -> None:
    # The node the workflow repeats when nobody dispatches it must name a real test, or the
    # smoke would pass as "matched no test" only after failing: keep it pointing here.
    node = "tests/test_ci_repeat_test.py::test_a_plain_test_is_repeated_under_its_count_ids"
    assert node in WORKFLOW.read_text(encoding="utf-8")
    path, name = node.split("::")
    assert (ROOT / path).is_file()
    assert f"def {name}(" in (ROOT / path).read_text(encoding="utf-8")
