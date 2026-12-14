"""``load_replay_set``: what it says when a recording cannot be replayed, with no stand and no recording (m1 §8, #741, #865).

The refusals that need a recording to copy (two cameras, a scan with no objective, a dry run) are
in ``tests/test_replay_stand_demo.py``; here is what a profile alone gives, and what a survey
built in a temporary folder gives (a survey needs no run document to be written).
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile

from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile
from smc.testing.replay_stand import (
    ReplaySurvey,
    load_replay_set,
    replay_lines,
    survey_matrix,
)

HEIGHT, WIDTH = 30, 44


def test_a_missing_run_is_named_as_typed_with_its_backslashes(tmp_path: Path) -> None:
    # A lab PC writes the share as a TOML literal string: `\\lab-share\scans\run.json`.
    # The message must show what was typed, not a repr that doubles every backslash
    # (a UNC path with four leading backslashes is not a path the operator can open).
    typed = r"\\lab-share\scans\run.json"
    path = tmp_path / "p.toml"
    path.write_text(
        '[microscope]\nname = "t"\n[replay]\nruns = [' + f"'{typed}'" + "]\n",
        encoding="utf-8",
    )

    with pytest.raises(ProfileError) as info:
        load_replay_set(Profile.load(path))

    message = str(info.value)
    assert f"runs: '{typed}' cannot be replayed" in message
    assert "\\\\\\\\lab-share" not in message


def test_a_profile_with_no_replay_table_has_no_set_to_load() -> None:
    with pytest.raises(ProfileError, match=r"no \[replay\] table"):
        load_replay_set(Profile.demo())


# -- a survey as a source (#865) ------------------------------------------------------


def write_survey(
    folder: Path,
    positions: list[tuple[float, float, float | None]],
    *,
    objective: str = "Fluar 5x/0.25 M27",
    shape: tuple[int, int] = (HEIGHT, WIDTH),
) -> Path:
    """A survey in the probe's shape: one TIFF per ``(x, y, z)`` and the ``index.json`` that lists them."""
    folder.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    for number, (x_um, y_um, z_um) in enumerate(positions):
        name = f"r{number:02d}_c00.tif"
        tifffile.imwrite(folder / name, np.full(shape, 100 + number, dtype=np.uint16))
        record: dict[str, Any] = {
            "file": name,
            "xy_um": [x_um, y_um],
            "objective": objective,
        }
        if z_um is not None:
            record["z_um"] = z_um
        records.append(record)
    index = folder / "index.json"
    index.write_text(json.dumps(records), encoding="utf-8")
    return index


def survey_block(
    index: str,
    *,
    well: str = "b4",
    pixel_size_um: float = 3.7,
    rotation_deg: float = 33.3,
    mirrored: bool = True,
) -> str:
    """One ``[[replay.surveys]]``: numbers that are none of the shipped profile's, a well typed in lower case."""
    return (
        "[[replay.surveys]]\n"
        f"index = '{index}'\n"
        f'well = "{well}"\n'
        f"pixel_size_um = {pixel_size_um}\n"
        f"camera_rotation_deg = {rotation_deg}\n"
        f"mirrored = {str(mirrored).lower()}\n"
        'measured = "2026-12-11, typed for the test"\n'
    )


def survey_profile(path: Path, surveys: str, *, camera: str = "") -> Profile:
    """A profile whose ``[replay]`` is made of the given ``[[replay.surveys]]`` blocks."""
    file = path / "p.toml"
    file.write_text(
        '[microscope]\nname = "t"\n' + camera + "[replay]\nmatch_um = 2.5\n" + surveys,
        encoding="utf-8",
    )
    return Profile.load(file)


def test_a_missing_survey_is_named_as_typed_with_its_backslashes(
    tmp_path: Path,
) -> None:
    typed = r"\\lab-share\surveys\well1\index.json"

    with pytest.raises(ProfileError) as info:
        load_replay_set(survey_profile(tmp_path, survey_block(typed)))

    message = str(info.value)
    assert f"surveys: '{typed}' cannot be replayed" in message
    assert "\\\\\\\\lab-share" not in message


