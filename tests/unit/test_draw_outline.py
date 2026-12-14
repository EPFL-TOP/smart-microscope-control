"""``smc.data.draw.outline_of``: the well's wall, shrunk by the band the route keeps fields out of (m5 §34.3).

The band's inner edge on the tool's well picture is this polyline, so it must be the very
rule ``WellGeometry.contains(margin_um=)`` applies to a field's corners: a point of the ring
is inside the well shrunk by the band and outside the well shrunk by more.
"""

from __future__ import annotations

import math

import pytest

from smc.data.draw import outline_of
from smc.plugins.slots import WellGeometry

ROUND = WellGeometry(
    well="B3",
    center_um=(12_000.0, -8_000.0),
    size_um=(6_000.0, 6_000.0),
    circular=True,
    rotation_deg=0.0,
)
#: A rectangular well, turned by the plate's 3 degrees, unequal sides.
SQUARE = WellGeometry(
    well="C2",
    center_um=(-4_000.0, 2_500.0),
    size_um=(5_000.0, 3_000.0),
    circular=False,
    rotation_deg=3.0,
)


def test_outline_of_with_no_margin_is_the_wall_as_before() -> None:
    round_wall = outline_of(ROUND)
    # A disc as 128 segments, closed.
    assert len(round_wall) == 129
    assert round_wall[0] == round_wall[-1]
    for x, y in round_wall:
        assert math.hypot(x - 12_000.0, y + 8_000.0) == pytest.approx(3_000.0)
    # The rectangle, turned: four corners, closed.
    square_wall = outline_of(SQUARE)
    assert len(square_wall) == 5
    assert square_wall[0] == square_wall[-1]
    angle = math.radians(3.0)
    expected = [
        (
            -4_000.0 + math.cos(angle) * u - math.sin(angle) * v,
            2_500.0 + math.sin(angle) * u + math.cos(angle) * v,
        )
        for u, v in ((-2_500.0, -1_500.0), (2_500.0, -1_500.0), (2_500.0, 1_500.0))
    ]
    for got, want in zip(square_wall[:3], expected, strict=True):
        assert got == pytest.approx(want)
    # An explicit zero is no margin.
    assert outline_of(ROUND, margin_um=0.0) == round_wall


@pytest.mark.parametrize("well", [ROUND, SQUARE], ids=["round", "square"])
def test_outline_of_with_a_margin_is_the_well_shrunk_round_and_square(
    well: WellGeometry,
) -> None:
    band = 800.0
    ring = outline_of(well, margin_um=band)
    assert ring, "a band of 800 um leaves something of a well of several mm"
    assert ring[0] == ring[-1]
    for x, y in ring:
        # On the well shrunk by the band (the edge counts) and not on one shrunk by more.
        assert well.contains(x, y, margin_um=band - 1e-6)
        assert not well.contains(x, y, margin_um=band + 1.0)
    # The ring is smaller than the wall, all the way round.
    wall = outline_of(well)
    ring_reach = max(
        math.hypot(x - well.center_um[0], y - well.center_um[1]) for x, y in ring
    )
    wall_reach = max(
        math.hypot(x - well.center_um[0], y - well.center_um[1]) for x, y in wall
    )
    assert ring_reach < wall_reach


def test_a_margin_at_or_beyond_the_half_size_leaves_nothing() -> None:
    assert outline_of(ROUND, margin_um=3_000.0) == []
    assert outline_of(ROUND, margin_um=4_000.0) == []
    # The rectangle is gone when its shorter half-size is: 1500 um here.
    assert outline_of(SQUARE, margin_um=1_500.0) == []
    assert outline_of(SQUARE, margin_um=1_499.0) != []


@pytest.mark.parametrize("margin", [-1.0, math.nan, math.inf])
def test_a_margin_that_is_negative_or_not_finite_is_refused(margin: float) -> None:
    with pytest.raises(ValueError, match="margin_um"):
        outline_of(ROUND, margin_um=margin)
