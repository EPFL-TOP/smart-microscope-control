"""The last finished run's times in the stand's store (m5 §40 D2, D3, #1143).

The file is data a later run reads (FM-125): a file cut short, of another stand, of a time that is
no time, is refused with its reason, and never read as a time.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from smc.plugins.kept import KeptError, kept_path
from smc.plugins.kept_times import RecipeTimes, keep_times, read_times

WHEN = datetime(2026, 12, 24, 15, 30, tzinfo=timezone.utc)


def times(**changes: Any) -> RecipeTimes:
    given: dict[str, Any] = {
        "profile": "nikon-ti2e",
        "recipe": "plate-to-nis",
        "recipe_version": 10,
        "ended_utc": WHEN,
        "wells": 2,
        "seconds": {"register": 26.0, "map": 71.5, "export": 0.0},
    }
    given.update(changes)
    return RecipeTimes(**given)


def read(root: Path, **changes: Any) -> RecipeTimes | None:
    asked: dict[str, Any] = {
        "profile": "nikon-ti2e",
        "recipe": "plate-to-nis",
        "recipe_version": 10,
    }
    asked.update(changes)
    return read_times(root=root, **asked)


def test_the_times_come_back_as_kept(tmp_path: Path) -> None:
    kept = times()

    path = keep_times(kept, root=tmp_path)

    assert path == kept_path(tmp_path, "recipe-times", "nikon-ti2e", "plate-to-nis")
    assert read(tmp_path) == kept
    # Replaced whole at the next finished run: the latest only.
    keep_times(times(wells=12), root=tmp_path)
    assert read(tmp_path) == times(wells=12)


def test_nothing_kept_is_none(tmp_path: Path) -> None:
    assert read(tmp_path) is None


def test_another_version_of_the_recipe_keeps_nothing_for_this_one(
    tmp_path: Path,
) -> None:
    keep_times(times(recipe_version=9), root=tmp_path)

    assert read(tmp_path) is None
    assert read(tmp_path, recipe_version=9) == times(recipe_version=9)


def test_a_file_cut_short_is_refused_with_its_reason(tmp_path: Path) -> None:
    path = keep_times(times(), root=tmp_path)
    path.write_bytes(path.read_bytes()[:40])

    with pytest.raises(KeptError) as refused:
        read(tmp_path)

    assert refused.value.reason.startswith("not JSON")


def test_a_number_past_the_digit_limit_is_refused_with_its_reason(
    tmp_path: Path,
) -> None:
    # ``json.loads`` raises a plain ``ValueError``, not a ``JSONDecodeError``, over 4300 digits.
    path = keep_times(times(), root=tmp_path)
    path.write_bytes(b'{"wells": ' + b"1" * 5000 + b"}")

    with pytest.raises(KeptError) as refused:
        read(tmp_path)

    # Python 3.10 writes "(4300)" where the later ones write "(4300 digits)" (FM-102).
    assert refused.value.reason.startswith(
        "not JSON that can be read (Exceeds the limit (4300"
    )
    assert "\n" not in refused.value.reason
    # The interpreter's advice to a programmer is no line of the tool's.
    assert "set_int_max_str_digits" not in refused.value.reason


def test_a_file_nested_past_the_recursion_limit_is_refused(tmp_path: Path) -> None:
    path = keep_times(times(), root=tmp_path)
    path.write_bytes(b"[" * 200_000)

    with pytest.raises(KeptError) as refused:
        read(tmp_path)

    assert refused.value.reason.startswith("not JSON")


def test_a_file_that_is_not_utf_8_is_refused_with_its_reason(tmp_path: Path) -> None:
    path = keep_times(times(), root=tmp_path)
    path.write_bytes(b"\xff\xfe{}")

    with pytest.raises(KeptError) as refused:
        read(tmp_path)

    assert refused.value.reason.startswith("not UTF-8")


def test_a_file_that_cannot_be_read_is_refused_with_its_reason(tmp_path: Path) -> None:
    path = kept_path(tmp_path, "recipe-times", "nikon-ti2e", "plate-to-nis")
    path.mkdir(parents=True)

    with pytest.raises(KeptError):
        read(tmp_path)


def test_a_file_held_for_a_moment_is_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A scanner or a sync client holds the file for a moment (Windows, FM-24): it is read again,
    # never said to be unusable.
    path = keep_times(times(), root=tmp_path)
    real = Path.read_bytes
    refused: list[Path] = []

    def held(self: Path) -> bytes:
        if self == path and not refused:
            refused.append(self)
            raise PermissionError(13, "held by a scanner")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", held)

    assert read(tmp_path) == times()
    assert refused == [path]


def test_a_file_of_another_stand_is_refused(tmp_path: Path) -> None:
    other = keep_times(times(profile="zeiss-observer"), root=tmp_path)
    mine = kept_path(tmp_path, "recipe-times", "nikon-ti2e", "plate-to-nis")
    mine.parent.mkdir(parents=True)
    # Copied by hand into this stand's folder.
    mine.write_bytes(other.read_bytes())

    with pytest.raises(KeptError) as refused:
        read(tmp_path)

    assert refused.value.reason == "it is of zeiss-observer, plate-to-nis"


@pytest.mark.parametrize(
    "changes",
    [
        {"seconds": {"map": -1.0}},
        {"seconds": {"map": float("inf")}},
        {"seconds": {"map": float("nan")}},
        {"wells": -1},
        {"ended_utc": datetime(2026, 12, 24, 15, 30)},
    ],
)
def test_a_negative_or_non_finite_time_is_refused(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError):
        times(**changes)


@pytest.mark.parametrize("value", [-1.0, "Infinity", "NaN", None])
def test_a_file_with_a_time_that_is_none_is_refused_when_read(
    tmp_path: Path, value: object
) -> None:
    path = keep_times(times(), root=tmp_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["seconds"]["map"] = value
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(KeptError) as refused:
        read(tmp_path)

    assert refused.value.reason.startswith("seconds.map")


def test_the_store_is_the_stands_folder_when_no_root_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SMC_STAND_DATA", str(tmp_path))

    path = keep_times(times())

    assert tmp_path in path.parents
    assert (
        read_times(profile="nikon-ti2e", recipe="plate-to-nis", recipe_version=10)
        == times()
    )
