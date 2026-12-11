"""Stand-ins for the collaborator's detector and selector, under their names, for the recipe's walks (m5 §30.12 D53, #946).

After the map, plate-to-nis version 7 runs the cells stage with ``detector=dark-objects`` and
route with ``selector=low-mag-survey``. The walks on ``demo-sample`` that are about anything else
(the map, a STOP, the tool's screens) reach the end with these: the function the cells stage's
``dark-objects`` branch calls finds one object per frame, at its centre, of a class of its own,
and the selector registry holds a ``low-mag-survey`` that keeps one field per well, at its first
object. The recipe is not changed: what runs is the stand's plumbing, whatever the algorithm
does. ``tests/test_recipe_ten_x_end_demo.py`` runs the algorithm itself.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib.metadata import EntryPoint
from typing import Any

import pytest

from smc.plugins.cells import plugin as cells_plugin
from smc.plugins.slots import Cell
from smc.selection import registry
from smc.selection.api import Choice, SelectionInput, SelectorParams

#: The stand-in detector's class: not ``dark-object``, so that a label named by the recipe
#: rather than read from the record fails the walk.
STAND_IN_CLASS = "stand-in"


class StandInParams(SelectorParams):
    """One parameter with a default, so that the route's record shows it resolved."""

    per_well: int = 1


class StandInSurvey:
    """A ``low-mag-survey`` of the tests': one field per well, at its first object the layer allows."""

    name = "low-mag-survey"
    summary = "A stand-in: one field per well, at its first object."
    Params = StandInParams

    def select(self, data: SelectionInput, params: StandInParams) -> list[Choice]:
        chosen: list[Choice] = []
        for well in data.scan.wells:
            for cell in data.cells:
                if cell.well == well and data.allowed(cell.x_um, cell.y_um, well):
                    chosen.append(Choice(well, cell.x_um, cell.y_um))
                    break
        return chosen


def register_the_stand_in_selector(monkeypatch: pytest.MonkeyPatch) -> None:
    """The built-ins and the stand-in under ``low-mag-survey``, in place of what is installed."""
    groups = {
        registry.SELECTOR_GROUP: [
            EntryPoint(
                "most-cells", "smc.selection.builtin:MostCells", registry.SELECTOR_GROUP
            ),
            EntryPoint(
                "low-mag-survey", f"{__name__}:StandInSurvey", registry.SELECTOR_GROUP
            ),
        ],
        registry.ORDERER_GROUP: [
            EntryPoint(
                "nearest", "smc.selection.builtin:Nearest", registry.ORDERER_GROUP
            ),
        ],
    }
    monkeypatch.setattr(registry, "entry_points", lambda *, group: list(groups[group]))


class StandInDetector:
    """What the cells stage calls for ``detector=dark-objects``: one object at each frame's centre, of its own class.

    ``calls`` counts the frames it was called on, by well; ``empty`` are wells it finds nothing
    in; ``on_call`` runs before each call (a STOP pressed from inside the stage).
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.empty: set[str] = set()
        self.on_call: Callable[[str], None] = lambda well: None

    def __call__(
        self,
        image: Any,
        *,
        well: str,
        frame_index: int,
        frame_x_um: float,
        frame_y_um: float,
        matrix_um_per_px: Any,
        params: Any,
    ) -> list[Cell]:
        self.on_call(well)
        self.calls.append(well)
        if well in self.empty:
            return []
        rows, cols = image.shape
        return [
            Cell(
                well=well,
                x_um=frame_x_um,
                y_um=frame_y_um,
                label=STAND_IN_CLASS,
                score=1.0,
                frame=frame_index,
                box_px=(rows / 2 - 5, cols / 2 - 5, rows / 2 + 5, cols / 2 + 5),
            )
        ]


def put_the_stand_ins(monkeypatch: pytest.MonkeyPatch) -> StandInDetector:
    """The detector and the selector replaced for the test; the detector, for what it counted."""
    detector = StandInDetector()
    monkeypatch.setattr(cells_plugin, "detect_dark_objects", detector)
    monkeypatch.setattr(cells_plugin._ObjectsDetector, "classes", (STAND_IN_CLASS,))
    register_the_stand_in_selector(monkeypatch)
    return detector
