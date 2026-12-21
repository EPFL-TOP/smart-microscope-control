"""The well-objects slot: the objects proposed on each scanned well's picture (timelapse §4.4 D45, D46)."""

from __future__ import annotations

from pydantic import Field

from smc.plugins.api import PluginResult
from smc.plugins.slots.base import SlotValue
from smc.plugins.slots.route import AlgorithmUse

__all__ = ["WellObject", "WellObjectsResult"]


class WellObject(SlotValue):
    """One object found on a well's picture, placed on the stage.

    ``diameter_um`` is the diameter at half depth (``dark_objects``' rule), ``depth`` how
    much darker than its background the object's darkest point is, in (0, 1]: the larger,
    the clearer the object, and the order of a well's objects.
    """

    well: str
    x_um: float
    y_um: float
    diameter_um: float = Field(gt=0.0)
    depth: float = Field(gt=0.0, le=1.0)


class WellObjectsResult(PluginResult):
    """The objects of each scanned well, deepest first within a well, and what the proposal could not look at.

    ``detector`` names the detection that ran, with its validated parameters, every
    default resolved (route's ``AlgorithmUse``): two records made under two releases of
    the detector's defaults could not be told apart by the parameters as typed.
    ``objective`` is the scan's, ``None`` when the scan did not say: the picture's scale is
    its pixel size, never a default. ``wells`` are the scan's wells in its order, so that a
    well with no object is told from a well nobody looked at. ``notes`` says in words what
    was not looked at: a dry run, a frame that could not be read, a well with no frame.
    """

    detector: AlgorithmUse
    objective: str | None
    wells: tuple[str, ...]
    objects: tuple[WellObject, ...]
    notes: tuple[str, ...] = ()
