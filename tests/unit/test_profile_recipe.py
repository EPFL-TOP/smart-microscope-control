"""The profile's ``[recipe]`` table: the two objectives the recipe from the plate to the NIS list turns to (m5 §28.2 D5, #772).

They are the stand's, so a profile names them, by the turret's labels; a recipe that registers at
one objective and has none to scan at, or turns to the one it is at, is refused at the load, where
the owner reads the fix, and never at the stand.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile, RecipeSection

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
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
    body = f'[recipe]\nregister_objective = "{TEN_X}"\nscan_objective = "{FORTY_X}"\n'

    loaded = Profile.load(_write(tmp_path / "p.toml", body)).recipe

    assert loaded.register_objective == TEN_X
    assert loaded.scan_objective == FORTY_X


def test_a_profile_without_the_table_names_no_recipe_objectives(
    tmp_path: Path,
) -> None:
    loaded = Profile.load(_write(tmp_path / "p.toml", "")).recipe

    assert loaded == RecipeSection()
    assert (loaded.register_objective, loaded.scan_objective) == (None, None)
    assert Profile.demo().recipe == loaded


@pytest.mark.parametrize(
    "line",
    [f'register_objective = "{TEN_X}"', f'scan_objective = "{FORTY_X}"'],
    ids=["register-only", "scan-only"],
)
def test_one_recipe_objective_without_the_other_is_refused(
    tmp_path: Path, line: str
) -> None:
    error = _load_error(tmp_path, f"[recipe]\n{line}\n")

    assert "register_objective and scan_objective go together" in error


@pytest.mark.parametrize("blank", ['""', '"   "'], ids=["empty", "spaces"])
def test_a_blank_recipe_objective_is_refused(tmp_path: Path, blank: str) -> None:
    error = _load_error(
        tmp_path,
        f'[recipe]\nregister_objective = {blank}\nscan_objective = "{FORTY_X}"\n',
    )

    assert "register_objective must name an objective by its turret label" in error


def test_the_same_objective_twice_is_refused(tmp_path: Path) -> None:
    error = _load_error(
        tmp_path,
        f'[recipe]\nregister_objective = "{TEN_X}"\nscan_objective = "{TEN_X}"\n',
    )

    assert f"register_objective and scan_objective are both '{TEN_X}'" in error


def test_an_unknown_recipe_key_is_refused(tmp_path: Path) -> None:
    error = _load_error(tmp_path, f'[recipe]\nobjective = "{TEN_X}"\n')

    assert "recipe" in error
    assert "objective" in error


def test_the_ti2_and_demo_sample_profiles_name_their_recipe_objectives() -> None:
    ti2 = Profile.load(PROFILES / "nikon-ti2.toml").recipe
    demo = Profile.load(PROFILES / "demo-sample.toml").recipe

    # Session 7's labels (#737): registered at the 10x, scanned at the 40x.
    assert (ti2.register_objective, ti2.scan_objective) == (TEN_X, FORTY_X)
    assert (demo.register_objective, demo.scan_objective) == (
        "Nikon 10X S Fluor",
        "Nikon 40X Plan Fluor ELWD",
    )
