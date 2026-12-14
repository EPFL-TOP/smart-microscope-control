"""``load_survey``: a probe's ``index.json`` and its files, read with no camera and no profile (m1 §8, #865).

The survey is built in a temporary folder with the probe's own shape (a list of records,
``xy_um`` the readback and ``target_um`` what was asked), on frames that are not square
(30 rows by 44 columns), so that a transposed read is not hidden by a square (FM-73), and
with positions that are not the origin's (FM-289).
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import tifffile

from smc.data import DatasetError
from smc.testing.replay_survey import Survey, SurveyFrame, load_survey

HEIGHT, WIDTH = 30, 44
OBJECTIVE = "Plan-Apo 7x/0.31"


def pixels(seed: int, shape: tuple[int, int] = (HEIGHT, WIDTH)) -> npt.NDArray[Any]:
    """A frame whose every pixel is its own number, so that a pixel read from the wrong file shows."""
    return (np.arange(shape[0] * shape[1], dtype=np.uint16) + 1000 * seed).reshape(
        shape
    )


def record(name: str, x_um: float, y_um: float, **changes: Any) -> dict[str, Any]:
    """One record in the probe's shape: the readback is 0.3 µm off the target, Z 2 µm off its Z before."""
    entry: dict[str, Any] = {
        "file": name,
        "row": 0,
        "col": 0,
        "target_um": [x_um - 0.3, y_um + 0.3],
        "xy_um": [x_um, y_um],
        "z_before_um": 4001.5,
        "z_um": 4003.5,
        "exposure_ms": 20.0,
        "objective": OBJECTIVE,
        "move_s": 1.2,
        "field_s": 1.9,
        "mean": 812.0,
    }
    entry.update(changes)
    return {k: v for k, v in entry.items() if v is not ...}


def build(
    folder: Path, records: list[dict[str, Any]], *, write: bool = True
) -> tuple[Path, list[npt.NDArray[Any]]]:
    """Write ``records`` as ``index.json`` and one TIFF per file they name; give the index and the frames."""
    folder.mkdir(parents=True, exist_ok=True)
    frames = []
    for number, entry in enumerate(records):
        frame = pixels(number + 1)
        frames.append(frame)
        name = entry.get("file")
        # Only a plain name is a file of the folder: the others are the cases of a test.
        plain = isinstance(name, str) and not any(c in name for c in "/\\:")
        if write and plain and name.endswith(".tif"):
            tifffile.imwrite(folder / name, frame)
    index = folder / "index.json"
    index.write_text(json.dumps(records), encoding="utf-8")
    return index, frames


def three_frames(folder: Path) -> Path:
    index, _ = build(
        folder,
        [
            record("r00_c00.tif", -7100.5, 3350.25),
            record("r00_c01.tif", -5100.5, 3350.25),
            record("r01_c00.tif", -7100.5, 1350.25),
        ],
    )
    return index


def test_a_survey_loads_in_the_index_order_with_the_readback_and_not_the_target(
    tmp_path: Path,
) -> None:
    # The index lists r01 first: the order is the index's, not the file names'.
    index, _ = build(
        tmp_path,
        [
            record("r01_c00.tif", -7100.5, 1350.25),
            record("r00_c00.tif", -7100.5, 3350.25),
            record("r00_c01.tif", -5100.5, 3350.25),
        ],
    )

    survey = load_survey(index)

    assert survey.folder == tmp_path
    assert survey.objective == OBJECTIVE
    assert survey.frames == (
        SurveyFrame("r01_c00.tif", -7100.5, 1350.25, 4003.5),
        SurveyFrame("r00_c00.tif", -7100.5, 3350.25, 4003.5),
        SurveyFrame("r00_c01.tif", -5100.5, 3350.25, 4003.5),
    )
    # The readback (0.3 um off the target) and the Z after the move (2 um off the Z before).
    assert survey.frames[0].x_um != -7100.5 - 0.3
    assert survey.frames[0].z_um != 4001.5


def test_a_record_with_no_z_is_a_frame_with_no_recorded_z(tmp_path: Path) -> None:
    index, _ = build(
        tmp_path,
        [
            record("a.tif", 10.0, 20.0, z_um=...),
            record("b.tif", 30.0, 40.0, z_um=None),
            record("c.tif", 50.0, 60.0, z_um=0),
        ],
    )

    survey = load_survey(index)

    # Absent and null are both "not read": unknown, never guessed as 0; a Z of 0 is a Z.
    assert [f.z_um for f in survey.frames] == [None, None, 0.0]


