"""The route slot: the fields to visit, in order, to image the cells that matter (m3 §3.5)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import useq
from pydantic import (
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from smc.plugins.api import PluginResult
from smc.plugins.geometry import Matrix2
from smc.plugins.slots.base import SlotValue

__all__ = [
    "AlgorithmUse",
    "OffsetFromFocus",
    "RoutePosition",
    "RouteResult",
    "measures_text",
    "score_text",
]


def score_text(score: float) -> str:
    """A selector's score as the page, the report and the drawing write it: three significant digits.

    The rule is ``smc.data.draw.label_of``'s, so that the number on the map's hover
    and in the report's titles is the number printed beside a stop in the drawing
    (m5 §21, D9; a test pins the two together). A score of ``0.0`` is ``0``: it is
    a score, and the caller tests ``is None``, never falsiness.
    """
    return f"{score:.3g}"


def measures_text(measures: Mapping[str, float], *, limit: int = 6) -> str:
    """A stop's measures as ``key value`` pairs sorted by key, the first ``limit``, then ``, +N more``.

    A selector may record many numbers and a hover or a title holds a line, so the
    text is bounded and the omitted count is said (FM-74); sorted so that two
    stops read alike whatever order the selector filled the mapping in. ``""``
    for no measures: the caller decides whether that leaves out the parentheses.
    """
    pairs = [f"{key} {score_text(value)}" for key, value in sorted(measures.items())]
    shown = ", ".join(pairs[:limit])
    if len(pairs) > limit:
        shown += f", +{len(pairs) - limit} more"
    return shown


class OffsetFromFocus(SlotValue):
    """How a stop's ``pfs_offset`` was derived for the cells' plane, not read (m3 §26.3).

    ``lock_offset`` is the offset the scan read locked at the frame's field,
    before the focus step switched the autofocus off (the frame's
    ``pfs_offset``); ``dz_um`` is the frame's ``cell_focus.dz_um``, its plane
    minus the plane the autofocus held; ``offset_per_um`` is the profile's
    factor for the scan's objective, sign included. A factor of zero would make
    every distance worth nothing, so it is refused here and not only by the
    rule that builds the record.
    """

    lock_offset: float
    dz_um: float
    offset_per_um: float

    @model_validator(mode="after")
    def _the_factor_is_not_zero(self) -> OffsetFromFocus:
        if self.offset_per_um == 0.0:
            raise ValueError(
                "offset_per_um must not be 0: a factor of zero turns no distance "
                "into an offset"
            )
        return self


class RoutePosition(SlotValue):
    """One stop of the route: a field, its stage position and the cells it holds.

    ``z_um`` and ``pfs_offset`` are what the scan recorded, both from one frame,
    at the nearest frame of the well that was not ``unlocked`` (the autofocus had
    not lost the sample on it, FM-118): ``None`` when the well has no such frame,
    and ``pfs_offset`` ``None`` also when that frame did not use the autofocus.
    ``counts`` are the wanted labels' cells in the field.

    ``score`` and ``measures`` are the selector's own (algorithms §5.2): its
    ranking of this field (larger is better, on its own scale) and the numbers it
    decided on, keys in ``snake_case`` with their unit. ``route``'s default
    selector gives neither, and a stop with neither is written without the keys.

    ``pfs_offset`` is the scan's **reading** except for a stop that has
    ``offset_from_focus``: that stop's frame was taken at the cells' plane with
    the autofocus off, and its ``pfs_offset`` is the offset of that plane,
    ``round(lock_offset + dz_um * offset_per_um)``, derived and never read. The
    validator checks that there is an offset to name and does not recompute the
    sum: the rule that built it (``route/focus.py``) owns the arithmetic.
    """

    order: int = Field(ge=0)
    well: str
    name: str
    x_um: float
    y_um: float
    z_um: float | None
    pfs_offset: float | None
    counts: dict[str, int]
    offset_from_focus: OffsetFromFocus | None = None
    score: float | None = None
    measures: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _a_derived_offset_is_an_offset(self) -> RoutePosition:
        if self.offset_from_focus is not None and self.pfs_offset is None:
            raise ValueError(
                "offset_from_focus says how pfs_offset was derived, so a stop "
                "that has it must have a pfs_offset"
            )
        return self

    @model_serializer(mode="wrap")
    def _leave_out_what_is_missing(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        # A stop that was not derived is written exactly as before the field
        # existed, so a route from a scan without the focus step still reads in
        # an older smc, whose model refuses a key it does not know (FM-107),
        # and SCHEMA_VERSION stays 1. A route with a derived stop does not read
        # there, as intended: that smc would drop what says the offset is not a
        # reading.
        data: dict[str, Any] = handler(self)
        if self.offset_from_focus is None:
            data.pop("offset_from_focus", None)
        # The same for the selector's own score and measures (algorithms §5.6): the
        # default selector gives neither, so its route is byte for byte what it was.
        # `is None` and not falsy: a score of 0.0 is a score.
        if self.score is None:
            data.pop("score", None)
        if not self.measures:
            data.pop("measures", None)
        return data


class AlgorithmUse(SlotValue):
    """Which selection algorithm a route ran and with what, every default resolved (m5 §30.12 D54).

    ``params`` is the algorithm's validated ``Params`` dumped as JSON, defaults
    included: a route's stage record keeps the parameters as they were typed
    (``selector_params={}`` for the defaults), and two records with ``{}`` made under
    two releases of the algorithm could not be told apart. With this, and the cells
    record's ``model_sha256`` for the detector, two lists can be compared.
    """

    name: str
    params: dict[str, JsonValue]


class RouteResult(PluginResult):
    """The ordered stops, with what the route does not cover and what it costs.

    ``uncovered`` counts, per well, the cells of the wanted labels that no
    chosen field holds. ``travel_s`` is ``None`` when no timing model was
    available: an unknown is not a zero.

    ``selector`` and ``orderer`` name the two algorithms the route ran, with their
    resolved parameters (m5 §30.12 D54); every run fills them. ``None`` is a record
    written before they existed, which loads, and is left out of the written record,
    so that a route without them reads in an older smc (FM-107).
    """

    objective: str | None
    matrix_um_per_px: Matrix2
    image_shape_px: tuple[int, int]
    fov_um: tuple[float, float]
    labels: tuple[str, ...]
    positions: tuple[RoutePosition, ...]
    uncovered: dict[str, int]
    distance_um: float = Field(ge=0.0)
    travel_s: float | None = Field(ge=0.0)
    selector: AlgorithmUse | None = None
    orderer: AlgorithmUse | None = None

    @model_serializer(mode="wrap")
    def _leave_out_the_algorithms_not_named(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.selector is None:
            data.pop("selector", None)
        if self.orderer is None:
            data.pop("orderer", None)
        return data

    def to_useq(self) -> tuple[useq.AbsolutePosition, ...]:
        """The stops as ``useq`` positions, in route order.

        ADR-0004: where to image is a ``useq`` object, derived here from the
        one stored list rather than stored twice. An unknown ``z_um`` stays
        ``None`` (measured), never 0.
        """
        return tuple(
            useq.AbsolutePosition(x=stop.x_um, y=stop.y_um, z=stop.z_um, name=stop.name)
            for stop in self.positions
        )
