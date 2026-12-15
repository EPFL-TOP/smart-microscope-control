"""The rules of the marks (timelapse §3.3, D23, D24, D27): names, the radius, the Z of a field."""

from __future__ import annotations

import pytest

from smc.plugins.slots import ScanFrame
from smc.run import Mark, MosaicField
from smc.ui.marks import (
    MARK_RADIUS_PX,
    field_z_um,
    mark_near,
    new_mark,
    next_mark_name,
)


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
