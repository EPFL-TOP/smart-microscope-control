"""The list as a function of the proposal and the hand edits (m5 §36.2 D3, D7).

Pure: a proposal built here, cells placed by hand, edits in the stops' frame.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from smc.plugins.fields_edit.algorithm import (
    EDITED_LINE,
    FieldProblem,
    added_name,
    edited_route,
    field_problems,
)
from smc.plugins.geometry import Matrix2
from smc.plugins.slots import Cell, RoutePosition, RouteResult, WellGeometry
from smc.run import FieldEdit

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
#: 1 um a pixel, +Y up: a frame of 100 x 60 um.
UPRIGHT: Matrix2 = ((1.0, 0.0), (0.0, -1.0))
FRAME = (60, 100)  # (height, width)


def _stop(order: int, name: str, x: float, y: float, well: str = "B2") -> RoutePosition:
    return RoutePosition(
        order=order,
        well=well,
        name=name,
        x_um=x,
        y_um=y,
        z_um=12.5,
        pfs_offset=3000.0,
        counts={"single": 0},
    )


def _proposal(
    *stops: RoutePosition,
    matrix: Matrix2 = UPRIGHT,
    uncovered: dict[str, int] | None = None,
) -> RouteResult:
    return RouteResult(
        objective="40x",
        matrix_um_per_px=matrix,
        image_shape_px=FRAME,
        fov_um=(100.0, 60.0),
        labels=("single",),
        positions=stops,
        uncovered=uncovered if uncovered is not None else {"B2": 0},
        distance_um=0.0,
        travel_s=1.5,
        assumed=("the selector's line",),
    )


def _three() -> RouteResult:
    return _proposal(
        _stop(0, "B2_r000", 0.0, 0.0),
        _stop(1, "B2_r001", 500.0, 0.0),
        _stop(2, "B2_r002", 1000.0, 0.0),
    )


def _cell(x: float, y: float, well: str = "B2", label: str = "single") -> Cell:
    return Cell(
        well=well, x_um=x, y_um=y, label=label, score=0.9, frame=0, box_px=(0, 0, 1, 1)
    )


def _delete(name: str, at: tuple[float, float] = (0.0, 0.0)) -> FieldEdit:
    return FieldEdit(kind="delete", name=name, well="B2", utc=T0, from_um=at)


def _move(name: str, to: tuple[float, float]) -> FieldEdit:
    return FieldEdit(
        kind="move", name=name, well="B2", utc=T0, from_um=(0.0, 0.0), to_um=to
    )


def _add(name: str, to: tuple[float, float], after: str | None = None) -> FieldEdit:
    return FieldEdit(kind="add", name=name, well="B2", utc=T0, to_um=to, after=after)


def test_no_edit_returns_the_proposal_as_it_is() -> None:
    proposal = _three()
    assert edited_route(proposal, (), cells=[_cell(0.0, 0.0)]) is proposal


def test_a_deleted_field_leaves_the_list_and_the_order_is_renumbered() -> None:
    route = edited_route(_three(), [_delete("B2_r001")], cells=[])

    assert [p.name for p in route.positions] == ["B2_r000", "B2_r002"]
    assert [p.order for p in route.positions] == [0, 1]
    assert route.distance_um == pytest.approx(1000.0)
    assert route.travel_s is None
    assert route.assumed == (
        "the selector's line",
        EDITED_LINE.format(deleted=1, moved=0, added=0),
    )


def test_a_moved_field_keeps_its_name_and_place_and_drops_its_z() -> None:
    route = edited_route(_three(), [_move("B2_r001", (510.0, -5.0))], cells=[])

    moved = route.positions[1]
    assert (moved.name, moved.order, moved.well) == ("B2_r001", 1, "B2")
    assert (moved.x_um, moved.y_um) == (510.0, -5.0)
    assert moved.z_um is None
    assert moved.pfs_offset is None
    assert moved.offset_from_focus is None
    # The fields not moved keep their Z.
    assert route.positions[0].z_um == 12.5
    # Moved twice is one field moved.
    twice = edited_route(
        _three(),
        [_move("B2_r001", (510.0, 0.0)), _move("B2_r001", (520.0, 0.0))],
        cells=[],
    )
    assert twice.positions[1].x_um == 520.0
    assert twice.assumed[-1] == EDITED_LINE.format(deleted=0, moved=1, added=0)


def test_an_added_field_follows_its_after_or_ends_the_list() -> None:
    route = edited_route(
        _three(),
        [
            _add("B2_a001", (250.0, 0.0), after="B2_r000"),
            _add("B2_a002", (2000.0, 0.0)),
            # Its `after` was deleted: the end of the list.
            _delete("B2_r002"),
            _add("B2_a003", (3000.0, 0.0), after="B2_r002"),
        ],
        cells=[],
    )

    assert [p.name for p in route.positions] == [
        "B2_r000",
        "B2_a001",
        "B2_r001",
        "B2_a002",
        "B2_a003",
    ]
    assert [p.order for p in route.positions] == [0, 1, 2, 3, 4]
    added = route.positions[1]
    assert (added.x_um, added.y_um, added.z_um, added.pfs_offset) == (
        250.0,
        0.0,
        None,
        None,
    )
    assert route.assumed[-1] == EDITED_LINE.format(deleted=1, moved=0, added=3)


def test_a_cell_is_held_again_by_the_field_moved_over_it() -> None:
    proposal = _proposal(
        _stop(0, "B2_r000", 0.0, 0.0),
        _stop(1, "B2_r001", 500.0, 0.0),
        uncovered={"B2": 1, "B3": 4},
    )
    cells = [
        _cell(0.0, 0.0),  # held by r000 where it stands
        _cell(500.0, 0.0),  # held by r001 before its move
        _cell(5000.0, 0.0),  # held by nobody
        _cell(0.0, 0.0, label="doublet"),  # not a wanted label
        _cell(0.0, 0.0, well="B3"),  # another well's
    ]
    # r001 moves onto r000: the cell at (0, 0) is held by the first in the list, r000,
    # and the one at (500, 0) by nobody any more.
    route = edited_route(proposal, [_move("B2_r001", (10.0, 0.0))], cells=cells)

    assert route.positions[0].counts == {"single": 1}
    assert route.positions[1].counts == {"single": 0}
    assert route.uncovered == {"B2": 2, "B3": 1}
    # An untouched list keeps the proposal's counts and uncovered.
    assert edited_route(proposal, (), cells=cells).uncovered == {"B2": 1, "B3": 4}


def test_an_edit_of_a_field_not_in_the_list_is_refused_with_its_name() -> None:
    with pytest.raises(ValueError, match="B2_r009"):
        edited_route(_three(), [_delete("B2_r009")], cells=[])
    with pytest.raises(ValueError, match="move of B2_r001"):
        edited_route(
            _three(), [_delete("B2_r001"), _move("B2_r001", (0.0, 0.0))], cells=[]
        )
    with pytest.raises(ValueError, match="B2_r000 cannot be added"):
        edited_route(_three(), [_add("B2_r000", (0.0, 0.0))], cells=[])
    # A deleted field's name stays taken.
    with pytest.raises(ValueError, match="B2_r001 cannot be added"):
        edited_route(
            _three(), [_delete("B2_r001"), _add("B2_r001", (0.0, 0.0))], cells=[]
        )


def test_edits_that_leave_no_field_are_refused() -> None:
    with pytest.raises(ValueError, match="no field"):
        edited_route(
            _three(),
            [_delete("B2_r000"), _delete("B2_r001"), _delete("B2_r002")],
            cells=[],
        )


def test_an_added_name_is_never_given_twice_an_undone_add_included() -> None:
    assert added_name("B2", {}) == "B2_a001"
    # B2_a001 and B2_a002 were given, the second undone: the next is the third.
    assert added_name("B2", {"B2": 2, "C3": 7}) == "B2_a003"
    assert added_name("C3", {"B2": 2, "C3": 7}) == "C3_a008"


def _well(circular: bool = False) -> WellGeometry:
    return WellGeometry(
        well="B2",
        center_um=(0.0, 0.0),
        size_um=(2000.0, 2000.0),
        circular=circular,
        rotation_deg=0.0,
    )


@pytest.mark.parametrize(
    "matrix",
    [
        UPRIGHT,
        # Turned by 90 degrees: the frame's width runs along stage Y.
        ((0.0, 1.0), (1.0, 0.0)),
        # Mirrored: +Y down.
        ((1.0, 0.0), (0.0, 1.0)),
    ],
)
def test_field_problems_name_every_overlap_and_every_field_out_with_a_mirrored_matrix(
    matrix: Matrix2,
) -> None:
    turned = matrix[0][0] == 0.0
    step = (0.0, 36.0) if turned else (60.0, 0.0)  # 0.6 of the frame's width
    route = _proposal(
        _stop(0, "B2_r000", 0.0, 0.0),
        _stop(1, "B2_r001", step[0], step[1]),
        _stop(2, "B2_r002", 2 * step[0], 2 * step[1]),
        # Its corners reach past the wall at x = +1000.
        _stop(3, "B2_r003", 980.0, 500.0),
        _stop(4, "B2_r004", -500.0, -500.0),
        matrix=matrix,
    )
    if turned:
        # The turned frame is 60 um wide along X, 100 um along Y: 0.6 of 60 is 36.
        route = route.model_copy(
            update={
                "positions": (
                    _stop(0, "B2_r000", 0.0, 0.0),
                    _stop(1, "B2_r001", 0.0, 60.0),
                    _stop(2, "B2_r002", 0.0, 120.0),
                    _stop(3, "B2_r003", 980.0, 500.0),
                    _stop(4, "B2_r004", -500.0, -500.0),
                )
            }
        )

    problems = field_problems(
        route, {"B2": _well()}, band_um=0.0, exclude_centre_um=0.0
    )

    assert problems == (
        FieldProblem("B2_r000", "overlap", "B2_r001"),
        FieldProblem("B2_r001", "overlap", "B2_r002"),
        FieldProblem("B2_r003", "outside", None),
    )
    # The band of the proposal's params: 600 um from the wall takes r004's corners too.
    banded = field_problems(
        route, {"B2": _well()}, band_um=600.0, exclude_centre_um=0.0
    )
    assert FieldProblem("B2_r004", "outside", None) in banded
    # The excluded centre takes r000 to r002.
    centred = field_problems(
        route, {"B2": _well()}, band_um=0.0, exclude_centre_um=200.0
    )
    assert {p.name for p in centred if p.kind == "outside"} == {
        "B2_r000",
        "B2_r001",
        "B2_r002",
        "B2_r003",
    }
    # A well with no geometry is not judged.
    assert all(
        p.kind == "overlap"
        for p in field_problems(route, {}, band_um=0.0, exclude_centre_um=0.0)
    )