@pytest.mark.parametrize(
    "z_um", [float("nan"), float("inf"), -float("inf"), "4003.5", True, [4003.5], {}]
)
def test_a_z_that_is_not_a_finite_number_is_refused(tmp_path: Path, z_um: Any) -> None:
    index, _ = build(tmp_path, [record("a.tif", 1.0, 2.0, z_um=z_um)])

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    message = str(info.value)
    assert message.startswith(str(index))
    assert "record 1" in message
    assert "z_um must be a finite number" in message


def test_the_shape_is_height_then_width_from_the_first_files_header(
    tmp_path: Path,
) -> None:
    survey = load_survey(three_frames(tmp_path))

    # 30 rows by 44 columns: a transposed read would give (44, 30).
    assert survey.image_shape_px == (HEIGHT, WIDTH)


def test_a_first_file_that_is_not_a_two_dimensional_image_is_refused(
    tmp_path: Path,
) -> None:
    index, _ = build(tmp_path, [record("a.tif", 1.0, 2.0)], write=False)
    # A colour frame (rows, columns, channels): three dimensions in the header.
    colour = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint16)
    tifffile.imwrite(tmp_path / "a.tif", colour, photometric="rgb")

    with pytest.raises(DatasetError, match="two-dimensional"):
        load_survey(index)


@pytest.mark.parametrize(
    ("text", "what"),
    [
        ('{"frames": []}', "an object"),
        ("[]", "an empty list"),
        ("42", "a number"),
        ("not json at all", "is not valid JSON"),
        ("[1]", "record 1 is a number, not an object"),
        ('[{"file": "a.tif", "xy_um": [1, 2], "objective": "x"}, "b"]', "record 2 is"),
    ],
)
def test_an_index_that_is_not_a_non_empty_list_of_objects_is_refused_naming_the_file(
    tmp_path: Path, text: str, what: str
) -> None:
    index = tmp_path / "index.json"
    index.write_text(text, encoding="utf-8")

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    assert str(info.value).startswith(f"{index}: ")
    assert what in str(info.value)


