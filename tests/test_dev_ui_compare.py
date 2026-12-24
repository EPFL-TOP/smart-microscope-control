"""scripts/dev/ui_compare.py: two ``summary.txt`` of ``/ui-check``, side by side (#1155).

The summaries here are written by ``ui_snap.format_summary``, so the reader is held to the
writer: a change of the layout that the comparison cannot read fails here.
"""

import importlib.util
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, file: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "dev" / file)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def snap() -> Any:
    return _load("ui_snap_for_compare", "ui_snap.py")


@pytest.fixture(scope="module")
def compare() -> Any:
    return _load("ui_compare_script", "ui_compare.py")


def _record(snap, name, facts=(), on_screen=(), texts=(), reached=True, reason=None):
    if not reached:
        return snap.StateRecord(name, False, reason)
    return snap.StateRecord(
        name,
        True,
        None,
        "4. Scan",
        "'B2'",
        tuple(texts),
        tuple(on_screen),
        tuple(facts),
    )


def _write(snap, path: Path, records, *, errors=(), browser=(), warnings=None) -> Path:
    path.write_text(
        snap.format_summary(
            records,
            server="stopped by SIGINT, exit 0 in 0.4 s",
            server_errors=list(errors),
            browser_errors=list(browser),
            browser_warnings=warnings,
        ),
        encoding="utf-8",
    )
    return path


def _run(compare, capsys, before: Path, after: Path, *more: str) -> tuple[int, str]:
    code = compare.main([str(before), str(after), *more])
    out = capsys.readouterr()
    return code, out.out + out.err


def _scan(snap, *, fits: str = "yes", y: str = "397 to 428") -> Any:
    return _record(
        snap,
        "scanned",
        facts=["result: Scanned in a dry run"],
        on_screen=[f"first action: {fits} (y {y} of 800)"],
        texts=[
            "Run document  /tmp/smc-ui-check-abc123/run.json\nDone 2026-12-24 09:27"
        ],
    )


def test_the_writers_summary_is_read_state_by_state(compare, snap, tmp_path) -> None:
    path = _write(
        snap,
        tmp_path / "summary.txt",
        [
            _scan(snap),
            _record(snap, "tool-lacks", reached=False, reason="nothing is lacking"),
        ],
        errors=["ERROR x"],
        warnings=Counter({"[bokeh N] could not set": 3}),
    )
    read = compare.parse(path.read_text(encoding="utf-8"))
    assert list(read.states) == ["scanned", "tool-lacks"]
    scanned = read.states["scanned"]
    assert scanned.reached
    assert "on screen: first action: yes (y 397 to 428 of 800)" in scanned.facts
    assert "result: Scanned in a dry run" in scanned.facts
    assert any("Done <date>" in line for line in scanned.texts)
    assert (read.states["tool-lacks"].reached, read.states["tool-lacks"].reason) == (
        False,
        "nothing is lacking",
    )
    assert (read.server_errors, read.browser_errors) == (1, 0)


def test_two_runs_that_differ_only_in_what_every_run_differs_in_are_the_same(
    compare, snap, tmp_path, capsys
) -> None:
    def run(folder: str, date: str, checkout: str, seconds: str, free: str) -> Path:
        return _write(
            snap,
            tmp_path / f"{folder}.txt",
            [
                _record(
                    snap,
                    "scanned",
                    facts=[
                        f"progress: Field 72 of 72 ({seconds})",
                        "time (autofocus off): Time: about 13 s, with the autofocus not used",
                        f"folder line: files go to /var/T/smc-ui-check-{folder}/plate. {free} GB free.",
                    ],
                    texts=[
                        f"smc run scan -p {checkout}/profiles/demo-sample.toml --run-doc"
                        f" /var/T/smc-ui-check-{folder}/run.json",
                        f"Done {date}",
                    ],
                )
            ],
        )

    before = run(
        "a1", "2026-12-24 09:27", "/r/.claude/worktrees/agent-a1", "0.22 s", "385.2"
    )
    after = run(
        "b2", "2026-12-25 11:46", "/r/.claude/worktrees/agent-b2", "0.31 s", "360.5"
    )
    code, said = _run(compare, capsys, before, after)
    assert code == 0, said
    assert "no difference" in said


def test_a_fact_that_read_yes_and_now_reads_no_is_named_first(
    compare, snap, tmp_path, capsys
) -> None:
    before = _write(snap, tmp_path / "before.txt", [_scan(snap)])
    after = _write(
        snap, tmp_path / "after.txt", [_scan(snap, fits="NO", y="813 to 845")]
    )
    code, said = _run(compare, capsys, before, after)
    assert code == 1
    assert "yes -> NO (1):" in said
    flip = said.index("yes -> NO (1):")
    assert flip < said.index("== scanned ==")
    assert "scanned: on screen: first action: yes (y 397 to 428 of 800)" in said
    assert "now on screen: first action: NO (y 813 to 845 of 800)" in said
    assert "NO -> yes" not in said
    # The other way round is a fix, and says so.
    code, said = _run(compare, capsys, after, before)
    assert code == 1
    assert "NO -> yes (1):" in said
    assert "yes -> NO" not in said


