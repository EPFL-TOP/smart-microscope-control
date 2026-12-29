"""Where the session writes the user's corrections as labels (m5 §42, #1076).

On ``FakeCore``'s stand at the editor's choice, with a scripted detector in the place of
``resolve_model``: what a line says is compared with the run document and with the frames on
disk, and a label that cannot be written changes nothing else.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
import tifffile
from test_field_cells_session import (
    _checks,
    _classes,
    _Detector,
    _seen,
    detector,
)
from test_field_editor_session import (
    B2,
    MATRIX,
    SHIFT,
    STOPS,
    TEN,
    THEN,
    WAIT_S,
    _at,
    _at_the_choice,
    _done,
    _edits,
    _profile,
    _record,
    _route,
    _scan,
    _visit,
    core,
    stand,
)

from smc.hardware import Microscope
from smc.hardware.capabilities import XY, XYStage
from smc.hardware.errors import MotionStoppedError
from smc.plugins.cells.store import frame_digest
from smc.plugins.slots import (
    AlgorithmUse,
    ScanFrame,
    WellObject,
    WellObjectsResult,
)
from smc.run import (
    MosaicField,
    RunDocument,
    RunDocumentError,
    WellMosaicRecord,
    write_mosaic,
    write_stage,
)
from smc.run.labels import (
    CellJudgement,
    Checked,
    FieldJudgement,
    LabelFrame,
    ObjectJudgement,
    Proposal,
    RunLabels,
    Shown,
    Undone,
    label_id,
    read_labels,
)
from smc.testing import FakeCore
from smc.ui import session as session_module
from smc.ui.labels import LABELS_NOT_SAVED
from smc.ui.session import StandSession

__all__ = [
    "core",
    "detector",
    "stand",
]  # the fixtures, imported for pytest to find them

FIELDS = "fields/checked"


@pytest.fixture
def session(stand: Microscope, tmp_path: Path) -> Iterator[StandSession]:
    held = StandSession(stand, _at_the_choice(tmp_path), entry_points=[])
    try:
        yield held
    finally:
        held.join(WAIT_S)
        held.close()


@pytest.fixture
def cells_session(
    stand: Microscope, tmp_path: Path, detector: _Detector
) -> Iterator[StandSession]:
    held = StandSession(stand, _at_the_choice(tmp_path), entry_points=[])
    held.start_cells()
    try:
        yield held
    finally:
        held.join(WAIT_S)
        proposer = held._cells_proposer
        held.close()
        if proposer is not None:
            assert proposer.wait_ended(WAIT_S)


def _book(run_dir: Path) -> RunLabels:
    return read_labels(run_dir / "run.labels.jsonl")


def _lines(run_dir: Path, kind: type) -> list[Any]:
    found = _book(run_dir)
    assert found.problems == ()
    return [line for line in found.lines if isinstance(line, kind)]


def _kept(run_dir: Path, folder: str = FIELDS) -> list[Path]:
    return sorted((run_dir / folder).glob("*.tif"))


def _nudge(session: StandSession, dx_um: float, name: str = "B2_r001") -> None:
    session.recentre_field(name, dx_um, 0.0, frame_number=None)
    _done(session)


def _with_a_map(run_dir: Path) -> None:
    """A map's frame and well picture for B2, so that a mark can be placed there."""
    frame = ScanFrame(
        well="B2",
        index=0,
        name="B2_0000",
        file="scan/abc/B2_0000.tif",
        x_um=B2[0],
        y_um=B2[1],
        z_um=5.0,
        focus="off",
        pfs_offset=None,
        t_s=0.0,
    )
    (run_dir / "scan" / "abc").mkdir(parents=True, exist_ok=True)
    tifffile.imwrite(
        run_dir / frame.file, np.arange(512 * 512, dtype=np.uint16).reshape(512, 512)
    )
    scan = _scan().model_copy(update={"frames": (frame,)})
    write_stage(run_dir / "run.json", _record("scan", scan, 1))
    write_mosaic(
        run_dir / "run.json",
        WellMosaicRecord(
            well="B2",
            objective=TEN,
            file="scan/abc/mosaic/B2.png",
            x_min_um=B2[0] - 256.0,
            y_max_um=B2[1] + 256.0,
            um_per_px=1.0,
            width_px=512,
            height_px=512,
            reduction=1,
            matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
            image_shape_px=(512, 512),
            fields=(
                MosaicField(name="B2_0000", x_um=B2[0], y_um=B2[1], file=frame.file),
            ),
            missing=(),
            made_utc=THEN,
        ),
    )