def test_an_index_that_cannot_be_read_is_refused_naming_the_file(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "index.json"
    with pytest.raises(DatasetError, match="cannot be read") as info:
        load_survey(missing)
    assert str(info.value).startswith(str(missing))

    # A file saved in a Windows code page: the bytes are not UTF-8.
    bad = tmp_path / "latin.json"
    bad.write_bytes('[{"objective": "Fluar 5x \u00b5"}]'.encode("cp1252"))
    with pytest.raises(DatasetError, match="not UTF-8") as info:
        load_survey(bad)
    assert str(info.value).startswith(str(bad))


@pytest.mark.parametrize(
    "position",
    [
        [float("nan"), 1.0],
        [1.0, float("inf")],
        [1.0],
        [1.0, 2.0, 3.0],
        ["1.0", "2.0"],
        [True, False],
        [10**400, 1.0],  # an integer JSON reads whole, that no float holds
        "1.0, 2.0",
        None,
        [[1.0], [2.0]],
    ],
)
def test_a_position_that_is_not_two_finite_numbers_is_refused(
    tmp_path: Path, position: Any
) -> None:
    index, _ = build(tmp_path, [record("a.tif", 1.0, 2.0, xy_um=position)])

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    assert "record 1" in str(info.value)
    assert "xy_um must be two finite numbers" in str(info.value)


def test_a_position_given_as_integers_is_a_position(tmp_path: Path) -> None:
    index, _ = build(tmp_path, [record("a.tif", 1.0, 2.0, xy_um=[-7000, 3300])])

    survey = load_survey(index)

    assert (survey.frames[0].x_um, survey.frames[0].y_um) == (-7000.0, 3300.0)


@pytest.mark.parametrize(
    ("key", "bad", "says"),
    [
        ("file", ..., "has no file"),
        ("file", "", "has no file"),
        ("file", 7, "has no file"),
        ("xy_um", ..., "has no position"),
        ("objective", ..., "names no objective"),
        ("objective", "  ", "names no objective"),
    ],
)
def test_a_record_with_no_file_no_position_or_no_objective_is_refused_naming_its_number(
    tmp_path: Path, key: str, bad: Any, says: str
) -> None:
    index, _ = build(
        tmp_path,
        [
            record("a.tif", 1.0, 2.0),
            record("b.tif", 3.0, 4.0),
            record("c.tif", 5.0, 6.0, **{key: bad}),
        ],
    )

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    assert str(info.value).startswith(f"{index}: record 3")
    assert says in str(info.value)


def test_two_objectives_in_one_index_are_refused(tmp_path: Path) -> None:
    index, _ = build(
        tmp_path,
        [
            record("a.tif", 1.0, 2.0),
            record("b.tif", 3.0, 4.0),
            record("c.tif", 5.0, 6.0, objective="Fluar 20x/0.75"),
        ],
    )

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    message = str(info.value)
    assert message.startswith(str(index))
    assert OBJECTIVE in message
    assert "Fluar 20x/0.75" in message
    assert "record 1" in message
    assert "record 3" in message


def test_a_file_the_index_names_and_the_folder_lacks_is_refused_naming_the_first_three_and_the_count(
    tmp_path: Path,
) -> None:
    names = [f"r00_c0{n}.tif" for n in range(7)]
    index, _ = build(
        tmp_path, [record(name, 100.0 * n, 2.0) for n, name in enumerate(names)]
    )
    for lost in names[2:]:
        (tmp_path / lost).unlink()

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    message = str(info.value)
    assert message.startswith(str(index))
    assert "5 of 7 files" in message
    # The first three, in the index's order, and how many more.
    assert "r00_c02.tif, r00_c03.tif, r00_c04.tif and 2 more" in message
    assert "r00_c05.tif" not in message


@pytest.mark.parametrize(
    "name", ["../x.tif", "/x.tif", "C:\\x.tif", "a\\..\\..\\x.tif", "sub/../../x.tif"]
)
def test_a_file_that_leaves_the_folder_is_refused(tmp_path: Path, name: str) -> None:
    # Both path flavours are read on any OS: a drive is refused on macOS too.
    folder = tmp_path / "survey"
    index, _ = build(folder, [record(name, 1.0, 2.0)], write=False)
    (tmp_path / "x.tif").write_bytes(b"outside")

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    assert str(info.value).startswith(f"{index}: record 1")
    assert "file" in str(info.value)


def test_a_folder_named_as_the_index_is_refused_with_the_hint(tmp_path: Path) -> None:
    three_frames(tmp_path)

    with pytest.raises(DatasetError) as info:
        load_survey(tmp_path)

    message = str(info.value)
    assert message.startswith(str(tmp_path))
    assert "is a folder" in message
    assert f"did you mean {tmp_path / 'index.json'}?" in message

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(DatasetError) as other:
        load_survey(empty)
    assert "is a folder" in str(other.value)
    assert "did you mean" not in str(other.value)


def test_image_returns_the_files_pixels_and_refuses_a_cut_short_or_a_wrong_shaped_file(
    tmp_path: Path,
) -> None:
    index, frames = build(
        tmp_path,
        [
            record("a.tif", 1.0, 2.0),
            record("b.tif", 3.0, 4.0),
            record("c.tif", 5.0, 6.0),
            record("d.tif", 7.0, 8.0),
        ],
    )
    survey = load_survey(index)

    # What was written is read back, dtype and all.
    for frame, expected in zip(survey.frames, frames, strict=True):
        got = survey.image(frame)
        assert got.dtype == np.uint16
        assert np.array_equal(got, expected)
    # Nothing is cached: the file's bytes now are what the next read gives.
    tifffile.imwrite(tmp_path / "a.tif", pixels(9))
    assert np.array_equal(survey.image(survey.frames[0]), pixels(9))

    # A file a power cut cut short, inside its header and after it.
    data = (tmp_path / "b.tif").read_bytes()
    (tmp_path / "b.tif").write_bytes(data[:6])
    (tmp_path / "c.tif").write_bytes(data[: len(data) // 2])
    # A frame written transposed is the right size and the wrong shape (FM-73).
    tifffile.imwrite(tmp_path / "d.tif", pixels(4, (WIDTH, HEIGHT)))
    for name, frame in zip("bcd", survey.frames[1:], strict=True):
        with pytest.raises(DatasetError) as info:
            survey.image(frame)
        assert str(info.value).startswith(str(tmp_path / f"{name}.tif"))
    assert f"{(WIDTH, HEIGHT)}" in str(info.value)
    assert f"{(HEIGHT, WIDTH)}" in str(info.value)


def test_image_names_a_file_that_was_removed_after_the_load(tmp_path: Path) -> None:
    survey = load_survey(three_frames(tmp_path))
    (tmp_path / "r01_c00.tif").unlink()

    with pytest.raises(DatasetError) as info:
        survey.image(survey.frames[2])

    assert "r01_c00.tif" in str(info.value)


def test_the_unreadable_errors_are_the_ones_scan_image_catches() -> None:
    # `tifffile.TiffFileError` is a ValueError only from tifffile 2026 and the floor is
    # 2024.1; a file cut inside its header raises `struct.error`. The tuple is Scan.image's.
    from smc.testing import replay_survey

    for error in (OSError, ValueError, tifffile.TiffFileError, struct.error):
        assert error in replay_survey._UNREADABLE


def test_a_survey_is_a_value_the_load_does_not_change(tmp_path: Path) -> None:
    index = three_frames(tmp_path)
    before = index.read_bytes()

    first, second = load_survey(index), load_survey(index)

    assert first == second
    assert isinstance(first, Survey)
    assert index.read_bytes() == before


# -- what the Windows PC does to a file it just copied (FM-24, FM-80) ---------------------


def _locked(
    monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, times: int
) -> list[int]:
    """``owner.name`` raises ``PermissionError`` ``times`` times, then does what it did.

    An antivirus or a sync client holds a file it just copied for a moment, and Windows
    refuses a read of it as it refuses a rename (FM-24). The waits of the retry are
    patched out. The returned list counts the calls.
    """
    real = getattr(owner, name)
    calls: list[int] = []

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) <= times:
            raise PermissionError(13, "Permission denied")
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, flaky)
    monkeypatch.setattr("smc.run.files.time.sleep", lambda _s: None)
    return calls


def test_an_index_held_for_a_moment_is_read_once_it_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = three_frames(tmp_path)
    calls = _locked(monkeypatch, Path, "read_bytes", 2)

    assert len(load_survey(index).frames) == 3
    assert len(calls) == 3


def test_an_index_held_for_good_is_refused_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = three_frames(tmp_path)
    _locked(monkeypatch, Path, "read_bytes", 99)

    with pytest.raises(DatasetError, match="cannot be read") as info:
        load_survey(index)

    assert str(info.value).startswith(str(index))


def test_an_index_saved_by_notepad_with_a_byte_order_mark_loads(tmp_path: Path) -> None:
    index = three_frames(tmp_path)
    index.write_bytes(b"\xef\xbb\xbf" + index.read_bytes())

    assert [f.file for f in load_survey(index).frames] == [
        "r00_c00.tif",
        "r00_c01.tif",
        "r01_c00.tif",
    ]


def test_a_frame_held_for_a_moment_is_read_once_it_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index, frames = build(tmp_path, [record("a.tif", 1.0, 2.0)])
    survey = load_survey(index)
    calls = _locked(monkeypatch, tifffile, "imread", 2)

    assert np.array_equal(survey.image(survey.frames[0]), frames[0])
    assert len(calls) == 3

    calls.clear()
    monkeypatch.setattr(tifffile, "imread", _always_locked)
    with pytest.raises(DatasetError, match="cannot be read") as info:
        survey.image(survey.frames[0])
    assert str(info.value).startswith(str(tmp_path / "a.tif"))


def _always_locked(*_args: Any, **_kwargs: Any) -> Any:
    raise PermissionError(13, "Permission denied")


def test_a_first_file_held_for_a_moment_gives_its_shape_once_it_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = three_frames(tmp_path)
    calls = _locked(monkeypatch, tifffile, "TiffFile", 2)

    assert load_survey(index).image_shape_px == (HEIGHT, WIDTH)
    assert len(calls) == 3


@pytest.mark.parametrize(
    "content",
    [b"", b"II*\x00\x08\x00", b"not a tiff, a text file renamed"],
    ids=["empty", "cut inside its header", "not a tiff"],
)
def test_a_first_file_that_cannot_be_read_is_refused_naming_the_index_and_the_file(
    tmp_path: Path, content: bytes
) -> None:
    index = three_frames(tmp_path)
    (tmp_path / "r00_c00.tif").write_bytes(content)

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    message = str(info.value)
    assert message.startswith(str(index))
    assert "its first file r00_c00.tif cannot be read" in message


def test_the_shape_is_the_first_files_and_another_shaped_file_is_refused_when_read(
    tmp_path: Path,
) -> None:
    index = three_frames(tmp_path)
    tifffile.imwrite(tmp_path / "r00_c01.tif", pixels(2, (WIDTH + 2, HEIGHT - 1)))
    tifffile.imwrite(tmp_path / "r01_c00.tif", pixels(3, (WIDTH + 2, HEIGHT - 1)))

    survey = load_survey(index)

    assert survey.image_shape_px == (HEIGHT, WIDTH)
    with pytest.raises(DatasetError, match="cut short or is not this survey's frame"):
        survey.image(survey.frames[1])


def test_a_file_the_file_system_will_not_describe_is_named_as_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = three_frames(tmp_path)
    lost = tmp_path / "r00_c01.tif"
    real = Path.is_file

    def is_file(path: Path) -> bool:
        if path == lost:
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(Path, "is_file", is_file)

    with pytest.raises(DatasetError) as info:
        load_survey(index)

    assert "1 of 3 files it names are missing" in str(info.value)
    assert "r00_c01.tif" in str(info.value)


def test_an_index_whose_folder_test_the_file_system_refuses_is_still_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = three_frames(tmp_path)
    real = Path.is_dir

    def is_dir(path: Path) -> bool:
        if path == index:
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(Path, "is_dir", is_dir)

    assert len(load_survey(index).frames) == 3
