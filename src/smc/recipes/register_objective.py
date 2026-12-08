"""Which objective the plate is registered at: the stand's lowest magnification that can be used, or the map's (m5 §28.12 D27, D30).

The owner (2026-12-07): the Ti2-E has a 4x, where a frame holds a longer arc of each wall,
but the procedure must work on every stand, and not every stand has a 4x. So nothing here
names a magnification: a label is a turret's text, a pixel size a measurement. An objective
is **lower** than the map's when the profile's ``[camera.pixel_size_um]`` gives it a larger
size; of the lower ones, those with a usable kept camera calibration (the caller judges it as
``from_kept`` would before its check on the plate, D28) and a field that does not hold a whole
well (``check_frame``'s own test, so the rule never chooses an objective ``plate-walls`` would
refuse) are eligible, and the one whose kept calibration measured the largest pixel size is
chosen, the turret's order breaking a tie. None eligible: the map objective, whose calibration
the recipe makes anyway. The kept calibration is the gate: until an expert keeps one at the
4x, the Ti2-E registers at the 10x (D27).

A profile may name the objective (``[recipe] register_objective``): that is taken as it is.

Pure: it imports ``smc.plugins.slots``, ``smc.plugins.geometry`` and the standard library.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from smc.plugins.geometry import fov_of
from smc.plugins.slots import CameraCalibration

__all__ = [
    "ObjectiveCandidate",
    "RegisterChoice",
    "choose_register_objective",
]

#: D30's words, the head of every ``why``.
OVERRIDE_WHY = "the profile's [recipe] register_objective"
LOWEST_WHY = (
    "the lowest magnification with a usable kept camera calibration "
    "({pixel_size:.4g} µm per pixel)"
)
MAP_WHY = "the map's objective: {reasons}"
NO_MAP_SIZE = "{map} has no pixel size in the profile"
NO_LOWER = "no lower objective has a pixel size"
NOTHING_KEPT = "no camera calibration is kept there"
WHOLE_WELL = "its field of {field:.0f} µm holds a whole well of {diameter:.0f} µm"


@dataclass(frozen=True, slots=True)
class ObjectiveCandidate:
    """One turret position the registration could use, as the caller read it (m5 §28.12.3).

    ``profile_pixel_size_um`` is the profile's ``[camera.pixel_size_um]`` entry (``None``: no
    entry); it says which objectives are a lower magnification than the map's. ``kept`` is the
    usable kept camera calibration there (D28), else ``None`` and ``kept_problem`` says why.
    """

    label: str
    profile_pixel_size_um: float | None
    kept: CameraCalibration | None
    kept_problem: str | None


@dataclass(frozen=True, slots=True)
class RegisterChoice:
    """The registration objective and why it is that one, in D30's words."""

    label: str
    why: str


def _passed_over(
    candidate: ObjectiveCandidate, well_diameter_um: float | None
) -> str | None:
    """Why ``candidate`` cannot register the plate, or ``None`` when it is eligible."""
    kept = candidate.kept
    if kept is None:
        return candidate.kept_problem or NOTHING_KEPT
    if well_diameter_um is not None:
        field_um = max(fov_of(kept.matrix_um_per_px, kept.image_shape_px))
        if field_um >= well_diameter_um:
            return WHOLE_WELL.format(field=field_um, diameter=well_diameter_um)
    return None


def choose_register_objective(
    candidates: Sequence[ObjectiveCandidate],
    *,
    map_objective: str,
    override: str | None,
    well_diameter_um: float | None,
) -> RegisterChoice:
    """The objective the plate is registered at, with why (m5 §28.12 D27, D30).

    ``candidates`` are in the turret's order and hold no scan objective; the map objective
    is one of them (its own pixel size is what "lower" is measured against). ``override`` is
    the profile's ``[recipe] register_objective``. ``well_diameter_um`` is the chosen plate's
    well, ``None`` before a plate is chosen: the field is then not tested.

    The map objective's own kept calibration is not asked: the recipe's ``calibrate-map`` and
    ``calibrate-register`` refuse in their own words when there is none.
    """
    if override is not None:
        return RegisterChoice(override, OVERRIDE_WHY)
    map_size = next(
        (
            candidate.profile_pixel_size_um
            for candidate in candidates
            if candidate.label == map_objective
        ),
        None,
    )
    if map_size is None:
        return RegisterChoice(
            map_objective,
            MAP_WHY.format(reasons=NO_MAP_SIZE.format(map=map_objective)),
        )
    best: ObjectiveCandidate | None = None
    best_size = 0.0
    reasons: list[str] = []
    for candidate in candidates:
        size = candidate.profile_pixel_size_um
        if candidate.label == map_objective or size is None or size <= map_size:
            continue
        reason = _passed_over(candidate, well_diameter_um)
        kept = candidate.kept
        if reason is not None or kept is None:
            reasons.append(f"{candidate.label}: {reason or NOTHING_KEPT}")
            continue
        # Strictly larger: on a tie the first in the turret's order stays.
        if best is None or kept.pixel_size_um > best_size:
            best, best_size = candidate, kept.pixel_size_um
    if best is not None:
        return RegisterChoice(best.label, LOWEST_WHY.format(pixel_size=best_size))
    if not reasons:
        return RegisterChoice(map_objective, MAP_WHY.format(reasons=NO_LOWER))
    return RegisterChoice(map_objective, MAP_WHY.format(reasons="; ".join(reasons)))
