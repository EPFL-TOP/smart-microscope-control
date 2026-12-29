"""The labels of a run: the lines, the writer and the reader (algorithms §2.6, #1076)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from smc.run import labels as labels_module
from smc.run.labels import (
    CellJudgement,
    Checked,
    FieldJudgement,
    LabelBook,
    LabelCounts,
    LabelFrame,
    LabelLine,
    ObjectJudgement,
    Proposal,
    ProposedItem,
    Shown,
    Undone,
    label_id,
    labels_path,
    parse_labels,
    read_labels,
)

THEN = datetime(2026, 12, 29, 9, 0, 0, 123456, tzinfo=timezone.utc)


def _at(seconds: float = 0.0) -> datetime:
    return THEN + timedelta(seconds=seconds)


def _proposal(
    id_: str = "route:a", of: str = "fields", *names: str, **more: Any
) -> Proposal:
    items = tuple(
        ProposedItem(item=name, well="B2", at_um=(float(k), 0.0))
        for k, name in enumerate(names or ("B2_r000", "B2_r001"))
    )
    return Proposal(
        id=id_,
        of=of,  # type: ignore[arg-type]
        utc=_at(),
        smc_version="0",
        plugin="route",
        items=items,
        **more,
    )


def _frame(file: str = "fields/checked/a.tif", digest: str = "d1") -> LabelFrame:
    return LabelFrame(
        file=file,
        digest=digest,
        well="B2",
        pixel_size_um=0.25,
        image_shape_px=(512, 512),
        stage_um=(10.0, 20.0),
    )


def _field(
    item: str,
    verdict: str,
    seconds: float,
    proposal: str | None = "route:a",
    **more: Any,
) -> FieldJudgement:
    wants = {"deleted": (True, False), "moved": (True, True), "added": (False, True)}
    has_from, has_to = wants[verdict]
    return FieldJudgement(
        id=label_id("field", item, _at(seconds)),
        utc=_at(seconds),
        proposal=proposal,
        item=item,
        well="B2",
        verdict=verdict,  # type: ignore[arg-type]
        from_um=(1.0, 1.0) if has_from else None,
        to_um=(2.0, 2.0) if has_to else None,
        **more,
    )


def _cell(
    item: str,
    verdict: str,
    seconds: float,
    label: str | None = None,
    **more: Any,
) -> CellJudgement:
    return CellJudgement(
        id=label_id("cell", item, _at(seconds)),
        utc=_at(seconds),
        proposal="cells:cells/checked/a.tif",
        item=item,
        well="B2",
        file="cells/checked/a.tif",
        digest="d1",
        verdict=verdict,  # type: ignore[arg-type]
        label=label,
        **more,
    )


def _object(
    name: str, verdict: str, seconds: float, proposal: str | None = None
) -> ObjectJudgement:
    return ObjectJudgement(
        id=label_id("object", name, _at(seconds)),
        utc=_at(seconds),
        proposal=proposal,
        item=name,
        well="B2",
        verdict=verdict,  # type: ignore[arg-type]
        at_um=(3.0, 4.0),
    )


def _cells_proposal() -> Proposal:
    return Proposal(
        id="cells:cells/checked/a.tif",
        of="cells",
        utc=_at(),
        smc_version="0",
        plugin="cells",
        file="cells/checked/a.tif",
        digest="d1",
        items=tuple(
            ProposedItem(
                item=str(k), well="B2", box_px=(0.0, 0.0, 1.0, 1.0), label="single"
            )
            for k in range(3)
        ),
    )


def _every_kind() -> list[LabelLine]:
    return [
        _proposal(),
        _frame(),
        _field("B2_r000", "moved", 1),
        _cell("0", "wrong-class", 2, "doublet"),
        _object("B2_1", "ticked", 3, "well-objects:a"),
        Checked(utc=_at(4), proposal="cells:x", file="cells/checked/a.tif"),
        Shown(utc=_at(5), proposal="route:a", item="B2_r000"),
        Undone(line="undone", utc=_at(6), of=label_id("field", "B2_r000", _at(1))),
        Undone(line="redone", utc=_at(7), of=label_id("field", "B2_r000", _at(1))),
    ]


def _text(line: LabelLine) -> str:
    return line.model_dump_json()


def test_the_labels_file_is_beside_the_run_document(tmp_path: Path) -> None:
    assert labels_path(tmp_path / "run.json") == tmp_path / "run.labels.jsonl"
    assert labels_path(tmp_path / "other.json") == tmp_path / "other.labels.jsonl"


def test_a_torn_last_line_loses_only_itself(tmp_path: Path) -> None:
    run_doc = tmp_path / "run.json"
    path = labels_path(run_doc)
    path.write_bytes(b'{"v":1,"line":"shown","utc":"2026-12-29T09:00:00Z","it')

    assert LabelBook(run_doc).write(Shown(utc=_at(), item="B2_1")) == ""

    found = read_labels(path)
    assert [line.line for line in found.lines] == ["shown"]
    (problem,) = found.problems
    assert problem.startswith("line 1:"), problem


def test_every_kind_of_line_comes_back_as_written(tmp_path: Path) -> None:
    run_doc = tmp_path / "run.json"
    written = _every_kind()

    assert LabelBook(run_doc).write(*written) == ""

    found = read_labels(labels_path(run_doc))
    assert found.problems == ()
    assert list(found.lines) == written
    data = labels_path(run_doc).read_bytes()
    data.decode("ascii")  # ensure_ascii, whatever the values hold
    assert data.endswith(b"\n")


def test_a_name_that_is_not_ascii_is_written_escaped(tmp_path: Path) -> None:
    run_doc = tmp_path / "run.json"
    item = ProposedItem(item="B2_r000", well="B2", label="cellule d\u00e9chir\u00e9e")
    proposal = _proposal().model_copy(update={"items": (item,)})

    assert LabelBook(run_doc).write(proposal) == ""

    labels_path(run_doc).read_bytes().decode("ascii")
    assert read_labels(labels_path(run_doc)).lines == (proposal,)


def test_no_file_is_no_line(tmp_path: Path) -> None:
    found = read_labels(tmp_path / "run.labels.jsonl")
    assert (found.lines, found.problems) == ((), ())


def test_a_file_that_cannot_be_read_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "run.labels.jsonl").mkdir()
    with pytest.raises((IsADirectoryError, PermissionError)):
        read_labels(tmp_path / "run.labels.jsonl")


def test_a_line_of_a_newer_version_is_a_problem_and_the_others_are_read() -> None:
    good = _text(Shown(utc=_at(), item="B2_1"))
    newer = json.dumps({**json.loads(good), "v": 2, "extra": True})
    data = "\n".join((newer, good, "[1]", "not json", '{"line":"shown"}', "")).encode()

    found = parse_labels(data)

    assert [line.line for line in found.lines] == ["shown"]
    assert [p.split(":")[0] for p in found.problems] == [
        "line 1",
        "line 3",
        "line 4",
        "line 5",
    ]
    assert "newer smc" in found.problems[0]


def test_an_unknown_line_and_a_broken_line_are_problems_without_their_values() -> None:
    lines = [
        '{"v":1,"line":"nothing"}',
        '{"v":1,"line":["x"]}',
        '{"v":1,"line":"shown","item":"secret-name","utc":"not a date"}',
        "\xff\xfe",
    ]

    found = parse_labels("\n".join(lines).encode("latin-1"))

    assert found.lines == ()
    assert len(found.problems) == 4
    assert "secret-name" not in " ".join(found.problems)


def test_a_line_of_an_older_version_is_upgraded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def up(value: dict[str, Any]) -> dict[str, Any]:
        return {**value, "v": 1, "item": value["name"]} | {"name": None}

    def strip(value: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in up(value).items() if k != "name"}

    monkeypatch.setitem(labels_module._UPGRADES, 0, strip)
    old = {"v": 0, "line": "shown", "utc": "2026-12-29T09:00:00Z", "name": "B2_1"}

    found = parse_labels(json.dumps(old).encode())

    assert found.problems == ()
    (line,) = found.lines
    assert isinstance(line, Shown)
    assert line.item == "B2_1"


@pytest.mark.parametrize(
    "fields",
    [
        {"verdict": "deleted"},
        {"verdict": "deleted", "from_um": (1, 1), "to_um": (2, 2)},
        {"verdict": "added", "from_um": (1, 1), "to_um": (2, 2)},
        {"verdict": "moved", "from_um": (1, 1)},
        {"verdict": "moved", "from_um": (1, 1), "to_um": (2, 2), "after": "x"},
    ],
)
def test_a_field_judgement_has_the_shape_of_its_verdict(
    fields: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        FieldJudgement(id="x", utc=_at(), proposal=None, item="a", well="B2", **fields)


@pytest.mark.parametrize(
    "fields",
    [
        {"verdict": "right"},
        {"verdict": "wrong-class"},
        {"verdict": "missed", "label": "single"},
        {"verdict": "not-an-object", "label": "single"},
        {"verdict": "withdrawn", "at_px": (1, 1)},
        {"verdict": "right", "label": "single", "at_px": (1, 1)},
    ],
)
def test_a_cell_judgement_has_a_label_and_a_point_only_where_it_means_one(
    fields: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        CellJudgement(id="x", utc=_at(), proposal=None, item="0", well="B2", **fields)


def test_a_proposal_a_frame_and_a_shown_item_are_written_once_after_a_restart_too(
    tmp_path: Path,
) -> None:
    run_doc = tmp_path / "run.json"
    once = (_proposal(), _frame(), Shown(utc=_at(), proposal="route:a", item="B2_r000"))
    again = (
        _proposal(),
        _frame(),
        Shown(utc=_at(9), proposal="route:a", item="B2_r000"),
    )
    book = LabelBook(run_doc)

    assert book.write(*once, *again) == ""
    assert book.write(*again) == ""
    assert LabelBook(run_doc).write(*again) == ""
    assert [line.line for line in read_labels(labels_path(run_doc)).lines] == [
        "proposal",
        "frame",
        "shown",
    ]

    # Another proposal, another digest of the same file and another item are written.
    assert (
        LabelBook(run_doc).write(
            _proposal("route:b"),
            _frame(digest="d2"),
            Shown(utc=_at(), proposal="route:b", item="B2_r000"),
        )
        == ""
    )
    assert len(read_labels(labels_path(run_doc)).lines) == 6


def test_a_judgement_is_written_every_time(tmp_path: Path) -> None:
    run_doc = tmp_path / "run.json"
    book = LabelBook(run_doc)
    for _ in range(2):
        assert book.write(_object("B2_1", "ticked", 1)) == ""
    assert len(read_labels(labels_path(run_doc)).lines) == 2


def test_the_book_knows_the_proposal_of_a_mark_after_a_restart(
    tmp_path: Path,
) -> None:
    run_doc = tmp_path / "run.json"
    proposal = _proposal("well-objects:a", "objects", "B2_1", "B2_2")
    assert LabelBook(run_doc).object_proposals() == {}
    assert LabelBook(run_doc).write(proposal) == ""

    assert LabelBook(run_doc).object_proposals() == {
        "B2_1": "well-objects:a",
        "B2_2": "well-objects:a",
    }


def test_an_undone_judgement_is_out_until_redone() -> None:
    first = _field("B2_r000", "moved", 1)
    second = _field("B2_r000", "deleted", 2)
    nothing = Undone(line="undone", utc=_at(3), of="field/nowhere@never")
    proposal = _proposal()

    def read(*lines: LabelLine) -> list[str]:
        data = "\n".join(_text(line) for line in (proposal, *lines)).encode()
        return [label.verdict for label in parse_labels(data).labels()]

    undone = Undone(line="undone", utc=_at(3), of=second.id)
    redone = Undone(line="redone", utc=_at(4), of=second.id)
    assert read(first, second) == ["deleted"]
    assert read(first, second, undone) == ["moved"]
    assert read(first, second, undone, redone) == ["deleted"]
    assert read(first, second, undone, redone, undone) == ["moved"]
    assert read(first, Undone(line="undone", utc=_at(3), of=first.id)) == []
    assert read(first, nothing) == ["moved"], "an unknown id takes nothing back"


def test_the_same_name_in_two_proposals_is_two_items() -> None:
    lines = [
        _proposal("route:a"),
        _proposal("route:b"),
        _field("B2_r000", "deleted", 1, "route:a"),
        _field("B2_r000", "moved", 2, "route:b"),
    ]

    found = parse_labels("\n".join(map(_text, lines)).encode()).labels()

    assert [(label.verdict, label.proposal.id) for label in found] == [  # type: ignore[union-attr]
        ("deleted", "route:a"),
        ("moved", "route:b"),
    ]
    assert found[0].proposed is not None
    assert found[0].proposed.item == "B2_r000"
    assert (found[0].at_um, found[1].at_um) == ((1.0, 1.0), (2.0, 2.0))


def test_an_item_added_then_taken_away_is_no_label() -> None:
    added_cell = _cell("3", "missed", 1, "single", at_px=(5.0, 6.0))
    lines: list[LabelLine] = [
        _cells_proposal(),
        _field("B2_a1", "added", 1),
        _field("B2_a1", "deleted", 2),
        added_cell,
        _cell("3", "withdrawn", 3),
        _object("B2_1", "added", 1),
        _object("B2_1", "unticked", 2),
        _object("B2_1", "removed", 3),
        # Added and then corrected: still a label.
        _object("B2_2", "added", 1),
        _object("B2_2", "unticked", 2),
        # Proposed and removed: a label.
        _proposal("well-objects:a", "objects", "B2_3"),
        _object("B2_3", "removed", 1, "well-objects:a"),
    ]

    found = parse_labels("\n".join(map(_text, lines)).encode()).labels()

    assert [(label.of, label.item, label.verdict) for label in found] == [
        ("object", "B2_2", "unticked"),
        ("object", "B2_3", "removed"),
    ]
    assert found[0].proposed is None
    assert found[0].proposal is None
    assert found[1].proposed is not None


def test_the_untouched_cells_of_a_checked_frame_are_right_and_of_another_are_not_labels() -> (
    None
):
    lines: list[LabelLine] = [
        _cells_proposal(),
        _frame("cells/checked/a.tif"),
        _cell("0", "wrong-class", 1, "doublet"),
        Checked(
            utc=_at(2),
            proposal="cells:cells/checked/a.tif",
            file="cells/checked/a.tif",
            digest="d1",
        ),
    ]
    checked = parse_labels("\n".join(map(_text, lines)).encode())

    assert [(x.item, x.verdict, x.label, x.utc) for x in checked.labels()] == [
        ("0", "wrong-class", "doublet", _at(1)),
        ("1", "right", "single", _at(2)),
        ("2", "right", "single", _at(2)),
    ]
    assert all(x.frame is not None for x in checked.labels())
    assert [f.file for f in checked.checked_frames()] == ["cells/checked/a.tif"]

    unchecked = parse_labels("\n".join(map(_text, lines[:-1])).encode())
    assert [x.item for x in unchecked.labels()] == ["0"]
    assert unchecked.checked_frames() == ()


def test_a_later_correction_takes_the_check_back() -> None:
    check = Checked(
        utc=_at(2),
        proposal="cells:cells/checked/a.tif",
        file="cells/checked/a.tif",
        digest="d1",
    )
    lines: list[LabelLine] = [
        _cells_proposal(),
        _frame("cells/checked/a.tif"),
        check,
        _cell("0", "not-an-object", 3),
    ]

    found = parse_labels("\n".join(map(_text, lines)).encode())

    assert [x.item for x in found.labels()] == ["0"]
    assert found.checked_frames() == ()


def test_the_counts_are_of_the_labels_in_force() -> None:
    lines: list[LabelLine] = [
        _proposal(),
        _frame(),
        _field("B2_r000", "moved", 1, file="fields/checked/a.tif", digest="d1"),
        _field("B2_r001", "deleted", 2),
        _cells_proposal(),
        _frame("cells/checked/a.tif"),
        Checked(
            utc=_at(3),
            proposal="cells:cells/checked/a.tif",
            file="cells/checked/a.tif",
            digest="d1",
        ),
        _object("B2_1", "added", 1),
        Shown(utc=_at(1), proposal="route:a", item="B2_r000"),
        Shown(utc=_at(2), proposal="route:a", item="B2_r001"),
    ]

    counts = parse_labels("\n".join(map(_text, lines)).encode()).counts()

    assert counts == LabelCounts(
        fields={"moved": 1, "deleted": 1},
        cells={"right": 3},
        objects={"added": 1},
        frames=2,
        checked=1,
        shown=2,
    )


def test_a_write_that_fails_says_why_and_the_next_one_is_tried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_doc = tmp_path / "run.json"
    book = LabelBook(run_doc)
    real = labels_module.append_lines

    def refuse(path: Path, texts: Any) -> None:
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(labels_module, "append_lines", refuse)

    assert book.write(_proposal()) == "Access is denied"

    monkeypatch.setattr(labels_module, "append_lines", real)
    assert book.write(_proposal()) == "", "what was not written is not remembered"
    assert len(read_labels(labels_path(run_doc)).lines) == 1


def test_a_proposal_that_was_not_written_goes_with_the_next_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The marks' proposal is written once, when they are adopted: lost, every later label of a mark would not say what proposed it."""
    run_doc = tmp_path / "run.json"
    book = LabelBook(run_doc)
    real = labels_module.append_lines

    def refuse(path: Path, texts: Any) -> None:
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(labels_module, "append_lines", refuse)
    assert book.write(_proposal("well-objects:a", "objects", "B2_1")) != ""
    assert book.write(_object("B2_1", "ticked", 1)) != ""
    monkeypatch.setattr(labels_module, "append_lines", real)

    assert book.write(_object("B2_1", "unticked", 2)) == ""
    assert book.write(_object("B2_1", "ticked", 3)) == ""

    lines = read_labels(labels_path(run_doc)).lines
    assert [line.line for line in lines] == ["proposal", "object", "object"]
    assert [line.proposal for line in lines[1:]] == ["well-objects:a"] * 2  # type: ignore[union-attr]


