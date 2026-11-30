"""The store of the cells found while the scan goes: the digest, the line and the reader (inference.md §10.3).

No stand, no model: the lines are written by ``encode_record``, the worker's own
encoder, and read back by ``read_live``, which is what ``cells`` calls. Every
expectation is written out here, never read from the code under test (FM-124).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from smc.inference.detector import Detection
from smc.plugins.cells.store import (
    LIVE_FOLDER,
    LiveRecord,
    encode_record,
    frame_digest,
    read_live,
)
from smc.plugins.scan.algorithm import encode_frame
from smc.plugins.slots import ScanFrame, load_frame

CLASSES = ("single", "doublet", "debris")
IDENTITY = f"{'a' * 64}+{'b' * 64}"
THRESHOLD = 0.5
BOX = (1.0, 2.0, 3.0, 4.0, "single", 0.9)
OTHER_BOX = (5.0, 6.0, 7.0, 8.0, "doublet", 0.7)


def _hit(
    frame: str = "A1_0000",
    digest: str = "d1",
    *,
    identity: str = IDENTITY,
    threshold: float = THRESHOLD,
    boxes: tuple[tuple[float, float, float, float, str, float], ...] = (BOX,),
    seconds: float = 0.25,
    runs_on: str = "local:cpu",
    device: str = "cpu",
) -> LiveRecord:
    return LiveRecord(
        frame=frame,
        digest=digest,
        model="stub",
        identity=identity,
        runs_on=runs_on,
        device=device,
        score_threshold=threshold,
        seconds=seconds,
        detections=boxes,
    )


def _store(run_dir: Path, name: str, *records: LiveRecord | str) -> Path:
    """A store file of ``run_dir``: the records as the worker writes them, or a line as it is."""
    folder = run_dir / LIVE_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    text = "".join(r if isinstance(r, str) else encode_record(r) for r in records)
    path.write_bytes(text.encode("ascii"))
    return path


def _read(run_dir: Path, **kwargs: Any) -> Any:
    given: dict[str, Any] = {
        "identity": IDENTITY,
        "score_threshold": THRESHOLD,
        "classes": CLASSES,
        **kwargs,
    }
    return read_live(run_dir, **given)


# ------------------------------------------------------------------ the digest


def test_the_digest_changes_with_the_shape_the_dtype_and_one_pixel() -> None:
    frame = np.arange(24, dtype=np.uint16).reshape(4, 6)
    same_bytes_other_shape = frame.reshape(6, 4)
    same_numbers_other_dtype = frame.astype(np.int16)
    one_pixel = frame.copy()
    one_pixel[3, 5] += 1

    digest = frame_digest(frame)

    assert frame_digest(frame.copy()) == digest
    assert frame_digest(same_bytes_other_shape) != digest
    assert frame_digest(same_numbers_other_dtype) != digest
    assert frame_digest(one_pixel) != digest
    assert len(digest) == 64
    assert set(digest) <= set("0123456789abcdef")


def test_the_digest_is_of_the_pixels_whatever_their_layout_in_memory() -> None:
    """A transposed view, a read-only view and a slice give the digest of the same pixels, contiguous."""
    frame = np.arange(24, dtype=np.uint16).reshape(4, 6)
    fortran = np.asfortranarray(frame)
    read_only = frame.view()
    read_only.flags.writeable = False
    padded = np.zeros((4, 9), dtype=np.uint16)
    padded[:, :6] = frame

    assert frame_digest(fortran) == frame_digest(frame)
    assert frame_digest(read_only) == frame_digest(frame)
    assert frame_digest(padded[:, :6]) == frame_digest(frame)


def test_the_digest_is_of_a_two_dimensional_frame_only() -> None:
    with pytest.raises(ValueError, match="2-D"):
        frame_digest(np.zeros((2, 3, 4), dtype=np.uint16))


def test_the_digest_survives_the_scans_tiff_round_trip(tmp_path: Path) -> None:
    """What the scan hands the worker and what ``cells`` reads from the TIFF are one key (§10.1)."""
    frame = np.random.default_rng(7).integers(0, 4000, (60, 80)).astype(np.uint16)
    meta = ScanFrame(
        well="A1",
        index=0,
        name="A1_0000",
        file="scan/t/A1_0000.tif",
        x_um=0.0,
        y_um=0.0,
        z_um=None,
        focus="none",
        pfs_offset=None,
        t_s=0.0,
    )
    path = tmp_path / "scan" / "t" / "A1_0000.tif"
    path.parent.mkdir(parents=True)
    path.write_bytes(encode_frame(frame, meta))

    read_back = load_frame(tmp_path, meta)

    assert frame_digest(read_back) == frame_digest(frame)


# ------------------------------------------------------------------- the line


def test_a_hit_and_a_miss_round_trip_as_one_line_each() -> None:
    hit = _hit(boxes=(BOX, OTHER_BOX))
    miss = LiveRecord(
        frame="A1_0001", digest="d2", missed="timeout", message="no answer in 60 s"
    )

    for record in (hit, miss):
        line = encode_record(record)
        assert line.endswith("\n")
        assert line.count("\n") == 1
        assert line.isascii()
        assert LiveRecord.model_validate_json(line) == record
    assert LiveRecord.model_validate_json(encode_record(hit)).score_threshold == 0.5


def test_a_line_that_is_neither_a_hit_nor_a_miss_is_refused() -> None:
    complete: dict[str, Any] = {
        "frame": "A1_0000",
        "digest": "d1",
        "identity": IDENTITY,
        "runs_on": "local:cpu",
        "device": "cpu",
        "score_threshold": 0.5,
        "seconds": 0.1,
        "detections": (BOX,),
    }
    with pytest.raises(ValidationError, match="neither"):
        LiveRecord(frame="A1_0000")
    for lacking in ("digest", "identity", "runs_on", "device", "score_threshold"):
        incomplete = {k: v for k, v in complete.items() if k != lacking}
        with pytest.raises(ValidationError, match=f"a hit has {lacking}"):
            LiveRecord(**incomplete)
    with pytest.raises(ValidationError, match="not a miss"):
        LiveRecord(**complete, missed="failed")
    with pytest.raises(ValidationError):
        LiveRecord(**{**complete, "seconds": -1.0})
    with pytest.raises(ValidationError):
        LiveRecord(**{**complete, "score_threshold": float("nan")})
    with pytest.raises(ValidationError):
        LiveRecord(frame="x", missed="not-a-kind")


# ------------------------------------------------------------------ the reader


def test_no_live_folder_is_an_empty_index(tmp_path: Path) -> None:
    index = _read(tmp_path)

    assert dict(index.hits) == {}
    assert index.unreadable == ()


def test_read_live_gives_a_hit_by_its_digest_with_its_detections(
    tmp_path: Path,
) -> None:
    _store(
        tmp_path,
        "one.jsonl",
        _hit("A1_0000", "d1", boxes=(BOX, OTHER_BOX), seconds=0.4, device="cuda"),
        LiveRecord(frame="A1_0001", digest="d2", missed="failed", message="x"),
    )

    index = _read(tmp_path)

    assert set(index.hits) == {"d1"}  # a miss is not a hit
    hit = index.hits["d1"]
    assert hit.frame == "A1_0000"
    assert hit.detections == (Detection(*BOX), Detection(*OTHER_BOX))
    assert (hit.seconds, hit.runs_on, hit.device) == (0.4, "local:cpu", "cuda")
    assert index.unreadable == ()


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ({"identity": f"{'a' * 64}+{'c' * 64}"}, "another identity"),
        ({"score_threshold": 0.6}, "another threshold"),
    ],
)
def test_read_live_keeps_only_the_identity_and_threshold_asked_for(
    tmp_path: Path, asked: dict[str, Any], why: str
) -> None:
    _store(tmp_path, "one.jsonl", _hit("A1_0000", "d1"))

    other = _read(tmp_path, **asked)
    same = _read(tmp_path)

    assert dict(other.hits) == {}, why
    assert set(same.hits) == {"d1"}
    # Not a damaged store: the line is whole, it is only not this model's.
    assert other.unreadable == ()


def test_a_hit_with_a_label_outside_the_classes_is_dropped(tmp_path: Path) -> None:
    alien = (1.0, 2.0, 3.0, 4.0, "alien", 0.9)
    _store(
        tmp_path,
        "one.jsonl",
        _hit("A1_0000", "d1", boxes=(BOX, alien)),
        _hit("A1_0001", "d2", boxes=(BOX,)),
    )

    index = _read(tmp_path)

    assert set(index.hits) == {"d2"}


def test_a_later_hit_of_a_digest_replaces_the_earlier(tmp_path: Path) -> None:
    _store(tmp_path, "a.jsonl", _hit("A1_0000", "d1", boxes=(BOX,), seconds=1.0))
    _store(tmp_path, "b.jsonl", _hit("B1_0000", "d1", boxes=(OTHER_BOX,), seconds=2.0))
    _store(
        tmp_path,
        "c.jsonl",
        _hit("C1_0000", "d1", boxes=(BOX,), seconds=3.0),
        _hit("C1_0001", "d1", boxes=(BOX, OTHER_BOX), seconds=4.0),
    )

    index = _read(tmp_path)

    assert set(index.hits) == {"d1"}
    assert index.hits["d1"].frame == "C1_0001"  # the last file's last line
    assert index.hits["d1"].seconds == 4.0


def test_the_stores_are_read_in_name_order(tmp_path: Path) -> None:
    """A later file in name order wins a digest, whatever order they were written in."""
    _store(tmp_path, "b.jsonl", _hit("B1_0000", "d1", seconds=2.0))
    _store(tmp_path, "a.jsonl", _hit("A1_0000", "d1", seconds=1.0))

    assert _read(tmp_path).hits["d1"].frame == "B1_0000"


def test_a_torn_last_line_is_skipped_and_the_lines_before_it_count(
    tmp_path: Path,
) -> None:
    """A store cut by a crash ends with half a line (FM-194): the frames before it are kept."""
    whole = encode_record(_hit("A1_0001", "d2"))
    _store(
        tmp_path,
        "one.jsonl",
        _hit("A1_0000", "d1"),
        whole + whole[: len(whole) // 2],
    )

    index = _read(tmp_path)

    assert set(index.hits) == {"d1", "d2"}
    assert index.unreadable == ("cells/live/one.jsonl",)


def test_a_line_cut_before_its_newline_is_still_a_whole_line(tmp_path: Path) -> None:
    line = encode_record(_hit("A1_0000", "d1")).rstrip("\n")
    _store(tmp_path, "one.jsonl", line)

    index = _read(tmp_path)

    assert set(index.hits) == {"d1"}
    assert index.unreadable == ()


def test_a_line_of_another_schema_is_skipped_and_its_file_named(
    tmp_path: Path,
) -> None:
    future = encode_record(_hit("A1_0001", "d2")).replace(
        '"schema_version":1', '"schema_version":2'
    )
    assert '"schema_version":2' in future
    _store(tmp_path, "one.jsonl", _hit("A1_0000", "d1"), future, _hit("A1_0002", "d3"))
    _store(tmp_path, "two.jsonl", _hit("B1_0000", "d4"))

    index = _read(tmp_path)

    assert set(index.hits) == {"d1", "d3", "d4"}
    assert index.unreadable == ("cells/live/one.jsonl",)


def test_a_line_that_is_not_json_or_not_an_object_is_skipped(tmp_path: Path) -> None:
    _store(
        tmp_path,
        "one.jsonl",
        "not json\n",
        "[1, 2]\n",
        "\n",
        _hit("A1_0000", "d1"),
    )

    index = _read(tmp_path)

    assert set(index.hits) == {"d1"}
    assert index.unreadable == ("cells/live/one.jsonl",)


def test_an_unreadable_store_is_named_and_the_others_read(tmp_path: Path) -> None:
    _store(tmp_path, "a.jsonl", _hit("A1_0000", "d1"))
    bad = _store(tmp_path, "b.jsonl", _hit("B1_0000", "d2"))
    bad.write_bytes(b"\xff\xfe not utf-8 \x80")
    _store(tmp_path, "c.jsonl", _hit("C1_0000", "d3"))

    index = _read(tmp_path)

    assert set(index.hits) == {"d1", "d3"}
    assert index.unreadable == ("cells/live/b.jsonl",)


def test_a_store_that_cannot_be_opened_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _store(tmp_path, "a.jsonl", _hit("A1_0000", "d1"))
    _store(tmp_path, "b.jsonl", _hit("B1_0000", "d2"))
    real = Path.read_bytes

    def refused(self: Path) -> bytes:
        if self.name == "a.jsonl":
            raise PermissionError(13, "in use")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", refused)
    monkeypatch.setattr("smc.run.files._LOCK_WAIT_S", 0.0)

    index = _read(tmp_path)

    assert set(index.hits) == {"d2"}
    assert index.unreadable == ("cells/live/a.jsonl",)


def test_a_store_that_is_locked_for_a_moment_is_still_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker's process holds the file it appends to, and an antivirus may hold it (FM-24)."""
    _store(tmp_path, "a.jsonl", _hit("A1_0000", "d1"))
    real = Path.read_bytes
    refused: list[str] = []

    def locked_once(self: Path) -> bytes:
        if self.name == "a.jsonl" and not refused:
            refused.append(self.name)
            raise PermissionError(13, "in use")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", locked_once)
    monkeypatch.setattr("smc.run.files._LOCK_WAIT_S", 0.0)

    index = _read(tmp_path)

    assert refused
    assert set(index.hits) == {"d1"}
    assert index.unreadable == ()


