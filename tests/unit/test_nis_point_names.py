"""The names ``nis-export`` writes into the list: the position in the list, then the route's name (#919).

NIS-Elements splits an acquisition into one file per position, named after ``strName``. The route's
names restart at ``r000`` in every well, so two wells gave two files called ``..._r004`` (HSClass002,
2026-12-02). The list is the one thing that numbers its positions across the wells, and ``nis-export``
is what defines it, so the number is written there. Every expected name is spelled out here, never
taken from the function under test (FM-124).
"""

from __future__ import annotations

import re

import pytest

from smc.plugins.nis_export.plugin import _point_names
from smc.plugins.slots import RoutePosition


def _stops(*names: str) -> tuple[RoutePosition, ...]:
    """Stops in the order given, numbered ``0..n-1`` as the route's own are."""
    return tuple(
        RoutePosition(
            order=order,
            well=name.split("_")[0],
            name=name,
            x_um=float(order),
            y_um=float(order),
            z_um=None,
            pfs_offset=None,
            counts={"single": 1},
        )
        for order, name in enumerate(names)
    )


def test_two_wells_of_three_stops_give_xy001_to_xy006_with_no_repeat() -> None:
    # The route's `k` starts again in the second well: B2_r000 and C2_r000 are both "r000".
    stops = _stops("B2_r000", "B2_r001", "B2_r002", "C2_r000", "C2_r001", "C2_r002")

    names = _point_names(stops)

    assert names == (
        "xy001_B2_r000",
        "xy002_B2_r001",
        "xy003_B2_r002",
        "xy004_C2_r000",
        "xy005_C2_r001",
        "xy006_C2_r002",
    )
    assert len(set(names)) == 6
    # What the downstream loader keys on, the number after "xy", is the list position.
    assert [int(name[2:].split("_")[0]) for name in names] == [1, 2, 3, 4, 5, 6]


def test_the_index_is_the_position_in_the_list_not_the_stop_s_name() -> None:
    names = _point_names(_stops("C9_r007", "A1_r000", "B2_r003"))

    assert names == ("xy001_C9_r007", "xy002_A1_r000", "xy003_B2_r003")


def test_the_index_is_the_position_even_when_the_stops_order_says_otherwise() -> None:
    """``_require_numbered`` makes ``order`` equal the position today; the name must not lean on it.

    A list that holds a subset of a route (a later source of stops) would otherwise restart or
    skip indices, and the loader downstream would meet a gap or a repeat (FM-111).
    """
    second_half = _stops("A1_r000", "A1_r001", "B2_r000", "B2_r001")[2:]
    assert [stop.order for stop in second_half] == [2, 3]

    assert _point_names(second_half) == ("xy001_B2_r000", "xy002_B2_r001")


def test_the_route_s_name_is_kept_inside_the_exported_one() -> None:
    stops = _stops("B03_r000", "E8_r012")

    for stop, name in zip(stops, _point_names(stops), strict=True):
        assert re.fullmatch(r"xy\d{3}_(.+)", name) is not None
        # The well and the stop stay readable, and lead back to the report's name.
        assert name.endswith("_" + stop.name)


def test_a_route_with_one_stop_has_the_index_one() -> None:
    assert _point_names(_stops("A1_r000")) == ("xy001_A1_r000",)


def test_no_stops_give_no_names() -> None:
    assert _point_names(()) == ()


@pytest.mark.parametrize(
    ("count", "first", "last"),
    [
        (6, "xy001_A1_r000", "xy006_A1_r000"),
        (999, "xy001_A1_r000", "xy999_A1_r000"),
        # The width grows with the list, so the names still sort in list order.
        (1000, "xy0001_A1_r000", "xy1000_A1_r000"),
        (100_000, "xy000001_A1_r000", "xy100000_A1_r000"),
    ],
)
def test_the_width_is_three_digits_up_to_999_stops_then_grows(
    count: int, first: str, last: str
) -> None:
    names = _point_names(_stops(*["A1_r000"] * count))

    assert (names[0], names[-1]) == (first, last)
    assert len(set(names)) == count
    assert list(names) == sorted(names)
