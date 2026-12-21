"""``fields-edit`` turns the selector's proposal and the user's hand edits into the slot ``route`` (m5 §36.2 D4).

The user edits the 40x fields in the tool (m5 §36): the edits are their own record in
the run document (``RunDocument.field_edits``) and the ``route`` record, the selector's
proposal, is never rewritten. This plugin is the one place that makes the list of them:

* **It reads the latest *other* provider of ``route``** (m3 §24 D8, as
  ``plate-orientation`` reads ``plate``), so it never reads its own previous output, and
  a later ``route`` (*Choose again*) is the latest provider again: this record is then
  stale by the runner's own rule.
* **The edits are applied by ``edited_route``**, the function the tool draws with, so
  the list saved is the list shown. With no edit it returns the proposal unchanged and
  says so.
* **Edits of another choice of the fields are refused**, nothing written: the edits
  name the ``(plugin, attempt)`` of the record they were made on.
* **Overlaps and fields outside the allowed area do not block** (D7): they are said in
  ``assumed``, one line each, read with the band and the excluded centre the proposal
  was chosen with.

``plate-to-nis``'s step ``export`` runs it before ``nis-export``, which reads the latest
provider of ``route`` and is not changed. It moves nothing, so it runs offline.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Final

from pydantic import ValidationError

from smc.plugins.api import PluginParams, RunContext
from smc.plugins.errors import PluginRunError
from smc.plugins.fields_edit.algorithm import (
    NOT_EDITED_LINE,
    FieldProblem,
    edited_route,
    field_problems,
)
from smc.plugins.route.plugin import RouteParams
from smc.plugins.slots import (
    CellsResult,
    RouteResult,
    ScanPlanResult,
    WellGeometry,
    load_cells,
    well_geometry,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from smc.hardware.microscope import Microscope
    from smc.run.document import FieldEdits, RunDocument

__all__ = [
    "EDITS_OF_ANOTHER_CHOICE",
    "FieldsEditParams",
    "FieldsEditPlugin",
    "edits_belong_to",
    "problem_lines",
    "proposal_bounds",
    "wells_geometry",
]

_NAME = "fields-edit"

#: The refusal of edits made on another choice of the fields (D4).
EDITS_OF_ANOTHER_CHOICE: Final = (
    "The edits were made on another choice of the fields: choose again, or undo them"
)


class FieldsEditParams(PluginParams):
    """No parameter: the edits are in the run document, written by the tool."""


class FieldsEditPlugin:
    """Applies the user's edits of the 40x fields to the selector's proposal and provides the list as ``route``."""

    name = _NAME
    summary = (
        "Apply the fields edited by hand at the 40x to the route's proposal; the list "
        "nis-export writes."
    )
    Params = FieldsEditParams
    Result = RouteResult
    requires: tuple[type, ...] = ()
    provides = "route"
    reads: tuple[str, ...] = ("route", "cells")
    #: The plate's wells, for the allowed area of D7's lines; without it only the
    #: overlaps are said.
    reads_optional: tuple[str, ...] = ("scan-plan",)
    #: Never drives the stand (algorithms §4).
    offline: ClassVar[bool] = True

    def run(
        self,
        microscope: Microscope,
        params: FieldsEditParams,
        ctx: RunContext,
    ) -> RouteResult:
        """The proposal with the document's edits applied, with the problems left on ``assumed``.

        Raises:
            PluginRunError: The edits were made on another ``route`` record than the one
                read, an edit names a field not in the list or leaves none, or the cells
                file cannot be read.
        """
        proposal = ctx.upstream("route", RouteResult)
        document = ctx.document
        edits = document.field_edits
        done = () if edits is None else edits.done
        # Every edit undone is no edit, whichever choice it was made on.
        if edits is not None and done and not edits_belong_to(edits, document):
            raise PluginRunError(_NAME, EDITS_OF_ANOTHER_CHOICE)

        problem = ""
        route = proposal
        if done:
            cells_result = ctx.upstream("cells", CellsResult)
            try:
                cells = load_cells(ctx.run_dir, cells_result)
                route = edited_route(proposal, done, cells=cells)
            except ValueError as exc:
                problem = str(exc)
            if problem:
                # Raised outside the handler: nothing here keeps the error (FM-98).
                raise PluginRunError(_NAME, problem)

        plan = ctx.upstream_or_none("scan-plan", ScanPlanResult)
        band_um, exclude_um = proposal_bounds(document)
        problems = field_problems(
            route,
            _geometry(plan, route),
            band_um=band_um,
            exclude_centre_um=exclude_um,
        )
        lines = problem_lines(problems)
        return route.model_copy(
            update={
                "assumed": (
                    *route.assumed,
                    *(() if done else (NOT_EDITED_LINE,)),
                    *lines,
                )
            }
        )


def edits_belong_to(edits: FieldEdits, document: RunDocument) -> bool:
    """Whether ``edits`` were made on the latest ``route`` record other than ``fields-edit``'s: the proposal read."""
    read = document.provider("route", excluding=_NAME)
    return read is not None and (edits.proposal.plugin, edits.proposal.attempt) == (
        read.plugin,
        read.attempt,
    )