def test_a_folder_that_cannot_be_listed_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(self: Path, pattern: str) -> Any:
        raise PermissionError(13, "denied")

    monkeypatch.setattr(Path, "glob", refused)

    index = _read(tmp_path)

    assert dict(index.hits) == {}
    assert index.unreadable == (LIVE_FOLDER,)


def test_only_jsonl_files_are_stores(tmp_path: Path) -> None:
    _store(tmp_path, "a.jsonl", _hit("A1_0000", "d1"))
    (tmp_path / LIVE_FOLDER / "notes.txt").write_bytes(
        encode_record(_hit("B1_0000", "not-a-store")).encode()
    )

    assert set(_read(tmp_path).hits) == {"d1"}


def test_a_byte_that_is_not_utf8_costs_its_own_line_and_not_the_files(
    tmp_path: Path,
) -> None:
    """A bad sector or a copy tool damages one byte (FM-194): the frames of the other lines are kept."""
    lines = [encode_record(_hit(f"A1_{k:04d}", f"d{k}")).encode() for k in range(5)]
    lines[2] = lines[2].replace(b"A1_0002", b"A1_\xff\xfe02")
    _store(tmp_path, "one.jsonl")
    (tmp_path / LIVE_FOLDER / "one.jsonl").write_bytes(b"".join(lines))

    index = _read(tmp_path)

    assert set(index.hits) == {"d0", "d1", "d3", "d4"}
    assert index.unreadable == ("cells/live/one.jsonl",)


def test_a_line_with_a_key_this_smc_does_not_know_is_skipped(tmp_path: Path) -> None:
    """A newer smc's line is not read as if it were this one's (FM-107)."""
    newer = encode_record(_hit("A1_0001", "d2")).replace(
        '{"schema_version":1,', '{"schema_version":1,"also":"something",'
    )
    assert '"also"' in newer
    _store(tmp_path, "one.jsonl", _hit("A1_0000", "d1"), newer)

    index = _read(tmp_path)

    assert set(index.hits) == {"d1"}
    assert index.unreadable == ("cells/live/one.jsonl",)
