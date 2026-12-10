"""The review of fields: its file, its queues and its session (analysis design §2.4 to §2.7, §2.9).

Every scan is seeded by ``select_fields_seed.seed_run`` in ``tmp_path``: wells
A1 and B2, 2 x 2 fields each, so positions 0-3 are A1's fields 0-3 and
positions 4-7 B2's fields 0-3. The oracles are the bytes on disk read with
``json``, the seed's own records and ``hashlib``/``random`` called here, never
the review's own helpers.
"""

from __future__ import annotations

import codecs
import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile

import smc.analysis.review as review_module
from select_fields_seed import SHAPE, Seed, cell_at, flat_frame, record, seed_run
from smc.analysis import (
    BY_HAND,
    STRATEGIES,
    FieldFilter,
    ReviewError,
    ReviewSession,
    Verdict,
    WellCount,
)
from smc.analysis.review import DEFAULT_TAGS, frame_digest, load_review, review_path
from smc.data import DatasetError, Scan, load_scan
from smc.data.dataset import check_dataset, export_dataset
from smc.plugins.slots import PlanSelection

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
STARTED = "2026-10-28T09:30:00Z"
PURPOSE = "fields with at least three single cells, for the 40x"


def _clock() -> datetime:
    return NOW


def _seed(tmp_path: Path, **kwargs: Any) -> Seed:
    """Two wells, A1 and B2, and one cell on A1's first field (position 0)."""
    kwargs.setdefault("cells", [cell_at("A1", 0.0, 0.0)])
    return seed_run(tmp_path, wells=("A1", "B2"), **kwargs)


def _open(
    seed: Seed, reviewer: str | None = "ana", purpose: str | None = PURPOSE, **kw: Any
) -> ReviewSession:
    return ReviewSession.open(
        seed.path, reviewer=reviewer, purpose=purpose, clock=_clock, **kw
    )


def _file(seed: Seed, reviewer: str = "ana") -> Path:
    return seed.path.parent / "review" / f"fields-{reviewer}.json"


