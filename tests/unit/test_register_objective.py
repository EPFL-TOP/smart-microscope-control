"""The registration objective's rule: the lowest magnification with a usable kept calibration, or the map's (m5 §28.12 D27, D30, #846).

Candidates are built by hand in the turret's order; nothing reads a store or a stand. The
labels are the Ti2-E's where a test reads a sentence the operator sees, and names that say
nothing of a magnification where the rule must not read one.
"""

from __future__ import annotations

import ast
from pathlib import Path

import smc.recipes.register_objective as register_objective_module
from smc.plugins.geometry import fov_of
from smc.plugins.slots import CameraCalibration
from smc.recipes import (
    ObjectiveCandidate,
    RegisterChoice,
    choose_register_objective,
)

FOUR_X = "1-Plan Fluor 4x"
TEN_X = "2-Plan Fluor 10x"
TWENTY_X = "Nikon 20X Plan Fluor ELWD"
FORTY_X = "3-Plan Apo LmbdD0.25 40x"
LOWEST = "the lowest magnification with a usable kept camera calibration"


def _kept(label: str, pixel_size_um: float, side_px: int = 1200) -> CameraCalibration:
    return CameraCalibration(
        objective=label,
        image_shape_px=(side_px, side_px),
        matrix_um_per_px=((pixel_size_um, 0.0), (0.0, pixel_size_um)),
        pixel_size_um=pixel_size_um,
        rotation_deg=0.0,
        mirrored=False,
        residual_um=0.5,
        response=0.9,
        return_error_um=None,
        step_um=300.0,
    )


def _candidate(
    label: str,
    profile_um: float | None,
    kept_um: float | None = None,
    *,
    problem: str | None = None,
    side_px: int = 1200,
) -> ObjectiveCandidate:
    kept = None if kept_um is None else _kept(label, kept_um, side_px)
    if kept is None and problem is None:
        problem = "no camera calibration is kept there"
    return ObjectiveCandidate(label, profile_um, kept, problem)


def test_the_profiles_override_is_taken_whatever_is_kept() -> None:
    candidates = [
        _candidate(FOUR_X, 2.739, 2.739),
        _candidate(TEN_X, 1.124, 1.124),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=FORTY_X, well_diameter_um=6400.0
    )

    assert choice == RegisterChoice(
        FORTY_X, "the profile's [recipe] register_objective"
    )
    # Even with nothing at all known of the stand.
    assert choose_register_objective(
        [], map_objective=TEN_X, override=TEN_X, well_diameter_um=None
    ) == RegisterChoice(TEN_X, "the profile's [recipe] register_objective")


def test_the_largest_kept_pixel_size_lower_than_the_maps_is_chosen() -> None:
    candidates = [
        _candidate("a", 5.5, 5.5),
        _candidate(TEN_X, 1.124, 1.124),
        _candidate("b", 2.739, 2.739),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=None
    )

    assert choice == RegisterChoice("a", f"{LOWEST} (5.5 µm per pixel)")
    # The turret order does not decide when the sizes differ.
    reversed_choice = choose_register_objective(
        list(reversed(candidates)),
        map_objective=TEN_X,
        override=None,
        well_diameter_um=None,
    )
    assert reversed_choice.label == "a"


def test_the_order_is_the_kept_calibrations_measured_size_not_the_profiles() -> None:
    # The profile says which are lower than the map; the kept measurement orders them.
    candidates = [
        _candidate("p", 6.0, 2.6),
        _candidate("q", 2.5, 2.8),
        _candidate(TEN_X, 1.124, 1.124),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=None
    )

    assert choice == RegisterChoice("q", f"{LOWEST} (2.8 µm per pixel)")


def test_a_lower_objective_with_nothing_kept_is_passed_over_and_named() -> None:
    candidates = [
        _candidate(FOUR_X, 2.739),
        _candidate(TEN_X, 1.124, 1.124),
        _candidate(FORTY_X, 0.275, 0.275),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=6400.0
    )

    # D30's second example, word for word.
    assert choice == RegisterChoice(
        TEN_X, f"the map's objective: {FOUR_X}: no camera calibration is kept there"
    )
    # The kept problem the caller read is named as it is, and several are joined.
    other = [
        _candidate("w", 5.0, problem="measured 2026-11-01, 37.0 days ago, over 14"),
        _candidate(FOUR_X, 2.739),
        _candidate(TEN_X, 1.124),
    ]
    assert choose_register_objective(
        other, map_objective=TEN_X, override=None, well_diameter_um=None
    ) == RegisterChoice(
        TEN_X,
        "the map's objective: w: measured 2026-11-01, 37.0 days ago, over 14; "
        f"{FOUR_X}: no camera calibration is kept there",
    )


