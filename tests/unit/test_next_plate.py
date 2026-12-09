"""The next plate's run document: its folder is named from the runs folder and the day (m5 §30 D10, #858).

The function is pure but for the folder listing it needs: ``exists()`` on real folders under
``tmp_path``, because a folder that is there is what makes a number taken, and a fake listing would
prove the fake. It never makes anything (the session makes the folder, once no activity goes).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from smc.run.next_plate import PLATE_FOLDER, next_run_doc

DAY = date(2026, 12, 9)


def test_next_run_doc_names_the_first_plate_folder_of_the_day_beside_the_run_document(
    tmp_path: Path,
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    assert next_run_doc(runs / "run.json", DAY) == (
        runs / "plate-2026-12-09-1" / "run.json"
    )


def test_next_run_doc_takes_the_smallest_free_number_not_the_count(
    tmp_path: Path,
) -> None:
    runs = tmp_path / "runs"
    (runs / "plate-2026-12-09-1").mkdir(parents=True)
    (runs / "plate-2026-12-09-3").mkdir()
    # Two folders, and the number 2 is free: the count would say 3, which is taken.
    assert next_run_doc(runs / "run.json", DAY) == (
        runs / "plate-2026-12-09-2" / "run.json"
    )
    (runs / "plate-2026-12-09-2").mkdir()
    assert next_run_doc(runs / "run.json", DAY) == (
        runs / "plate-2026-12-09-4" / "run.json"
    )


def test_next_run_doc_from_a_plate_folder_stays_in_the_runs_folder_and_follows_the_date(
    tmp_path: Path,
) -> None:
    runs = tmp_path / "runs"
    (runs / "plate-2026-12-09-1").mkdir(parents=True)
    current = runs / "plate-2026-12-09-1" / "run.json"
    assert next_run_doc(current, DAY) == runs / "plate-2026-12-09-2" / "run.json"
    # Another day: the number starts again, in the same runs folder.
    assert next_run_doc(current, date(2026, 12, 10)) == (
        runs / "plate-2026-12-10-1" / "run.json"
    )


@pytest.mark.parametrize(
    "name",
    [
        "plate-notes",
        "plate-2026-12-09",
        "myplate-2026-12-09-1",
        "plate-2026-12-09-1-old",
    ],
)
def test_a_folder_that_only_looks_like_a_plate_folder_is_a_runs_folder(
    tmp_path: Path, name: str
) -> None:
    assert PLATE_FOLDER.fullmatch(name) is None
    folder = tmp_path / name
    folder.mkdir()
    # The run document lies in a folder of the operator's own: the plates go beside it, in it.
    assert next_run_doc(folder / "run.json", DAY) == (
        folder / "plate-2026-12-09-1" / "run.json"
    )


def test_next_run_doc_skips_a_file_named_like_the_folder(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "plate-2026-12-09-1").write_text("not a folder", encoding="utf-8")
    assert next_run_doc(runs / "run.json", DAY) == (
        runs / "plate-2026-12-09-2" / "run.json"
    )


def test_next_run_doc_of_a_relative_path_is_absolute_and_makes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    found = next_run_doc(Path("run.json"), DAY)
    assert found.is_absolute()
    assert found == tmp_path.absolute() / "plate-2026-12-09-1" / "run.json"
    assert sorted(tmp_path.iterdir()) == []