def test_a_moved_part_that_still_fits_is_a_difference_and_no_flip(
    compare, snap, tmp_path, capsys
) -> None:
    before = _write(snap, tmp_path / "before.txt", [_scan(snap)])
    after = _write(snap, tmp_path / "after.txt", [_scan(snap, y="420 to 451")])
    code, said = _run(compare, capsys, before, after)
    assert code == 1
    assert "yes -> NO" not in said
    assert "- on screen: first action: yes (y 397 to 428 of 800)" in said
    assert "+ on screen: first action: yes (y 420 to 451 of 800)" in said


def test_a_measured_value_is_never_masked(compare, snap, tmp_path, capsys) -> None:
    def run(path: str, count: str, shift: str) -> Path:
        return _write(
            snap,
            tmp_path / path,
            [
                _record(
                    snap, "tool-choice", facts=[f"counts: {count}", f"shift: {shift}"]
                )
            ],
        )

    before = run("a.txt", "13 fields holding 14 objects", "(+16.2, -39.9) um")
    after = run("b.txt", "13 fields holding 13 objects", "(+16.4, -39.9) um")
    code, said = _run(compare, capsys, before, after)
    assert code == 1
    assert "14 objects" in said
    assert "13 objects" in said
    assert "(+16.4, -39.9) um" in said


def test_states_that_appear_disappear_or_are_no_longer_reached_are_named(
    compare, snap, tmp_path, capsys
) -> None:
    before = _write(
        snap,
        tmp_path / "before.txt",
        [_record(snap, "empty"), _record(snap, "snap"), _record(snap, "expert")],
    )
    after = _write(
        snap,
        tmp_path / "after.txt",
        [
            _record(snap, "empty"),
            _record(snap, "snap", reached=False, reason="needs empty"),
            _record(snap, "turned"),
        ],
    )
    code, said = _run(compare, capsys, before, after)
    assert code == 1
    assert "before 3 of 3 states reached, after 2 of 3" in said
    assert "states only before: expert" in said
    assert "states only after: turned" in said
    assert "snap: reached before, not reached after: needs empty" in said


def test_the_panes_of_a_state_are_one_line_without_texts_and_the_lines_with_it(
    compare, snap, tmp_path, capsys
) -> None:
    def run(path: str, words: str) -> Path:
        return _write(
            snap, tmp_path / path, [_record(snap, "tool-focus", texts=[words])]
        )

    before, after = run("a.txt", "Scan stopped by STOP"), run("b.txt", "Scan stopped")
    code, said = _run(compare, capsys, before, after)
    assert code == 1
    assert "(the text panes differ too: --texts)" in said
    assert "Scan stopped by STOP" not in said
    code, said = _run(compare, capsys, before, after, "--texts")
    assert code == 1
    assert "- Scan stopped by STOP" in said
    assert "+ Scan stopped" in said


def test_new_errors_are_a_difference(compare, snap, tmp_path, capsys) -> None:
    before = _write(snap, tmp_path / "before.txt", [_record(snap, "empty")])
    after = _write(
        snap,
        tmp_path / "after.txt",
        [_record(snap, "empty")],
        errors=["ERROR a", "ERROR b"],
        browser=["page: boom"],
        warnings=Counter({"noise": 2000}),
    )
    code, said = _run(compare, capsys, before, after)
    assert code == 1
    assert "server errors: 0 -> 2" in said
    assert "browser errors: 0 -> 1" in said
    # The warnings' count is the demo's own noise (2274 and 2277 of two runs of one commit).
    assert "warnings" not in said


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not a summary at all\n",
        "== empty ==\nreached\n",
        "server: x\nserver errors: 0\nbrowser errors: 0\n",
        "== empty ==\nmaybe\n\nserver: x\nserver errors: 0\nbrowser errors: 0\n",
    ],
)
def test_a_file_that_is_no_summary_is_exit_2_with_a_line(
    compare, snap, tmp_path, capsys, text
) -> None:
    good = _write(snap, tmp_path / "good.txt", [_record(snap, "empty")])
    bad = tmp_path / "bad.txt"
    bad.write_text(text, encoding="utf-8")
    code, said = _run(compare, capsys, good, bad)
    assert code == 2
    assert f"ui_compare: {bad}: " in said


def test_a_missing_file_is_exit_2_with_a_line(compare, tmp_path, capsys) -> None:
    missing = tmp_path / "gone" / "summary.txt"
    code, said = _run(compare, capsys, missing, missing)
    assert code == 2
    assert "ui_compare: " in said
