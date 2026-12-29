"""What a change of the run document says, as lines of its labels file (m5 §42, #1076).

A line is what differs between two states of the document, so that no handler decides by
itself what a click meant: the session compares the edits of the fields, the judgements of a
frame's cells and the marks before and after a write, and these functions turn the
difference into lines (D2). They are pure: no file, no device, no clock but the time they
are given, and no Panel.

The file, its lines and what each verdict means are ``smc.run.labels`` (algorithms §2.6).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Final, Literal

from smc import __version__
from smc.data.scrub import scrub_value
from smc.plugins.geometry import pixel_of_stage
from smc.plugins.slots import RouteResult, ScanFrame, ScanResult, WellObjectsResult
from smc.run import CellsCheck, FieldEdit, FieldEdits, Mark, StageRecord
from smc.run.labels import (
    CellJudgement,
    Checked,
    FieldJudgement,
    LabelFrame,
    LabelLine,
    ObjectJudgement,
    Point,
    Proposal,
    ProposedItem,
    Undone,
    label_id,
)

__all__ = [
    "FIELDS_CHECKED_FOLDER",
    "LABELS_NOT_SAVED",
    "cell_lines",
    "cells_proposal",
    "field_lines",
    "fields_proposal",
    "mark_lines",
    "objects_proposal",
    "on_frame",
    "scan_frame",
]

#: Where the 40x frame of a field's label is kept, under the run folder (D4).
FIELDS_CHECKED_FOLDER: Final = "fields/checked"
#: The warning line, once a plate and a view, when a label cannot be written (D8).
LABELS_NOT_SAVED: Final = (
    "Your corrections are applied, but not saved as labels: {why}. The work goes on"
)

_VERDICT_OF_EDIT: Final[dict[str, Literal["deleted", "moved", "added"]]] = {
    "delete": "deleted",
    "move": "moved",
    "add": "added",
}


def _fields_id(attempt: str) -> str:
    return f"route:{attempt}"


def _cells_id(file: str) -> str:
    return f"cells:{file}"


def fields_proposal(record: StageRecord, route: RouteResult) -> Proposal:
    """The list of the fields as smc proposed it: ``record`` is the ``route`` record, ``route`` its result (D3)."""
    selector = route.selector
    scan = record.reads.get("scan")
    return Proposal(
        id=_fields_id(record.attempt),
        of="fields",
        utc=record.finished_utc or record.started_utc,
        smc_version=record.smc_version,
        plugin=record.plugin,
        plugin_version=record.plugin_version,
        params=scrub_value(record.params),
        algorithm=None if selector is None else selector.name,
        algorithm_params={} if selector is None else scrub_value(selector.params),
        scan=None if scan is None else scan.attempt,
        matrix_um_per_px=route.matrix_um_per_px,
        image_shape_px=route.image_shape_px,
        items=tuple(
            ProposedItem(
                item=stop.name,
                well=stop.well,
                at_um=(stop.x_um, stop.y_um),
                score=stop.score,
                measures=stop.measures,
            )
            for stop in route.positions
        ),
    )


def objects_proposal(
    record: StageRecord, result: WellObjectsResult, added: Sequence[Mark]
) -> Proposal:
    """The marks an adoption added, by their names, with each object's diameter and depth (D3).

    An object left out (near a kept mark, on no frame) was not offered and is not in it.
    """
    found = {(o.well, o.x_um, o.y_um): o for o in result.objects}
    items: list[ProposedItem] = []
    for mark in added:
        object_ = found.get((mark.well, mark.x_um, mark.y_um))
        items.append(
            ProposedItem(
                item=mark.name,
                well=mark.well,
                at_um=(mark.x_um, mark.y_um),
                measures={}
                if object_ is None
                else {"diameter_um": object_.diameter_um, "depth": object_.depth},
            )
        )
    scan = record.reads.get("scan")
    return Proposal(
        id=f"well-objects:{record.attempt}",
        of="objects",
        utc=record.finished_utc or record.started_utc,
        smc_version=record.smc_version,
        plugin=record.plugin,
        plugin_version=record.plugin_version,
        params=scrub_value(record.params),
        algorithm=result.detector.name,
        algorithm_params=scrub_value(result.detector.params),
        scan=None if scan is None else scan.attempt,
        items=tuple(items),
    )


def cells_proposal(check: CellsCheck) -> Proposal:
    """What the model answered on the frame of ``check``, as it was judged.

    Where it ran (``runs_on``, ``device``) is left out: it is in the run document (L9).
    """
    return Proposal(
        id=_cells_id(check.frame),
        of="cells",
        utc=check.taken_utc,
        smc_version=__version__,
        plugin="cells",
        algorithm=scrub_value(check.model),
        algorithm_params={
            "score_threshold": check.score_threshold,
            "max_overlap": check.max_overlap,
        },
        identity=scrub_value(check.identity),
        classes=check.classes,
        file=check.frame,
        digest=check.frame_sha256,
        items=tuple(
            ProposedItem(
                item=str(index),
                well=check.well,
                box_px=cell.box_px,
                label=cell.label,
                score=cell.score,
            )
            for index, cell in enumerate(check.proposed)
        ),
    )


def scan_frame(frame: ScanFrame, result: ScanResult, digest: str | None) -> LabelFrame:
    """The frame of the map's scan that a mark lies on: already in the run folder, at no shift (D5, L1)."""
    return LabelFrame(
        file=frame.file,
        digest=digest,
        well=frame.well,
        objective=result.objective,
        pixel_size_um=result.pixel_size_um,
        image_shape_px=result.image_shape_px,
        matrix_um_per_px=result.matrix_um_per_px,
        stage_um=(frame.x_um, frame.y_um),
        shift_um=(0.0, 0.0),
    )


