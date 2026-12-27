"""The folder a plate is written to: the check before anything moves and the estimate of what it needs (m5 §33 D6 to D8, #950).

The check is pure but for the file system calls it names, so these tests run on real folders under
``tmp_path`` (a fake listing would prove the fake) and replace one call at a time with a stand-in that
does what the real call does for a wrong argument (FM-260) or raises for one path only (FM-116).
"""

from __future__ import annotations

import os
from collections import namedtuple
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import pytest

from smc.plugins.scan_plan.plugin import ScanPlanParams
from smc.ui import plate_folder as module
from smc.ui.plate_folder import (
    COVERAGE,
    FOLDER_DRIVE,
    FOLDER_EMPTY,
    FOLDER_HOLDS_A_RUN,
    FOLDER_HOLDS_FILES,
    FOLDER_IS_A_FILE,
    FOLDER_NO_PARENT,
    FOLDER_NOT_FULL,
    FOLDER_NOT_WRITABLE,
    FOLDER_RESERVED,
    FOLDER_SPACE_UNKNOWN,
    FOLDER_TOO_LONG,
    FOLDER_TOO_SMALL,
    FOLDER_UNREADABLE,
    OVERLAP,
    RECIPE_LONGEST_PATH_CHARS,
    Estimate,
    FrameBasis,
    PlateFolderError,
    check_open_folder,
    check_plate_folder,
    estimate_bytes,
    human_bytes,
    typed_folder,
)
from smc.ui.tool import LABEL_PLATE_ON

# No verdict here rests on the machine's disk: 1 TB free (#1199).
pytestmark = pytest.mark.usefixtures("a_disk_with_1_tb_free")

BASIS = FrameBasis("Nikon 10X S Fluor", 1.0, (512, 512))
TI2_BASIS = FrameBasis("Nikon 10X", 1.12447, (1200, 1200))
_Usage = namedtuple("_Usage", "total used free")


def _suggestion(tmp_path: Path) -> Path:
    return tmp_path / "suggested" / "plate-2026-12-11-1"


def _check(
    tmp_path: Path,
    text: str | Path,
    *,
    max_path: int | None = None,
    estimate: Estimate | None = None,
) -> module.PlateFolder:
    return check_plate_folder(
        str(text),
        max_path=max_path,
        estimate=estimate,
        suggestion=_suggestion(tmp_path),
    )


def _refused(tmp_path: Path, text: str | Path, **kwargs: Any) -> str:
    with pytest.raises(PlateFolderError) as error:
        _check(tmp_path, text, **kwargs)
    return str(error.value)


def _fail_for(
    monkeypatch: pytest.MonkeyPatch, name: str, target: Path, error: OSError
) -> None:
    """Make ``Path.<name>`` raise ``error`` for ``target`` only, as a share that drops does (FM-116)."""
    original = getattr(Path, name)

    def refuse(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == target:
            raise error
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, name, refuse)


def _free(monkeypatch: pytest.MonkeyPatch, free: int) -> list[Path]:
    """A ``shutil.disk_usage`` that raises for a path that is not there, as the real one, and records its argument (FM-260)."""
    asked: list[Path] = []

    def usage(path: str | os.PathLike[str]) -> _Usage:
        asked.append(Path(path))
        if not Path(path).exists():
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return _Usage(10 * free, 9 * free, free)

    monkeypatch.setattr(module.shutil, "disk_usage", usage)
    return asked


# ---------------------------------------------------------------- the text


def test_a_folder_that_holds_files_is_refused_with_the_dated_folder_inside_it_as_the_suggestion(
    tmp_path: Path,
) -> None:
    data = tmp_path / "Data"
    data.mkdir()
    (data / "notes.txt").write_text("a lab's own file", encoding="utf-8")

    said = _refused(tmp_path, data)

    assert said == FOLDER_HOLDS_FILES.format(
        folder=data, suggestion=_suggestion(tmp_path)
    )
    assert sorted(p.name for p in data.iterdir()) == ["notes.txt"]  # nothing made


