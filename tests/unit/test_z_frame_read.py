"""``read_z_frame``: the layer reads a focus's frame by property name (m4 §15.2 D3).

On a stub core, so that each answer a device may give is pinned: no ``Frame``,
``absolute``, a value the layer does not know, a read that raises, and an origin
that is absent, failing, not finite, or a str (FakeCore's) as well as a float
(unicore's).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, cast

import pytest

from smc.hardware.backends.mm import (
    Z_FRAME_ADVICE_PROPERTY,
    Z_FRAME_PROPERTY,
    Z_ORIGIN_PROPERTY,
    read_z_frame,
)
from smc.hardware.safety import ZFrame

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

ADVICE = "Make one objective turn with nothing on the stage, then start smc again."


class StubCore:
    """``hasProperty`` and ``getProperty`` of one device, from a dict; an exception value raises."""

    def __init__(self, props: dict[str, object]) -> None:
        self.props = props

    def hasProperty(self, label: str, name: str) -> bool:  # noqa: N802 - MMCore's name
        assert label == "Focus"
        return name in self.props

    def getProperty(self, label: str, name: str) -> object:  # noqa: N802 - MMCore's name
        assert label == "Focus"
        value = self.props[name]
        if isinstance(value, BaseException):
            raise value
        return value


def _read(props: dict[str, object]) -> ZFrame | None:
    return read_z_frame(cast("CMMCorePlus", StubCore(props)), "Focus")


def test_a_focus_without_a_frame_property_declares_none() -> None:
    assert _read({}) is None
    assert _read({Z_ORIGIN_PROPERTY: 6251.949}) is None


@pytest.mark.parametrize("origin", ["6251.949", 6251.949])
def test_an_absolute_frame_carries_its_origin_and_advice(origin: object) -> None:
    frame = _read(
        {
            Z_FRAME_PROPERTY: "absolute",
            Z_ORIGIN_PROPERTY: origin,
            Z_FRAME_ADVICE_PROPERTY: ADVICE,
        }
    )
    assert frame is not None
    assert frame.absolute is True
    assert frame.origin_um == 6251.949
    assert frame.cause == ""
    assert frame.advice == ADVICE


def test_an_unknown_frame_value_is_in_doubt() -> None:
    frame = _read({Z_FRAME_PROPERTY: "absolut", Z_ORIGIN_PROPERTY: 6251.949})
    assert frame is not None
    assert frame.absolute is False
    assert frame.cause == "Focus reports Frame = 'absolut'"
    in_doubt = _read({Z_FRAME_PROPERTY: "in doubt", Z_ORIGIN_PROPERTY: "0.0000"})
    assert in_doubt is not None
    assert in_doubt.absolute is False
    assert in_doubt.origin_um == 0.0
    assert in_doubt.cause == "Focus reports Frame = 'in doubt'"


def test_a_frame_read_that_raises_is_in_doubt_with_the_cause() -> None:
    frame = _read(
        {
            Z_FRAME_PROPERTY: RuntimeError("MTBFocus: GetMeasurementOrigin raised"),
            Z_FRAME_ADVICE_PROPERTY: ADVICE,
        }
    )
    assert frame is not None
    assert frame.absolute is False
    assert frame.cause == (
        "Focus: its frame could not be read: RuntimeError: MTBFocus: "
        "GetMeasurementOrigin raised"
    )
    assert frame.advice == ADVICE


@pytest.mark.parametrize(
    "origin", [None, RuntimeError("no origin"), math.nan, "inf", "-inf", "not a number"]
)
def test_an_origin_absent_failing_or_not_finite_is_none(origin: object) -> None:
    props: dict[str, object] = {Z_FRAME_PROPERTY: "absolute"}
    if origin is not None:
        props[Z_ORIGIN_PROPERTY] = origin
    frame = _read(props)
    assert frame is not None
    assert frame.absolute is True
    assert frame.origin_um is None


def test_an_advice_that_fails_is_empty() -> None:
    frame = _read(
        {Z_FRAME_PROPERTY: "in doubt", Z_FRAME_ADVICE_PROPERTY: OSError("gone")}
    )
    assert frame is not None
    assert frame.advice == ""
    absent = _read({Z_FRAME_PROPERTY: "in doubt"})
    assert absent is not None
    assert absent.advice == ""
