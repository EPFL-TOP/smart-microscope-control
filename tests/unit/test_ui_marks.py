"""The rules of the marks (timelapse §3.3, D23, D24, D27): names, the radius, the Z of a field."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from smc.data.draw import Canvas
from smc.plugins.slots import ScanFrame, WellObject
from smc.run import Mark, MosaicField
from smc.ui.field_editor import EDIT_KEYS
from smc.ui.marks import (
    FIRST_STEP,
    MARK_KEYS,
    MARK_RADIUS_PX,
    NO_MARK_TO_VISIT,
    adopt_proposals,
    drive_end_words,
    field_z_um,
    mark_near,
    mark_standing_line,
    neighbour,
    new_mark,
    next_mark_name,
    thumbnail,
)
from smc.ui.plate_drawing import MapFlips
from smc.ui.well_mosaic import drawn_point, picture_point


def _mark(name: str, x_um: float = 0.0, y_um: float = 0.0) -> Mark:
    well = name.rpartition("_")[0]
    return Mark(name=name, well=well, x_um=x_um, y_um=y_um, z_um=0.0, field="f")


def _frame(name: str, z_um: float | None, *, well: str = "B2") -> ScanFrame:
    return ScanFrame(
        well=well,
        index=0,
        name=name,
        file=f"scan/t/{well}/{name}.tif",
        x_um=0.0,
        y_um=0.0,
        z_um=z_um,
        focus="none",
        pfs_offset=None,
        t_s=0.0,
    )


def _field(name: str) -> MosaicField:
    return MosaicField(name=name, x_um=0.0, y_um=0.0, file="")


def test_the_next_name_is_one_more_than_the_largest_given_in_the_well() -> None:
    assert next_mark_name("B2", {}) == "B2_1"
    assert next_mark_name("B2", {"B2": 3, "C4": 9}) == "B2_4"
    # Another well's numbers are its own.
    assert next_mark_name("C4", {"B2": 3}) == "C4_1"
    assert next_mark_name("C4", {"B2": 3, "C4": 9}) == "C4_10"


def test_a_tap_within_the_radius_is_on_the_mark_and_outside_is_not() -> None:
    # The radius is 12 screen pixels; on a picture drawn at 2.5 um a screen pixel it is 30 um.
    assert MARK_RADIUS_PX == 12
    um_per_screen_px = 2.5
    radius_um = MARK_RADIUS_PX * um_per_screen_px
    marks = [_mark("B2_1", 1000.0, 2000.0)]
    at_11 = mark_near(marks, "B2", 1000.0 + 11 * um_per_screen_px, 2000.0, radius_um)
    at_13 = mark_near(marks, "B2", 1000.0, 2000.0 - 13 * um_per_screen_px, radius_um)
    assert at_11 == marks[0]
    assert at_13 is None


def test_the_nearest_mark_of_the_well_is_the_one_tapped() -> None:
    marks = [
        _mark("B2_1", 0.0, 0.0),
        _mark("B2_2", 20.0, 0.0),
        # Another well's mark at the very point: never the one a tap on B2's mosaic means.
        _mark("C3_1", 14.0, 0.0),
    ]
    near = mark_near(marks, "B2", 14.0, 0.0, 30.0)
    assert near is not None
    assert near.name == "B2_2"
    near = mark_near(marks, "B2", 6.0, 0.0, 30.0)
    assert near is not None
    assert near.name == "B2_1"
    assert mark_near(marks, "D5", 14.0, 0.0, 30.0) is None


def test_a_mark_takes_the_z_of_the_field_it_lies_in() -> None:
    frames = [
        _frame("B2_0000", 101.5),
        _frame("B2_0001", -7.25),
        _frame("B2_0002", 3.0),
        # A resumed scan imaged B2_0001 again: its later frame is the one drawn.
        _frame("B2_0001", -8.5),
    ]
    mark = new_mark(
        "B2",
        120.0,
        -40.0,
        field=_field("B2_0001"),
        frames=frames,
        given={"B2": 2},
    )
    assert mark == Mark(
        name="B2_3", well="B2", x_um=120.0, y_um=-40.0, z_um=-8.5, field="B2_0001"
    )
    assert field_z_um(frames, "B2_0000") == 101.5
    assert field_z_um(frames, "B2_0002") == 3.0


@pytest.mark.parametrize(
    ("field", "frames"),
    [
        # Off every field of the mosaic.
        (None, [_frame("B2_0000", 1.0)]),
        # On a field whose frame the scan read no Z for (no focus stage).
        (_field("B2_0000"), [_frame("B2_0000", None)]),
        # On a field the scan's record does not hold (a record from another scan).
        (_field("B2_0007"), [_frame("B2_0000", 1.0)]),
    ],
)
def test_a_point_off_every_field_or_on_a_frame_with_no_z_is_not_marked(
    field: MosaicField | None, frames: list[ScanFrame]
) -> None:
    assert new_mark("B2", 0.0, 0.0, field=field, frames=frames, given={}) is None


def test_the_cap_on_marks_is_the_time_lapses_cap_on_positions() -> None:
    # The marks cannot be edited once the question is answered, so the screen that places them
    # stops at what the plugin takes (#861): a number copied here is pinned to the plugin's.
    from smc.plugins.timelapse.plan import TimelapseParams
    from smc.ui.marks import MAX_MARKS, TOO_MANY_MARKS

    limit = next(
        meta.max_length
        for meta in TimelapseParams.model_fields["positions"].metadata
        if hasattr(meta, "max_length")
    )
    assert limit == MAX_MARKS
    assert TOO_MANY_MARKS.format(n=MAX_MARKS).startswith(f"{limit} marks")


# --- the proposals of well-objects become marks (timelapse §4.4 D47) -----------------------


def _object(well: str, x_um: float, y_um: float) -> WellObject:
    return WellObject(well=well, x_um=x_um, y_um=y_um, diameter_um=400.0, depth=0.8)


def _everywhere(field: MosaicField | None = None):  # type: ignore[no-untyped-def]
    found = field or _field("B2_0000")
    return lambda _well, _x, _y: found


FRAMES = [_frame("B2_0000", 12.5), _frame("B3_0000", -3.0, well="B3")]


def test_a_proposal_becomes_an_unticked_proposed_mark_with_its_fields_z() -> None:
    marks, counts = adopt_proposals(
        (),
        {},
        [_object("B2", 100.0, 200.0), _object("B3", -50.0, 80.0)],
        frames=FRAMES,
        fields=lambda well, _x, _y: _field(f"{well}_0000"),
        merge_um=700.0,
    )

    assert [m.name for m in marks] == ["B2_1", "B3_1"]
    first, second = marks
    assert (first.x_um, first.y_um, first.z_um, first.field) == (
        100.0,
        200.0,
        12.5,
        "B2_0000",
    )
    assert second.z_um == -3.0
    assert all(m.proposed and not m.ticked for m in marks)
    assert counts == {"added": 2, "dropped": 0, "near": 0, "off_field": 0}


def test_new_proposals_drop_the_old_unticked_ones_and_keep_ticked_and_placed_marks() -> (
    None
):
    placed = _mark("B2_1", 0.0, 0.0)  # a click's: ticked, not proposed
    ticked = _mark("B2_2", 3000.0, 0.0).model_copy(update={"proposed": True})
    waiting = _mark("B2_3", -3000.0, 0.0).model_copy(
        update={"proposed": True, "ticked": False}
    )
    unticked_placed = _mark("B2_4", 0.0, 3000.0).model_copy(update={"ticked": False})

    marks, counts = adopt_proposals(
        (placed, ticked, waiting, unticked_placed),
        {"B2": 4},
        [_object("B2", -3000.0, 0.0), _object("B2", 0.0, -3000.0)],
        frames=FRAMES,
        fields=_everywhere(),
        merge_um=700.0,
    )

    names = [m.name for m in marks]
    # The operator's four stay; the old waiting proposal B2_3 is gone, and the object at its
    # place is proposed again under a new name (a name never designates two places).
    assert names[:3] == ["B2_1", "B2_2", "B2_4"]
    assert "B2_3" not in names
    assert names[3:] == ["B2_5", "B2_6"]
    assert counts["dropped"] == 1
    assert counts["added"] == 2
    assert marks[0] == placed
    assert marks[1] == ticked
    assert marks[2] == unticked_placed


def test_a_proposal_within_merge_um_of_a_kept_mark_is_not_added() -> None:
    placed = _mark("B2_1", 0.0, 0.0)
    marks, counts = adopt_proposals(
        (placed,),
        {"B2": 1},
        [
            _object("B2", 300.0, 400.0),  # 500 um from the placed mark: within 700
            _object("B2", 1000.0, 0.0),  # 1000 um: apart
            _object("B2", 1200.0, 0.0),  # 200 um from the proposal just added
            _object("B3", 100.0, 0.0),  # another well's mark is no neighbour
        ],
        frames=FRAMES,
        fields=lambda well, _x, _y: _field(f"{well}_0000"),
        merge_um=700.0,
    )

    assert [(m.well, m.x_um) for m in marks] == [
        ("B2", 0.0),
        ("B2", 1000.0),
        ("B3", 100.0),
    ]
    assert counts["near"] == 2
    assert counts["added"] == 2


def test_a_proposal_off_every_field_or_on_a_frame_with_no_z_is_not_added() -> None:
    nowhere = lambda _w, _x, _y: None  # noqa: E731
    marks, counts = adopt_proposals(
        (), {}, [_object("B2", 0.0, 0.0)], frames=FRAMES, fields=nowhere, merge_um=700.0
    )
    assert marks == ()
    assert counts["off_field"] == 1

    no_z = [_frame("B2_0000", None)]
    marks, counts = adopt_proposals(
        (),
        {},
        [_object("B2", 0.0, 0.0)],
        frames=no_z,
        fields=_everywhere(),
        merge_um=700.0,
    )
    assert marks == ()
    assert counts["off_field"] == 1


def test_a_proposal_on_a_frame_whose_focus_was_unlocked_is_left_out_but_a_click_keeps_its_z() -> (
    None
):
    # FM-154: on an `unlocked` frame the autofocus was searching, so the Z is wherever the search
    # had got to; `cells` and `route` skip such a frame. A proposal is the program's and is not
    # placed on it, a click is a person's choice at the mosaic and keeps the Z it always had.
    unlocked = _frame("B2_0000", -950.0).model_copy(update={"focus": "unlocked"})
    marks, counts = adopt_proposals(
        (),
        {},
        [_object("B2", 0.0, 0.0)],
        frames=[unlocked],
        fields=_everywhere(),
        merge_um=700.0,
    )
    assert marks == ()
    assert counts["off_field"] == 1
    assert field_z_um([unlocked], "B2_0000") == -950.0
    assert field_z_um([unlocked], "B2_0000", skip_unlocked=True) is None
    # The frame beside it, locked, is taken as before.
    locked = _frame("B2_0001", 12.5).model_copy(update={"focus": "locked"})
    assert field_z_um([unlocked, locked], "B2_0001", skip_unlocked=True) == 12.5


def test_a_proposal_takes_the_z_a_click_at_the_same_point_would() -> None:
    # D24: one field rule and one Z rule, so that a proposed mark is where a clicked one is.
    field = _field("B2_0000")
    clicked = new_mark("B2", 10.0, 20.0, field=field, frames=FRAMES, given={})
    proposed, _ = adopt_proposals(
        (),
        {},
        [_object("B2", 10.0, 20.0)],
        frames=FRAMES,
        fields=_everywhere(field),
        merge_um=700.0,
    )
    assert clicked is not None
    assert (proposed[0].z_um, proposed[0].field) == (clicked.z_um, clicked.field)


# --- Next and Previous (D52) -----------------------------------------------------------------


def test_next_and_previous_start_at_the_first_and_stop_at_the_ends() -> None:
    order = ["B2_1", "B2_2", "B3_1"]
    # Nothing current, or a current mark that is gone: the first, whichever button.
    assert neighbour(order, None, 1) == "B2_1"
    assert neighbour(order, None, -1) == "B2_1"
    assert neighbour(order, "B9_9", 1) == "B2_1"
    assert neighbour(order, "B2_1", 1) == "B2_2"
    assert neighbour(order, "B2_2", 1) == "B3_1"
    assert neighbour(order, "B3_1", -1) == "B2_2"
    # No wrapping: past an end there is no mark, and an empty list has none at all.
    assert neighbour(order, "B3_1", 1) is None
    assert neighbour(order, "B2_1", -1) is None
    assert neighbour([], None, 1) is None
    assert neighbour(["B2_1"], "B2_1", 1) is None


# --- the keys and the one status line (timelapse §4.6) ---------------------------------------


def test_the_marks_keys_are_next_previous_keep_drop_and_leave_with_no_space_or_enter() -> (
    None
):
    assert dict(MARK_KEYS) == {
        "n": "next",
        "PageDown": "next",
        "p": "previous",
        "PageUp": "previous",
        "k": "keep",
        "d": "drop",
        "Delete": "drop",
        "Escape": "leave",
    }
    # A focused button takes both (D66, m5 §36 D9); letters are sent in lower case.
    assert " " not in MARK_KEYS
    assert "Enter" not in MARK_KEYS
    assert all(len(key) > 1 or key == key.lower() for key in MARK_KEYS)
    # The keys the editor also has mean the same there.
    assert {EDIT_KEYS[key] for key in ("n", "PageDown")} == {"next"}
    assert {EDIT_KEYS[key] for key in ("p", "PageUp")} == {"previous"}
    assert {EDIT_KEYS[key] for key in ("d", "Delete")} == {"delete"}


def test_the_standing_line_says_the_current_mark_the_first_step_or_that_none_exists() -> (
    None
):
    marks = [
        _mark("B3_1"),
        _mark("B2_2").model_copy(update={"ticked": False}),
        _mark("B2_1"),
    ]
    marks[0] = marks[0].model_copy(update={"well": "B3"})

    # D51: the plate's order and then the mark's number, whatever the list's order.
    assert mark_standing_line(marks, "B2_1") == "B2_1: 1 of 3, to image"
    assert mark_standing_line(marks, "B2_2") == "B2_2: 2 of 3, not to image"
    assert mark_standing_line(marks, "B3_1") == "B3_1: 3 of 3, to image"
    assert mark_standing_line(marks, None) == FIRST_STEP
    # A current mark that another tab removed is none.
    assert mark_standing_line(marks, "B9_9") == FIRST_STEP
    assert mark_standing_line([], None) == NO_MARK_TO_VISIT
    assert mark_standing_line([], "B2_1") == NO_MARK_TO_VISIT


@pytest.mark.parametrize(
    ("facts", "line"),
    [
        ({}, "press N to go to the first object"),
        ({"running": "goto-point", "going_to": "B2_1"}, "Still going to B2_1"),
        ({"running": "goto-point"}, "Still going to the mark"),
        ({"running": "goto-point", "halted": True}, "Still going to the mark"),
        ({"halted": True}, "press Resume, then N to go to the first object"),
        (
            {"halted": True, "running": "live"},
            "press Resume, then N to go to the first object",
        ),
        (
            {"halted": True, "connected": False},
            "press Resume, then N to go to the first object",
        ),
        (
            {"connected": False},
            "press Connect the stand, then N to go to the first object",
        ),
        ({"running": "live"}, "press End Live, then N to go to the first object"),
        ({"running": "scan"}, "scan is running: press N when it ends"),
    ],
    ids=[
        "idle",
        "a-drive",
        "a-drive-of-another-tab",
        "a-drive-being-stopped",
        "halted",
        "halted-and-live",
        "halted-and-closed",
        "closed",
        "live",
        "another-activity",
    ],
)
def test_the_standing_line_says_what_comes_before_n(
    facts: dict[str, Any], line: str
) -> None:
    # The press of N is refused in each of these but the first (timelapse §4.8 D81, #1185).
    assert mark_standing_line([_mark("B2_1")], None, **facts) == line
    # A current mark that another tab removed is none: the same line.
    assert mark_standing_line([_mark("B2_1")], "B9_9", **facts) == line


def test_the_standing_line_with_no_mark_sends_no_click_where_there_is_no_mosaic() -> (
    None
):
    # The mosaic is not shown during Live, and a click is refused while anything else runs.
    assert mark_standing_line([], None, running="live") == (
        "no object to go to yet: press End Live, then click the mosaic to add one"
    )
    assert mark_standing_line([], None, running="scan") == (
        "no object to go to yet: scan is running"
    )
    assert mark_standing_line([], None, running="goto-point") == (
        "no object to go to yet: goto-point is running"
    )
    # A halted or closed stand can still be marked: the click is the mosaic's, not the stage's.
    assert mark_standing_line([], None, halted=True) == NO_MARK_TO_VISIT
    assert mark_standing_line([], None, connected=False) == NO_MARK_TO_VISIT


@pytest.mark.parametrize(
    "facts",
    [
        {},
        {"running": "goto-point", "going_to": "B2_1"},
        {"halted": True},
        {"connected": False},
        {"running": "live"},
        {"running": "scan"},
    ],
    ids=["idle", "a-drive", "halted", "closed", "live", "another-activity"],
)
def test_a_current_mark_reads_the_same_whatever_the_stand_does(
    facts: dict[str, Any],
) -> None:
    assert mark_standing_line([_mark("B2_1")], "B2_1", **facts) == (
        "B2_1: 1 of 1, to image"
    )


def test_a_drive_that_ends_done_says_nothing_and_one_that_does_not_says_the_mark_was_not_reached() -> (
    None
):
    title = "Go to a mark"

    def words(outcome: str | None) -> str:
        return drive_end_words("B2_1", outcome, title=title)

    assert words(None) == ""
    assert words("") == ""
    # The `assumed:` tail of a done drive stays in the record and the log (D69).
    assert words("Go to a mark done in 1.2 s; assumed: the autofocus was off") == ""
    assert words("Go to a mark done in 0.3 s") == ""
    assert words("Go to a mark failed: X is outside the soft limits") == (
        "B2_1 was not reached: X is outside the soft limits"
    )
    assert words("Go to a mark stopped by STOP") == (
        "B2_1 was not reached: stopped by STOP"
    )
    assert words("Go to a mark stopped") == "B2_1 was not reached: stopped"


def test_a_drive_that_ran_but_was_not_recorded_is_not_said_as_not_reached() -> None:
    # The record could not be written (FM-24): the stage moved all the same.
    outcome = "Go to a mark ran, but its record could not be written: run.json is held"

    said = drive_end_words("B2_1", outcome, title="Go to a mark")

    assert said == "B2_1: ran, but its record could not be written: run.json is held"
    assert "not reached" not in said


def test_another_activitys_outcome_says_nothing_of_the_drive() -> None:
    # A Live started right after the drive ended and ended before the next tick.
    assert drive_end_words("B2_1", "Live ended", title="Go to a mark") == ""
    assert drive_end_words("B2_1", "Snap done in 0.1 s", title="Go to a mark") == ""


# --- the card's crop (D53) -------------------------------------------------------------------

#: 10 um a pixel on a 400 x 300 pixel picture whose top left corner is at (-2000, 1500) um.
CANVAS = Canvas(
    x_min_um=-2000.0, y_max_um=1500.0, um_per_px=10.0, width_px=400, height_px=300
)


def _picture() -> np.ndarray:
    grey = np.full((300, 400), 50, dtype=np.uint8)
    return grey


@pytest.mark.parametrize("flip_x", [False, True])
@pytest.mark.parametrize("flip_y", [False, True])
def test_the_thumbnail_is_centred_on_the_mark_under_each_flip_and_black_past_the_picture(
    flip_x: bool, flip_y: bool
) -> None:
    flips = MapFlips(x=flip_x, y=flip_y)
    x_um, y_um = 300.0, -200.0
    row, col = drawn_point(CANVAS, flips, x_um, y_um)
    grey = _picture()
    # A bright 9 x 9 spot where the drawn picture holds the mark.
    grey[int(row) - 4 : int(row) + 5, int(col) - 4 : int(col) + 5] = 250

    crop = thumbnail(grey, CANVAS, flips, x_um, y_um, side_um=1000.0, out_px=50)

    assert crop.shape == (50, 50)
    assert crop.dtype == np.uint8
    # The spot is in the middle of the card, whatever the flips.
    ys, xs = np.nonzero(crop >= 150)
    assert abs(ys.mean() - 24.5) <= 1.5
    assert abs(xs.mean() - 24.5) <= 1.5
    # Inside the picture the card is the picture's grey: nothing black.
    assert crop.min() >= 40

    # A mark 10 pixels in from the drawn picture's top left corner (whichever stage point the
    # flips put there): the card's first 40 of 100 source pixels, 20 of its 50, are past the
    # picture's edge, above and to the left, and black; the rest is the picture's.
    corner_x, corner_y = picture_point(CANVAS, flips, 10 * 10.0, 10 * 10.0)
    edge = thumbnail(
        _picture(), CANVAS, flips, corner_x, corner_y, side_um=1000.0, out_px=50
    )
    assert (edge[:20, :] == 0).all()
    assert (edge[:, :20] == 0).all()
    assert (edge[20:, 20:] == 50).all()


def test_the_thumbnail_refuses_a_side_or_size_that_is_not_positive() -> None:
    for side, size in ((0.0, 50), (-5.0, 50), (100.0, 0)):
        with pytest.raises(ValueError, match="thumbnail"):
            thumbnail(
                _picture(), CANVAS, MapFlips(), 0.0, 0.0, side_um=side, out_px=size
            )