def _raw(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _write_raw(path: Path, raw: dict[str, Any]) -> None:
    path.write_text(json.dumps(raw, indent=2), encoding="utf-8")


def _files(seed: Seed) -> list[str]:
    return [frame.file for frame in seed.scan.frames]


def _with_frames(scan: Scan, count: int) -> Scan:
    """The same scan with its first ``count`` frames only: a scan still being taken."""
    return Scan.from_results(
        scan.run_dir,
        scan.document,
        plan=scan.plan,
        result=scan.result.model_copy(update={"frames": scan.result.frames[:count]}),
        cells_result=scan.cells_result,
        cells=scan.cells,
    )


def _all_writes_refused(session: ReviewSession, words: str) -> None:
    calls = [
        lambda: session.judge(0, Verdict.WANTED, boxes_shown=False),
        lambda: session.judge_many([0, 1], Verdict.UNSURE),
        lambda: session.judge_many([], Verdict.UNSURE),
        lambda: session.clear(0),
        lambda: session.start_queue("in-order"),
    ]
    for call in calls:
        with pytest.raises(ReviewError, match=words):
            call()


# --- Opening ---------------------------------------------------------------


def test_a_new_review_needs_a_purpose_and_is_written_when_it_opens(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    for purpose in (None, "", "   \n"):
        with pytest.raises(ReviewError, match="purpose"):
            _open(seed, purpose=purpose)
    assert not (tmp_path / "review").exists()

    session = _open(seed, purpose=f"  {PURPOSE} ")
    assert session.path == _file(seed)
    raw = _raw(_file(seed))
    assert raw["schema_version"] == 1
    assert raw["reviewer"] == "ana"
    assert raw["purpose"] == PURPOSE
    assert datetime.fromisoformat(raw["scan_started_utc"].replace("Z", "+00:00")) == (
        datetime.fromisoformat(STARTED.replace("Z", "+00:00"))
    )
    assert raw["image_judgements"] == []
    assert raw["queues"] == []
    assert raw["outputs"] == []
    assert raw["selection"] is None

    # Opened again with no purpose, or the same one with other spaces: the file's.
    assert _open(seed, purpose=None).review is not None
    again = _open(seed, purpose=f"\t{PURPOSE}")
    assert again.review is not None
    assert again.review.purpose == PURPOSE


def test_a_new_review_has_the_default_tags_and_tags_given_later_are_added(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    _open(seed)
    assert _raw(_file(seed))["tags"] == [
        "out-of-focus",
        "bubble",
        "droplet",
        "wall",
        "debris",
    ]

    before = _file(seed).read_bytes()
    _open(seed, purpose=None, tags=["bubble", "wall"])
    assert _file(seed).read_bytes() == before  # nothing to add: nothing written

    session = _open(seed, purpose=None, tags=["bubble", "clumps", "halo"])
    assert _raw(_file(seed))["tags"] == [*DEFAULT_TAGS, "clumps", "halo"]
    assert session.review is not None
    assert session.review.tags == (*DEFAULT_TAGS, "clumps", "halo")

    for bad in (["Bad Tag"], ["ok", "ok"], "bubble", ["-x"]):
        with pytest.raises(ReviewError, match="tag"):
            _open(seed, purpose=None, tags=bad)
    assert _raw(_file(seed))["tags"] == [*DEFAULT_TAGS, "clumps", "halo"]

    other = _open(seed, reviewer="bo", tags=["a", "b-2"])
    assert other.review is not None
    assert other.review.tags == ("a", "b-2")


def test_a_reviewer_name_that_is_not_a_slug_is_refused(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    for name in ("", "Ana B", "../x", "-ana", "ana\n", "a" * 33, "ana.b", "Ana"):
        with pytest.raises(ReviewError, match="not a lowercase slug"):
            review_path(tmp_path, name)
        with pytest.raises(ReviewError, match="not a lowercase slug"):
            _open(seed, reviewer=name)
    assert not (tmp_path / "review").exists()
    assert review_path(tmp_path, "a" * 32) == (
        tmp_path / "review" / f"fields-{'a' * 32}.json"
    )
    assert review_path(tmp_path, "0-ana") == tmp_path / "review" / "fields-0-ana.json"


def test_a_review_of_another_scan_is_refused_naming_both_times(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    _open(seed)
    before = _file(seed).read_bytes()

    record(seed.path, "scan", "scan", seed.scan, attempt="a2", day=31)
    with pytest.raises(ReviewError) as caught:
        _open(seed, purpose=None)
    assert "2026-10-28T09:30:00+00:00" in str(caught.value)
    assert "2026-10-31T09:30:00+00:00" in str(caught.value)
    assert str(_file(seed)) in str(caught.value)
    assert _file(seed).read_bytes() == before


def test_the_scan_time_is_compared_as_a_time_not_as_text(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    _open(seed)
    raw = _raw(_file(seed))
    raw["scan_started_utc"] = "2026-10-28T11:30:00+02:00"  # the same instant
    _write_raw(_file(seed), raw)
    assert _open(seed, purpose=None, read_only=True).review is not None


def test_a_purpose_that_differs_from_the_files_is_refused(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    _open(seed)
    before = _file(seed).read_bytes()
    with pytest.raises(ReviewError, match="choose another reviewer name") as caught:
        _open(seed, purpose="fields with doublets")
    assert PURPOSE in str(caught.value)
    assert _file(seed).read_bytes() == before


def test_browsing_writes_nothing_and_refuses_every_write(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    session = _open(seed, reviewer=None, purpose=None, tags=["x"])
    assert session.path is None
    assert session.review is None
    assert session.read_only
    assert [f.judgement for f in session.fields()] == [None] * 8
    assert session.unknown_files == ()
    _all_writes_refused(session, "browsing: no reviewer was given")
    assert not (tmp_path / "review").exists()


def test_read_only_reads_the_file_and_refuses_every_write(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    # No file: an empty review, no purpose needed, nothing written.
    looking = _open(seed, purpose=None, read_only=True)
    assert looking.review is not None
    assert looking.review.purpose == ""
    assert looking.review.tags == DEFAULT_TAGS
    _all_writes_refused(looking, "open to look only")
    assert not (tmp_path / "review").exists()

    _open(seed).judge(3, Verdict.WANTED, boxes_shown=False)
    before = _file(seed).read_bytes()
    session = _open(seed, purpose=None, read_only=True, tags=["clumps"])
    assert session.field(3).judgement is not None
    assert session.review is not None
    assert "clumps" not in session.review.tags
    _all_writes_refused(session, "open to look only")
    assert _file(seed).read_bytes() == before


def test_from_scan_opens_the_review_of_a_scan_it_is_given(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    scan = _with_frames(load_scan(seed.path), 3)
    session = ReviewSession.from_scan(
        scan, reviewer="ana", purpose=PURPOSE, clock=_clock
    )
    assert session.scan is scan
    assert [f.position for f in session.fields()] == [0, 1, 2]
    session.judge(2, Verdict.UNSURE, boxes_shown=False)
    assert _open(seed, purpose=None).field(2).judgement is not None


# --- Judging ---------------------------------------------------------------


def test_a_judgement_is_on_disk_when_judge_returns(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    made = session.judge(5, Verdict.WANTED, boxes_shown=False, note=" fine ")
    second = _open(seed, purpose=None)
    assert second.field(5).judgement == made
    (written,) = _raw(_file(seed))["image_judgements"]
    assert written["file"] == "scan/t/B2_0001.tif"
    assert written["well"] == "B2"
    assert written["name"] == "B2_0001"
    assert written["verdict"] == "wanted"
    assert written["note"] == "fine"
    assert written["asked_by"] == BY_HAND
    assert written["stop"] is None
    assert datetime.fromisoformat(written["judged_utc"].replace("Z", "+00:00")) == NOW


def test_a_clock_in_another_zone_is_stored_in_utc(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    zone = timezone(timedelta(hours=2))
    session = ReviewSession.open(
        seed.path,
        reviewer="ana",
        purpose=PURPOSE,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=zone),
    )
    made = session.judge(0, Verdict.WANTED, boxes_shown=False)
    assert made.judged_utc == NOW
    assert made.judged_utc.utcoffset() == timedelta(0)


def test_a_second_judgement_replaces_the_first_and_clear_removes_it(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    files = _files(seed)
    session = _open(seed)
    session.judge(2, Verdict.WANTED, boxes_shown=False)
    session.judge(1, Verdict.UNSURE, boxes_shown=False)
    session.judge(2, Verdict.NOT_WANTED, boxes_shown=False)
    written = _raw(_file(seed))["image_judgements"]
    assert [(j["file"], j["verdict"]) for j in written] == [
        (files[2], "not-wanted"),
        (files[1], "unsure"),
    ]
    session.clear(2)
    assert [j["file"] for j in _raw(_file(seed))["image_judgements"]] == [files[1]]
    assert session.field(2).judgement is None

    # Clearing an unjudged field reads nothing: even a file deleted since is not seen.
    _file(seed).unlink()
    session.clear(2)
    assert not _file(seed).exists()


def test_a_tag_outside_the_vocabulary_is_refused_and_tags_keep_its_order(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    made = session.judge(
        0, Verdict.NOT_WANTED, tags=["debris", "bubble", "debris"], boxes_shown=False
    )
    assert made.tags == ("bubble", "debris")
    assert _raw(_file(seed))["image_judgements"][0]["tags"] == ["bubble", "debris"]

    before = _file(seed).read_bytes()
    with pytest.raises(ReviewError, match="'clumps'"):
        session.judge(1, Verdict.UNSURE, tags=["wall", "clumps"], boxes_shown=False)
    with pytest.raises(ReviewError, match="string"):
        session.judge(1, Verdict.UNSURE, tags="wall", boxes_shown=False)
    assert _file(seed).read_bytes() == before


def test_the_cells_of_a_field_are_those_of_its_position_not_of_its_index_in_the_well(
    tmp_path: Path,
) -> None:
    on_b2 = cell_at("B2", 0.0, 0.0, "doublet").model_copy(update={"frame": 4})
    on_a1 = cell_at("A1", 0.0, 0.0, "single")
    seed = _seed(tmp_path, cells=[on_b2, on_a1])
    session = _open(seed)
    b2_first = session.field(4)
    assert (b2_first.frame.well, b2_first.frame.index) == ("B2", 0)
    assert b2_first.cells == (on_b2,)
    assert session.field(0).cells == (on_a1,)
    assert all(on_b2 not in session.field(k).cells for k in range(4))
    assert [f.position for f in session.fields(FieldFilter(label="doublet"))] == [4]


def test_boxes_shown_names_the_output_and_none_when_hidden_or_without_cells(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    assert session.judge(0, Verdict.WANTED, boxes_shown=True).boxes_shown == "m1"
    assert session.judge(1, Verdict.WANTED, boxes_shown=False).boxes_shown is None
    assert _raw(_file(seed))["outputs"] == [
        {
            "id": "m1",
            "model": "m.pth",
            "model_sha256": "0" * 64,
            "model_identity": None,
            "score_threshold": 0.5,
            "classes": ["single", "doublet", "debris"],
        }
    ]

    scan = load_scan(seed.path)
    bare = Scan.from_results(
        scan.run_dir,
        scan.document,
        plan=scan.plan,
        result=scan.result,
        cells_result=None,
        cells=None,
    )
    other = ReviewSession.from_scan(bare, reviewer="bo", purpose=PURPOSE, clock=_clock)
    assert other.judge(0, Verdict.WANTED, boxes_shown=True).boxes_shown is None
    assert _raw(_file(seed, "bo"))["outputs"] == []


def test_the_same_model_and_threshold_is_one_output_and_another_threshold_is_another(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    assert _open(seed).judge(0, Verdict.WANTED, boxes_shown=True).boxes_shown == "m1"

    stricter = seed.result.model_copy(update={"score_threshold": 0.7})
    record(seed.path, "cells", "cells", stricter, attempt="a2", day=29)
    assert _open(seed).judge(1, Verdict.WANTED, boxes_shown=True).boxes_shown == "m2"

    record(seed.path, "cells", "cells", seed.result, attempt="a3", day=30)
    assert _open(seed).judge(2, Verdict.WANTED, boxes_shown=True).boxes_shown == "m1"
    outputs = _raw(_file(seed))["outputs"]
    assert [(o["id"], o["score_threshold"]) for o in outputs] == [
        ("m1", 0.5),
        ("m2", 0.7),
    ]


def test_an_output_with_an_identity_is_matched_by_it_not_by_the_weights(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    first = seed.result.model_copy(update={"model_identity": "a" * 64 + "+" + "b" * 64})
    record(seed.path, "cells", "cells", first, attempt="a2", day=29)
    assert _open(seed).judge(0, Verdict.WANTED, boxes_shown=True).boxes_shown == "m1"
    # The same weights and another pre-processing: another output.
    second = first.model_copy(update={"model_identity": "a" * 64 + "+" + "c" * 64})
    record(seed.path, "cells", "cells", second, attempt="a3", day=30)
    assert _open(seed).judge(1, Verdict.WANTED, boxes_shown=True).boxes_shown == "m2"


def test_a_scan_without_cells_is_reviewed_with_no_boxes_and_says_why(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    scan = load_scan(seed.path)
    bare = Scan.from_results(
        scan.run_dir,
        scan.document,
        plan=scan.plan,
        result=scan.result,
        cells_result=None,
        cells=None,
    )
    session = ReviewSession.from_scan(
        bare, reviewer="ana", purpose=PURPOSE, clock=_clock
    )
    assert session.scan.cells_absent == "no cells record"
    assert [f.cells for f in session.fields()] == [()] * 8
    assert session.fields(FieldFilter(label="whatever")) == ()
    assert session.judge(0, Verdict.WANTED, boxes_shown=True).boxes_shown is None


def test_the_digest_is_the_frames_and_pinned() -> None:
    pixels = np.arange(6, dtype=np.uint16).reshape(2, 3)
    assert frame_digest(pixels) == (
        "86d80193af9ed5538903b4004af9aa6cd546af4956eaac506325af6979e1a2eb"
    )
    by_hand = hashlib.sha256(b"2x3|<u2|" + pixels.tobytes()).hexdigest()
    assert frame_digest(pixels) == by_hand
    assert frame_digest(pixels.reshape(3, 2)) != frame_digest(pixels)
    assert frame_digest(np.asfortranarray(pixels)) == by_hand
    with pytest.raises(ValueError, match="2-D"):
        frame_digest(np.zeros((2, 2, 2), dtype=np.uint16))


def test_a_judgement_on_other_pixels_is_stale_and_one_without_digest_never_is(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    made = session.judge(0, Verdict.WANTED, boxes_shown=False)
    flat = flat_frame(SHAPE)
    by_hand = hashlib.sha256(
        f"60x80|{flat.dtype.str}|".encode("ascii") + flat.tobytes()
    )
    assert made.digest == by_hand.hexdigest()
    seen = session.image(0)
    assert seen.digest == made.digest
    assert not seen.stale
    assert np.array_equal(seen.pixels, flat)

    session.judge_many([1], Verdict.UNSURE)
    other = np.full(SHAPE, 7, dtype=np.uint16)
    tifffile.imwrite(tmp_path / seed.scan.frames[0].file, other)
    tifffile.imwrite(tmp_path / seed.scan.frames[1].file, other)
    assert session.image(0).stale
    assert session.image(0).digest == frame_digest(other)
    assert not session.image(1).stale
    assert not session.image(2).stale  # no judgement at all


def test_a_frame_that_cannot_be_read_is_judged_with_no_digest(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    (tmp_path / seed.scan.frames[2].file).unlink()
    session = _open(seed)
    with pytest.raises(DatasetError):
        session.image(2)
    made = session.judge(2, Verdict.NOT_WANTED, boxes_shown=False)
    assert made.digest is None
    assert _raw(_file(seed))["image_judgements"][0]["digest"] is None


def test_judge_many_writes_once_reads_no_pixels_and_refuses_a_bad_position_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _seed(tmp_path)
    files = _files(seed)
    session = _open(seed)
    session.judge(5, Verdict.WANTED, boxes_shown=False)

    writes: list[Path] = []
    real_write = review_module.write_atomically

    def counting(path: Path, data: bytes, *, make_parents: bool = True) -> None:
        writes.append(path)
        real_write(path, data, make_parents=make_parents)

    def no_pixels(self: Scan, frame: Any) -> Any:
        raise AssertionError("judge_many read a frame")

    monkeypatch.setattr(review_module, "write_atomically", counting)
    monkeypatch.setattr(Scan, "image", no_pixels)

    made = session.judge_many(
        [3, 5, 1, 3], Verdict.NOT_WANTED, tags=["wall"], note=" r "
    )
    assert len(writes) == 1
    assert [j.file for j in made] == [files[1], files[3], files[5]]
    assert {(j.digest, j.boxes_shown, j.asked_by, j.judged_utc) for j in made} == {
        (None, None, BY_HAND, NOW)
    }
    assert {(j.tags, j.note) for j in made} == {(("wall",), "r")}
    # B2_0001 was judged first and is replaced where it was; the new ones follow.
    assert [j["file"] for j in _raw(_file(seed))["image_judgements"]] == [
        files[5],
        files[1],
        files[3],
    ]

    before = _file(seed).read_bytes()
    with pytest.raises(ReviewError, match="position 8 is not a field of this scan"):
        session.judge_many([0, 8], Verdict.WANTED)
    with pytest.raises(ReviewError, match="position -1"):
        session.judge_many([-1, 0], Verdict.WANTED)
    assert session.judge_many([], Verdict.WANTED) == ()
    assert _file(seed).read_bytes() == before
    assert len(writes) == 1


# --- Queues ----------------------------------------------------------------


def test_the_strategies_are_named_and_only_random_takes_a_seed() -> None:
    assert {name: s.takes_seed for name, s in STRATEGIES.items()} == {
        "in-order": False,
        "random": True,
    }


def test_an_in_order_queue_asks_the_filtered_fields_in_the_scans_order(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    files = _files(seed)
    session = _open(seed)
    queue = session.start_queue("in-order", flt=FieldFilter(well="b2"))
    assert (queue.id, queue.strategy, queue.seed, queue.follows) == (
        "q1",
        "in-order",
        None,
        False,
    )
    assert queue.files == tuple(files[4:])
    assert queue.started_utc == NOW
    assert _raw(_file(seed))["queues"][0]["files"] == files[4:]
    assert session.next_in_queue("q1") == 4

    before = _file(seed).read_bytes()
    with pytest.raises(ReviewError, match="takes no seed"):
        session.start_queue("in-order", seed=3)
    with pytest.raises(ReviewError, match="in-order, random"):
        session.start_queue("best-first")
    assert _file(seed).read_bytes() == before

    second = session.start_queue("in-order")
    assert second.id == "q2"
    assert second.files == tuple(files)
    assert _raw(_file(seed))["queues"][0]["files"] == files[4:]


def test_a_random_queue_needs_a_seed_and_stores_the_order_it_drew(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _seed(tmp_path)
    files = _files(seed)
    session = _open(seed)
    for bad in (None, -1, True):
        with pytest.raises(ReviewError, match="seed"):
            session.start_queue("random", seed=bad)

    queue = session.start_queue("random", seed=7)
    drawn = tuple(random.Random(7).sample(files, len(files)))
    assert queue.files == drawn
    assert queue.seed == 7
    assert drawn != tuple(files)

    class NoRandom:
        def __init__(self, *args: Any) -> None:
            raise AssertionError("the queue's order was drawn again")

    class Stub:
        Random = NoRandom

    monkeypatch.setattr(review_module, "random", Stub)
    assert session.next_in_queue("q1") == files.index(drawn[0])
    reopened = _open(seed, purpose=None)
    assert reopened.review is not None
    assert reopened.review.queues[0].files == drawn
    assert reopened.next_in_queue("q1") == files.index(drawn[0])


def test_next_in_queue_skips_fields_judged_by_anyone_and_ends_with_none(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    session.start_queue("in-order", flt=FieldFilter(well="A1"))
    assert session.next_in_queue("q1") == 0
    _open(seed, purpose=None).judge(0, Verdict.WANTED, boxes_shown=False)
    session = _open(seed, purpose=None)
    assert session.next_in_queue("q1") == 1
    session.judge_many([1, 2], Verdict.UNSURE)
    assert session.next_in_queue("q1") == 3
    session.judge(3, Verdict.WANTED, boxes_shown=False, asked_by="q1")
    assert session.next_in_queue("q1") is None
    with pytest.raises(ReviewError, match="'q2' is not in this review"):
        session.next_in_queue("q2")


def test_a_following_queue_is_in_order_only_and_filtered_by_well_only(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    before = _file(seed).read_bytes()
    with pytest.raises(ReviewError, match="in-order only"):
        session.start_queue("random", seed=1, follows=True)
    for flt in (
        FieldFilter(verdict=Verdict.WANTED),
        FieldFilter(verdict="unjudged"),
        FieldFilter(well="A1", label="single"),
        FieldFilter(tag="bubble"),
    ):
        with pytest.raises(ReviewError, match="a well only"):
            session.start_queue("in-order", flt=flt, follows=True)
    assert _file(seed).read_bytes() == before
    queue = session.start_queue("in-order", flt=FieldFilter(well="b02"), follows=True)
    assert queue.follows
    assert queue.well == "B2"


def test_a_judgement_names_the_queue_that_asked_and_an_unknown_queue_is_refused(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    session.start_queue("in-order", flt=FieldFilter(well="A1"))
    assert (
        session.judge(0, Verdict.WANTED, boxes_shown=False, asked_by="q1").asked_by
        == "q1"
    )
    # A field need not be in the queue that is named.
    assert (
        session.judge(6, Verdict.UNSURE, boxes_shown=False, asked_by="q1").asked_by
        == "q1"
    )
    assert session.judge(1, Verdict.UNSURE, boxes_shown=False).asked_by == BY_HAND
    before = _file(seed).read_bytes()
    with pytest.raises(ReviewError, match="'q9'"):
        session.judge(2, Verdict.WANTED, boxes_shown=False, asked_by="q9")
    assert _file(seed).read_bytes() == before


# --- A scan that grows -----------------------------------------------------


def test_refresh_adds_the_new_fields_and_a_following_queue_asks_them(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    files = _files(seed)
    full = load_scan(seed.path)
    part = _with_frames(full, 2)
    session = ReviewSession.from_scan(
        part, reviewer="ana", purpose=PURPOSE, clock=_clock
    )
    session.start_queue("in-order", follows=True)
    session.start_queue("in-order", flt=FieldFilter(well="B2"), follows=True)
    session.start_queue("in-order")
    session.judge_many([0, 1], Verdict.WANTED)
    assert session.next_in_queue("q1") is None
    assert session.next_in_queue("q2") is None

    assert session.refresh(full) == (2, 3, 4, 5, 6, 7)
    assert session.scan is full
    assert len(session.fields()) == 8
    queues = {q["id"]: q["files"] for q in _raw(_file(seed))["queues"]}
    assert queues == {"q1": files, "q2": files[4:], "q3": files[:2]}
    assert session.next_in_queue("q1") == 2
    assert session.next_in_queue("q2") == 4
    assert session.next_in_queue("q3") is None

    before = _file(seed).read_bytes()
    assert session.refresh(full) == ()
    assert _file(seed).read_bytes() == before


def test_refresh_writes_nothing_when_no_queue_follows(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    full = load_scan(seed.path)
    session = ReviewSession.from_scan(
        _with_frames(full, 4), reviewer="ana", purpose=PURPOSE, clock=_clock
    )
    session.start_queue("in-order")
    before = _file(seed).read_bytes()
    _file(seed).unlink()  # a write would find the file changed and raise
    assert session.refresh(full) == (4, 5, 6, 7)
    assert not _file(seed).exists()
    _file(seed).write_bytes(before)


def test_refresh_refuses_another_scan_and_frames_that_changed_and_keeps_its_scan(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    full = load_scan(seed.path)
    part = _with_frames(full, 4)
    session = ReviewSession.from_scan(
        part, reviewer="ana", purpose=PURPOSE, clock=_clock
    )

    record(seed.path, "scan", "scan", seed.scan, attempt="a2", day=31)
    other = load_scan(seed.path)
    with pytest.raises(ReviewError) as caught:
        session.refresh(other)
    assert "2026-10-31T09:30:00+00:00" in str(caught.value)
    assert "2026-10-28T09:30:00+00:00" in str(caught.value)

    reordered = Scan.from_results(
        full.run_dir,
        full.document,
        plan=full.plan,
        result=full.result.model_copy(
            update={"frames": tuple(reversed(full.result.frames))}
        ),
        cells_result=full.cells_result,
        cells=full.cells,
    )
    with pytest.raises(ReviewError, match=r"frame 0 is scan/t/B2_0003\.tif"):
        session.refresh(reordered)
    with pytest.raises(ReviewError, match="has 2 frames and this review's 4"):
        session.refresh(_with_frames(full, 2))
    assert session.scan is part
    assert len(session.fields()) == 4


# --- Writing safely --------------------------------------------------------


def test_the_stop_and_the_selection_are_copied_from_a_plan_of_a_selection(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    scan = load_scan(seed.path)
    selection = PlanSelection(
        run_doc="survey/run.json",
        route_attempt="a1",
        measured="2026-10-27T10:00:00Z",
        selector="low-mag-survey",
        source_objective="Nikon 10X S Fluor",
        shift_um=(1.5, -2.0),
        wells_without_fields=(),
        fields_left_out=0,
    )
    fields = tuple(
        f.model_copy(update={"stop": f"stop-{k}"})
        for k, f in enumerate(scan.plan.fields)
    )
    plan = scan.plan.model_copy(update={"selection": selection, "fields": fields})
    chosen = Scan.from_results(
        scan.run_dir,
        scan.document,
        plan=plan,
        result=scan.result,
        cells_result=scan.cells_result,
        cells=scan.cells,
    )
    session = ReviewSession.from_scan(
        chosen, reviewer="ana", purpose=PURPOSE, clock=_clock
    )
    assert session.review is not None
    assert session.review.selection == selection
    assert _raw(_file(seed))["selection"] == selection.model_dump(mode="json")
    assert session.field(6).stop == "stop-6"
    assert session.judge(6, Verdict.WANTED, boxes_shown=False).stop == "stop-6"
    assert _raw(_file(seed))["image_judgements"][0]["stop"] == "stop-6"
    assert list(session.table()["stop"]) == ["stop-6"]
    # A rule applied from a script copies the stop too: the file reads without the scan.
    assert [j.stop for j in session.judge_many([1, 2], Verdict.UNSURE)] == [
        "stop-1",
        "stop-2",
    ]
    written = {j["file"]: j["stop"] for j in _raw(_file(seed))["image_judgements"]}
    assert written[scan.result.frames[2].file] == "stop-2"


def test_a_file_changed_by_another_writer_is_not_overwritten_and_the_judgement_is_not_kept(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    files = _files(seed)
    mine = _open(seed)
    mine.judge(0, Verdict.WANTED, boxes_shown=False)
    theirs = _open(seed, purpose=None)
    theirs.judge(1, Verdict.UNSURE, boxes_shown=False)
    after_theirs = _file(seed).read_bytes()

    for write in (
        lambda: mine.judge(2, Verdict.WANTED, boxes_shown=False),
        lambda: mine.judge_many([2, 3], Verdict.WANTED),
        lambda: mine.clear(0),
        lambda: mine.start_queue("in-order"),
    ):
        with pytest.raises(
            ReviewError, match="changed since this review read it"
        ) as caught:
            write()
        assert str(_file(seed)) in str(caught.value)
    assert _file(seed).read_bytes() == after_theirs
    assert mine.review is not None
    assert [j.file for j in mine.review.image_judgements] == [files[0]]
    assert mine.field(2).judgement is None


def test_a_deleted_file_is_a_change_and_nothing_is_written(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    _file(seed).unlink()
    with pytest.raises(ReviewError, match="changed since this review read it"):
        session.judge(0, Verdict.WANTED, boxes_shown=False)
    assert not _file(seed).exists()
    assert session.field(0).judgement is None


def test_a_failed_write_raises_naming_the_file_and_keeps_the_last_saved_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    session.judge(0, Verdict.WANTED, boxes_shown=False)
    saved = session.review
    before = _file(seed).read_bytes()

    def refused(path: Path, data: bytes, *, make_parents: bool = True) -> None:
        raise PermissionError(13, "the file is open in another program", str(path))

    monkeypatch.setattr(review_module, "write_atomically", refused)
    with pytest.raises(ReviewError, match="cannot be written") as caught:
        session.judge(1, Verdict.UNSURE, boxes_shown=True)
    assert str(_file(seed)) in str(caught.value)
    assert session.review is saved
    assert session.field(1).judgement is None
    assert _file(seed).read_bytes() == before

    monkeypatch.undo()
    session.judge(1, Verdict.UNSURE, boxes_shown=False)
    assert len(_raw(_file(seed))["image_judgements"]) == 2


def test_a_file_held_for_a_moment_by_another_program_is_read_on_a_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-24: a sync client or an antivirus holds a file that was just replaced,
    # and Windows refuses the read for a moment; the open and the re-read
    # before a write both wait for it.
    seed = _seed(tmp_path)
    _open(seed)
    held = {"times": 0}
    real_read = Path.read_bytes

    def held_once(self: Path) -> bytes:
        if self.name == "fields-ana.json" and held["times"] == 0:
            held["times"] += 1
            raise PermissionError(13, "held by another program", str(self))
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", held_once)
    session = _open(seed, purpose=None)
    assert held["times"] == 1
    held["times"] = 0
    session.judge(0, Verdict.WANTED, boxes_shown=False)
    assert held["times"] == 1
    assert len(load_review(_file(seed)).image_judgements) == 1


def test_a_new_review_in_a_folder_that_cannot_be_written_is_refused_at_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _seed(tmp_path)

    def refused(path: Path, data: bytes, *, make_parents: bool = True) -> None:
        raise PermissionError(13, "read-only share", str(path))

    monkeypatch.setattr(review_module, "write_atomically", refused)
    with pytest.raises(ReviewError, match="cannot be written"):
        _open(seed)


# --- The file's versions and bytes ----------------------------------------


def test_a_newer_schema_is_refused_naming_both_versions(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    _open(seed)
    raw = _raw(_file(seed))
    raw["schema_version"] = 2
    raw["detections"] = []
    _write_raw(_file(seed), raw)
    before = _file(seed).read_bytes()
    for read in (lambda: load_review(_file(seed)), lambda: _open(seed, purpose=None)):
        with pytest.raises(ReviewError) as caught:
            read()
        message = str(caught.value)
        assert "newer smc (schema 2)" in message
        assert "reads schema 1" in message
    assert _file(seed).read_bytes() == before


def test_a_schema_with_no_upgrade_path_is_refused(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    _open(seed)
    raw = _raw(_file(seed))
    for version in (0, -1, "1", True, None):
        raw["schema_version"] = version
        _write_raw(_file(seed), raw)
        with pytest.raises(ReviewError, match="schema"):
            load_review(_file(seed))
    raw["schema_version"] = 0
    _write_raw(_file(seed), raw)
    with pytest.raises(ReviewError, match="schema 0 has no upgrade to schema 1"):
        _open(seed, purpose=None)


def test_an_older_schema_is_upgraded_on_load_and_written_back_only_at_a_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _seed(tmp_path)
    _open(seed)
    raw = _raw(_file(seed))
    del raw["tags"]
    raw["schema_version"] = 0
    _write_raw(_file(seed), raw)
    before = _file(seed).read_bytes()

    def add_tags(old: dict[str, Any]) -> dict[str, Any]:
        return {**old, "tags": ["bubble"]}

    monkeypatch.setitem(review_module._UPGRADES, 0, add_tags)
    session = _open(seed, purpose=None)
    assert session.review is not None
    assert session.review.tags == ("bubble",)
    assert _file(seed).read_bytes() == before

    session.judge(0, Verdict.WANTED, tags=["bubble"], boxes_shown=False)
    upgraded = _raw(_file(seed))
    assert upgraded["schema_version"] == 1
    assert upgraded["tags"] == ["bubble"]


def test_a_file_with_a_byte_order_mark_is_read(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    _open(seed).judge(0, Verdict.WANTED, boxes_shown=False)
    _file(seed).write_bytes(codecs.BOM_UTF8 + _file(seed).read_bytes())
    assert load_review(_file(seed)).image_judgements[0].verdict is Verdict.WANTED
    session = _open(seed, purpose=None)
    session.judge(1, Verdict.UNSURE, boxes_shown=False)  # the hash is of the bytes read
    assert not _file(seed).read_bytes().startswith(codecs.BOM_UTF8)


def test_a_file_that_is_not_a_review_is_refused_naming_it(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    _open(seed)
    path = _file(seed)
    for data, words in (
        (b"\xff\xfe{}", "not UTF-8"),
        (b"{", "not valid JSON"),
        (b"[]", "not an object"),
        (b'{"schema_version": 1, "reviewer": "ana"}', "purpose"),
    ):
        path.write_bytes(data)
        with pytest.raises(ReviewError, match=words) as caught:
            load_review(path)
        assert str(path) in str(caught.value)
    with pytest.raises(ReviewError, match="no such file"):
        load_review(tmp_path / "none.json")


def test_a_note_with_accents_comes_back_as_written(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    _open(seed).judge(
        0, Verdict.NOT_WANTED, note="cellules fusionnées", boxes_shown=False
    )
    assert "cellules fusionnées".encode() in _file(seed).read_bytes()
    judgement = _open(seed, purpose=None).field(0).judgement
    assert judgement is not None
    assert judgement.note == "cellules fusionnées"


# --- Reading ---------------------------------------------------------------


def test_filters_by_well_by_verdict_by_unjudged_by_label_and_by_tag(
    tmp_path: Path,
) -> None:
    on_b2 = cell_at("B2", 0.0, 0.0, "doublet").model_copy(update={"frame": 5})
    seed = _seed(tmp_path, cells=[cell_at("A1", 0.0, 0.0), on_b2])
    session = _open(seed)
    session.judge(0, Verdict.WANTED, tags=["bubble"], boxes_shown=False)
    session.judge(4, Verdict.NOT_WANTED, boxes_shown=False)

    def positions(flt: FieldFilter | None) -> list[int]:
        return [f.position for f in session.fields(flt)]

    assert positions(None) == positions(FieldFilter()) == list(range(8))
    assert positions(FieldFilter(well="b2")) == [4, 5, 6, 7]
    assert positions(FieldFilter(verdict=Verdict.WANTED)) == [0]
    assert positions(FieldFilter(verdict="not-wanted")) == [4]  # type: ignore[arg-type]
    assert positions(FieldFilter(verdict="unjudged")) == [1, 2, 3, 5, 6, 7]
    assert positions(FieldFilter(label="single")) == [0]
    assert positions(FieldFilter(label="doublet")) == [5]
    assert positions(FieldFilter(label="debris")) == []
    assert positions(FieldFilter(tag="bubble")) == [0]
    assert positions(FieldFilter(tag="wall")) == []
    assert positions(FieldFilter(well="A1", verdict="unjudged")) == [1, 2, 3]

    for flt, words in (
        (FieldFilter(well="C9"), "well 'C9'"),
        (FieldFilter(label="cat"), "label 'cat'"),
        (FieldFilter(tag="clumps"), "tag 'clumps'"),
        (FieldFilter(verdict="maybe"), "verdict 'maybe'"),  # type: ignore[arg-type]
    ):
        with pytest.raises(ReviewError, match=words):
            session.fields(flt)


def test_next_position_follows_the_filter_and_ends_with_none(tmp_path: Path) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    session.judge(1, Verdict.WANTED, boxes_shown=False)
    assert session.next_position(None) == 0
    assert session.next_position(0) == 1
    assert session.next_position(0, FieldFilter(verdict="unjudged")) == 2
    assert session.next_position(2, FieldFilter(well="B2")) == 4
    assert session.next_position(7) is None
    assert session.next_position(5, FieldFilter(well="A1")) is None
    with pytest.raises(ReviewError, match="position 8"):
        session.next_position(8)


def test_counts_follow_the_plans_wells_and_include_a_well_with_no_field(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    only_a1 = _with_frames(load_scan(seed.path), 4)
    session = ReviewSession.from_scan(
        only_a1, reviewer="ana", purpose=PURPOSE, clock=_clock
    )
    session.judge(0, Verdict.WANTED, boxes_shown=False)
    session.judge(1, Verdict.UNSURE, boxes_shown=False)
    session.judge(2, Verdict.NOT_WANTED, boxes_shown=False)
    counts = session.counts()
    assert counts == (
        WellCount(well="A1", fields=4, wanted=1, not_wanted=1, unsure=1),
        WellCount(well="B2", fields=0, wanted=0, not_wanted=0, unsure=0),
    )
    assert [c.unjudged for c in counts] == [1, 0]


def test_the_table_has_a_row_per_judgement_and_its_columns_when_empty(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    columns = [
        "position",
        "well",
        "name",
        "file",
        "stop",
        "verdict",
        "tags",
        "note",
        "asked_by",
        "boxes_shown",
        "judged_utc",
        "x_um",
        "y_um",
        "well_dx_um",
        "well_dy_um",
    ]
    empty = session.table()
    assert list(empty) == columns
    assert all(len(values) == 0 for values in empty.values())
    assert empty["position"].dtype == np.int64
    assert empty["well"].dtype.kind == "U"
    assert empty["x_um"].dtype == np.float64

    session.judge(5, Verdict.WANTED, tags=["wall", "bubble"], boxes_shown=True)
    session.judge(0, Verdict.UNSURE, note="dim", boxes_shown=False)
    table = session.table()
    assert list(table["position"]) == [0, 5]
    assert table["position"].dtype == np.int64
    assert list(table["file"]) == [seed.scan.frames[0].file, seed.scan.frames[5].file]
    assert list(table["verdict"]) == ["unsure", "wanted"]
    assert list(table["tags"]) == ["", "bubble,wall"]
    assert list(table["note"]) == ["dim", ""]
    assert list(table["boxes_shown"]) == ["", "m.pth"]
    assert list(table["stop"]) == ["", ""]
    assert list(table["asked_by"]) == [BY_HAND, BY_HAND]
    assert list(table["judged_utc"]) == [NOW.isoformat()] * 2
    assert list(table["x_um"]) == [seed.scan.frames[0].x_um, seed.scan.frames[5].x_um]
    assert table["x_um"].dtype == np.float64
    assert np.isnan(table["well_dx_um"]).all()  # the seeded frames do not record it


def test_a_judgement_of_a_file_the_scan_lacks_is_kept_and_counted_never_shown(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    session.start_queue("in-order", flt=FieldFilter(well="A1"))
    session.judge(0, Verdict.WANTED, boxes_shown=False)
    raw = _raw(_file(seed))
    ghost = {**raw["image_judgements"][0], "file": "scan/t/Z9_0000.tif"}
    raw["image_judgements"].append(ghost)
    raw["queues"][0]["files"] = ["scan/t/Y9_0000.tif", *raw["queues"][0]["files"]]
    raw["queues"][0]["files"].append("scan/t/Z9_0000.tif")
    _write_raw(_file(seed), raw)

    session = _open(seed, purpose=None)
    assert session.unknown_files == ("scan/t/Z9_0000.tif", "scan/t/Y9_0000.tif")
    assert all(f.frame.file != "scan/t/Z9_0000.tif" for f in session.fields())
    assert list(session.table()["position"]) == [0]
    assert session.next_in_queue("q1") == 1
    session.judge(1, Verdict.WANTED, boxes_shown=False)
    files = [j["file"] for j in _raw(_file(seed))["image_judgements"]]
    assert "scan/t/Z9_0000.tif" in files


def test_a_review_folder_in_a_dataset_leaves_its_check_green(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    seed = _seed(src)
    out = tmp_path / "out"
    export_dataset(seed.path, out)
    session = ReviewSession.open(
        out / "run.json", reviewer="ana", purpose=PURPOSE, clock=_clock
    )
    session.judge(0, Verdict.WANTED, boxes_shown=True)
    assert (out / "review" / "fields-ana.json").is_file()
    assert check_dataset(out).problems == ()


def test_a_position_outside_the_scan_is_refused_naming_its_count(
    tmp_path: Path,
) -> None:
    seed = _seed(tmp_path)
    session = _open(seed)
    for call in (
        lambda: session.field(8),
        lambda: session.image(-1),
        lambda: session.judge(8, Verdict.WANTED, boxes_shown=False),
        lambda: session.clear(8),
    ):
        with pytest.raises(ReviewError, match="it has 8, numbered from 0"):
            call()
