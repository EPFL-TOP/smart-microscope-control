"""scripts/dev/next_fm_id.py: the next checklist id, across branches."""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dev" / "next_fm_id.py"


@pytest.fixture(scope="module")
def fm():
    spec = importlib.util.spec_from_file_location("next_fm_id_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_highest_id_on_any_branch_wins(fm) -> None:
    main = "- **FM-12 A** text\n- **FM-85 B** text"
    other_branch = "+- **FM-86 C** text, see FM-9"
    assert fm.next_id([main, other_branch]) == "FM-87"


def test_ids_are_compared_as_numbers_not_text(fm) -> None:
    assert fm.next_id(["- **FM-9 A**", "- **FM-10 B**"]) == "FM-11"


def test_a_mention_of_an_id_does_not_reserve_it(fm) -> None:
    # A Report that names the id it will take, or a line that says "see FM-9",
    # moved the next id for another branch (#196, #330).
    main = "- **FM-12 A** text"
    report = "+this PR adds FM-13 and refers to FM-40 in its text"
    assert fm.next_id([main, report]) == "FM-13"


def test_no_entry_starts_at_one(fm) -> None:
    assert fm.next_id([]) == "FM-01"
    assert fm.next_id(["no ids here, PFM-3x"]) == "FM-01"


def test_a_definition_id_that_appears_twice_is_reported(fm) -> None:
    # #685 and #688 each took the next free id from its own branch and both merged:
    # FM-276 and FM-277 were defined twice (#714). A mention is no definition.
    text = (
        "- **FM-275 A** text\n"
        "- **FM-276 B** text\n"
        "- **FM-277 C** text, see FM-278\n"
        "- **FM-276 D** text\n"
        "- **FM-277 E** text\n"
        "- **FM-277 F** text\n"
    )
    assert fm.duplicate_ids(text) == [276, 277]


def test_the_repeated_ids_come_back_in_numeric_order(fm) -> None:
    # A set of small ints iterates out of order ({7, 8} gives [8, 7]), so a list built
    # from one without `sorted` is caught only by ids chosen for it.
    text = "- **FM-8 A**\n- **FM-7 B**\n- **FM-8 C**\n- **FM-7 D**\n"
    assert fm.duplicate_ids(text) == [7, 8]


def test_a_mention_of_an_id_is_not_a_second_definition(fm) -> None:
    text = "- **FM-9 A** text, see FM-10\n- **FM-10 B** text, after FM-9 and FM-9\n"
    assert fm.duplicate_ids(text) == []


def test_a_checklist_without_a_repeated_id_reports_none(fm) -> None:
    # Ids are not in order in the file (one section per topic) and some are never used.
    text = "- **FM-254 A**\n- **FM-20 B**\n- **FM-302 C**\n- **FM-286 D**\n"
    assert fm.duplicate_ids(text) == []
    assert fm.duplicate_ids("") == []


def test_an_id_is_compared_whole_not_by_its_leading_digits(fm) -> None:
    text = "- **FM-27 A**\n- **FM-277 B**\n- **FM-2 C**\n- **FM-277 D**\n"
    assert fm.duplicate_ids(text) == [277]
    assert fm.duplicate_ids("- **FM-27 A**\n- **FM-277 B**\n- **FM-2 C**\n") == []


def test_no_failure_mode_id_is_defined_twice_in_the_checklist(fm) -> None:
    # Each PR takes the next free id from its own branch, and two that merge in a row
    # can take the same one without a textual conflict (#714): the second to merge turns
    # `main` red here instead of leaving two entries under one id.
    on_disk = (ROOT / "docs" / "design" / "failure-modes.md").read_text(
        encoding="utf-8"
    )
    assert fm.duplicate_ids(on_disk) == []
    # The check is vacuous if the entries' shape stops matching its pattern (a `*`
    # bullet, two spaces): every bullet that opens with a bold FM id is seen by it.
    bullets = re.findall(r"^\s*[-*+]\s+\*\*FM-\d+", on_disk, re.MULTILINE)
    assert len(bullets) == len(fm._ID.findall(on_disk)) > 0


@pytest.mark.skipif(
    not (ROOT / ".git").exists(),
    reason="needs the repository's history: mutant.py's scratch copies have no .git (#14)",
)
def test_the_script_prints_an_id_beyond_the_checklist_on_disk() -> None:
    out = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()
    on_disk = (ROOT / "docs" / "design" / "failure-modes.md").read_text(
        encoding="utf-8"
    )
    highest = max(int(n) for n in re.findall(r"\bFM-(\d+)\b", on_disk))
    assert out.startswith("FM-")
    assert int(out[3:]) > highest
