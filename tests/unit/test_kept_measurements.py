"""The store of the stand's measurements, with no stand (m3 §30.2)."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import smc.run.files as files_module
from smc.plugins.kept import (
    STAND_DATA_ENV,
    KeptError,
    KeptRecord,
    StandDataError,
    keep,
    kept_label,
    kept_path,
    read_kept,
    stand_data_root,
)
from smc.run.files import AtomicWriteError

_WHEN = datetime(2026, 12, 4, 9, 30, 12, tzinfo=timezone.utc)
_KIND = "camera-calibration"


def _record(
    *,
    profile: str = "demo",
    objective: str | None = "Nikon 10X S Fluor",
    measured_utc: datetime = _WHEN,
    result: dict[str, Any] | None = None,
) -> KeptRecord:
    return KeptRecord(
        kind=_KIND,
        profile=profile,
        objective=objective,
        measured_utc=measured_utc,
        run_doc="runs/plate-1/run.json",
        result=result if result is not None else {"pixel_size_um": 1.0},
    )


def test_a_kept_record_is_read_back_with_its_measured_time(tmp_path: Path) -> None:
    written = _record()
    path = keep(written, root=tmp_path)
    read = read_kept(
        _KIND, profile="demo", objective="Nikon 10X S Fluor", root=tmp_path
    )
    assert read == written
    assert read is not None
    assert read.measured_utc == _WHEN
    assert read.measured_utc.tzinfo is not None
    assert path == kept_path(tmp_path, _KIND, "demo", "Nikon 10X S Fluor")


def test_nothing_kept_reads_as_none(tmp_path: Path) -> None:
    assert read_kept(_KIND, profile="demo", objective="x", root=tmp_path) is None
    # Another objective of the same stand is not this one.
    keep(_record(objective="a"), root=tmp_path)
    assert read_kept(_KIND, profile="demo", objective="b", root=tmp_path) is None


def test_the_latest_record_replaces_the_previous_one(tmp_path: Path) -> None:
    keep(_record(result={"pixel_size_um": 1.0}), root=tmp_path)
    later = _record(measured_utc=_WHEN + timedelta(days=1), result={"v": 2})
    keep(later, root=tmp_path)
    assert (
        read_kept(_KIND, profile="demo", objective="Nikon 10X S Fluor", root=tmp_path)
        == later
    )
    assert len(list((tmp_path / "demo").iterdir())) == 1


def test_the_store_is_the_environment_variable_and_a_blank_one_is_no_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(STAND_DATA_ENV, str(tmp_path))
    assert stand_data_root() == tmp_path
    # Read at the call: keep and read_kept with no root go there.
    keep(_record())
    assert read_kept(_KIND, profile="demo", objective="Nikon 10X S Fluor") is not None
    assert (tmp_path / "demo").is_dir()
    home_default = Path.home() / ".smc" / "stand-data"
    monkeypatch.setenv(STAND_DATA_ENV, "  ")
    assert stand_data_root() == home_default
    monkeypatch.setenv(STAND_DATA_ENV, "")
    assert stand_data_root() == home_default
    monkeypatch.delenv(STAND_DATA_ENV)
    assert stand_data_root() == home_default
    # Surrounding blanks are not part of the folder's name.
    monkeypatch.setenv(STAND_DATA_ENV, f" {tmp_path} ")
    assert stand_data_root() == tmp_path


def test_an_objective_label_with_spaces_and_a_slash_is_one_file_in_the_profile_folder(
    tmp_path: Path,
) -> None:
    path = kept_path(tmp_path, _KIND, "nikon-ti2", "40x/0.95 Ph")
    assert path.parent == tmp_path / "nikon-ti2"
    assert path.name == "camera-calibration@40x_0.95_ph.json"
    ti2 = kept_path(tmp_path, _KIND, "nikon-ti2", "3-Plan Apo LmbdD0.25 40x")
    assert ti2.name == "camera-calibration@3-plan_apo_lmbdd0.25_40x.json"
    keep(_record(profile="nikon-ti2", objective="40x/0.95 Ph"), root=tmp_path)
    assert [p.name for p in (tmp_path / "nikon-ti2").iterdir()] == [path.name]


def test_a_profile_name_of_dots_stays_in_the_store(tmp_path: Path) -> None:
    path = kept_path(tmp_path, _KIND, "..", "10x")
    assert path.parent.parent == tmp_path
    assert path.parent.name == "__"


def test_two_labels_that_differ_only_in_case_are_one_file_on_every_system(
    tmp_path: Path,
) -> None:
    # One file whatever the file system folds: the test passes on ext4 because the
    # slug is lower case, not because the disk folds it, so Linux sees what NTFS does.
    assert kept_path(tmp_path, _KIND, "demo", "40x") == kept_path(
        tmp_path, _KIND, "demo", "40X"
    )
    keep(_record(objective="40x", result={"v": 1}), root=tmp_path)
    keep(_record(objective="40X", result={"v": 2}), root=tmp_path)
    assert [p.name for p in (tmp_path / "demo").iterdir()] == [
        "camera-calibration@40x.json"
    ]
    # The record names the objective it was measured at: the replaced label's read
    # is refused, never answered with the other's calibration.
    with pytest.raises(KeptError) as info:
        read_kept(_KIND, profile="demo", objective="40x", root=tmp_path)
    assert info.value.reason == "it is of demo, 40X"
    kept = read_kept(_KIND, profile="demo", objective="40X", root=tmp_path)
    assert kept is not None
    assert kept.result == {"v": 2}


def test_a_slug_is_lower_case_and_ends_in_no_dot(tmp_path: Path) -> None:
    def folder(profile: str) -> str:
        return kept_path(tmp_path, _KIND, profile, "10x").parent.name

    def file(objective: str) -> str:
        return kept_path(tmp_path, _KIND, "demo", objective).name

    # Windows strips a trailing dot from a folder's name: `nikon.` would be `nikon`.
    assert folder("nikon.") == "nikon_"
    assert folder("Nikon-Ti2") == "nikon-ti2"
    assert file("40x.") == "camera-calibration@40x_.json"
    assert folder("x..") == "x__"
    assert folder("..") == "__"
    assert folder(".") == "_"
    assert folder("") == "_"
    # A dot inside a name stays: only the trailing ones are written `_`. A leading one
    # too: records written under `.5` or `.hidden` are still found.
    assert folder("a.b") == "a.b"
    assert file("0.25") == "camera-calibration@0.25.json"
    assert folder(".hidden") == ".hidden"
    assert file(".5") == "camera-calibration@.5.json"
    # A trailing blank is `_` already, and then no dot is left to strip.
    assert folder("nikon ") == "nikon_"


@pytest.mark.parametrize(
    ("profile", "folder"),
    [
        ("CON", "_con"),
        ("con", "_con"),
        ("NUL", "_nul"),
        ("COM1", "_com1"),
        ("LPT9", "_lpt9"),
        ("Aux.log", "_aux.log"),
        ("nul.tar.gz", "_nul.tar.gz"),
        ("con.txt", "_con.txt"),
        ("COM10", "com10"),
        ("CONSOLE", "console"),
        ("comx", "comx"),
        ("a.con", "a.con"),
    ],
)
def test_a_name_windows_keeps_for_a_device_is_written_under_another_folder(
    tmp_path: Path, profile: str, folder: str
) -> None:
    # The `<kind>@` prefix keeps a *file* off the device names; a profile's folder has
    # none, and Windows opens the device for `CON` and for `CON.txt` alike (FM-24).
    assert kept_path(tmp_path, _KIND, profile, "10x").parent.name == folder
    # Written and read back: on Windows this is the job that creates the folder.
    written = keep(_record(profile=profile, objective="10x"), root=tmp_path)
    assert written.parent == tmp_path / folder
    read = read_kept(_KIND, profile=profile, objective="10x", root=tmp_path)
    assert read is not None
    assert read.profile == profile


def test_no_objective_is_its_own_file(tmp_path: Path) -> None:
    path = kept_path(tmp_path, _KIND, "demo", None)
    assert path.name == "camera-calibration@no-objective.json"
    keep(_record(objective=None), root=tmp_path)
    read = read_kept(_KIND, profile="demo", objective=None, root=tmp_path)
    assert read is not None
    assert read.objective is None
    assert kept_label(_KIND, "demo", None) == "kept:demo/no objective"


@pytest.mark.parametrize(
    ("profile", "objective", "was"),
    [("other", "10x", "it is of other, 10x"), ("demo", "10x?", "it is of demo, 10x?")],
    ids=["another-profile", "another-objective-of-one-slug"],
)
def test_a_record_of_another_profile_or_objective_is_refused_not_used(
    tmp_path: Path, profile: str, objective: str, was: str
) -> None:
    # A file copied by hand, or a label whose slug is another's ("10x?" and "10x_").
    written = keep(_record(profile=profile, objective=objective), root=tmp_path)
    asked = kept_path(tmp_path, _KIND, "demo", "10x_")
    asked.parent.mkdir(parents=True, exist_ok=True)
    if written != asked:
        written.replace(asked)
    with pytest.raises(KeptError) as info:
        read_kept(_KIND, profile="demo", objective="10x_", root=tmp_path)
    assert info.value.label == "kept:demo/10x_"
    assert info.value.reason == was


def _valid_json() -> dict[str, Any]:
    return json.loads(_record().model_dump_json())


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"{ not json", "not JSON"),
        (b"\xff\xfe{}", "not UTF-8"),
        (
            json.dumps(
                {**_valid_json(), "measured_utc": "2026-12-04T09:30:12"}
            ).encode(),
            "measured_utc:",
        ),
        (json.dumps({**_valid_json(), "version": 2}).encode(), "version:"),
        (json.dumps({**_valid_json(), "note": "x"}).encode(), "note:"),
        # ``json.loads`` raises a plain ``ValueError`` over 4300 digits, a ``RecursionError``
        # past the nesting limit: both are a file this process will not read. Python 3.10
        # writes "(4300)" where the later ones write "(4300 digits)" (FM-102).
        (
            b'{"version": ' + b"1" * 5000 + b"}",
            "not JSON that can be read (Exceeds the limit (4300",
        ),
        (b"[" * 200_000, "not JSON"),
    ],
    ids=[
        "not-json",
        "not-utf8",
        "naive-time",
        "version-2",
        "unknown-key",
        "a-number-past-the-digit-limit",
        "nested-too-deep",
    ],
)
def test_a_hand_edited_record_is_refused_with_its_label(
    tmp_path: Path, content: bytes, reason: str
) -> None:
    path = kept_path(tmp_path, _KIND, "demo", "Nikon 10X S Fluor")
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    with pytest.raises(KeptError) as info:
        read_kept(_KIND, profile="demo", objective="Nikon 10X S Fluor", root=tmp_path)
    assert info.value.label == "kept:demo/Nikon 10X S Fluor"
    assert info.value.reason.startswith(reason)
    assert "\n" not in info.value.reason
    # The interpreter's advice to a programmer is no line of the tool's.
    assert "set_int_max_str_digits" not in info.value.reason
    assert str(info.value).startswith("kept:demo/Nikon 10X S Fluor: ")


def test_a_failed_replace_leaves_the_previous_record_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _record()
    keep(first, root=tmp_path)
    tries: list[object] = []

    def refuse(src: object, dst: object) -> None:
        tries.append(src)
        raise PermissionError(13, "held open by another process")

    monkeypatch.setattr(files_module.os, "replace", refuse)
    monkeypatch.setattr(files_module, "_LOCK_WAIT_S", 0.0)
    with pytest.raises(AtomicWriteError):
        keep(_record(result={"v": 2}), root=tmp_path)
    # Retried on PermissionError (FM-24), then given up.
    assert len(tries) == files_module._LOCK_TRIES
    monkeypatch.undo()
    assert (
        read_kept(_KIND, profile="demo", objective="Nikon 10X S Fluor", root=tmp_path)
        == first
    )


def test_the_record_is_written_in_utf8(tmp_path: Path) -> None:
    path = keep(_record(objective="10x 0.3 µm"), root=tmp_path)
    text = path.read_text(encoding="utf-8")
    assert '"objective": "10x 0.3 µm"' in text
    assert path.name == "camera-calibration@10x_0.3__m.json"
    read = read_kept(_KIND, profile="demo", objective="10x 0.3 µm", root=tmp_path)
    assert read is not None
    assert read.objective == "10x 0.3 µm"


def test_the_label_names_no_path(tmp_path: Path) -> None:
    label = kept_label(_KIND, "nikon-ti2", "3-Plan Apo LmbdD0.25 40x")
    assert label == "kept:nikon-ti2/3-Plan Apo LmbdD0.25 40x"
    assert str(tmp_path) not in label
    assert str(stand_data_root()) not in label
    assert "\\" not in label
    assert ".json" not in label
    # The only separator is the one between the profile and the objective.
    assert label.count("/") == 1
    assert os.sep in {"/", "\\"}


@pytest.fixture(scope="module")
def root_seen_by_a_module_fixture() -> Path:
    """Where the store is while a module-scoped fixture runs: before any function fixture."""
    return stand_data_root()


def test_a_module_fixture_never_keeps_in_the_home(
    root_seen_by_a_module_fixture: Path,
) -> None:
    # Twelve modules calibrate inside a module-scoped fixture (#773's review).
    assert root_seen_by_a_module_fixture != Path.home() / ".smc" / "stand-data"
    assert os.environ.get(STAND_DATA_ENV, "").strip()


def test_a_folder_where_the_record_should_be_is_refused_not_read_as_nothing(
    tmp_path: Path,
) -> None:
    kept_path(tmp_path, _KIND, "demo", "10x").mkdir(parents=True)
    with pytest.raises(KeptError) as info:
        read_kept(_KIND, profile="demo", objective="10x", root=tmp_path)
    assert info.value.label == "kept:demo/10x"
    assert info.value.reason


def test_a_record_held_open_for_a_moment_is_read_on_a_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written = _record()
    keep(written, root=tmp_path)
    real = Path.read_bytes
    refused: list[Path] = []

    def held_once(self: Path) -> bytes:
        if not refused:
            refused.append(self)
            raise PermissionError(13, "held open by another process")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", held_once)
    monkeypatch.setattr(files_module, "_LOCK_WAIT_S", 0.0)
    read = read_kept(
        _KIND, profile="demo", objective="Nikon 10X S Fluor", root=tmp_path
    )
    assert read == written
    assert len(refused) == 1


def test_a_store_named_with_a_tilde_is_the_home_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # NSSM and setx do not expand `~`: a folder named `~` in the working
    # directory would be a second store.
    monkeypatch.setenv(STAND_DATA_ENV, "~/smc-stand-data")
    assert stand_data_root() == Path.home() / "smc-stand-data"


@pytest.mark.parametrize("value", ["stand-data", "./store", "..\\store"])
def test_a_relative_store_is_refused_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str
) -> None:
    # A relative path is the working directory of each process that reads it: the
    # service's is not the expert console's, and that is two stores with it set (FM-78).
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv(STAND_DATA_ENV, value)
    with pytest.raises(StandDataError) as info:
        stand_data_root()
    assert str(info.value) == f'SMC_STAND_DATA is the relative path "{value}"'
    assert info.value.value == value
    assert isinstance(info.value, RuntimeError)
    # Neither a write nor a read goes anywhere, and no folder appears in the
    # working directory.
    with pytest.raises(StandDataError):
        keep(_record())
    with pytest.raises(StandDataError):
        read_kept(_KIND, profile="demo", objective="x")
    assert list(elsewhere.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own forms of a path")
@pytest.mark.parametrize(
    ("value", "relative"),
    [
        ("C:store", True),  # a drive and no root: the drive's current folder
        ("\\store", True),  # a root and no drive: the current drive
        ("/store", True),
        ("D:", True),
        ("\\\\server\\share\\x", False),
        ("C:/store", False),
    ],
)
def test_windows_forms_of_a_path_that_are_not_full_are_refused(
    monkeypatch: pytest.MonkeyPatch, value: str, relative: bool
) -> None:
    # Each is the current folder or drive of the process that reads it: the service's is
    # not the expert console's (FM-78). `Path.is_absolute` decides, as on every system.
    monkeypatch.setenv(STAND_DATA_ENV, value)
    if relative:
        with pytest.raises(StandDataError):
            stand_data_root()
    else:
        assert stand_data_root() == Path(value)


def test_an_absolute_store_and_a_tilde_one_are_not_relative(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(STAND_DATA_ENV, str(tmp_path / "store"))
    assert stand_data_root() == tmp_path / "store"
    monkeypatch.setenv(STAND_DATA_ENV, "~/x")
    assert stand_data_root() == Path.home() / "x"


def test_a_stand_data_error_survives_a_worker_process() -> None:
    import pickle

    error = pickle.loads(pickle.dumps(StandDataError("..\\store")))
    assert isinstance(error, StandDataError)
    assert error.value == "..\\store"
    assert str(error) == 'SMC_STAND_DATA is the relative path "..\\store"'


def test_a_kept_error_survives_a_worker_process() -> None:
    import pickle

    error = pickle.loads(pickle.dumps(KeptError("kept:demo/10x", "not JSON")))
    assert (error.label, error.reason) == ("kept:demo/10x", "not JSON")