def test_load_builds_the_survey_objective_with_the_declared_camera(
    tmp_path: Path,
) -> None:
    index = write_survey(
        tmp_path / "grid",
        [(-7080.0, 3336.0, 4000.0), (-7020.0, 3336.0, 4003.0), (-7080.0, 3276.0, None)],
    )

    loaded = load_replay_set(survey_profile(tmp_path, survey_block("grid/index.json")))

    # The camera is the profile's three numbers (second layer, after the section's own),
    # in the convention `survey_matrix` writes once.
    (objective,) = loaded.objectives.values()
    assert objective.objective == "Fluar 5x/0.25 M27"
    assert objective.pixel_size_um == 3.7
    assert objective.matrix_um_per_px == survey_matrix(3.7, 33.3, True)
    assert objective.image_shape_px == (HEIGHT, WIDTH)
    assert objective.wells == ("B4",)
    assert [(f.x_um, f.y_um, f.z_um) for f in objective.frames] == [
        (-7080.0, 3336.0, 4000.0),
        (-7020.0, 3336.0, 4003.0),
        (-7080.0, 3276.0, None),
    ]
    assert {f.run for f in objective.frames} == {"grid/index.json"}
    assert all(f.well == "B4" for f in objective.frames)
    # The runs are the index as typed; the survey carries the numbers and the measured line.
    assert loaded.runs == ("grid/index.json",)
    assert loaded.surveys == (
        ReplaySurvey(
            index="grid/index.json",
            well="B4",
            objective="Fluar 5x/0.25 M27",
            frames=3,
            pixel_size_um=3.7,
            camera_rotation_deg=33.3,
            mirrored=True,
            measured="2026-12-11, typed for the test",
        ),
    )
    # The median recorded Z of the frames that have one; a frame with none is not a zero.
    assert loaded.z_origin_um == statistics.median([4000.0, 4003.0])
    assert loaded.match_um == 2.5
    # A frame reads its own file, when asked.
    assert int(objective.frames[1].image()[0, 0]) == 101
    assert index.is_file()


def test_two_surveys_of_one_objective_are_one_set_in_order_when_their_cameras_agree(
    tmp_path: Path,
) -> None:
    write_survey(tmp_path / "a", [(-7080.0, 3336.0, 4000.0), (-7020.0, 3336.0, 4000.0)])
    write_survey(tmp_path / "b", [(100.0, 200.0, 4000.0)])
    block = survey_block("a/index.json", well="B4") + survey_block(
        "b/index.json", well="c2"
    )

    loaded = load_replay_set(survey_profile(tmp_path, block))

    (objective,) = loaded.objectives.values()
    assert [(f.run, f.well) for f in objective.frames] == [
        ("a/index.json", "B4"),
        ("a/index.json", "B4"),
        ("b/index.json", "C2"),
    ]
    assert objective.wells == ("B4", "C2")
    assert loaded.runs == ("a/index.json", "b/index.json")


@pytest.mark.parametrize(
    "other",
    [
        {"rotation_deg": 40.0},
        {"mirrored": False},
        {"pixel_size_um": 3.8},
    ],
    ids=["a different turn", "a different mirror", "a different pixel size"],
)
def test_two_surveys_of_one_objective_with_two_cameras_are_refused_naming_both(
    tmp_path: Path, other: dict[str, Any]
) -> None:
    write_survey(tmp_path / "a", [(-7080.0, 3336.0, 4000.0)])
    write_survey(tmp_path / "b", [(100.0, 200.0, 4000.0)])
    block = survey_block("a/index.json") + survey_block("b/index.json", **other)

    with pytest.raises(ProfileError) as info:
        load_replay_set(survey_profile(tmp_path, block))

    message = str(info.value)
    assert "'a/index.json' and 'b/index.json'" in message
    assert "different cameras" in message


def test_a_survey_whose_frames_are_another_shape_than_a_companions_is_refused(
    tmp_path: Path,
) -> None:
    write_survey(tmp_path / "a", [(-7080.0, 3336.0, 4000.0)])
    write_survey(tmp_path / "b", [(100.0, 200.0, 4000.0)], shape=(WIDTH, HEIGHT))
    block = survey_block("a/index.json") + survey_block("b/index.json")

    with pytest.raises(ProfileError, match="different cameras"):
        load_replay_set(survey_profile(tmp_path, block))