def test_a_mark_whose_proposal_could_not_be_read_at_first_is_named_at_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scanner holds the file for the read that builds the line, and lets go before the write."""
    run_doc = tmp_path / "run.json"
    proposal = _proposal("well-objects:a", "objects", "B2_1")
    assert LabelBook(run_doc).write(proposal) == ""
    book = LabelBook(run_doc)
    real = Path.read_bytes
    refused = [True]

    def held(path: Path) -> bytes:
        if refused[0]:
            raise PermissionError(13, "Access is denied")
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", held)
    assert book.object_proposals() == {}
    refused[0] = False

    assert (
        book.write(
            _object("B2_1", "ticked", 1),
            Shown(utc=_at(2), proposal=None, item="B2_1"),
        )
        == ""
    )

    lines = read_labels(labels_path(run_doc)).lines
    assert [line.proposal for line in lines[1:]] == ["well-objects:a"] * 2  # type: ignore[union-attr]


def test_a_file_another_program_holds_for_a_moment_is_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Antivirus or an indexer holds a file Windows just wrote (FM-24): the read and the append are tried again."""
    run_doc = tmp_path / "run.json"
    assert (
        LabelBook(run_doc).write(_proposal("well-objects:a", "objects", "B2_1")) == ""
    )
    path = labels_path(run_doc)
    real_open, real_read = Path.open, Path.read_bytes
    refusals = {"append": 2, "read": 2}

    def refuse(kind: str, target: Path) -> None:
        if target == path and refusals[kind]:
            refusals[kind] -= 1
            raise PermissionError(13, "Access is denied")

    def held_open(target: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if mode == "a+b":
            refuse("append", target)
        return real_open(target, mode, *args, **kwargs)

    def held_read(target: Path) -> bytes:
        refuse("read", target)
        return real_read(target)

    monkeypatch.setattr(Path, "open", held_open)
    monkeypatch.setattr(Path, "read_bytes", held_read)

    book = LabelBook(run_doc)
    assert book.object_proposals() == {"B2_1": "well-objects:a"}
    assert book.write(_object("B2_1", "ticked", 1)) == ""
    assert refusals == {"append": 0, "read": 0}


def test_a_folder_that_is_not_there_is_a_reason_and_not_made(tmp_path: Path) -> None:
    run_doc = tmp_path / "gone" / "run.json"

    assert LabelBook(run_doc).write(_proposal()) != ""
    assert not (tmp_path / "gone").exists()