def _with_objects(run_dir: Path, *at: tuple[float, float]) -> None:
    result = WellObjectsResult(
        detector=AlgorithmUse(name="dark", params={}),
        objective=TEN,
        wells=("B2",),
        objects=tuple(
            WellObject(well="B2", x_um=x, y_um=y, diameter_um=40.0, depth=0.5)
            for x, y in at
        ),
    )
    record = _record("well-objects", result, 6)
    # The default merges sightings 700 um apart, a whole well here.
    write_stage(
        run_dir / "run.json", record.model_copy(update={"params": {"merge_um": 5.0}})
    )


# --- the fields ------------------------------------------------------------------------------


def test_an_edit_is_labelled_after_the_document_took_it(
    session: StandSession, tmp_path: Path
) -> None:
    _visit(session, "B2_r001")
    frame = session.frame()
    assert frame is not None

    _nudge(session, 10.0)

    (proposal,) = _lines(tmp_path, Proposal)
    assert proposal.id == "route:route-1"
    assert proposal.of == "fields"
    assert [item.item for item in proposal.items] == [stop.name for stop in STOPS]
    (shown,) = _lines(tmp_path, Shown)
    assert (shown.proposal, shown.item) == ("route:route-1", "B2_r001")
    (edit,) = _edits(session).done
    (judged,) = _lines(tmp_path, FieldJudgement)
    assert (judged.verdict, judged.item, judged.proposal) == (
        "moved",
        "B2_r001",
        "route:route-1",
    )
    assert judged.from_um == pytest.approx((STOPS[1].x_um, STOPS[1].y_um))
    assert judged.to_um == pytest.approx((STOPS[1].x_um + 10.0, STOPS[1].y_um))
    assert judged.id == label_id("field", "B2_r001", edit.utc)
    assert judged.file is not None
    assert judged.file.startswith(f"{FIELDS}/")
    np.testing.assert_array_equal(tifffile.imread(tmp_path / judged.file), frame.image)
    (kept,) = _lines(tmp_path, LabelFrame)
    assert (kept.file, kept.digest) == (judged.file, frame_digest(frame.image))
    assert judged.digest == kept.digest
    assert kept.stage_um == pytest.approx(frame.xy_um)
    assert kept.shift_um == pytest.approx(SHIFT)
    assert kept.matrix_um_per_px == MATRIX
    (label,) = _book(tmp_path).labels()
    assert label.proposed is not None
    assert (label.proposed.item, label.frame) == ("B2_r001", kept)