def on_frame(frame: LabelFrame, at_um: Point) -> bool:
    """Whether the place ``at_um``, of the scan's stage frame, is on ``frame``; ``False`` when that is not known (L1)."""
    if frame.shift_um is None or frame.matrix_um_per_px is None:
        return False
    try:
        col, row = pixel_of_stage(
            frame.stage_um[0],
            frame.stage_um[1],
            at_um[0] + frame.shift_um[0],
            at_um[1] + frame.shift_um[1],
            matrix=frame.matrix_um_per_px,
            image_shape_px=frame.image_shape_px,
        )
    except ValueError:  # a matrix that cannot be inverted places nothing
        return False
    height, width = frame.image_shape_px
    return -0.5 <= col <= width - 0.5 and -0.5 <= row <= height - 0.5


def _edit_id(edit: FieldEdit) -> str:
    return label_id("field", edit.name, edit.utc)


def field_lines(
    before: FieldEdits | None,
    after: FieldEdits,
    *,
    frame: LabelFrame | None,
    utc: datetime,
) -> tuple[LabelLine, ...]:
    """The lines of one change of the edits of the fields, from ``before`` to ``after``.

    An edit that left ``done`` is ``undone``, one that came back from ``undone`` is
    ``redone``, and a new one is a judgement, which names ``frame`` (the frame line first);
    an undo and a redo name none. Edits of another proposal count as none: they are not
    compared, and they stay as the judgements of the proposal they were made on (D7).
    """
    old = before if before is not None and before.proposal == after.proposal else None
    done = () if old is None else old.done
    undone = () if old is None else old.undone
    lines: list[LabelLine] = [
        Undone(line="undone", utc=utc, of=_edit_id(edit))
        for edit in done
        if edit not in after.done
    ]
    for edit in after.done:
        if edit in done:
            continue
        if edit in undone:
            lines.append(Undone(line="redone", utc=utc, of=_edit_id(edit)))
            continue
        if frame is not None:
            lines.append(frame)
        lines.append(
            FieldJudgement(
                id=_edit_id(edit),
                utc=edit.utc,
                proposal=_fields_id(after.proposal.attempt),
                item=edit.name,
                well=edit.well,
                file=None if frame is None else frame.file,
                digest=None if frame is None else frame.digest,
                verdict=_VERDICT_OF_EDIT[edit.kind],
                from_um=edit.from_um,
                to_um=edit.to_um,
                after=edit.after,
            )
        )
    return tuple(lines)


