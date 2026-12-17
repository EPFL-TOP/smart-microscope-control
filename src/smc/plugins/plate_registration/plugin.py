"""``plate-registration`` fills the ``plate`` slot from wells the operator centred or walls they touched (m3 §5).

The pure part (the fit, the wall arithmetic) is ``algorithm.py``. This moves no
device and sends nothing, so a dry run is the same computation; it reads the
references from its parameters and keeps nothing between two runs, so the run
document's ``params`` hold every reference that made the registration. It reads
the turret, when there is one, for the objective the plate was seen with. What it
decides, because every later stage places its fields by the plate it writes:

* **The plate records the objective it was seen with** (m3 §18.3): two objectives
  do not centre the same feature at the same stage position, and ``goto-well`` and
  ``scan-plan`` move the plate by the profile's offset between this one and theirs.
  It is the objective in place unless ``objective`` names another, which is
  recorded and never turned to; no turret records none (unknown, not guessed), and
  a turret at an empty position is refused before the fit.

* **The operator declares which way the plate lies** (``orientation``, m3 §24): a
  plate turned 180° lands on itself, so only the well names show the turn. The fit
  is checked against the declaration, and a fit that turns the plate the other way
  is refused with the words that say so.
* **The stand says which way the rows run** (m3 §35): its profile's ``[holder]
  back`` and ``right`` give the layout, which the fit takes and the result keeps
  (``mirrored``). No parameter, so the command line cannot contradict the stand.
  A stand that does not say is fitted with rows toward -Y, and the result says so
  when the references could not tell.
* **A seed is a result, not a fit.** One reference sets A1 and takes its
  rotation from the declared orientation; it says so in ``assumed`` and has no
  residual, so nothing reads it as a measured registration.
* **A wall centre is a reference like any other, and says what it assumed.** A
  well given by walls goes into the fit with the others; an axis where only one
  wall was touched is reported (the centre is one wall plus the nominal
  half-size).
* **A wall is named by a stage direction** (``-X``, ``+X``, ``-Y``, ``+Y``), the
  frame of ``smc stage get``. A side as an operator sees it on an image is refused
  with its reason, never read in this frame (FM-189): the plate page names walls on
  the image and maps them with the camera calibration before it gets here (m3 §19).
* **A bad fit is a refusal, not a ``done`` result to be checked.** A reference
  further than ``GOOD_RESIDUAL_UM`` from where the others put it fails the stage
  and names the well, so no unusable ``plate`` fills the slot.
* **A rotation beyond the bound of the declared orientation is a refusal** (FM-121): two equidistant
  references fit a turn of 90 degrees with no residual, and a plate is put on the
  stage by hand.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from pydantic import Field

from smc.hardware.capabilities import ObjectiveTurret
from smc.plugins.api import PluginParams, RunContext
from smc.plugins.errors import PluginRunError
from smc.plugins.objectives import objective_for
from smc.plugins.plate_registration.algorithm import (
    GOOD_RESIDUAL_UM,
    MAX_ROTATION_DEG,
    EdgeCentre,
    calibrate,
    centre_from_walls,
)
from smc.plugins.slots import (
    PlateResult,
    WallTouch,
    WellRef,
    normalise_well,
    well_geometry,
)
from smc.plugins.slots.plate import LAYOUT_CLAUSE, PlateOrientation

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = ["PlateRegistrationParams", "PlateRegistrationPlugin"]

_NAME = "plate-registration"


class PlateRegistrationParams(PluginParams):
    """The plate, and the wells or walls that locate it on the stage."""

    plate: str = Field(
        "96-well",
        description="A useq plate name (96-well, 384-well); names are exact.",
    )
    refs: tuple[WellRef, ...] = Field(
        (),
        description=(
            "Wells centred under the objective, JSON: "
            'refs=[{"well": "A1", "x_um": 1000, "y_um": 2000}], the position '
            "from smc stage get. One is a seed (its rotation assumed from the "
            "orientation); every reference so far goes in each run."
        ),
    )
    walls: tuple[WallTouch, ...] = Field(
        (),
        description=(
            "Stage positions at a well's walls, JSON: "
            'walls=[{"well": "B2", "side": "+X", "x_um": 0, "y_um": 0}]. '
            "A side is a stage direction, the wall that the stage reaches by going "
            "that way from the well's centre: -X or +X, -Y or +Y (+Y is towards "
            "row A on a plate that is not turned on a stand whose rows run toward "
            "-Y, and away from it on a mirrored one); the plate page's left, right, "
            "top and bottom are sides on the "
            "image, which it maps with the camera calibration, and are refused "
            "here. Each well needs one -X or +X and one -Y or +Y; an opposite pair "
            "gives the centre and measures the well."
        ),
    )
    max_rotation_deg: float = Field(
        MAX_ROTATION_DEG,
        gt=0.0,
        le=45.0,
        description=(
            "The largest tilt of the plate from its declared orientation that the "
            "fit accepts; a tilt past it is read as a misnamed well. Raise it "
            "only for a plate that is really tilted in its holder."
        ),
    )
    orientation: PlateOrientation = Field(
        "not-turned",
        description=(
            "Which way the plate lies in its holder: not-turned (A1 at the stage's "
            "-X side, columns toward +X: at -X +Y, or at -X -Y on a stand whose "
            "[holder] back and right say its axes are mirrored) or turned-180 (that "
            "plate turned 180°)."
        ),
    )
    objective: str | None = Field(
        None,
        description=(
            "The objective the references were centred with, by its turret label; "
            "default the one in place when the registration runs. It is recorded "
            "and never turned to."
        ),
    )


class PlateRegistrationPlugin:
    """Locates a plate on the stage: A1's centre and the plate's rotation, from references and wall touches."""

    name = _NAME
    summary = (
        "Locate a well plate on the stage from wells you centred and walls you "
        "touched; one well is a seed."
    )
    Params = PlateRegistrationParams
    Result = PlateResult
    requires: tuple[type, ...] = ()
    provides = "plate"
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()

    def run(
        self,
        microscope: Microscope,
        params: PlateRegistrationParams,
        ctx: RunContext,
    ) -> PlateResult:
        """Fit the plate from the references and the wall centres, or refuse.

        Raises:
            PluginRunError: No reference at all; a well given both as a reference
                and by walls; a plate, well, wall or spacing the algorithm
                refuses; a rotation beyond ``max_rotation_deg``; a reference
                further than ``GOOD_RESIDUAL_UM`` from where the others put it;
                or an objective that is not on the turret, asked for on a stand
                with no turret, or a turret at an empty position. A turret that
                cannot be read raises its own error, not caught (FM-19).
        """
        # First, before the fit: the objective is part of what the plate says.
        objective, _ = objective_for(
            _NAME, params.objective, microscope.get(ObjectiveTurret)
        )
        walls_of: dict[str, list[WallTouch]] = {}
        for touch in params.walls:
            walls_of.setdefault(normalise_well(touch.well), []).append(touch)

        both = [
            name
            for name in dict.fromkeys(normalise_well(r.well) for r in params.refs)
            if name in walls_of
        ]
        if both:
            raise PluginRunError(
                _NAME,
                f"{both[0]} is given both as a reference and by walls: give it one way",
            )
        if not params.refs and not params.walls:
            raise PluginRunError(
                _NAME,
                "no reference: give refs (a centred well) or walls (wall touches); "
                "see docs/plugins/plate-registration.md",
            )

        # The stand's layout, read once (m3 §35 D7): None when it does not say.
        mirrored = microscope.profile.holder.stage_mirrored
        problem = ""
        edges: dict[str, EdgeCentre] = {}
        fitted: PlateResult | None = None
        try:
            for well, touches in walls_of.items():
                edges[well] = centre_from_walls(params.plate, well, touches)
            references = [
                *params.refs,
                *(WellRef(well=w, x_um=e.x_um, y_um=e.y_um) for w, e in edges.items()),
            ]
            fitted = calibrate(
                params.plate,
                references,
                max_rotation_deg=params.max_rotation_deg,
                orientation=params.orientation,
                mirrored=mirrored,
            )
        except ValueError as exc:
            problem = str(exc) or "the registration was refused"
        if problem or fitted is None:
            # Raised outside the handler: nothing here keeps the algorithm's error (FM-98).
            raise PluginRunError(_NAME, problem)

        if fitted.residual_um is not None and fitted.residual_um > GOOD_RESIDUAL_UM:
            worst, distance = max(
                (
                    (r.well, math.dist(fitted.well_center_um(r.well), (r.x_um, r.y_um)))
                    for r in fitted.refs
                ),
                key=lambda pair: pair[1],
            )
            raise PluginRunError(
                _NAME,
                f"{worst} is {distance:.0f} µm from where the others put it: "
                f"centre it again" + (LAYOUT_CLAUSE if mirrored is None else ""),
                # A mirrored plate fitted as one that is not leaves a pitch-sized
                # residual on references off one line (m3 §35 D7).
            )

        plan = fitted.to_plan()
        lines: list[str] = []
        for well, edge in edges.items():
            width_um, height_um = well_geometry(plan, well).size_um
            for axis in edge.assumed_axes:
                half_um = (width_um if axis == "x" else height_um) / 2.0
                lines.append(
                    f"{well}: the {axis.upper()} centre is one wall plus the "
                    f"nominal half-size, {half_um:.0f} µm"
                )
        return PlateResult.model_validate(
            {
                **fitted.model_dump(),
                "assumed": (*fitted.assumed, *lines),
                "objective": objective,
            }
        )
