"""The list of 40x fields as a function of the selector's proposal and the user's edits (m5 §36.2 D3, D7).

Pure: no stage, no camera, no file. The tool draws, and ``fields-edit`` writes, the one
result of ``edited_route``, so the list shown is the list saved. The selector's code is
not touched (ADR-0010): its fields are a proposal the user edits, and the edits are
applied here in the order they were made.

Every point is in **the stops' frame** (FM-207): the 10x scan's stage frame in which
the selector placed the fields. The shift to the 40x is added once, at the export.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from smc.plugins.route.algorithm import (
    allowed,
    held_counts,
    overlapping_pairs,
    path_length_um,
)
from smc.plugins.slots import Cell, RoutePosition, RouteResult, WellGeometry
from smc.run.document import FieldEdit

__all__ = [
    "EDITED_LINE",
    "NOT_EDITED_LINE",
    "FieldProblem",
    "added_name",
    "edited_route",
    "field_problems",
]

#: The line ``assumed`` gains when the list was edited by hand (D3).
EDITED_LINE: Final = (
    "Edited by hand: {deleted} deleted, {moved} moved, {added} added; moved and added "
    "fields carry no Z"
)
#: The line ``fields-edit``'s ``assumed`` carries when nothing was edited (D4).
NOT_EDITED_LINE: Final = "Not edited: the list is the selector's proposal"

ProblemKind = Literal["overlap", "outside"]


@dataclass(frozen=True, slots=True)
class FieldProblem:
    """A field that overlaps another (``other`` names it) or leaves the well's allowed area (D7)."""

    name: str
    kind: ProblemKind
    other: str | None


def added_name(well: str, given: Mapping[str, int]) -> str:
    """The name of the next field added by hand in ``well``: ``<well>_a<NNN>``, ``NNN`` from 1.

    ``given`` is ``FieldEdits.added_given``: the largest number given in each well, an
    undone add's included, so that a name never designates two places in one document.
    The ``a`` keeps an added field's name apart from the selector's ``<well>_r<NNN>``.
    """
    return f"{well}_a{given.get(well, 0) + 1:03d}"


@dataclass(slots=True)
class _Entry:
    """A field of the list while the edits are applied: the proposal's stop, or ``None`` for an added one."""

    name: str
    well: str
    x_um: float
    y_um: float
    stop: RoutePosition | None
    moved: bool = False


def edited_route(
    proposal: RouteResult, edits: Sequence[FieldEdit], *, cells: Sequence[Cell]
) -> RouteResult:
    """The proposal with ``edits`` applied in order: the list the tool shows and ``fields-edit`` writes (D3).

    A deleted field leaves the list; a moved one keeps its name, its place and its well,
    at ``to_um``, with its Z (``z_um``, ``pfs_offset``, ``offset_from_focus``) set to
    ``None``: a Z read at the old point is not the new point's. An added one follows its
    ``after`` when that field is in the list, else ends it. ``order`` is then ``0..n-1``.

    With no edit the proposal is returned as it is (the same object). With one or more,
    each well's counts are held again by ``held_counts`` over its cells of the proposal's
    ``labels``, in the list's order (a move may take a cell from a neighbour),
    ``uncovered`` is the well's wanted cells less the held ones, ``distance_um`` the path
    over the new order, ``travel_s`` ``None`` (no timing model here: unknown, not zero),
    and ``assumed`` the proposal's plus ``EDITED_LINE``.

    Raises:
        ValueError: An edit names a field not in the list at its turn, an add's name is
            taken, or the edits leave no field. The message names the field.
    """
    if not edits:
        return proposal
    entries = [
        _Entry(stop.name, stop.well, stop.x_um, stop.y_um, stop)
        for stop in proposal.positions
    ]
    taken = {stop.name for stop in proposal.positions}
    deleted = 0
    added = 0
    for edit in edits:
        at = _index_of(entries, edit.name)
        if edit.kind == "add":
            if edit.name in taken:
                raise ValueError(
                    f"the field {edit.name} cannot be added: the name is taken"
                )
            assert edit.to_um is not None  # FieldEdit's validator
            where = _index_of(entries, edit.after) if edit.after is not None else None
            entry = _Entry(edit.name, edit.well, edit.to_um[0], edit.to_um[1], None)
            entries.insert(len(entries) if where is None else where + 1, entry)
            taken.add(edit.name)
            added += 1
            continue
        if at is None:
            raise ValueError(
                f"the {edit.kind} of {edit.name} names a field that is not in the list"
            )
        if edit.kind == "delete":
            del entries[at]
            deleted += 1
        else:
            assert edit.to_um is not None  # FieldEdit's validator
            entries[at].x_um, entries[at].y_um = edit.to_um
            entries[at].moved = True
    if not entries:
        raise ValueError(
            "the edits leave no field in the list: undo one, or choose again"
        )

    counts = _held_again(proposal, entries, cells)
    positions = tuple(_position(k, entry, counts[k]) for k, entry in enumerate(entries))
    wells = dict.fromkeys([*proposal.uncovered, *(e.well for e in entries)])
    wanted = {well: 0 for well in wells}
    labels = set(proposal.labels)
    for cell in cells:
        if cell.well in wanted and cell.label in labels:
            wanted[cell.well] += 1
    held = {well: 0 for well in wells}
    for position in positions:
        held[position.well] += sum(position.counts.values())
    points = [(p.x_um, p.y_um) for p in positions]
    return proposal.model_copy(
        update={
            "positions": positions,
            "uncovered": {well: wanted[well] - held[well] for well in wells},
            "distance_um": path_length_um(points, range(len(points))),
            "travel_s": None,
            "assumed": (
                *proposal.assumed,
                EDITED_LINE.format(
                    deleted=deleted,
                    # The proposal's fields kept and moved, each once however often
                    # it was nudged; an added field is counted as added.
                    moved=sum(e.moved and e.stop is not None for e in entries),
                    added=added,
                ),
            ),
        }
    )