def cell_lines(before: CellsCheck | None, after: CellsCheck) -> tuple[LabelLine, ...]:
    """The lines of one judgement of a frame's cells, from ``before`` to ``after`` (D3).

    The proposal and the frame first, which the writer leaves out once the file holds them,
    then a line for each change made since ``before``, then ``checked`` for an *All right*.
    A change that cycles a cell back to its proposed class reads ``right``; an added cell
    keeps the point it was added at, and one taken away is ``withdrawn``.
    """
    frame = LabelFrame(
        file=after.frame,
        digest=after.frame_sha256,
        well=after.well,
        taken_utc=after.taken_utc,
        channel=after.channel,
        pixel_size_um=after.pixel_size_um,
        image_shape_px=after.image_shape_px,
        stage_um=after.stage_um,
    )
    proposal = cells_proposal(after)
    lines: list[LabelLine] = [proposal, frame]
    known = 0 if before is None else len(before.changes)
    proposed = after.proposed
    points: dict[int, tuple[float, float]] = {}
    for position, change in enumerate(after.changes):
        if change.at_px is not None:
            points[change.cell] = change.at_px
        if position < known:
            continue
        label: str | None = change.to
        at_px: tuple[float, float] | None = None
        verdict: Literal["right", "wrong-class", "not-an-object", "missed", "withdrawn"]
        if change.cell < len(proposed):
            if change.to is None:
                verdict = "not-an-object"
            elif change.to == proposed[change.cell].label:
                verdict = "right"
            else:
                verdict = "wrong-class"
        elif change.to is None:
            verdict = "withdrawn"
        else:
            verdict, at_px = "missed", points[change.cell]
        lines.append(
            CellJudgement(
                id=label_id("cell", str(change.cell), change.utc),
                utc=change.utc,
                proposal=proposal.id,
                item=str(change.cell),
                well=after.well,
                file=after.frame,
                digest=after.frame_sha256,
                verdict=verdict,
                label=label,
                at_px=at_px,
            )
        )
    if after.accepted_utc is not None and (
        before is None or before.accepted_utc != after.accepted_utc
    ):
        lines.append(
            Checked(
                utc=after.accepted_utc,
                proposal=proposal.id,
                file=after.frame,
                digest=after.frame_sha256,
            )
        )
    return tuple(lines)


def mark_lines(
    before: Sequence[Mark],
    after: Sequence[Mark],
    *,
    proposals: Mapping[str, str],
    frames: Mapping[str, LabelFrame],
    utc: datetime,
) -> tuple[LabelLine, ...]:
    """The lines of one change of the marks, from ``before`` to ``after``.

    A mark placed by hand is ``added`` (born ticked), one whose tick changed is ``ticked``
    or ``unticked``, one that is gone ``removed``; a mark that an adoption added is in its
    proposal and is no judgement. ``proposals`` is a proposed mark's name to its proposal's
    id, ``frames`` the label frame of each field (``Mark.field``) a changed mark lies on.
    """
    old = {mark.name: mark for mark in before}
    new = {mark.name: mark for mark in after}
    changed: list[tuple[Mark, Literal["ticked", "unticked", "added", "removed"]]] = []
    for name, mark in new.items():
        was = old.get(name)
        if was is None:
            if not mark.proposed:
                changed.append((mark, "added"))
        elif was.ticked != mark.ticked:
            changed.append((mark, "ticked" if mark.ticked else "unticked"))
    changed += [(mark, "removed") for name, mark in old.items() if name not in new]
    lines: list[LabelLine] = []
    for mark, verdict in changed:
        frame = frames.get(mark.field)
        # A map scanned again gives its frames the same names, so the frame of that name may
        # not be the one the mark was made on: where a frame can say, it has to hold the mark.
        if (
            frame is not None
            and frame.matrix_um_per_px is not None
            and not on_frame(frame, (mark.x_um, mark.y_um))
        ):
            frame = None
        if frame is not None and frame not in lines:
            lines.append(frame)
        lines.append(
            ObjectJudgement(
                id=label_id("object", mark.name, utc),
                utc=utc,
                proposal=proposals.get(mark.name),
                item=mark.name,
                well=mark.well,
                file=None if frame is None else frame.file,
                digest=None if frame is None else frame.digest,
                verdict=verdict,
                at_um=(mark.x_um, mark.y_um),
            )
        )
    return tuple(lines)