def test_a_folder_that_holds_files_carries_its_suggestion(tmp_path: Path) -> None:
    # m5 §38 D3.3 (#1072, F4): the tool offers the suggested folder as one press. The line is
    # the same words with or without it, and a refusal that has nothing to suggest carries none.
    data = tmp_path / "Data"
    data.mkdir()
    (data / "notes.txt").write_text("a lab's own file", encoding="utf-8")

    with pytest.raises(PlateFolderError) as error:
        _check(tmp_path, data)

    assert error.value.suggestion == _suggestion(tmp_path)
    assert str(error.value) == FOLDER_HOLDS_FILES.format(
        folder=data, suggestion=_suggestion(tmp_path)
    )
    with pytest.raises(PlateFolderError) as nothing:
        _check(tmp_path, "")
    assert nothing.value.suggestion is None
    assert PlateFolderError("a line").suggestion is None


def test_a_folder_that_holds_a_run_document_carries_its_suggestion_too(
    tmp_path: Path,
) -> None:
    other = tmp_path / "plate-2026-12-10-1"
    other.mkdir()
    (other / "run.json").write_text("{}", encoding="utf-8")

    with pytest.raises(PlateFolderError) as error:
        _check(tmp_path, other)

    assert error.value.suggestion == _suggestion(tmp_path)


def test_a_folder_that_holds_a_run_document_is_another_plates(tmp_path: Path) -> None:
    other = tmp_path / "plate-2026-12-10-1"
    other.mkdir()
    (other / "run.json").write_text("{}", encoding="utf-8")

    said = _refused(tmp_path, other)

    assert said == FOLDER_HOLDS_A_RUN.format(
        folder=other, suggestion=_suggestion(tmp_path)
    )


@pytest.mark.parametrize("text", ["", "   ", '""', ' " " '])
def test_nothing_typed_is_asked_for(tmp_path: Path, text: str) -> None:
    # FM-78: ``Path("")`` is the working directory, a different folder for each process.
    assert _refused(tmp_path, text) == FOLDER_EMPTY


@pytest.mark.parametrize("text", ["plate-1", r"data\plate-1", "./plate-1"])
def test_a_relative_path_is_refused(tmp_path: Path, text: str) -> None:
    said = _refused(tmp_path, text)
    assert said == FOLDER_NOT_FULL.format(text=text)
    assert not any(tmp_path.iterdir())


def test_a_home_that_cannot_be_found_leaves_the_text_as_typed_and_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ``~user`` of a user the PC does not know raises ``RuntimeError`` in ``expanduser``.
    def no_home(self: Path) -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "expanduser", no_home)
    assert _refused(tmp_path, "~someone/plates") == FOLDER_NOT_FULL.format(
        text="~someone/plates"
    )


def test_the_quotes_of_copy_as_path_are_cut(tmp_path: Path) -> None:
    # Explorer's *Copy as path* puts one pair of quotes around the path; a paste adds spaces.
    new = tmp_path / "plate with spaces"
    found = _check(tmp_path, f'  "{new}"  ')
    assert found.path == new
    # Only the pair: quotes inside the path are the path's own and make no folder.
    assert typed_folder(f'"{new}"') == new


def test_a_tilde_is_the_home_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    found = _check(tmp_path, "~/plates")
    assert found.path == tmp_path / "plates"


def test_the_path_is_kept_as_typed_and_never_resolved(tmp_path: Path) -> None:
    # FM-24: a link or a mapped drive is the operator's spelling; resolving it would write the
    # plate's paths under the target's name.
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links need a privilege on this platform")
    assert _check(tmp_path, link).path == link


@pytest.mark.parametrize(
    "name", ["nul", "NUL.txt", "con", "Com1.log", "lpt9", "AUX", "prn.tar.gz", "nul .x"]
)
def test_a_device_name_is_refused_with_an_extension_too_and_in_any_case(
    tmp_path: Path, name: str
) -> None:
    # Windows opens the device whatever follows the first dot, and a plate under it loses its files;
    # the answer is the same on every platform, so that a laptop says what the PC will.
    inside = tmp_path / name / "plate-1"
    last = tmp_path / "plates" / name
    assert _refused(tmp_path, inside) == FOLDER_RESERVED.format(part=name)
    assert _refused(tmp_path, last) == FOLDER_RESERVED.format(part=name)
    assert not any(tmp_path.iterdir())