def field_problems(
    route: RouteResult,
    geometry: Mapping[str, WellGeometry],
    *,
    band_um: float,
    exclude_centre_um: float,
) -> tuple[FieldProblem, ...]:
    """Every pair of fields that overlap, then every field with a corner outside the allowed area (D7).

    The overlaps are ``overlapping_pairs``' (the selector's own rule: touching is no
    overlap), one problem a pair, named by its first field and the other; the allowed
    area is ``route.algorithm.allowed``'s with the band and the excluded centre the
    proposal was chosen with. One matrix for all of it, the route's: the one the
    selector placed and checked the fields with. A field whose well has no geometry is
    not judged: unknown is not outside.

    Raises:
        ValueError: The route's matrix cannot be inverted, or ``band_um`` is negative or
            not finite (``allowed``' refusal).
    """
    positions = route.positions
    shape = route.image_shape_px
    problems = [
        FieldProblem(positions[i].name, "overlap", positions[j].name)
        for i, j in overlapping_pairs(
            [(p.x_um, p.y_um) for p in positions],
            matrix=route.matrix_um_per_px,
            image_shape_px=shape,
        )
    ]
    for position in positions:
        well = geometry.get(position.well)
        if well is None:
            continue
        if not allowed(
            position.x_um,
            position.y_um,
            well,
            matrix=route.matrix_um_per_px,
            image_shape_px=shape,
            exclude_centre_um=exclude_centre_um,
            wall_margin_um=band_um,
        ):
            problems.append(FieldProblem(position.name, "outside", None))
    return tuple(problems)


def _index_of(entries: Sequence[_Entry], name: str) -> int | None:
    for k, entry in enumerate(entries):
        if entry.name == name:
            return k
    return None


def _held_again(
    proposal: RouteResult, entries: Sequence[_Entry], cells: Sequence[Cell]
) -> list[dict[str, int]]:
    """Each entry's counts, held again well by well in the list's order (``route``'s rule)."""
    by_well: dict[str, list[int]] = {}
    for k, entry in enumerate(entries):
        by_well.setdefault(entry.well, []).append(k)
    cells_of: dict[str, list[Cell]] = {well: [] for well in by_well}
    for cell in cells:
        if cell.well in cells_of:
            cells_of[cell.well].append(cell)
    counts: list[dict[str, int]] = [{} for _ in entries]
    for well, indices in by_well.items():
        held = held_counts(
            cells_of[well],
            [(entries[k].x_um, entries[k].y_um) for k in indices],
            labels=proposal.labels,
            matrix=proposal.matrix_um_per_px,
            image_shape_px=proposal.image_shape_px,
        )
        for k, count in zip(indices, held, strict=True):
            counts[k] = count
    return counts


def _position(order: int, entry: _Entry, counts: dict[str, int]) -> RoutePosition:
    if entry.stop is None:
        return RoutePosition(
            order=order,
            well=entry.well,
            name=entry.name,
            x_um=entry.x_um,
            y_um=entry.y_um,
            z_um=None,
            pfs_offset=None,
            counts=counts,
        )
    update: dict[str, object] = {"order": order, "counts": counts}
    if entry.moved:
        update.update(
            x_um=entry.x_um,
            y_um=entry.y_um,
            z_um=None,
            pfs_offset=None,
            offset_from_focus=None,
        )
    return entry.stop.model_copy(update=update)
