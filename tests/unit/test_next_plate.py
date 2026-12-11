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


def test_the_tenth_plate_of_a_day_is_still_a_plate_folder_and_the_next_stays_beside_it(
    tmp_path: Path,
) -> None:
    # Two digits: a pattern that took one would nest the eleventh plate in the tenth's folder.
    runs = tmp_path / "runs"
    (runs / "plate-2026-12-09-10").mkdir(parents=True)
    assert next_run_doc(runs / "plate-2026-12-09-10" / "run.json", DAY) == (
        runs / "plate-2026-12-09-1" / "run.json"
    )
    for number in range(1, 10):
        (runs / f"plate-2026-12-09-{number}").mkdir()
    assert next_run_doc(runs / "plate-2026-12-09-10" / "run.json", DAY) == (
        runs / "plate-2026-12-09-11" / "run.json"
    )


@pytest.mark.parametrize("name", ["Plate-2026-12-09-2", "PLATE-2026-12-09-2"])
def test_a_plate_folder_typed_in_another_case_is_still_a_plate_folder(
    tmp_path: Path, name: str
) -> None:
    # NTFS and APFS fold case, and a ``--run-doc`` is typed by hand (FM-24): the folder is the one
    # this module made, so the next plate goes beside it and never inside it. A text check, so it
    # holds on a volume that does not fold case too.
    assert PLATE_FOLDER.fullmatch(name) is not None
    runs = tmp_path / "runs"
    (runs / name).mkdir(parents=True)
    assert next_run_doc(runs / name / "run.json", DAY) == (
        runs / "plate-2026-12-09-1" / "run.json"
    )


def test_next_run_doc_keeps_a_symbolic_link_in_the_runs_folder_unresolved(
    tmp_path: Path,
) -> None:
    # FM-24: a mapped drive or a link is the operator's spelling; resolving it would write the
    # plates' paths into the run document under the target's name.
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links need a privilege on this platform")
    assert next_run_doc(link / "run.json", DAY) == (
        link / "plate-2026-12-09-1" / "run.json"
    )


def test_a_runs_folder_that_cannot_be_looked_into_is_told_with_the_systems_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A share that dropped or a folder the service's account may not search: ``Path.exists``
    # re-raises these on Python 3.10 to 3.13. The folder is named once, as typed, and the
    # error's own spelling of the path (the repr that doubles every backslash, FM-288) is not.
    runs = tmp_path / "runs"
    runs.mkdir()
    refused = PermissionError(13, "Access is denied", r"C:\smc\runs\plate-2026-12-09-1")

    def exists(self: Path, *args: object, **kwargs: object) -> bool:
        raise refused

    monkeypatch.setattr(Path, "exists", exists)
    with pytest.raises(RuntimeError, match="could not look into the folder") as error:
        next_run_doc(runs / "run.json", DAY)

    text = str(error.value)
    assert str(runs) in text
    assert "Access is denied" in text
    assert "C:\\\\smc" not in text
    assert error.value.__cause__ is refused


def test_next_run_doc_skips_a_file_named_like_the_folder(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "plate-2026-12-09-1").write_text("not a folder", encoding="utf-8")
    assert next_run_doc(runs / "run.json", DAY) == (
        runs / "plate-2026-12-09-2" / "run.json"
    )


def test_the_operators_plates_folder_is_the_runs_folder_whatever_the_current_document_is_called(
    tmp_path: Path,
) -> None:
    # #950 D4: the operator typed a folder for one plate; the next plate goes beside it, in its
    # parent, and never inside it, whatever the folder is called (a lab's "run-A" is not a
    # ``plate-<date>-<n>`` folder, which today's rule would take as a runs folder).
    plates = tmp_path / "plates"
    (plates / "run-A").mkdir(parents=True)
    current = plates / "run-A" / "run.json"
    assert next_run_doc(current, DAY, plates_folder=plates) == (
        plates / "plate-2026-12-09-1" / "run.json"
    )
    # Without it, today's rule nests the next plate in the odd folder: the difference is the point.
    assert (
        next_run_doc(current, DAY)
        == plates / "run-A" / "plate-2026-12-09-1" / "run.json"
    )
    # A plate folder of the day in the operator's folder is skipped by number.
    (plates / "plate-2026-12-09-1").mkdir()
    assert next_run_doc(current, DAY, plates_folder=plates) == (
        plates / "plate-2026-12-09-2" / "run.json"
    )


def test_no_plates_folder_is_todays_rule_and_the_oserror_sentence_is_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    assert next_run_doc(runs / "run.json", DAY, plates_folder=None) == (
        next_run_doc(runs / "run.json", DAY)
    )

    def exists(self: Path, *args: object, **kwargs: object) -> bool:
        raise PermissionError(13, "Access is denied", str(self))

    monkeypatch.setattr(Path, "exists", exists)
    with pytest.raises(RuntimeError, match="could not look into the folder") as error:
        next_run_doc(runs / "run.json", DAY, plates_folder=tmp_path / "elsewhere")
    assert str(tmp_path / "elsewhere") in str(error.value)
    assert "Access is denied" in str(error.value)


def test_next_run_doc_of_a_relative_path_is_absolute_and_makes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    found = next_run_doc(Path("run.json"), DAY)
    assert found.is_absolute()
    assert found == tmp_path.absolute() / "plate-2026-12-09-1" / "run.json"
    assert sorted(tmp_path.iterdir()) == []
