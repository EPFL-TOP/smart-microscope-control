"""scripts/dev/wait_for_run.py: a wait that ends under the harness's foreground limit.

The skills say how a session waits for a run that lasts longer than a Bash call; the
documents are read at the end of the module (#1055).
"""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dev" / "wait_for_run.py"
SKILLS = ROOT / ".claude" / "skills"

# A foreground Bash call is moved to the background at 120 s, 180 s when it carries an
# explicit `timeout` (measured 2026-12-17); a wait of 100 s fits under both.
FOREGROUND_S = 100


@pytest.fixture(scope="module")
def wr():
    spec = importlib.util.spec_from_file_location("wait_for_run_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FakeTime:
    """``time`` for the script: a clock that only ``sleep`` advances, and a record of the sleeps."""

    def __init__(self, on_sleep=None) -> None:
        self.now = 1000.0
        self.slept: list[float] = []
        self.on_sleep = on_sleep

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds
        if self.on_sleep is not None:
            self.on_sleep(len(self.slept))


@pytest.fixture
def clock(wr, monkeypatch) -> FakeTime:
    fake = FakeTime()
    monkeypatch.setattr(wr, "time", fake)
    return fake


def views(*answers):
    """A ``_view`` that gives each answer once and then the last one for ever."""
    queue = list(answers)

    def view(run_id: str, timeout: float = 30.0):
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    return view


RUNNING = {"status": "in_progress", "conclusion": "", "url": "https://x/1"}


def done(conclusion: str) -> dict[str, str]:
    return {"status": "completed", "conclusion": conclusion, "url": "https://x/1"}


# --- A run on GitHub.


def test_a_call_ends_at_its_timeout_not_one_poll_after_it(
    wr, clock, monkeypatch, capsys
) -> None:
    # `--every 60 --timeout 130` polled at 0, 60 and 120 s, found the deadline not reached
    # and slept 60 s more: the call ended at 180 s, on the limit of a foreground call
    # (#977's Report). The last sleep is what is left.
    monkeypatch.setattr(wr, "_view", views(RUNNING))
    assert wr.main(["7", "--every", "60", "--timeout", "100"]) == 2
    assert clock.slept == [60.0, 40.0]
    assert "still in_progress after 100 s" in capsys.readouterr().err


def test_a_run_that_completes_is_exit_0_and_a_failed_one_exit_1(
    wr, clock, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(wr, "_view", views(RUNNING, done("success")))
    assert wr.main(["7", "--every", "30", "--timeout", "100"]) == 0
    assert clock.slept == [30.0]
    assert capsys.readouterr().out == "run 7: success https://x/1\n"
    monkeypatch.setattr(wr, "_view", views(done("failure")))
    assert wr.main(["7"]) == 1
    assert "run 7: failure" in capsys.readouterr().out


def test_a_gh_error_is_exit_2_and_not_a_wait(wr, clock, monkeypatch, capsys) -> None:
    monkeypatch.setattr(wr, "_view", views(RuntimeError("HTTP 502")))
    assert wr.main(["7"]) == 2
    assert clock.slept == []
    assert "wait_for_run: HTTP 502" in capsys.readouterr().err


def test_a_run_id_or_a_log_is_asked_for_but_not_both(wr, capsys) -> None:
    with pytest.raises(SystemExit) as none:
        wr.main([])
    assert none.value.code == 2
    with pytest.raises(SystemExit) as both:
        wr.main(["7", "--log", "x.txt"])
    assert both.value.code == 2
    assert "not both" in capsys.readouterr().err


# --- The output of a suite: `--log`.

PASSED = "16152 passed, 154 skipped, 2 xfailed in 478.90s (0:07:58)"


def write_log(path: Path, *lines: str) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_a_log_that_ends_with_a_passed_summary_is_exit_0(
    wr, clock, tmp_path, capsys
) -> None:
    # Its last line, after the `short test summary info` block of a `-rs` run; and `xfailed`
    # is not `failed`.
    log = tmp_path / "pytest-run.txt"
    write_log(log, "." * 72 + " [100%]", "SKIPPED [1] a.py:3: no stand", PASSED)
    assert wr.main(["--log", str(log)]) == 0
    assert clock.slept == []
    assert capsys.readouterr().out == f"log {log}: {PASSED}\n"


@pytest.mark.parametrize(
    "summary",
    [
        "1 failed, 15 passed in 3.21s",
        "2 failed, 1 error, 15 passed in 3.21s",
        "1 error in 0.50s",
        "3 errors in 0.50s",
        "no tests ran in 0.01s",
    ],
)
def test_a_log_that_ends_with_a_summary_that_is_not_clean_is_exit_1(
    wr, clock, tmp_path, summary
) -> None:
    log = tmp_path / "pytest-run.txt"
    write_log(log, "FAILED tests/a.py::test_a - assert 1 == 2", summary)
    assert wr.main(["--log", str(log)]) == 1


def test_the_summary_with_the_equals_rule_of_a_run_without_q_is_read(
    wr, clock, tmp_path
) -> None:
    log = tmp_path / "pytest-run.txt"
    write_log(log, "=" * 20 + " 5 passed, 1 warning in 0.12s " + "=" * 20)
    assert wr.main(["--log", str(log)]) == 0


def test_a_progress_line_is_not_a_summary(wr, clock, tmp_path, capsys) -> None:
    # 97 % is not the end: a line that merely holds "passed" or " in " is not the summary
    # either (a test's own output can).
    log = tmp_path / "pytest-run.txt"
    write_log(log, "." * 72 + " [ 97%]", "test passed in 1s, they say")
    assert wr.main(["--log", str(log), "--timeout", "10", "--every", "5"]) == 2
    err = capsys.readouterr().err
    assert "still running after 10 s" in err
    assert "last line: test passed in 1s, they say" in err


def test_a_log_with_no_summary_at_the_timeout_says_its_size_and_last_line(
    wr, clock, tmp_path, capsys
) -> None:
    log = tmp_path / "pytest-run.txt"
    write_log(log, "." * 72 + " [ 97%]")
    size = log.stat().st_size
    assert wr.main(["--log", str(log), "--timeout", "100", "--every", "5"]) == 2
    err = capsys.readouterr().err
    assert f"{size} bytes" in err
    assert "last line: " + "." * 72 + " [ 97%]" in err
    assert sum(clock.slept) == 100.0
    assert max(clock.slept) <= 5.0


def test_a_summary_that_appears_while_waiting_ends_the_wait(
    wr, monkeypatch, tmp_path
) -> None:
    log = tmp_path / "pytest-run.txt"
    write_log(log, "." * 72 + " [ 97%]")

    def finish(sleeps: int) -> None:
        if sleeps == 3:
            with log.open("a", encoding="utf-8") as f:
                f.write(PASSED + "\n")

    fake = FakeTime(on_sleep=finish)
    monkeypatch.setattr(wr, "time", fake)
    assert wr.main(["--log", str(log), "--every", "5", "--timeout", "100"]) == 0
    assert fake.slept == [5.0, 5.0, 5.0]


def test_a_log_that_does_not_exist_yet_is_waited_for(
    wr, monkeypatch, tmp_path, capsys
) -> None:
    log = tmp_path / "pytest-run.txt"

    def appear(sleeps: int) -> None:
        if sleeps == 2:
            write_log(log, PASSED)

    fake = FakeTime(on_sleep=appear)
    monkeypatch.setattr(wr, "time", fake)
    assert wr.main(["--log", str(log), "--every", "5", "--timeout", "100"]) == 0
    assert len(fake.slept) == 2
    # And a file that never comes is a wait that ends, saying so.
    other = tmp_path / "never.txt"
    fake = FakeTime()
    monkeypatch.setattr(wr, "time", fake)
    capsys.readouterr()
    assert wr.main(["--log", str(other), "--every", "5", "--timeout", "20"]) == 2
    assert "still not there or not readable after 20 s" in capsys.readouterr().err


def test_only_the_end_of_a_big_log_is_read(wr, clock, tmp_path) -> None:
    # A suite's log is a few hundred lines; a log of a run that printed megabytes is not
    # read whole at every poll. The summary is in the last kilobytes.
    log = tmp_path / "pytest-run.txt"
    write_log(log, "x" * 5_000_000, PASSED)
    assert wr.main(["--log", str(log)]) == 0
    text, size = wr._tail(log)
    assert size == log.stat().st_size
    assert len(text) <= wr._TAIL_BYTES
    assert text.rstrip().endswith(PASSED)


def test_a_utf8_bom_is_not_part_of_the_first_line(wr, clock, tmp_path) -> None:
    # A log whose only line is the summary, written by something that starts a file with a
    # BOM: `str.strip` does not remove U+FEFF, so the summary was not recognised.
    log = tmp_path / "pytest-run.txt"
    log.write_bytes(b"\xef\xbb\xbf" + PASSED.encode("ascii") + b"\n")
    assert wr.main(["--log", str(log)]) == 0


def test_a_log_held_by_another_process_is_waited_for_not_a_traceback(
    wr, clock, tmp_path, monkeypatch, capsys
) -> None:
    # Windows refuses a read of a file that the redirecting program has just created with
    # no sharing (`PermissionError`): the same wait as a file not there yet. Any other
    # `OSError` is exit 2 with a line, never a traceback with exit 1 (a failed suite).
    log = tmp_path / "pytest-run.txt"
    write_log(log, PASSED)

    def refuse(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(wr.Path, "open", refuse)
    assert wr._tail(log) is None
    assert wr.main(["--log", str(log), "--every", "5", "--timeout", "20"]) == 2
    assert "still not there or not readable after 20 s" in capsys.readouterr().err


def test_a_log_that_cannot_be_read_at_all_is_exit_2_with_a_line(
    wr, clock, tmp_path, capsys
) -> None:
    # A directory: `IsADirectoryError` here, `PermissionError` (a wait that ends at the
    # timeout) on Windows; either way an exit code of the wait and no traceback.
    assert wr.main(["--log", str(tmp_path), "--timeout", "10", "--every", "5"]) == 2
    err = capsys.readouterr().err
    assert "wait_for_run:" in err or "still not there or not readable" in err


def test_a_last_line_that_is_long_is_cut_in_the_message(
    wr, clock, tmp_path, capsys
) -> None:
    log = tmp_path / "pytest-run.txt"
    write_log(log, "y" * 300)
    assert wr.main(["--log", str(log), "--timeout", "10", "--every", "5"]) == 2
    err = capsys.readouterr().err
    assert "last line: " + "y" * wr._LAST_LINE_CHARS in err
    assert "y" * (wr._LAST_LINE_CHARS + 1) not in err


def test_the_defaults_are_a_minute_for_a_run_and_five_seconds_for_a_log(
    wr, monkeypatch
) -> None:
    # The skills and the docstring say them: a top-level session's background wait has
    # no `--timeout` and an hour is its limit.
    seen: list[tuple] = []
    monkeypatch.setattr(wr, "wait_run", lambda *a: seen.append(("run", *a)) or 0)
    monkeypatch.setattr(wr, "wait_log", lambda *a: seen.append(("log", *a)) or 0)
    assert wr.main(["7"]) == 0
    assert wr.main(["--log", "x.txt"]) == 0
    assert seen == [("run", "7", 60.0, 3600.0), ("log", Path("x.txt"), 5.0, 3600.0)]


# --- The call to `gh`: bounded, and a failure of it is exit 2.


def completed(returncode: int = 0, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(["gh"], returncode, stdout, stderr)


def test_the_gh_call_is_a_child_with_a_timeout_and_no_stdin(wr, monkeypatch) -> None:
    # A `gh` that stalls (a network read, a credential prompt waiting on a stdin that is
    # attached) would hold a call of `--timeout 100` past the 120 s that a foreground call
    # lasts (FM-31).
    seen: dict = {}

    def run(args, **kwargs):
        seen.update(args=args, **kwargs)
        return completed(0, json_answer)

    json_answer = '{"status": "completed", "conclusion": "success", "url": "u"}'
    monkeypatch.setattr(wr.subprocess, "run", run)
    assert wr._view("7", 12.0)["conclusion"] == "success"
    assert seen["args"][:4] == ["gh", "run", "view", "7"]
    assert seen["timeout"] == 12.0
    assert seen["stdin"] == subprocess.DEVNULL


def test_a_gh_that_stalls_or_is_missing_or_fails_is_exit_2_with_a_line(
    wr, clock, monkeypatch, capsys
) -> None:
    # A missing `gh` was a `FileNotFoundError` traceback and exit 1: read by a caller as
    # "the run failed".
    def stall(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    def missing(args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory: 'gh'")

    for fake, said in ((stall, "did not answer"), (missing, "did not run")):
        monkeypatch.setattr(wr.subprocess, "run", fake)
        assert wr.main(["7", "--timeout", "100"]) == 2
        assert said in capsys.readouterr().err
    monkeypatch.setattr(wr.subprocess, "run", lambda *a, **k: completed(0, "not json"))
    assert wr.main(["7"]) == 2
    assert "wait_for_run:" in capsys.readouterr().err
    monkeypatch.setattr(
        wr.subprocess, "run", lambda *a, **k: completed(1, "", "HTTP 502")
    )
    assert wr.main(["7"]) == 2
    assert "wait_for_run: HTTP 502" in capsys.readouterr().err


def test_each_gh_call_is_given_what_is_left_of_the_timeout_but_not_less_than_a_floor(
    wr, clock, monkeypatch
) -> None:
    given: list[float] = []

    def view(run_id: str, timeout: float):
        given.append(timeout)
        return RUNNING

    monkeypatch.setattr(wr, "_view", view)
    assert wr.main(["7", "--every", "40", "--timeout", "100"]) == 2
    # Left: 100 s, 60 s, 20 s, none (a last look at the deadline).
    assert given == [30.0, 30.0, 20.0, wr._GH_FLOOR_S]


@pytest.mark.parametrize("codec", ["utf-16-le", "utf-16-be"])
def test_a_utf16_log_is_read_for_its_summary(
    wr, clock, tmp_path, capsys, codec
) -> None:
    # Windows PowerShell 5.1 writes `>` as UTF-16 with a byte-order mark: read as UTF-8, a NUL
    # sits between every two letters and no line is ever a summary (#1113's review).
    log = tmp_path / "pytest-run.txt"
    text = chr(0xFEFF) + "." * 72 + " [100%]\r\n" + PASSED + "\r\n"
    log.write_bytes(text.encode(codec))
    assert wr.main(["--log", str(log)]) == 0
    assert capsys.readouterr().out == f"log {log}: {PASSED}\n"
    log.write_bytes((chr(0xFEFF) + PASSED + "\n").encode(codec))
    assert wr.main(["--log", str(log)]) == 0


@pytest.mark.parametrize("extra", [0, 1])
def test_the_tail_of_a_big_utf16_log_starts_on_a_whole_code_unit(
    wr, clock, tmp_path, extra
) -> None:
    # A tail that started in the middle of a code unit would read every letter shifted by a
    # byte. A log that is still being written can end after half of one (`extra`), so the
    # start is taken from the size's parity, not assumed even.
    log = tmp_path / "pytest-run.txt"
    text = chr(0xFEFF) + "x" * wr._TAIL_BYTES + "\n" + PASSED + "\n"
    log.write_bytes(text.encode("utf-16-le") + b"\x00" * extra)
    tail = wr._tail(log)
    assert tail is not None
    assert PASSED in tail[0]
    assert len(tail[0]) <= wr._TAIL_BYTES // 2
    assert tail[1] == log.stat().st_size


# --- A ui-check's progress log.

PROGRESS = [
    "tool-dry-end: reached",
    "ui-check: 42 of 43 states reached; server: stopped by SIGINT, exit 0 in 0.4 s; "
    "0 server error line(s); 0 browser error(s); read summary.txt and the PNGs",
]


@pytest.mark.parametrize(("code", "exit_code"), [(0, 0), (3, 1), (1, 1), (130, 1)])
def test_a_ui_check_log_ends_the_wait_with_its_exit_code_and_counts(
    wr, clock, tmp_path, capsys, code, exit_code
) -> None:
    log = tmp_path / "progress.log"
    write_log(log, *PROGRESS, f"ui-check: exit {code}")
    assert wr.main(["--log", str(log)]) == exit_code
    said = capsys.readouterr().out
    assert said == f"log {log}: {PROGRESS[1]}\nlog {log}: ui-check: exit {code}\n"


def test_a_ui_check_that_ends_before_any_count_is_the_end_line_alone(
    wr, clock, tmp_path, capsys
) -> None:
    log = tmp_path / "progress.log"
    write_log(log, "empty: reached", "ui-check: exit 1")
    assert wr.main(["--log", str(log)]) == 1
    assert capsys.readouterr().out == f"log {log}: ui-check: exit 1\n"


def test_a_ui_check_still_walking_is_waited_for_and_says_its_last_state(
    wr, clock, tmp_path, capsys
) -> None:
    # A state's line that only holds the words is not the end of the run.
    log = tmp_path / "progress.log"
    write_log(log, "tool-marks: not reached: ui-check: exit 1 was never written")
    assert wr.main(["--log", str(log), "--timeout", "10", "--every", "5"]) == 2
    err = capsys.readouterr().err
    assert "still running after 10 s" in err
    assert "last line: tool-marks: not reached" in err


def test_a_log_with_bytes_that_are_not_utf8_is_still_read(wr, clock, tmp_path) -> None:
    # A Windows console writes cp1252; the summary is ASCII and the rest is not decoded
    # strictly.
    log = tmp_path / "pytest-run.txt"
    log.write_bytes(b"caf\xe9 \x81\n" + PASSED.encode("ascii") + b"\n")
    assert wr.main(["--log", str(log)]) == 0


def test_the_script_runs_as_a_command_and_reads_a_log(tmp_path) -> None:
    log = tmp_path / "pytest-run.txt"
    write_log(log, "1 failed, 2 passed in 0.10s")
    # The child prints the log's path: a profile folder with an accent would be cp1252 on a
    # Windows console and break the strict UTF-8 decode below (FM-20).
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--log", str(log)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )
    assert proc.returncode == 1
    assert "1 failed, 2 passed" in proc.stdout


# --- What the skills say (read as documents).


def skill_texts() -> dict[str, str]:
    """The skills, the agents and CLAUDE.md, each with its line breaks taken out (they are wrapped)."""
    paths = [
        *sorted(SKILLS.glob("*/SKILL.md")),
        *sorted((ROOT / ".claude" / "agents").glob("*.md")),
        ROOT / "CLAUDE.md",
    ]
    return {
        path.relative_to(ROOT).as_posix(): " ".join(
            path.read_text(encoding="utf-8").split()
        )
        for path in paths
    }


def test_no_skill_names_a_timeout_above_the_foreground_limit() -> None:
    # A call of `wait_for_run.py --timeout 540` cannot be made in the foreground, and a
    # lane's subagent is not woken by a background one: #977's plan named it and its
    # Report polled with `--timeout 130` about twelve times. The number a skill names is
    # the one a session can use.
    # The texts have no line break left: `--timeout` ended a line in the paragraph of the
    # repeat-test run, and a pattern read line by line did not see its number.
    # Three ways to write the number: `--timeout 540`, `--timeout=540s`, and prose, "a
    # `--timeout` of 540 s" (a mutant in that form passed the first pattern alone).
    seen: list[tuple[str, int]] = []
    for name, text in skill_texts().items():
        for match in re.finditer(r"--timeout`?(?:[ =]+|\s+of\s+)(\d+)(?!\d)", text):
            seen.append((name, int(match.group(1))))
    assert seen, "the check is vacuous: no skill names a --timeout"
    too_long = [(name, n) for name, n in seen if n > FOREGROUND_S]
    assert too_long == []
    assert any(n == FOREGROUND_S for _, n in seen)


def test_develop_plan_and_lane_name_the_bounded_call() -> None:
    texts = skill_texts()
    develop = texts[".claude/skills/develop/SKILL.md"]
    plan = texts[".claude/skills/plan/SKILL.md"]
    lane = texts[".claude/skills/lane/SKILL.md"]
    assert "wait_for_run.py <run-id> --every 30 --timeout 100" in develop
    assert "wait_for_run.py --log pytest-run.txt --every 5 --timeout 100" in develop
    # The limits it rests on, with their date.
    assert "120 s" in develop
    assert "180 s" in develop
    assert "2026-12-17" in develop
    # No more `tail` loop for a suite.
    assert "one plain call at a time until the summary line" not in develop
    assert "names no `--timeout`" in plan
    assert "bounded call" in plan
    assert "`/develop` step 10" in plan
    assert "bounded call" in lane
    assert "`/develop` step 10" in lane


def test_develop_carries_the_measured_suite_time_with_its_date() -> None:
    develop = skill_texts()[".claude/skills/develop/SKILL.md"]
    assert "4 to 8 minutes" not in develop
    assert "5 to 20 minutes" in develop
    assert "plan for 20" in develop
    assert "873 s to 1042 s" in develop
    assert "1101 s" in develop
    assert "2026-12-24" in develop
    # What the way the tests are shared out changed, beside the time without it (#1189).
    assert "267 s" in develop
    assert "1021 s" in develop


def test_develop_says_how_to_tell_a_slow_suite_from_a_dead_one() -> None:
    # #1111 and #1113 read the silent end of a suite as a hang (#1155).
    develop = skill_texts()[".claude/skills/develop/SKILL.md"]
    assert "Slow is not stuck" in develop
    assert "lsof pytest-run.txt" in develop
    assert "silent, not yet dead" in develop
    # The two verdicts of the check, each whole: running goes on, gone says so.
    assert "A `pytest` process still holds the file: it runs, go on calling." in develop
    assert (
        "Nothing does: the run died with no summary line to wait for: say so, no"
        " further call." in develop
    )
    assert "never a third call" not in develop
