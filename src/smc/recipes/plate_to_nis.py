"""The first recipe: from the plate on the stage to the position list loaded in NIS-Elements (m5 §28.3, ADR-0012).

Session 7's chain at the Ti2-E (#737), in the order it proved: the stand, the plate and the
wells clicked, the registration at the 10x, the turn to the 40x and its own calibration, the
fields, the scan with the cells counted as it goes, the density, the route, the report and the
list for NIS. Its three stops are the operator's (the owner, 2026-12-04): the plate on the
stage and the wells clicked, the focus by eye at the 10x, the focus by eye at the 40x. Each is
counted in the timeline; #777 removes the focus stops by making their steps good (#775 chooses
the registration's wells but does not focus, m3 §33.8). It is the **baseline** (#733): the
plugins as they are, so that each later issue of the build is measured against its minutes.

The objectives are the profile's ``[recipe]`` (D5); the calibrations are the stand's kept ones
(``from_kept``, m3 §30.6, D4). **The registration's wells are smc's** in a real run (m5 §28.2
D3, m3 §33): ``plate-walls`` gets the plate and its orientation and chooses the wells from the
holder's estimate, and the wells clicked are the wells scanned only. A dry run measures
nothing, so it keeps ``plate-registration`` with the wells clicked at the holder's estimates
(``registration_refs``). Pure: nothing here runs, moves or reads a file.
"""

from __future__ import annotations

import json
import math

from pydantic import ValidationError

from smc.plugins.slots import (
    CameraCalibration,
    WellRef,
    holder_estimate,
    normalise_well,
    well_geometry,
)
from smc.recipes.shape import (
    Ask,
    Connect,
    GoTo,
    Recipe,
    RecipeFacts,
    Run,
    Step,
    Turn,
)

__all__ = [
    "ASK_FOCUS_REGISTER",
    "ASK_FOCUS_SCAN",
    "ASK_PLATE_ON",
    "MAX_REFS",
    "NO_HOLDER",
    "NO_PLATE",
    "NO_RECIPE_OBJECTIVES",
    "NO_WELLS",
    "PLATE_TO_NIS",
    "registration_refs",
]

#: The first stop (D2): the plate, the wells and the two turns it confirms (D5, FM-14).
ASK_PLATE_ON = (
    "Choose the plate, put it on the stage with A1 at the back left and click the wells to "
    "scan; the recipe then turns to {register} and later to {scan}."
)
#: The second stop: the focus by eye at the registration's objective (#777 removes it).
ASK_FOCUS_REGISTER = (
    "Focus on the cells in {well} at {register} with Live and the Z buttons, end Live, "
    "then press Run the recipe."
)
#: The third stop: the 40x's plane of cells lies 23 to 130 µm under the 10x's focus and the
#: turn lands about 47 µm under it (m3 §29.1, m2 §15), so the operator focuses **up**.
ASK_FOCUS_SCAN = (
    "At {scan}, focus up from below to the first sharp plane of cells in {well}, end "
    "Live, then press Run the recipe."
)

NO_RECIPE_OBJECTIVES = (
    "the profile names no [recipe] objectives: an expert adds register_objective and "
    "scan_objective"
)
NO_PLATE = "choose the plate on the Plate screen"
NO_WELLS = "click the wells to scan on the map"
NO_HOLDER = (
    "the profile has no [holder] plate_centre_xy_um: an expert registers the plate on "
    "the bench"
)

#: ``plate-walls`` takes 2 to 6 references (m3 §17.4): the first six wells clicked.
MAX_REFS = 6


def _register(facts: RecipeFacts) -> str:
    return facts.register_objective or "the registration objective"


def _scan(facts: RecipeFacts) -> str:
    return facts.scan_objective or "the scan objective"


def _well(facts: RecipeFacts) -> str:
    return facts.wells[0] if facts.wells else "the first well clicked"


def _stand_closed(facts: RecipeFacts) -> str | None:
    """The stand is open and both ``[recipe]`` objectives are named and on the turret (step 1)."""
    if not facts.connected:
        return "the stand is not connected: press Connect"
    named = (facts.register_objective, facts.scan_objective)
    if named[0] is None or named[1] is None:
        return NO_RECIPE_OBJECTIVES
    if not facts.objective_labels:
        return "the turret's labels could not be read: an expert checks the stand"
    missing = [label for label in named if label not in facts.objective_labels]
    if missing:
        return (
            f"the turret has no {' and no '.join(repr(label) for label in missing)}: an "
            f"expert corrects [recipe] in the profile"
        )
    return None