def test_a_survey_pixel_size_that_disagrees_with_the_cameras_entry_is_refused(
    tmp_path: Path,
) -> None:
    write_survey(tmp_path / "grid", [(-7080.0, 3336.0, 4000.0)])
    entry = '[camera]\npixel_size_um = { "Fluar 5x/0.25 M27" = 3.9 }\n'

    with pytest.raises(ProfileError) as info:
        load_replay_set(
            survey_profile(tmp_path, survey_block("grid/index.json"), camera=entry)
        )

    message = str(info.value)
    assert "[camera] pixel_size_um for 'Fluar 5x/0.25 M27' is 3.9" in message
    assert "3.7" in message
    # Within 0.1 %: the profile's entry and the survey's are one number.
    near = '[camera]\npixel_size_um = { "Fluar 5x/0.25 M27" = 3.7003 }\n'
    loaded = load_replay_set(
        survey_profile(tmp_path, survey_block("grid/index.json"), camera=near)
    )
    assert next(iter(loaded.objectives.values())).pixel_size_um == 3.7


def test_a_survey_whose_files_are_lost_is_refused_naming_the_index_as_typed(
    tmp_path: Path,
) -> None:
    write_survey(tmp_path / "grid", [(-7080.0, 3336.0, 4000.0), (0.0, 0.0, 4000.0)])
    (tmp_path / "grid" / "r01_c00.tif").unlink()

    with pytest.raises(ProfileError) as info:
        load_replay_set(survey_profile(tmp_path, survey_block("grid/index.json")))

    message = str(info.value)
    assert "surveys: 'grid/index.json' cannot be replayed" in message
    assert "r01_c00.tif" in message


def test_replay_lines_say_the_surveys_camera_is_typed_and_not_measured(
    tmp_path: Path,
) -> None:
    write_survey(tmp_path / "grid", [(-7080.0, 3336.0, 4000.0)])
    loaded = load_replay_set(survey_profile(tmp_path, survey_block("grid/index.json")))

    lines = replay_lines(loaded)

    assert lines[0] == "Replay: 1 recorded frames from grid/index.json"
    assert lines[1] == (
        f"  'Fluar 5x/0.25 M27': 1 frames of B4, 3.7000 \u00b5m per pixel, {WIDTH} x {HEIGHT}"
    )
    assert lines[2] == (
        "  survey 'grid/index.json' (B4): the camera is typed in the profile, not "
        "measured from the frames: 3.7000 \u00b5m per pixel, rotation 33.3 deg, "
        "mirrored (2026-12-11, typed for the test)"
    )
    # The doctor prints through cp1252 on a Windows console: only the micro sign is not ASCII.
    for line in lines:
        line.encode("cp1252")
        assert {c for c in line if ord(c) > 127} <= {"\u00b5"}


def test_replay_lines_put_each_survey_under_its_own_objective_and_say_not_mirrored(
    tmp_path: Path,
) -> None:
    # Two objectives, one survey each: the 5x mirrored, the 10x upright. A survey's line
    # follows its own objective's line, never another's.
    write_survey(tmp_path / "a", [(-7080.0, 3336.0, 4000.0)])
    write_survey(
        tmp_path / "b",
        [(100.0, 200.0, 4000.0)],
        objective="Plan-Apo 10x/0.45",
        shape=(WIDTH, HEIGHT),
    )
    block = survey_block("a/index.json") + survey_block(
        "b/index.json", well="c2", pixel_size_um=0.9, rotation_deg=-41.0, mirrored=False
    )
    loaded = load_replay_set(survey_profile(tmp_path, block))

    lines = replay_lines(loaded)

    assert lines[1].startswith("  'Fluar 5x/0.25 M27': 1 frames of B4")
    assert lines[2].startswith("  survey 'a/index.json' (B4):")
    assert lines[2].endswith(", mirrored (2026-12-11, typed for the test)")
    assert lines[3].startswith("  'Plan-Apo 10x/0.45': 1 frames of C2")
    assert lines[4] == (
        "  survey 'b/index.json' (C2): the camera is typed in the profile, not "
        "measured from the frames: 0.9000 \u00b5m per pixel, rotation -41 deg, "
        "not mirrored (2026-12-11, typed for the test)"
    )
    assert sum(line.startswith("  survey ") for line in lines) == 2


def test_the_survey_z_origin_is_the_median_of_the_recorded_z_not_the_mean(
    tmp_path: Path,
) -> None:
    # Three recorded Z and one frame without: the median (4003) is not the mean (4011).
    write_survey(
        tmp_path / "grid",
        [
            (-7080.0, 3336.0, 4000.0),
            (-7020.0, 3336.0, 4030.0),
            (-7080.0, 3276.0, 4003.0),
            (-7020.0, 3276.0, None),
        ],
    )

    loaded = load_replay_set(survey_profile(tmp_path, survey_block("grid/index.json")))

    assert loaded.z_origin_um == 4003.0