@pytest.mark.parametrize("failure", ["stopped", "over the jog limit", "fell short"])
def test_a_move_that_did_not_reach_leaves_no_label(
    session: StandSession,
    stand: Microscope,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    _visit(session, "B2_r001")
    xy = stand.require(XYStage)
    real = xy.move_by_um

    def stopped(dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        raise MotionStoppedError("xy_stage XY")

    def short(dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        landed = real(dx_um, dy_um, force=force)
        return XY(landed.x_um - 3.0, landed.y_um)

    if failure != "over the jog limit":
        monkeypatch.setattr(
            xy, "move_by_um", stopped if failure == "stopped" else short
        )
    _nudge(session, 6000.0 if failure == "over the jog limit" else 10.0)

    assert _edits(session) is None
    assert _lines(tmp_path, FieldJudgement) == []
    assert _lines(tmp_path, LabelFrame) == []
    assert _kept(tmp_path) == []


@pytest.mark.parametrize("change", ["deleted", "moved"])
def test_an_edit_the_document_refuses_is_not_labelled(
    session: StandSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    _visit(session, "B2_r001")

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise RunDocumentError(Path("run.json"), "the document is not ours")

    monkeypatch.setattr(session_module, "write_field_edits", refuse)
    if change == "deleted":
        session.delete_field("B2_r001")
        _done(session)
    else:
        _nudge(session, 10.0)

    assert _edits(session) is None
    assert _lines(tmp_path, FieldJudgement) == []
    assert _lines(tmp_path, LabelFrame) == []
    assert _kept(tmp_path) == []


def test_a_frame_taken_off_the_field_is_not_shown(
    session: StandSession,
    stand: Microscope,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``T`` after the stage moved without the editor: the frame is of another place (m5 §42.1 D4)."""
    xy = stand.require(XYStage)

    def stopped(*args: Any, **kwargs: Any) -> XY:
        raise MotionStoppedError("xy_stage XY")

    monkeypatch.setattr(xy, "move_to_um", stopped)
    session.visit_field("B2_r001")
    _done(session)
    monkeypatch.undo()
    xy.move_by_um(120.0, 0.0)

    session.retake_field()
    _done(session)

    assert session.field_visit() is not None
    assert _lines(tmp_path, Shown) == []


def test_a_frame_taken_again_after_the_list_was_chosen_again_is_not_shown(
    session: StandSession, tmp_path: Path
) -> None:
    """The visit is of the old list: the same name in the new one is another item."""
    _visit(session, "B2_r001")
    record = _record("route", _route(), 6).model_copy(update={"attempt": "route-2"})
    write_stage(tmp_path / "run.json", record)

    session.retake_field()
    _done(session)

    assert [line.proposal for line in _lines(tmp_path, Shown)] == ["route:route-1"]


def test_a_deleted_field_names_its_own_frame_not_the_next_one(
    session: StandSession, tmp_path: Path
) -> None:
    _visit(session, "B2_r001")
    own = session.frame()
    assert own is not None

    session.delete_field("B2_r001")
    _done(session)

    visit = session.field_visit()
    assert visit is not None
    assert visit.name == "B2_r002", "the walk went on"
    (judged,) = _lines(tmp_path, FieldJudgement)
    assert judged.verdict == "deleted"
    (kept,) = _lines(tmp_path, LabelFrame)
    assert kept.file == judged.file
    assert kept.stage_um == pytest.approx(_at(STOPS[1]), abs=0.1)
    assert judged.digest == frame_digest(own.image)
    np.testing.assert_array_equal(tifffile.imread(tmp_path / kept.file), own.image)


def test_ten_nudges_keep_one_frame_and_a_far_move_another(
    session: StandSession, tmp_path: Path
) -> None:
    _visit(session, "B2_r001")

    for _ in range(10):
        _nudge(session, 1.0)
    assert len(_kept(tmp_path)) == 1

    # The field's centre is still on the first frame at this edit, and not at the next one.
    _nudge(session, 100.0)
    assert len(_kept(tmp_path)) == 1
    _nudge(session, 1.0)

    assert len(_kept(tmp_path)) == 2
    judged = _lines(tmp_path, FieldJudgement)
    assert len(judged) == 12
    assert {line.file for line in judged[:11]} == {judged[0].file}
    assert judged[11].file != judged[0].file


@pytest.mark.parametrize("first", ["the field", "the cells"])
def test_a_frame_the_cells_were_judged_on_is_not_kept_twice(
    cells_session: StandSession, tmp_path: Path, first: str
) -> None:
    number = _seen(cells_session, "B2_r001")
    if first == "the field":
        cells_session.add_field_here()
        _done(cells_session)
        _classes(cells_session)
        visit = cells_session.field_visit()
        assert visit is not None
        assert visit.frame_number is not None
        number = visit.frame_number

    assert cells_session.accept_cells(frame_number=number) == ""
    if first == "the cells":
        cells_session.recentre_field("B2_r001", 5.0, 0.0, frame_number=number)
        _done(cells_session)

    (check,) = _checks(tmp_path)
    (judged,) = _lines(tmp_path, FieldJudgement)
    assert (judged.file, judged.digest) == (check.frame, check.frame_sha256)
    assert len(list(tmp_path.rglob("*.tif"))) == 1
    (kept,) = [f for f in _lines(tmp_path, LabelFrame) if f.file == check.frame]
    # The richer of the two lines: the cells' own says no shift and no matrix.
    assert kept.shift_um == pytest.approx(SHIFT)
    assert kept.matrix_um_per_px == MATRIX


def test_a_judgement_that_is_not_written_leaves_the_field_s_frame(
    cells_session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seen(cells_session, "B2_r001")
    cells_session.add_field_here()
    _done(cells_session)
    _classes(cells_session)
    visit = cells_session.field_visit()
    assert visit is not None
    assert visit.frame_number is not None
    (file,) = _kept(tmp_path)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise RunDocumentError(Path("run.json"), "the document is not ours")

    monkeypatch.setattr(session_module, "write_cells_check", refuse)
    said = cells_session.accept_cells(frame_number=visit.frame_number)

    assert said.startswith("the cells were not written"), said
    assert file.is_file(), "the field's label names it"
    assert _lines(tmp_path, CellJudgement) == []
    assert _lines(tmp_path, Checked) == []


def test_choose_again_keeps_the_labels_and_begins_another_proposal(
    session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)
    monkeypatch.setattr(session, "run", lambda name, pairs, *, page=None: None)
    session.choose_again(400.0, drop_edits=True)
    record = _record("route", _route(), 6).model_copy(update={"attempt": "route-2"})
    write_stage(tmp_path / "run.json", record)

    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)

    assert [line.id for line in _lines(tmp_path, Proposal)] == [
        "route:route-1",
        "route:route-2",
    ]
    labels = _book(tmp_path).labels()
    assert [(label.item, label.verdict) for label in labels] == [
        ("B2_r001", "deleted"),
        ("B2_r001", "deleted"),
    ]
    assert [label.proposal.id for label in labels if label.proposal] == [
        "route:route-1",
        "route:route-2",
    ]


def test_an_undo_after_a_restart_names_the_edit_made_before_it(
    session: StandSession, tmp_path: Path
) -> None:
    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)
    (judged,) = _lines(tmp_path, FieldJudgement)
    session.close()

    second = Microscope.from_core(
        cast("Any", FakeCore.demo_like()), _profile(), dry_run=False
    )
    again = StandSession(second, tmp_path / "run.json", entry_points=[])
    try:
        again.undo_field_edit()
        assert again.join(WAIT_S)
    finally:
        again.close()

    (undone,) = _lines(tmp_path, Undone)
    assert (undone.line, undone.of) == ("undone", judged.id)
    assert _book(tmp_path).labels() == ()


def test_a_new_plate_has_its_own_labels_and_none_of_the_last_ones_frames(
    session: StandSession, tmp_path: Path
) -> None:
    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)
    old = (tmp_path / "run.labels.jsonl").read_text(encoding="utf-8")
    other = tmp_path / "next"

    session.new_run(other / "run.json")
    _at_the_choice(other)
    _visit(session, "B2_r001")
    _nudge(session, 5.0)

    (judged,) = _lines(other, FieldJudgement)
    assert judged.verdict == "moved"
    assert judged.file is not None
    assert (other / judged.file).is_file()
    assert [line.id for line in _lines(other, Proposal)] == ["route:route-1"]
    assert (tmp_path / "run.labels.jsonl").read_text(encoding="utf-8") == old


# --- the marks -------------------------------------------------------------------------------


def test_the_marks_are_labelled_with_the_scan_s_frame(
    session: StandSession, tmp_path: Path
) -> None:
    _with_a_map(tmp_path)

    session.place_mark("B2", B2[0] + 10.0, B2[1])
    (mark,) = session.marks()
    session.tick_mark(mark.name, False)
    session.tick_mark(mark.name, True)
    session.mark_shown(mark.name)
    session.remove_mark(mark.name)

    judged = _lines(tmp_path, ObjectJudgement)
    assert [(line.verdict, line.item, line.proposal) for line in judged] == [
        ("added", mark.name, None),
        ("unticked", mark.name, None),
        ("ticked", mark.name, None),
        ("removed", mark.name, None),
    ]
    (frame,) = _lines(tmp_path, LabelFrame)
    assert {line.file for line in judged} == {"scan/abc/B2_0000.tif"} == {frame.file}
    pixels = tifffile.imread(tmp_path / frame.file)
    assert frame.digest == frame_digest(pixels)
    assert judged[0].at_um == pytest.approx((B2[0] + 10.0, B2[1]))
    (shown,) = _lines(tmp_path, Shown)
    assert (shown.item, shown.proposal) == (mark.name, None)


def test_an_adopted_proposal_is_written_with_the_names_the_marks_took(
    session: StandSession, tmp_path: Path
) -> None:
    _with_a_map(tmp_path)
    session.place_mark("B2", B2[0] - 200.0, B2[1])
    _with_objects(tmp_path, (B2[0] + 10.0, B2[1]), (B2[0] + 100.0, B2[1] - 50.0))

    session._adopt_proposals()

    (proposal,) = _lines(tmp_path, Proposal)
    assert (proposal.id, proposal.of) == ("well-objects:well-objects-1", "objects")
    marks = [mark.name for mark in session.marks() if mark.proposed]
    assert [item.item for item in proposal.items] == marks
    assert len(marks) == 2
    assert [item.measures for item in proposal.items] == [
        {"diameter_um": 40.0, "depth": 0.5}
    ] * 2

    # After a restart the book reads the file to know which proposal a mark came from.
    session.close()
    second = Microscope.from_core(
        cast("Any", FakeCore.demo_like()), _profile(), dry_run=False
    )
    again = StandSession(second, tmp_path / "run.json", entry_points=[])
    try:
        again.tick_mark(marks[0], True)
        again.mark_shown(marks[1])
    finally:
        again.close()

    ticked = [j for j in _lines(tmp_path, ObjectJudgement) if j.verdict == "ticked"]
    assert [(j.item, j.proposal) for j in ticked] == [(marks[0], proposal.id)]
    assert [(s.item, s.proposal) for s in _lines(tmp_path, Shown)] == [
        (marks[1], proposal.id)
    ]


# --- a label that cannot be written ----------------------------------------------------------


def test_a_labels_file_that_cannot_be_written_stops_nothing_and_is_said_once(
    cells_session: StandSession, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _with_a_map(tmp_path)
    (tmp_path / "run.labels.jsonl").mkdir()
    assert cells_session.labels_problem() == ""

    with caplog.at_level(logging.WARNING):
        number = _seen(cells_session, "B2_r001")
        assert cells_session.accept_cells(frame_number=number) == ""
        _nudge(cells_session, 5.0)
        cells_session.delete_field("B2_r001")
        _done(cells_session)
        cells_session.place_mark("B2", B2[0] + 10.0, B2[1])
        (mark,) = cells_session.marks()
        cells_session.tick_mark(mark.name, False)
        cells_session.mark_shown(mark.name)

    problem = cells_session.labels_problem()
    assert problem.startswith(LABELS_NOT_SAVED.split("{why}")[0]), problem
    assert [e.kind for e in _edits(cells_session).done] == ["move", "delete"]
    assert len(_checks(tmp_path)) == 1
    assert [m.ticked for m in cells_session.marks()] == [False]
    said = [r for r in caplog.records if "not saved as labels" in r.getMessage()]
    assert len(said) == 1


def test_a_frame_that_cannot_be_kept_is_logged_once_and_the_label_has_none(
    session: StandSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _visit(session, "B2_r001")

    def full(*args: Any, **kwargs: Any) -> Any:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(session_module, "write_atomically", full)
    with caplog.at_level(logging.WARNING):
        _nudge(session, 5.0)
        _nudge(session, 5.0)

    assert len(_edits(session).done) == 2
    judged = _lines(tmp_path, FieldJudgement)
    assert [(line.file, line.digest) for line in judged] == [(None, None)] * 2
    said = [r for r in caplog.records if "frame was not kept" in r.getMessage()]
    assert len(said) == 1


def test_a_line_that_cannot_be_built_is_a_label_that_cannot_be_written(
    session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _visit(session, "B2_r001")

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("a matrix the line cannot take")

    monkeypatch.setattr(session_module, "fields_proposal", broken)
    session.delete_field("B2_r001")
    _done(session)

    assert [e.kind for e in _edits(session).done] == ["delete"]
    assert "ValueError" in session.labels_problem()


@pytest.mark.parametrize("damage", ["gone", "not a tiff"])
def test_a_scan_frame_that_cannot_be_read_gives_a_line_with_no_digest(
    session: StandSession, tmp_path: Path, damage: str
) -> None:
    _with_a_map(tmp_path)
    frame = tmp_path / "scan" / "abc" / "B2_0000.tif"
    if damage == "gone":
        frame.unlink()
    else:
        frame.write_bytes(b"a sync client left this half written")

    session.place_mark("B2", B2[0] + 10.0, B2[1])

    (judged,) = _lines(tmp_path, ObjectJudgement)
    assert (judged.file, judged.digest) == ("scan/abc/B2_0000.tif", None)
    assert session.labels_problem() == ""


def test_a_new_plate_starts_with_no_problem_of_the_last_one(
    session: StandSession, tmp_path: Path
) -> None:
    (tmp_path / "run.labels.jsonl").mkdir()
    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)
    assert session.labels_problem() != ""

    session.new_run(tmp_path / "next" / "run.json")

    assert session.labels_problem() == ""


# --- the document ----------------------------------------------------------------------------


def _timeless(run_doc: Path) -> Any:
    """The document with what differs from one run to the next taken out: times, the model's answer time, file tokens."""
    text = run_doc.read_text(encoding="utf-8")
    text = re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+(Z|\+00:00)", "<utc>", text)
    text = re.sub(r'("seconds": )[\d.e+-]+', r"\g<1>0", text)
    text = re.sub(r"checked/[\w-]+\.tif", "checked/<token>.tif", text)
    return json.loads(text)


def test_the_run_document_is_the_same_with_and_without_labels(
    tmp_path: Path, detector: _Detector, monkeypatch: pytest.MonkeyPatch
) -> None:
    documents = []
    for labelled in (True, False):
        run_dir = tmp_path / str(labelled)
        run_dir.mkdir()
        core = FakeCore.demo_like()
        stand = Microscope.from_core(cast("Any", core), _profile(), dry_run=False)
        held = StandSession(stand, _at_the_choice(run_dir), entry_points=[])
        if not labelled:
            monkeypatch.setattr(held._labels, "write", lambda *lines: "")
        held.start_cells()
        _with_a_map(run_dir)
        try:
            number = _seen(held, "B2_r001")
            assert held.click_cell(150.0, 150.0, frame_number=number) == ""
            _nudge(held, 5.0)
            held.delete_field("B2_r001")
            _done(held)
            held.undo_field_edit()
            _done(held)
            held.place_mark("B2", B2[0] + 10.0, B2[1])
            (mark,) = held.marks()
            held.tick_mark(mark.name, False)
        finally:
            proposer = held._cells_proposer
            held.close()
            if proposer is not None:
                assert proposer.wait_ended(WAIT_S)
            stand.close()
        documents.append(_timeless(run_dir / "run.json"))

    assert (tmp_path / "True" / "run.labels.jsonl").is_file()
    assert not (tmp_path / "False" / "run.labels.jsonl").exists()
    assert documents[0] == documents[1]
    assert RunDocument.load(tmp_path / "True" / "run.json").cells_checks