def test_a_name_that_only_starts_like_a_device_is_not_one(tmp_path: Path) -> None:
    assert _check(tmp_path, tmp_path / "nullable").path == tmp_path / "nullable"
    assert _check(tmp_path, tmp_path / "console.d").path == tmp_path / "console.d"


# ---------------------------------------------------------------- the length


def test_the_path_length_is_refused_at_the_limit_and_never_where_there_is_none(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "plate-1"
    length = len(str(folder))
    at_the_limit = length + 1 + RECIPE_LONGEST_PATH_CHARS
    # One under: the longest path is ``max_path - 1`` characters, which Windows takes.
    assert _check(tmp_path, folder, max_path=at_the_limit + 1).path == folder
    # Exactly at it: MAX_PATH counts the terminating NUL, so 260 characters is too many.
    said = _refused(tmp_path, folder, max_path=at_the_limit)
    assert said == FOLDER_TOO_LONG.format(
        folder=folder,
        n=length,
        m=RECIPE_LONGEST_PATH_CHARS,
        limit=at_the_limit - 1,
    )
    # No limit (every platform but Windows): the longest folder is accepted. The folder is made
    # one level deep, inside a folder that exists, so nothing long is ever created here.
    long_folder = tmp_path / ("x" * 250)
    assert _refused(tmp_path, long_folder, max_path=260).startswith(str(long_folder))
    assert _check(tmp_path, long_folder, max_path=None).path == long_folder


# ---------------------------------------------------------------- the folder


def test_a_missing_parent_is_refused_and_a_folder_with_its_parent_there_is_not(
    tmp_path: Path,
) -> None:
    assert _check(tmp_path, tmp_path / "new").path == tmp_path / "new"
    deep = tmp_path / "a" / "b"
    said = _refused(tmp_path, deep)
    assert said == FOLDER_NO_PARENT.format(parent=deep.parent, drive="")
    # Nothing was made, neither the folder nor a tree to it.
    assert not any(tmp_path.iterdir())


def test_a_drive_that_is_not_there_names_the_services_blindness_to_mapped_letters() -> (
    None
):
    missing = PureWindowsPath("Z:/Data/plate-1")
    assert _drive_hint(missing, lambda: False) == FOLDER_DRIVE
    assert "mapped drive letters" in FOLDER_DRIVE
    # The drive is there: the parent is missing for another reason, and the hint would mislead.
    assert _drive_hint(missing, lambda: True) == ""


def test_a_share_that_does_not_answer_is_not_a_mapped_drive() -> None:
    def never() -> bool:
        raise AssertionError("a share is not asked whether its drive is there")

    assert _drive_hint(PureWindowsPath("//server/share/x"), never) == ""
    assert _drive_hint(PurePosixPath("/data/x"), never) == ""


@pytest.mark.skipif(os.name != "nt", reason="a drive letter is a Windows spelling")
def test_a_drive_letter_that_is_not_in_use_is_refused_with_the_hint(
    tmp_path: Path,
) -> None:
    free = next(
        letter for letter in "ZYXWVUTSRQPONMLKJIH" if not Path(f"{letter}:/").exists()
    )
    folder = Path(f"{free}:/Data/plate-1")
    said = _refused(tmp_path, folder)
    assert said == FOLDER_NO_PARENT.format(parent=folder.parent, drive=FOLDER_DRIVE)


def test_a_file_is_refused(tmp_path: Path) -> None:
    file = tmp_path / "plate-1"
    file.write_text("not a folder", encoding="utf-8")
    assert _refused(tmp_path, file) == FOLDER_IS_A_FILE.format(folder=file)


def test_an_empty_existing_folder_is_accepted_and_left_empty(tmp_path: Path) -> None:
    folder = tmp_path / "plate-1"
    folder.mkdir()
    found = _check(tmp_path, folder)
    assert found.path == folder
    assert list(folder.iterdir()) == []  # the probe is gone at close


def test_an_unwritable_folder_is_refused_and_the_probe_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "plate-1"
    folder.mkdir()
    probed: list[Any] = []

    def refuse(*args: Any, **kwargs: Any) -> Any:
        probed.append(kwargs.get("dir"))
        raise PermissionError(13, r"Access is denied to \\lab\share")

    monkeypatch.setattr(module.tempfile, "TemporaryFile", refuse)
    said = _refused(tmp_path, folder)

    assert said == FOLDER_NOT_WRITABLE.format(
        folder=folder, why=r"Access is denied to \\lab\share"
    )
    assert r"\\\\" not in said  # the reason is the system's text, not its repr (FM-288)
    assert probed == [folder]
    assert list(folder.iterdir()) == []


def test_the_probe_is_made_in_the_parent_of_a_folder_to_be_made_and_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    real = tempfile.TemporaryFile
    where: list[Any] = []

    def spy(*args: Any, **kwargs: Any) -> Any:
        where.append(kwargs.get("dir"))
        return real(*args, **kwargs)

    monkeypatch.setattr(module.tempfile, "TemporaryFile", spy)
    _check(tmp_path, tmp_path / "new")

    assert where == [tmp_path]
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize(
    "call", ["exists", "is_dir", "iterdir", "parent exists", "parent is_dir"]
)
def test_every_oserror_of_the_check_is_a_sentence_with_the_reason(
    call: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-116: a share that drops answers each of these with an OSError. One path at a time, so that
    # a handler that is missing names the call that is unguarded, and the mutant that catches
    # another class is killed by the test of the call it guards.
    existing = tmp_path / "plate-1"
    existing.mkdir()
    folder = tmp_path / "plate-2" if call.startswith("parent") else existing
    target, name = {
        "exists": (folder, "exists"),
        "is_dir": (folder, "is_dir"),
        "iterdir": (folder, "iterdir"),
        "parent exists": (folder.parent, "exists"),
        "parent is_dir": (folder.parent, "is_dir"),
    }[call]
    _fail_for(
        monkeypatch,
        name,
        target,
        OSError(64, "The specified network name is no longer available"),
    )

    said = _refused(tmp_path, folder)

    assert said == FOLDER_UNREADABLE.format(
        folder=target, why="The specified network name is no longer available"
    )


def test_an_oserror_of_the_free_space_is_a_sentence_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(path: Any) -> Any:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(module.shutil, "disk_usage", refuse)
    said = _refused(tmp_path, tmp_path / "new")
    assert said == FOLDER_UNREADABLE.format(folder=tmp_path, why="Input/output error")


def test_a_reason_with_backslashes_is_said_once_not_doubled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "plate-1"
    folder.mkdir()
    reason = r"The network path \\lab-share\scans was not found"
    _fail_for(monkeypatch, "iterdir", folder, OSError(53, reason))
    said = _refused(tmp_path, folder)
    assert reason in said
    assert reason.replace("\\", "\\\\") not in said


@pytest.mark.parametrize("call", ["iterdir", "probe", "free space"])
def test_a_sentence_made_for_an_oserror_keeps_no_trace_of_it(
    call: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-98: the sentence is built inside the handler and raised after it, so that the system's
    # error (and the frames of its traceback) is not kept by the refusal that travels to a view.
    folder = tmp_path / "plate-1"
    folder.mkdir()

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise OSError(5, "Input/output error")

    if call == "iterdir":
        _fail_for(monkeypatch, "iterdir", folder, OSError(5, "Input/output error"))
    elif call == "probe":
        monkeypatch.setattr(module.tempfile, "TemporaryFile", refuse)
    else:
        monkeypatch.setattr(module.shutil, "disk_usage", refuse)

    with pytest.raises(PlateFolderError) as error:
        _check(tmp_path, folder if call == "iterdir" else tmp_path / "new")

    assert error.value.__context__ is None
    assert error.value.__cause__ is None


def test_a_missing_parent_carries_the_drive_hint_the_anchor_check_decides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The wiring of ``_drive_hint`` into the sentence, on any platform: the drive-letter test
    # above can only run on Windows, and the helper alone is tested through a wrapper.
    monkeypatch.setattr(module, "_drive_hint", lambda folder, is_there: " (a hint)")
    deep = tmp_path / "a" / "b"

    assert _refused(tmp_path, deep) == FOLDER_NO_PARENT.format(
        parent=deep.parent, drive=" (a hint)"
    )


@pytest.mark.parametrize(
    ("count", "said"),
    [
        (1, "A1"),
        (5, "A1, A2, A3, A4, A5"),
        (6, "A1, A2, A3, A4, A5 and 1 more"),
    ],
)
def test_wells_are_named_up_to_five_and_the_rest_counted(count: int, said: str) -> None:
    wells = tuple(f"A{n}" for n in range(1, count + 1))
    assert module._wells_text(wells) == said


# ---------------------------------------------------------------- the space


def test_the_free_space_is_asked_of_the_nearest_folder_that_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-260: the stand-in raises for a path that is not there, as ``shutil.disk_usage`` does, so a
    # check that asked about the folder to be made would read "unknown" and skip; and it records
    # its argument, which is what the test asserts.
    asked = _free(monkeypatch, 5_000_000_000)
    found = _check(
        tmp_path, tmp_path / "new", estimate=estimate_bytes("96-well", ("A1",), BASIS)
    )
    assert asked == [tmp_path]
    assert found.free_bytes == 5_000_000_000

    asked.clear()
    existing = tmp_path / "there"
    existing.mkdir()
    _check(tmp_path, existing)
    assert asked == [existing]


def test_too_little_space_is_refused_with_what_was_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    estimate = estimate_bytes(
        "96-well", tuple(f"A{n}" for n in range(1, 9)), BASIS, coverage=0.4
    )
    _free(monkeypatch, estimate.need_bytes - 1)

    said = _refused(tmp_path, tmp_path / "new", estimate=estimate)

    assert said == FOLDER_TOO_SMALL.format(
        where=tmp_path,
        free=human_bytes(estimate.need_bytes - 1),
        need=human_bytes(estimate.need_bytes),
        wells="A1, A2, A3, A4, A5 and 3 more",
        fields=estimate.fields,
        width=512,
        height=512,
        objective="Nikon 10X S Fluor",
    )
    assert not any(tmp_path.iterdir())


def test_exactly_the_estimate_free_is_enough(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    estimate = estimate_bytes("96-well", ("A1", "B2"), BASIS, coverage=0.4)
    _free(monkeypatch, estimate.need_bytes)
    found = _check(tmp_path, tmp_path / "new", estimate=estimate)
    assert found.free_bytes == estimate.need_bytes
    assert found.note == ""


def test_no_estimate_is_the_note_and_not_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _free(monkeypatch, 1_000)
    found = _check(tmp_path, tmp_path / "new", estimate=None)
    assert found.free_bytes == 1_000
    assert found.note == FOLDER_SPACE_UNKNOWN.format(
        button=LABEL_PLATE_ON, objective="the map objective"
    )
    assert LABEL_PLATE_ON in found.note


def test_the_answers_check_looks_at_the_folder_in_use_and_not_at_what_is_in_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The folder in use holds the plate's own question by the time the answer is pressed: step 5
    # of the first check is not asked again.
    folder = tmp_path / "plate-1"
    folder.mkdir()
    (folder / "run.json").write_text("{}", encoding="utf-8")
    estimate = estimate_bytes("96-well", ("A1",), BASIS, coverage=0.4)
    _free(monkeypatch, estimate.need_bytes)

    assert (
        check_open_folder(folder, max_path=None, estimate=estimate)
        == estimate.need_bytes
    )
    _free(monkeypatch, estimate.need_bytes - 1)
    with pytest.raises(PlateFolderError, match="needs up to"):
        check_open_folder(folder, max_path=None, estimate=estimate)


def test_the_answers_check_refuses_a_folder_that_became_unwritable_or_vanished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "plate-1"
    folder.mkdir()

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError(13, "Permission denied")

    # A context, not ``monkeypatch.undo()``: that would undo the module's disk too (#1199).
    with monkeypatch.context() as unwritable:
        unwritable.setattr(module.tempfile, "TemporaryFile", refuse)
        with pytest.raises(PlateFolderError, match="cannot be written to"):
            check_open_folder(folder, max_path=None, estimate=None)

    gone = tmp_path / "a" / "b"
    with pytest.raises(PlateFolderError) as error:
        check_open_folder(gone, max_path=None, estimate=None)
    assert str(error.value) == FOLDER_NO_PARENT.format(parent=gone.parent, drive="")


# ---------------------------------------------------------------- the estimate


def test_the_estimate_of_the_demos_two_wells_is_85_7_mb_and_over_what_was_written() -> (
    None
):
    found = estimate_bytes("96-well", ("A1", "B2"), BASIS, coverage=0.4)
    # 6 x 6 fields a well at coverage 0.4: 1.1 x (72 x (512 x 512 x 3 + 4000) + 40 x 512 x 512 x 2).
    assert found.fields == 72
    assert found.need_bytes == 85_670_886
    assert human_bytes(found.need_bytes) == "85.7 MB"
    assert found.need_bytes > 54_221_258  # the demo walk wrote 54.2 MB
    assert found.wells == ("A1", "B2")
    assert found.basis == BASIS


def test_the_estimate_of_four_wells_of_a_96_well_plate_at_the_ti2s_10x_is_0_81_gb() -> (
    None
):
    found = estimate_bytes("96-well", ("A1", "A2", "A3", "A4"), TI2_BASIS)
    assert found.fields == 144  # 6 x 6 a well
    assert found.need_bytes == 811_641_600
    assert human_bytes(found.need_bytes) == "811.6 MB"


def test_the_estimate_of_a_24_well_plate() -> None:
    found = estimate_bytes("24-well", ("A1",), TI2_BASIS)
    assert found.fields == 169  # 13 x 13
    assert found.need_bytes == 930_551_600


def test_the_estimate_follows_the_frames_pixels_and_the_coverage() -> None:
    wider = FrameBasis("o", 1.0, (512, 1024))
    assert (
        estimate_bytes("96-well", ("A1",), wider).need_bytes
        > estimate_bytes("96-well", ("A1",), BASIS).need_bytes
    )
    assert (
        estimate_bytes("96-well", ("A1",), BASIS, coverage=0.4).fields
        < estimate_bytes("96-well", ("A1",), BASIS).fields
    )


def test_the_estimate_refuses_a_plate_useq_does_not_know_and_no_well() -> None:
    with pytest.raises(ValueError, match="plate"):
        estimate_bytes("not-a-plate", ("A1",), BASIS)
    with pytest.raises(ValueError, match="at least one well"):
        estimate_bytes("96-well", (), BASIS)


def test_the_defaults_are_the_scan_plans() -> None:
    # The estimate is an upper bound only while it lays the grid the plugin lays by default.
    assert ScanPlanParams.model_fields["coverage"].default == COVERAGE
    assert ScanPlanParams.model_fields["overlap"].default == OVERLAP


@pytest.mark.parametrize(
    ("count", "text"),
    [
        (0, "0.0 MB"),
        (85_670_886, "85.7 MB"),
        (999_999_999, "1000.0 MB"),
        (1_000_000_000, "1.0 GB"),
        (412_000_000_000, "412.0 GB"),
    ],
)
def test_bytes_are_said_in_decimal_with_one_decimal(count: int, text: str) -> None:
    assert human_bytes(count) == text


def _drive_hint(folder: Any, anchor_is_there: Callable[[], bool]) -> str:
    return module._drive_hint(folder, anchor_is_there)
