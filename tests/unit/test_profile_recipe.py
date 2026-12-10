"""The profile's ``[recipe]`` table: the objectives the recipe from the plate to the NIS list turns to (m5 §28.2 D5, §28.12 D29, #772, #846).

They are the stand's, so a profile names them, by the turret's labels; a recipe that maps at
one objective and has none to scan at, or turns to the one it is at, is refused at the load, where
the owner reads the fix, and never at the stand. ``register_objective`` is the override of the
registration objective's rule; a profile written before version 5 maps where it registers.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile, RecipeSection

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
FOUR_X = "1-Plan Fluor 4x"
TEN_X = "2-Plan Fluor 10x"
FORTY_X = "3-Plan Apo LmbdD0.25 40x"


def _write(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[microscope]\nname = "t"\n' + body, encoding="utf-8")
    return path


def _load_error(tmp_path: Path, body: str) -> str:
    with pytest.raises(ProfileError) as info:
        Profile.load(_write(tmp_path / "p.toml", body))
    return str(info.value)


def test_recipe_objectives_load(tmp_path: Path) -> None:
    body = (
        f'[recipe]\nregister_objective = "{FOUR_X}"\nmap_objective = "{TEN_X}"\n'
        f'scan_objective = "{FORTY_X}"\n'
    )

    loaded = Profile.load(_write(tmp_path / "p.toml", body)).recipe

    assert loaded.register_objective == FOUR_X
    assert loaded.map_objective == TEN_X
    assert loaded.map_label == TEN_X
    assert loaded.scan_objective == FORTY_X
    # m3 §34 D9: the shift between the map and the scan objectives is measured unless the
    # profile says otherwise.
    assert loaded.measure_objective_shift is True


def test_measure_objective_shift_false_loads(tmp_path: Path) -> None:
    body = (
        f'[recipe]\nmap_objective = "{TEN_X}"\nscan_objective = "{FORTY_X}"\n'
        "measure_objective_shift = false\n"
    )
    loaded = Profile.load(_write(tmp_path / "p.toml", body)).recipe
    assert loaded.measure_objective_shift is False


def test_a_profile_before_version_five_maps_at_its_register_objective(
    tmp_path: Path,
) -> None:
    body = f'[recipe]\nregister_objective = "{TEN_X}"\nscan_objective = "{FORTY_X}"\n'

    loaded = Profile.load(_write(tmp_path / "p.toml", body)).recipe

    # D29: no map_objective, so the map is the register objective's, as in version 4,
    # and naming it is an override of the rule.
    assert loaded.map_objective is None
    assert loaded.map_label == TEN_X
    assert loaded.register_objective == TEN_X


def test_a_profile_with_a_map_objective_and_no_override_names_no_register_objective(
    tmp_path: Path,
) -> None:
    body = f'[recipe]\nmap_objective = "{TEN_X}"\nscan_objective = "{FORTY_X}"\n'

    loaded = Profile.load(_write(tmp_path / "p.toml", body)).recipe

    assert (loaded.register_objective, loaded.map_label) == (None, TEN_X)


def test_a_profile_without_the_table_names_no_recipe_objectives(
    tmp_path: Path,
) -> None:
    loaded = Profile.load(_write(tmp_path / "p.toml", "")).recipe

    assert loaded == RecipeSection()
    assert (
        loaded.register_objective,
        loaded.map_objective,
        loaded.map_label,
        loaded.scan_objective,
    ) == (None, None, None, None)
    assert Profile.demo().recipe == loaded


@pytest.mark.parametrize(
    "line",
    [f'register_objective = "{TEN_X}"', f'map_objective = "{TEN_X}"'],
    ids=["register-only", "map-only"],
)
def test_a_map_or_register_objective_without_a_scan_objective_is_refused(
    tmp_path: Path, line: str
) -> None:
    error = _load_error(tmp_path, f"[recipe]\n{line}\n")

    assert "scan_objective goes with map_objective" in error


def test_scan_without_a_map_or_register_objective_is_refused(tmp_path: Path) -> None:
    error = _load_error(tmp_path, f'[recipe]\nscan_objective = "{FORTY_X}"\n')

    assert "scan_objective goes with map_objective" in error


@pytest.mark.parametrize("key", ["register_objective", "map_objective"])
@pytest.mark.parametrize("blank", ['""', '"   "'], ids=["empty", "spaces"])
def test_a_blank_recipe_objective_is_refused(
    tmp_path: Path, key: str, blank: str
) -> None:
    error = _load_error(
        tmp_path,
        f'[recipe]\n{key} = {blank}\nscan_objective = "{FORTY_X}"\n',
    )

    assert f"{key} must name an objective by its turret label" in error


@pytest.mark.parametrize("blank", ['""', '"   "'], ids=["empty", "spaces"])
def test_a_blank_scan_objective_is_refused(tmp_path: Path, blank: str) -> None:
    error = _load_error(
        tmp_path,
        f'[recipe]\nmap_objective = "{TEN_X}"\nscan_objective = {blank}\n',
    )

    assert "scan_objective must name an objective by its turret label" in error


def test_the_scan_objective_equal_to_the_map_objective_is_refused(
    tmp_path: Path,
) -> None:
    error = _load_error(
        tmp_path,
        f'[recipe]\nmap_objective = "{TEN_X}"\nscan_objective = "{TEN_X}"\n',
    )

    assert f"map_objective and scan_objective are both '{TEN_X}'" in error


def test_the_scan_objective_equal_to_the_register_objective_is_refused(
    tmp_path: Path,
) -> None:
    error = _load_error(
        tmp_path,
        f'[recipe]\nregister_objective = "{FORTY_X}"\nmap_objective = "{TEN_X}"\n'
        f'scan_objective = "{FORTY_X}"\n',
    )

    assert f"register_objective and scan_objective are both '{FORTY_X}'" in error


def test_register_equal_to_map_is_allowed(tmp_path: Path) -> None:
    body = (
        f'[recipe]\nregister_objective = "{TEN_X}"\nmap_objective = "{TEN_X}"\n'
        f'scan_objective = "{FORTY_X}"\n'
    )

    loaded = Profile.load(_write(tmp_path / "p.toml", body)).recipe

    assert (loaded.register_objective, loaded.map_label) == (TEN_X, TEN_X)


def test_an_unknown_recipe_key_is_refused(tmp_path: Path) -> None:
    error = _load_error(tmp_path, f'[recipe]\nobjective = "{TEN_X}"\n')

    assert "recipe" in error
    assert "objective" in error


def test_the_ti2_and_demo_sample_profiles_name_their_recipe_objectives() -> None:
    ti2 = Profile.load(PROFILES / "nikon-ti2.toml").recipe
    demo = Profile.load(PROFILES / "demo-sample.toml").recipe

    # Session 7's labels (#737): mapped at the 10x, scanned at the 40x; the registration
    # objective is the rule's (m5 §28.12 D29), so neither profile names it.
    assert (ti2.register_objective, ti2.map_objective, ti2.scan_objective) == (
        None,
        TEN_X,
        FORTY_X,
    )
    assert (demo.register_objective, demo.map_objective, demo.scan_objective) == (
        None,
        "Nikon 10X S Fluor",
        "Nikon 40X Plan Fluor ELWD",
    )