def proposal_bounds(document: RunDocument) -> tuple[float, float]:
    """The band along the wall and the excluded centre the proposal was chosen with, in um (D7).

    Read from the latest ``route`` record's ``params`` other than ``fields-edit``'s,
    validated by ``RouteParams`` so that a key it left out is ``route``'s own default.
    Params that no longer validate (a selector uninstalled since) fall back to the two
    keys read alone, then to 0: the band said is then the one the record holds.
    """
    record = document.provider("route", excluding=_NAME)
    if record is None:
        return 0.0, 0.0
    try:
        params = RouteParams.model_validate(record.params)
    except ValidationError:
        return _number(record.params.get("wall_margin_um")), _number(
            record.params.get("exclude_centre_um")
        )
    return params.wall_margin_um, params.exclude_centre_um


def problem_lines(problems: Sequence[FieldProblem]) -> tuple[str, ...]:
    """One line for the overlaps and one for the fields outside, each naming its fields; none for none."""
    overlaps = [f"{p.name} and {p.other}" for p in problems if p.kind == "overlap"]
    outside = [p.name for p in problems if p.kind == "outside"]
    lines: list[str] = []
    if overlaps:
        pairs = (
            "1 pair of fields overlaps"
            if len(overlaps) == 1
            else (f"{len(overlaps)} pairs of fields overlap")
        )
        lines.append(f"{pairs}, kept as the user left them: " + "; ".join(overlaps))
    if outside:
        fields = (
            "1 field reaches" if len(outside) == 1 else (f"{len(outside)} fields reach")
        )
        lines.append(
            f"{fields} outside the allowed area, kept as the user left them: "
            + ", ".join(outside)
        )
    return tuple(lines)


def _number(value: object) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if number == number and number >= 0.0 and number != float("inf"):
            return number
    return 0.0


def _geometry(
    plan: ScanPlanResult | None, route: RouteResult
) -> dict[str, WellGeometry]:
    """The geometry of each well of the route that the plan's plate holds; none without a plan."""
    return wells_geometry(plan, (p.well for p in route.positions))


def wells_geometry(
    plan: ScanPlanResult | None, wells: Iterable[str]
) -> dict[str, WellGeometry]:
    """The geometry of each of ``wells`` that the plan's plate holds, in their order; none without a plan.

    The tool's editor reads the same wells as this plugin (m5 §36.2 D7), so that a
    field it draws outside the allowed area is the one this plugin says is outside.
    """
    if plan is None:
        return {}
    geometry: dict[str, WellGeometry] = {}
    for well in dict.fromkeys(wells):
        try:
            geometry[well] = well_geometry(plan.plate_plan, well)
        except ValueError:
            continue
    return geometry