def test_a_field_that_holds_a_whole_well_is_passed_over() -> None:
    # The Ti2-E's 4x: 1200 px at 2.739 µm is a field of 3287 µm, over a well of 3000 µm.
    four = _candidate(FOUR_X, 2.739, 2.739)
    assert four.kept is not None
    field = max(fov_of(four.kept.matrix_um_per_px, four.kept.image_shape_px))
    assert round(field) == 3287
    candidates = [four, _candidate(TEN_X, 1.124, 1.124)]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=3000.0
    )

    assert choice == RegisterChoice(
        TEN_X,
        f"the map's objective: {FOUR_X}: its field of 3287 µm holds a whole well of "
        "3000 µm",
    )
    # A field equal to the well holds it too (check_frame's own test).
    assert (
        choose_register_objective(
            candidates, map_objective=TEN_X, override=None, well_diameter_um=field
        ).label
        == TEN_X
    )
    # No plate chosen yet: the field is not tested, and the same candidate is chosen.
    assert choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=None
    ) == RegisterChoice(FOUR_X, f"{LOWEST} (2.739 µm per pixel)")
    # A 96-well's well of 6400 µm holds no field of 3287.
    assert (
        choose_register_objective(
            candidates, map_objective=TEN_X, override=None, well_diameter_um=6400.0
        ).label
        == FOUR_X
    )


def test_a_field_too_large_falls_back_to_the_next_lower_objective() -> None:
    candidates = [
        _candidate("a", 5.5, 5.5),  # 6600 µm: holds a 6400 µm well
        _candidate("b", 2.739, 2.739),  # 3287 µm: does not
        _candidate(TEN_X, 1.124, 1.124),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=6400.0
    )

    assert choice == RegisterChoice("b", f"{LOWEST} (2.739 µm per pixel)")


def test_a_higher_magnification_with_a_kept_calibration_is_never_chosen() -> None:
    candidates = [
        _candidate(FORTY_X, 0.275, 0.275),
        _candidate(TEN_X, 1.124, 1.124),
        _candidate(TWENTY_X, 0.55, 0.55),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=6400.0
    )

    assert choice == RegisterChoice(
        TEN_X, "the map's objective: no lower objective has a pixel size"
    )
    # Nor one of the map's own size: "lower" is strictly larger.
    same = [_candidate("twin", 1.124, 1.124), _candidate(TEN_X, 1.124, 1.124)]
    assert (
        choose_register_objective(
            same, map_objective=TEN_X, override=None, well_diameter_um=None
        ).label
        == TEN_X
    )


def test_no_pixel_size_for_the_map_registers_at_the_map() -> None:
    candidates = [
        _candidate(FOUR_X, 2.739, 2.739),
        _candidate(TEN_X, None, 1.124),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=None
    )

    assert choice == RegisterChoice(
        TEN_X, f"the map's objective: {TEN_X} has no pixel size in the profile"
    )
    # A map objective that is not among the candidates has no size either.
    assert choose_register_objective(
        candidates[:1], map_objective=TEN_X, override=None, well_diameter_um=None
    ) == RegisterChoice(
        TEN_X, f"the map's objective: {TEN_X} has no pixel size in the profile"
    )


def test_a_lower_objective_with_no_pixel_size_in_the_profile_is_not_considered() -> (
    None
):
    candidates = [
        _candidate("Objective-2", None, 2.5),
        _candidate(TEN_X, 0.65, 0.65),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=6400.0
    )

    assert choice == RegisterChoice(
        TEN_X, "the map's objective: no lower objective has a pixel size"
    )


def test_a_tie_takes_the_turrets_order() -> None:
    candidates = [
        _candidate(TEN_X, 1.124, 1.124),
        _candidate("second", 2.739, 2.739),
        _candidate("first-is-later", 3.0, 2.739),
    ]

    choice = choose_register_objective(
        candidates, map_objective=TEN_X, override=None, well_diameter_um=None
    )

    assert choice.label == "second"
    swapped = [candidates[0], candidates[2], candidates[1]]
    assert (
        choose_register_objective(
            swapped, map_objective=TEN_X, override=None, well_diameter_um=None
        ).label
        == "first-is-later"
    )


def test_no_label_names_a_magnification() -> None:
    # A label is the turret's text: "Objective-2" and "x" say nothing, and the sizes decide.
    candidates = [
        _candidate("x", 2.0, 2.0),
        _candidate("Objective-2", 2.5, 2.5),
        _candidate("40x", 0.65, 0.65),
    ]

    choice = choose_register_objective(
        candidates, map_objective="40x", override=None, well_diameter_um=None
    )

    assert choice == RegisterChoice("Objective-2", f"{LOWEST} (2.5 µm per pixel)")


def test_the_rule_imports_only_slots_geometry_and_the_standard_library() -> None:
    tree = ast.parse(
        Path(str(register_objective_module.__file__)).read_text(encoding="utf-8")
    )
    found = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }

    assert found <= {
        "__future__",
        "collections.abc",
        "dataclasses",
        "smc.plugins.geometry",
        "smc.plugins.slots",
    }, found
