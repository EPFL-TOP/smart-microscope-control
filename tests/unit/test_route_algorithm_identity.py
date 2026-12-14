"""The route record names the selector and the orderer it ran, every default resolved (m5 §30.12 D54).

The run document keeps the parameters as they were typed (``selector_params={}`` for the
defaults), which two releases of an algorithm read differently: the result keeps what the
algorithm was called with. The registry holds the built-ins and one stand-in, as
``tests/unit/test_route_selection.py`` puts them there.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

import pytest
from pydantic import Field, ValidationError

from select_fields_seed import CENTRES, cell_at, seed_run
from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins import run_plugin
from smc.plugins.route.plugin import RouteParams, RoutePlugin
from smc.plugins.slots import AlgorithmUse, RouteResult
from smc.recipes.plate_to_nis import SELECTOR
from smc.run import RunDocument, StageStatus
from smc.selection import registry
from smc.selection.api import Choice, SelectionInput, SelectorParams
from smc.selection.builtin import MostCellsParams, NearestParams

THIS = __name__


class StandInParams(SelectorParams):
    per_well: int = Field(default=1, ge=1)
    margin_um: float = 250.0


class StandIn:
    name = "stand-in"
    summary = "One field per well, at the well's first cell."
    Params = StandInParams

    def select(self, data: SelectionInput, params: StandInParams) -> Sequence[Choice]:
        seen: set[str] = set()
        choices: list[Choice] = []
        for cell in data.cells:
            if cell.well not in seen:
                seen.add(cell.well)
                choices.append(Choice(cell.well, cell.x_um, cell.y_um))
        return choices


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    def entry(name: str, module: str, target: str, group: str) -> EntryPoint:
        return EntryPoint(name, f"{module}:{target}", group)

    groups = {
        registry.SELECTOR_GROUP: [
            entry(
                "most-cells",
                "smc.selection.builtin",
                "MostCells",
                registry.SELECTOR_GROUP,
            ),
            entry("stand-in", THIS, "StandIn", registry.SELECTOR_GROUP),
        ],
        registry.ORDERER_GROUP: [
            entry(
                "nearest", "smc.selection.builtin", "Nearest", registry.ORDERER_GROUP
            ),
            entry(
                "as-chosen", "smc.selection.builtin", "AsChosen", registry.ORDERER_GROUP
            ),
        ],
    }
    monkeypatch.setattr(registry, "entry_points", lambda *, group: list(groups[group]))


def _route(tmp_path: Path, **params: Any) -> RouteResult:
    tmp_path.mkdir(parents=True, exist_ok=True)
    seed_run(
        tmp_path,
        cells=[
            cell_at("A1", 0.0, 0.0),
            cell_at("A1", 20.0, 10.0),
            cell_at("A2", 0.0, 0.0),
        ],
        wells=("A1", "A2"),
        write_frames=False,
        classes=("single",),
    )
    record = run_plugin(
        RoutePlugin(),
        Microscope.offline(Profile.demo()),
        RouteParams(labels=["single"], **params),
        tmp_path / "run.json",
    )
    assert record.status is StageStatus.done, record.error
    return RouteResult.model_validate(record.result)


def test_route_records_the_selectors_name_and_every_default_resolved(
    tmp_path: Path,
) -> None:
    result = _route(tmp_path, selector_params={})
    assert result.selector == AlgorithmUse(
        name="most-cells", params=MostCellsParams().model_dump(mode="json")
    )
    assert result.selector is not None
    # Every default is written out, not the empty dict that was typed.
    assert set(result.selector.params) == {"min_cells", "candidate_step_fraction"}
    stage = RunDocument.load(tmp_path / "run.json").stages["route"]
    assert stage.params["selector_params"] == {}
    assert stage.result is not None
    assert stage.result["selector"]["params"] == result.selector.params
    # route's own bounds are most-cells' parameters: what was given is what is recorded.
    other = _route(tmp_path / "bounds", min_cells=2)
    assert other.selector is not None
    assert other.selector.params["min_cells"] == 2


def test_a_stand_in_selectors_params_are_recorded(tmp_path: Path) -> None:
    result = _route(tmp_path, selector="stand-in", selector_params={"margin_um": 400})
    assert result.selector == AlgorithmUse(
        name="stand-in", params={"per_well": 1, "margin_um": 400.0}
    )
    assert [(stop.well, stop.x_um) for stop in result.positions] == [
        ("A1", CENTRES["A1"][0]),
        ("A2", CENTRES["A2"][0]),
    ]


def test_route_records_the_orderer(tmp_path: Path) -> None:
    default = _route(tmp_path)
    assert default.orderer == AlgorithmUse(
        name="nearest", params=NearestParams().model_dump(mode="json")
    )
    chosen = _route(tmp_path / "as-chosen", orderer="as-chosen")
    assert chosen.orderer is not None
    assert chosen.orderer.name == "as-chosen"


def test_every_registered_algorithms_default_params_are_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m5 §30.14 D78 (FM-334): `route` writes the parameters it called the algorithm with, and
    # a `Params` that cannot be built with no argument or dumped to JSON would refuse the
    # whole route, in words that name the selector, on the stand. The algorithms installed are
    # the ones that meet the rule, so this reads the real registry (the collaborator's
    # selectors included, in CI on their own PR) and not the stand-ins `registered` puts in.
    # Only that stand-in is put back: `monkeypatch.undo()` would also undo the suite's own
    # isolation of the test (the model server, the stand's data folder).
    monkeypatch.setattr(registry, "entry_points", entry_points)
    named = [("selector", name) for name in registry.selector_names()] + [
        ("orderer", name) for name in registry.orderer_names()
    ]
    # An empty or stale registry would pass the loop below for nothing: smc is not installed,
    # or an editable install that lacks the selector the recipe runs.
    assert {kind for kind, _ in named} == {"selector", "orderer"}
    assert ("selector", SELECTOR) in named
    problems: list[str] = []
    skipped: list[str] = []
    for kind, name in named:
        algorithm = (
            registry.selector(name) if kind == "selector" else registry.orderer(name)
        )
        try:
            params = algorithm.Params()
        except ValidationError:
            # A required field: no default to record, and none to resolve (none today).
            skipped.append(f"{kind} {name}")
            continue
        try:
            json.dumps(params.model_dump(mode="json"))
        except (TypeError, ValueError) as exc:
            problems.append(f"{kind} {name}: {exc}")
    # Named in the test's output (`-rP`), as D78 says; none today.
    print(f"skipped, a parameter with no default: {skipped}")
    assert problems == []


def test_a_route_record_without_them_still_loads(tmp_path: Path) -> None:
    # FM-107: a record written before D54 has neither key; it loads with None, and a result
    # with None writes neither key, so that an older smc reads it.
    written = _route(tmp_path).model_dump(mode="json")
    del written["selector"]
    del written["orderer"]
    old = RouteResult.model_validate(written)
    assert (old.selector, old.orderer) == (None, None)
    dumped = old.model_dump(mode="json")
    assert "selector" not in dumped
    assert "orderer" not in dumped