def _plate_on_closed(facts: RecipeFacts) -> str | None:
    """A plate chosen and a well clicked (step 2)."""
    if facts.plate is None:
        return NO_PLATE
    if not facts.wells:
        return NO_WELLS
    return None


def _in_place(label: str | None, facts: RecipeFacts) -> str | None:
    """The turret reads ``label`` (steps 3 and 7).

    A dry run turns no turret (the layer logs the turn and sends nothing): the line says so,
    so that a dry run that stops here is not read as a turret that did not answer.
    """
    if label is None:
        return NO_RECIPE_OBJECTIVES
    if facts.objective == label:
        return None
    now = facts.objective or "no objective"
    if facts.dry_run:
        return (
            f"a dry run turns no turret: {now} is in place, not {label}, so the steps "
            f"from here need the stand"
        )
    return f"the turret reads {now}, not {label}: turn it again"


def _calibrated_at_register(facts: RecipeFacts) -> str | None:
    """The run document's camera calibration is usable and of the registration objective (step 5)."""
    problem = facts.unusable("camera-calibration")
    if problem is not None:
        return problem
    provider = facts.document.provider("camera-calibration")
    if provider is None:  # unreachable once the slot is usable
        return "the run document has no camera-calibration"
    try:
        found = CameraCalibration.model_validate(provider.result)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "result"
        return f"camera-calibration: result does not validate: {where}: {first['msg']}"
    if found.objective != facts.register_objective:
        return (
            f"the camera calibration is of {found.objective or 'no objective'}, not "
            f"{_register(facts)}"
        )
    return None


def _scanned(facts: RecipeFacts) -> str | None:
    """The scan is usable, and the cells counted as it went unless a dry run (step 11)."""
    problem = facts.unusable("scan")
    if problem is not None or facts.dry_run:
        return problem
    return facts.unusable("cells")


def registration_refs(facts: RecipeFacts) -> tuple[WellRef, ...] | str:
    """The references a **dry run's** ``plate-registration`` gets: the wells clicked, at the holder's estimates (m5 §28.2 D3).

    A real run no longer takes them: ``plate-walls`` chooses its wells (m3 §33). A dry run
    measures nothing, so it keeps this and the page shows the registration it would make.
    The first ``MAX_REFS`` wells of the page's selection, in click order, each at its centre in
    ``holder_estimate`` of the page's plate and orientation: session 7 recorded its references
    there without centring, 110 to 190 µm from the registered centres. One well clicked gets a
    second reference, the well of ``reachable_corners`` whose estimated centre is farthest from
    it (ties: the first listed), when it is another well: two wells far apart pin the rotation.
    A ``str`` is the refusal, with what to do.
    """
    if facts.holder_centre_um is None:
        return NO_HOLDER
    if facts.plate is None:
        return NO_PLATE
    if not facts.wells:
        return NO_WELLS
    try:
        plan = holder_estimate(facts.plate, facts.holder_centre_um, facts.orientation)
        chosen = [well_geometry(plan, well) for well in facts.wells[:MAX_REFS]]
        if len(chosen) == 1:
            only = chosen[0]
            farthest = None
            best = -1.0
            for corner in facts.reachable_corners:
                if normalise_well(corner) == only.well:
                    continue
                other = well_geometry(plan, corner)
                distance = math.hypot(
                    other.center_um[0] - only.center_um[0],
                    other.center_um[1] - only.center_um[1],
                )
                if distance > best:
                    best, farthest = distance, other
            if farthest is not None:
                chosen.append(farthest)
    except ValueError as exc:
        # A plate useq does not know or a well not on it: the text, raised by no one (FM-98).
        return str(exc)
    return tuple(
        WellRef(
            well=geometry.well, x_um=geometry.center_um[0], y_um=geometry.center_um[1]
        )
        for geometry in chosen
    )


