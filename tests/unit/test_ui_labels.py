"""What a change of the run document says, as lines of its labels file (m5 §42.2, #1076)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from smc.plugins.slots import (
    RoutePosition,
    RouteResult,
    ScanFrame,
    ScanResult,
    WellObject,
    WellObjectsResult,
)
from smc.plugins.slots.route import AlgorithmUse
from smc.run import (
    CellChange,
    CellsCheck,
    CheckedCell,
    FieldEdit,
    FieldEdits,
    Mark,
    StageRecord,
    StageStatus,
)
from smc.run.document import ReadRecord
from smc.run.labels import (
    CellJudgement,
    Checked,
    FieldJudgement,
    LabelFrame,
    ObjectJudgement,
    Proposal,
    Undone,
    label_id,
)
from smc.ui.labels import (
    cell_lines,
    cells_proposal,
    field_lines,
    fields_proposal,
    mark_lines,
    objects_proposal,
    on_frame,
    scan_frame,
)

THEN = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)


def _at(seconds: float) -> datetime:
    return THEN + timedelta(seconds=seconds)


def _record(plugin: str, params: dict[str, Any], result: Any) -> StageRecord:
    return StageRecord(
        plugin=plugin,
        provides=plugin,
        attempt=f"{plugin}-7",
        status=StageStatus.done,
        started_utc=THEN,
        finished_utc=_at(5),
        profile="demo",
        dry_run=False,
        smc_version="1.2",
        plugin_version="3",
        params=params,
        result=result.model_dump(mode="json"),
        reads={"scan": ReadRecord(plugin="scan", attempt="scan-2")},
    )


def _route() -> RouteResult:
    stops = tuple(
        RoutePosition(
            order=k,
            well="B2",
            name=f"B2_r00{k}",
            x_um=100.0 * k,
            y_um=0.0,
            z_um=None,
            pfs_offset=None,
            counts={"single": 1},
            score=0.5 if k else None,
            measures={"crowding": 0.25} if k else {},
        )
        for k in range(2)
    )
    return RouteResult(
        objective="40x",
        matrix_um_per_px=((0.25, 0.0), (0.0, -0.25)),
        image_shape_px=(512, 512),
        fov_um=(128.0, 128.0),
        labels=("single",),
        positions=stops,
        uncovered={"B2": 0},
        distance_um=0.0,
        travel_s=None,
        selector=AlgorithmUse(
            name="low-mag-survey",
            params={"model_path": "/home/alice/models/pick.pt", "k": 2},
        ),
    )


def test_the_fields_proposal_is_the_routes_record_and_stops() -> None:
    proposal = fields_proposal(
        _record("route", {"wall_margin_um": 800.0}, _route()), _route()
    )

    assert (proposal.id, proposal.of) == ("route:route-7", "fields")
    assert (proposal.plugin, proposal.plugin_version, proposal.smc_version) == (
        "route",
        "3",
        "1.2",
    )
    assert proposal.utc == _at(5)
    assert proposal.scan == "scan-2"
    assert proposal.algorithm == "low-mag-survey"
    assert proposal.matrix_um_per_px == ((0.25, 0.0), (0.0, -0.25))
    assert proposal.image_shape_px == (512, 512)
    assert [(i.item, i.well, i.at_um, i.score) for i in proposal.items] == [
        ("B2_r000", "B2", (0.0, 0.0), None),
        ("B2_r001", "B2", (100.0, 0.0), 0.5),
    ]
    assert proposal.items[1].measures == {"crowding": 0.25}


def test_a_path_in_a_parameter_never_reaches_the_file() -> None:
    route = _route()
    params = {
        "model_path": "/home/alice/models/m.pt",
        "out": r"C:\Users\alice\x",
    }
    check = _check().model_copy(update={"model": "/Users/alice/models/cells.pt"})
    result = WellObjectsResult(
        detector=AlgorithmUse(
            name="dark-objects", params={"file": "/home/alice/d.json"}
        ),
        objective="10x",
        wells=("B2",),
        objects=(),
    )
    proposals = (
        fields_proposal(_record("route", params, route), route),
        objects_proposal(_record("well-objects", params, result), result, []),
        cells_proposal(check),
    )

    for proposal in proposals:
        text = proposal.model_dump_json()
        assert "alice" not in text, text
    assert proposals[0].params == {"model_path": "m.pt", "out": "x"}
    assert proposals[2].algorithm == "cells.pt"
    assert "runs_on" not in proposals[2].model_dump_json()
    assert "device" not in proposals[2].model_dump_json()


def _edit(kind: str, name: str, seconds: float, **more: Any) -> FieldEdit:
    points = {
        "delete": {"from_um": (1.0, 1.0)},
        "move": {"from_um": (1.0, 1.0), "to_um": (2.0, 2.0)},
        "add": {"to_um": (3.0, 3.0), "after": "B2_r000"},
    }[kind]
    return FieldEdit(
        kind=kind,  # type: ignore[arg-type]
        name=name,
        well="B2",
        utc=_at(seconds),
        **points,
        **more,
    )


def _edits(
    done: tuple[FieldEdit, ...], undone: tuple[FieldEdit, ...] = (), attempt: str = "a"
) -> FieldEdits:
    return FieldEdits(
        proposal=ReadRecord(plugin="route", attempt=attempt), done=done, undone=undone
    )


def _frame() -> LabelFrame:
    return LabelFrame(
        file="fields/checked/a.tif",
        digest="d",
        well="B2",
        pixel_size_um=0.25,
        image_shape_px=(512, 512),
        stage_um=(0.0, 0.0),
    )


def test_each_edit_of_the_fields_is_its_line() -> None:
    delete = _edit("delete", "B2_r000", 1)
    move = _edit("move", "B2_r001", 2)
    add = _edit("add", "B2_a1", 3)
    frame = _frame()

    (first, judged) = field_lines(None, _edits((delete,)), frame=frame, utc=_at(9))
    assert first == frame
    assert judged == FieldJudgement(
        id=label_id("field", "B2_r000", _at(1)),
        utc=_at(1),
        proposal="route:a",
        item="B2_r000",
        well="B2",
        file=frame.file,
        digest="d",
        verdict="deleted",
        from_um=(1.0, 1.0),
    )

    (moved,) = field_lines(
        _edits((delete,)), _edits((delete, move)), frame=None, utc=_at(9)
    )
    assert isinstance(moved, FieldJudgement)
    assert (moved.verdict, moved.from_um, moved.to_um, moved.file) == (
        "moved",
        (1.0, 1.0),
        (2.0, 2.0),
        None,
    )
    (added,) = field_lines(
        _edits((delete, move)), _edits((delete, move, add)), frame=None, utc=_at(9)
    )
    assert isinstance(added, FieldJudgement)
    assert (added.verdict, added.from_um, added.to_um, added.after) == (
        "added",
        None,
        (3.0, 3.0),
        "B2_r000",
    )

    # An undo and a redo name no frame, whatever is given.
    (undo,) = field_lines(
        _edits((delete, move, add)),
        _edits((delete, move), (add,)),
        frame=frame,
        utc=_at(10),
    )
    assert undo == Undone(line="undone", utc=_at(10), of=added.id)
    (redo,) = field_lines(
        _edits((delete, move), (add,)),
        _edits((delete, move, add)),
        frame=frame,
        utc=_at(11),
    )
    assert redo == Undone(line="redone", utc=_at(11), of=added.id)

    # An edit after an undo: the undone one stays as it was, the new one is judged.
    other = _edit("move", "B2_r000", 4)
    (after_undo,) = field_lines(
        _edits((delete, move), (add,)),
        _edits((delete, move, other)),
        frame=None,
        utc=_at(12),
    )
    assert isinstance(after_undo, FieldJudgement)
    assert after_undo.id == label_id("field", "B2_r000", _at(4))


def test_edits_of_another_proposal_are_not_compared() -> None:
    old = _edits((), (_edit("delete", "B2_r000", 1),), attempt="old")
    new = _edits((_edit("delete", "B2_r000", 2),), attempt="new")

    (line,) = field_lines(old, new, frame=None, utc=_at(9))

    assert isinstance(line, FieldJudgement)
    assert line.proposal == "route:new"
    # And the other way round, a choice made again drops the edits: no undone line.
    assert field_lines(old, _edits((), attempt="new"), frame=None, utc=_at(9)) == ()


def _check(
    changes: tuple[CellChange, ...] = (), accepted: datetime | None = None
) -> CellsCheck:
    return CellsCheck(
        field="B2_r000",
        well="B2",
        proposal=ReadRecord(plugin="route", attempt="a"),
        taken_utc=THEN,
        stage_um=(5.0, 6.0),
        pixel_size_um=0.25,
        image_shape_px=(512, 512),
        channel="Cy5",
        frame="cells/checked/a.tif",
        frame_sha256="abc",
        model="cell-classes-v2",
        identity="id",
        runs_on="local:cpu",
        device="cpu",
        score_threshold=0.5,
        max_overlap=0.3,
        seconds=1.0,
        classes=("single", "doublet", "debris"),
        proposed=(
            CheckedCell(box_px=(0.0, 0.0, 10.0, 10.0), label="single", score=0.9),
            CheckedCell(box_px=(20.0, 20.0, 30.0, 30.0), label="doublet", score=0.8),
        ),
        changes=changes,
        accepted_utc=accepted,
    )


def test_each_click_on_a_cell_is_its_verdict() -> None:
    steps = [
        CellChange(cell=0, to="doublet", utc=_at(1)),
        CellChange(cell=0, to="single", utc=_at(2)),
        CellChange(cell=1, to=None, utc=_at(3)),
        CellChange(cell=2, to="single", at_px=(40.0, 41.0), utc=_at(4)),
        CellChange(cell=2, to="debris", utc=_at(5)),
        CellChange(cell=2, to=None, utc=_at(6)),
    ]
    seen: list[tuple[str, str, str | None, tuple[float, float] | None]] = []
    before: CellsCheck | None = None
    for count in range(1, len(steps) + 1):
        after = _check(tuple(steps[:count]))
        proposal, frame, *judged = cell_lines(before, after)
        assert isinstance(proposal, Proposal)
        assert isinstance(frame, LabelFrame)
        (line,) = judged
        assert isinstance(line, CellJudgement)
        assert (line.file, line.digest, line.proposal) == (
            "cells/checked/a.tif",
            "abc",
            "cells:cells/checked/a.tif",
        )
        seen.append((line.item, line.verdict, line.label, line.at_px))
        before = after

    assert seen == [
        ("0", "wrong-class", "doublet", None),
        ("0", "right", "single", None),
        ("1", "not-an-object", None, None),
        ("2", "missed", "single", (40.0, 41.0)),
        ("2", "missed", "debris", (40.0, 41.0)),
        ("2", "withdrawn", None, None),
    ]


def test_an_all_right_is_a_checked_line() -> None:
    before = _check((CellChange(cell=0, to="doublet", utc=_at(1)),))
    after = _check(before.changes, accepted=_at(2))

    _proposal, _frame_line, check = cell_lines(before, after)

    assert check == Checked(
        utc=_at(2),
        proposal="cells:cells/checked/a.tif",
        file="cells/checked/a.tif",
        digest="abc",
    )
    # Accepted before and untouched since: nothing new to say.
    assert len(cell_lines(after, after)) == 2
    # An All right on a frame nothing was judged on yet.
    assert isinstance(cell_lines(None, _check(accepted=_at(3)))[2], Checked)


def test_the_frame_and_proposal_of_the_cells_are_the_checks() -> None:
    proposal, frame, *_ = cell_lines(None, _check(accepted=_at(3)))

    assert isinstance(proposal, Proposal)
    assert [(i.item, i.box_px, i.label, i.score) for i in proposal.items] == [
        ("0", (0.0, 0.0, 10.0, 10.0), "single", 0.9),
        ("1", (20.0, 20.0, 30.0, 30.0), "doublet", 0.8),
    ]
    assert (proposal.identity, proposal.classes, proposal.digest) == (
        "id",
        ("single", "doublet", "debris"),
        "abc",
    )
    assert proposal.algorithm_params == {"score_threshold": 0.5, "max_overlap": 0.3}
    assert isinstance(frame, LabelFrame)
    assert (frame.stage_um, frame.channel, frame.objective, frame.shift_um) == (
        (5.0, 6.0),
        "Cy5",
        None,
        None,
    )


def _mark(name: str, *, ticked: bool = True, proposed: bool = False) -> Mark:
    return Mark(
        name=name,
        well="B2",
        x_um=1.0,
        y_um=2.0,
        z_um=3.0,
        field=f"{name}_field",
        ticked=ticked,
        proposed=proposed,
    )


def test_each_change_of_the_marks_is_its_line() -> None:
    placed = _mark("B2_1")
    offered = _mark("B2_2", ticked=False, proposed=True)
    frames = {"B2_1_field": _frame()}
    proposals = {"B2_2": "well-objects:a"}

    def lines(before: tuple[Mark, ...], after: tuple[Mark, ...]) -> list[Any]:
        return list(
            mark_lines(before, after, proposals=proposals, frames=frames, utc=_at(4))
        )

    frame, added = lines((offered,), (offered, placed))
    assert frame == _frame()
    assert added == ObjectJudgement(
        id=label_id("object", "B2_1", _at(4)),
        utc=_at(4),
        proposal=None,
        item="B2_1",
        well="B2",
        file="fields/checked/a.tif",
        digest="d",
        verdict="added",
        at_um=(1.0, 2.0),
    )
    (ticked,) = lines((offered,), (offered.model_copy(update={"ticked": True}),))
    assert (ticked.verdict, ticked.proposal, ticked.file) == (
        "ticked",
        "well-objects:a",
        None,
    )
    _frame_line, unticked = lines(
        (placed,), (placed.model_copy(update={"ticked": False}),)
    )
    assert unticked.verdict == "unticked"
    _frame_line, removed = lines((placed, offered), (offered,))
    assert (removed.verdict, removed.item) == ("removed", "B2_1")
    # A mark an adoption added is in its proposal, not a judgement.
    assert lines((), (offered,)) == []
    assert lines((placed,), (placed,)) == []


@pytest.mark.parametrize(
    ("stage_um", "file"),
    [((0.0, 0.0), "fields/checked/a.tif"), ((5000.0, 0.0), None)],
    ids=["on the frame", "off it: a frame of a map scanned again"],
)
def test_a_mark_names_the_frame_of_its_field_only_when_that_frame_holds_it(
    stage_um: tuple[float, float], file: str | None
) -> None:
    calibrated = _frame().model_copy(
        update={
            "stage_um": stage_um,
            "shift_um": (0.0, 0.0),
            "matrix_um_per_px": ((0.25, 0.0), (0.0, 0.25)),
        }
    )

    found = mark_lines(
        (),
        (_mark("B2_1"),),
        proposals={},
        frames={"B2_1_field": calibrated},
        utc=_at(4),
    )

    assert [line.line for line in found] == (
        ["frame", "object"] if file else ["object"]
    )
    assert found[-1].file == file  # type: ignore[union-attr]


def test_the_objects_proposal_names_the_marks_an_adoption_added() -> None:
    result = WellObjectsResult(
        detector=AlgorithmUse(name="dark-objects", params={"a": 1}),
        objective="10x",
        wells=("B2",),
        objects=(
            WellObject(well="B2", x_um=1.0, y_um=2.0, diameter_um=50.0, depth=0.4),
        ),
    )

    proposal = objects_proposal(
        _record("well-objects", {}, result),
        result,
        [_mark("B2_7", ticked=False, proposed=True)],
    )

    assert (proposal.id, proposal.of, proposal.algorithm, proposal.scan) == (
        "well-objects:well-objects-7",
        "objects",
        "dark-objects",
        "scan-2",
    )
    (item,) = proposal.items
    assert (item.item, item.at_um, item.measures) == (
        "B2_7",
        (1.0, 2.0),
        {"diameter_um": 50.0, "depth": 0.4},
    )


def test_the_frame_of_a_scan_is_found_at_no_shift() -> None:
    frame = ScanFrame(
        well="B2",
        index=0,
        name="B2_0000",
        file="scan/t/B2_0000.tif",
        x_um=100.0,
        y_um=200.0,
        z_um=None,
        focus="none",
        pfs_offset=None,
        t_s=0.0,
    )
    result = ScanResult(
        folder="scan/t",
        objective="10x",
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        image_shape_px=(300, 400),
        exposure_ms=1.0,
        frames=(frame,),
        failed=(),
    )

    label = scan_frame(frame, result, "abc")

    assert (label.file, label.digest, label.stage_um, label.shift_um) == (
        "scan/t/B2_0000.tif",
        "abc",
        (100.0, 200.0),
        (0.0, 0.0),
    )
    assert (label.objective, label.pixel_size_um, label.image_shape_px) == (
        "10x",
        1.0,
        (300, 400),
    )
    assert on_frame(label, (100.0, 200.0))
    assert not on_frame(label, (400.0, 200.0))


@pytest.mark.parametrize(
    ("shift", "at_um", "expected"),
    [
        ((0.0, 0.0), (0.0, 0.0), True),
        ((0.0, 0.0), (63.0, 0.0), True),
        ((0.0, 0.0), (65.0, 0.0), False),
        ((100.0, -100.0), (-100.0, 100.0), True),
        ((100.0, -100.0), (0.0, 0.0), False),
        (None, (0.0, 0.0), False),
    ],
)
def test_a_place_is_on_its_frame_only_with_the_shift(
    shift: tuple[float, float] | None, at_um: tuple[float, float], expected: bool
) -> None:
    frame = LabelFrame(
        file="f.tif",
        digest="d",
        well="B2",
        pixel_size_um=0.25,
        image_shape_px=(512, 512),
        matrix_um_per_px=((0.25, 0.0), (0.0, -0.25)),
        stage_um=(0.0, 0.0),
        shift_um=shift,
    )

    assert on_frame(frame, at_um) is expected


def test_a_frame_with_no_matrix_places_nothing() -> None:
    frame = _frame().model_copy(update={"shift_um": (0.0, 0.0)})
    assert not on_frame(frame, (0.0, 0.0))
    singular = frame.model_copy(update={"matrix_um_per_px": ((0.0, 0.0), (0.0, 0.0))})
    assert not on_frame(singular, (0.0, 0.0))