def _walls_pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    """What the registration step runs with (m3 §33.7).

    A real run: ``plate`` and ``orientation`` and **no ``refs``**, so that ``plate-walls``
    chooses the wells from the holder's estimate; it needs the holder and the plate, which
    are refused here with what to do, before anything runs. A dry run measures nothing:
    ``plate``, ``refs`` at the holder's estimates of the wells clicked, and ``orientation``,
    dumped as the page's ``_walls_pairs`` dumps them, for ``plate-registration``.
    """
    if not facts.dry_run:
        if facts.holder_centre_um is None:
            return NO_HOLDER
        if facts.plate is None:
            return NO_PLATE
        return (f"plate={facts.plate}", f"orientation={facts.orientation}")
    refs = registration_refs(facts)
    if isinstance(refs, str):
        return refs
    dumped = json.dumps([ref.model_dump(mode="json") for ref in refs])
    return (
        f"plate={facts.plate}",
        f"refs={dumped}",
        f"orientation={facts.orientation}",
    )


def _layout_pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    """The wells clicked and the scan objective, as the Wells screen's *Lay out the fields* names them."""
    if facts.scan_objective is None:
        return NO_RECIPE_OBJECTIVES
    if not facts.wells:
        return NO_WELLS
    return (f"wells={','.join(facts.wells)}", f"objective={facts.scan_objective}")


def _from_kept(facts: RecipeFacts) -> tuple[str, ...]:
    return ("from_kept=true",)


PLATE_TO_NIS = Recipe(
    name="plate-to-nis",
    version=1,
    title="From the plate to the NIS list",
    steps=(
        Step("stand", lambda f: "The stand", (Connect(),), _stand_closed),
        Step(
            "plate-on",
            lambda f: "The plate and the wells",
            (
                Ask(
                    "plate-on",
                    lambda f: ASK_PLATE_ON.format(register=_register(f), scan=_scan(f)),
                ),
            ),
            _plate_on_closed,
        ),
        Step(
            "register-objective",
            lambda f: f"{_register(f)} in place",
            (Turn("register"),),
            lambda f: _in_place(f.register_objective, f),
        ),
        Step(
            "focus-register",
            lambda f: f"The focus at {_register(f)}",
            (
                GoTo(),
                Ask(
                    "focus-register",
                    lambda f: ASK_FOCUS_REGISTER.format(
                        well=_well(f), register=_register(f)
                    ),
                ),
            ),
            lambda f: None,
        ),
        Step(
            "calibrate-register",
            lambda f: f"The camera at {_register(f)}",
            (Run("camera-calibration", _from_kept),),
            _calibrated_at_register,
            reuses="the stand's kept camera calibration, checked on the plate",
        ),
        # The wells of the registration are smc's in a real run (m3 §33): the wells clicked are
        # the wells scanned. A dry run keeps the clicked wells as references (D9).
        Step(
            "register",
            lambda f: "The plate registered",
            (Run("plate-walls", _walls_pairs, in_dry_run="plate-registration"),),
            lambda f: f.unusable("plate"),
        ),
        Step(
            "scan-objective",
            lambda f: f"{_scan(f)} in place",
            (Turn("scan"),),
            lambda f: _in_place(f.scan_objective, f),
        ),
        Step(
            "focus-scan",
            lambda f: f"The focus at {_scan(f)}",
            (
                GoTo(),
                Ask(
                    "focus-scan",
                    lambda f: ASK_FOCUS_SCAN.format(well=_well(f), scan=_scan(f)),
                ),
            ),
            lambda f: None,
        ),
        Step(
            "calibrate-scan",
            lambda f: f"The camera at {_scan(f)}",
            (Run("camera-calibration", _from_kept, into="objective-doc"),),
            lambda f: f.scan_calibration_problem,
            reuses="the stand's kept camera calibration, checked on the plate",
        ),
        Step(
            "lay-out",
            lambda f: "The fields",
            (Run("scan-plan", _layout_pairs),),
            lambda f: f.unusable("scan-plan"),
        ),
        Step(
            "scan",
            lambda f: "The scan, the cells counted as it goes",
            (Run("scan", count_cells=True),),
            _scanned,
        ),
        Step(
            "results",
            lambda f: "The density, the route and the report",
            (Run("density"), Run("route"), Run("report")),
            lambda f: f.unusable("report"),
        ),
        Step(
            "export",
            lambda f: "The list for NIS-Elements",
            (Run("nis-export"),),
            lambda f: f.unusable("nis-export"),
        ),
    ),
    dry_run_ends_after="scan",
)
