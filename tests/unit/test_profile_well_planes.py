"""``[sample] well_plane_um`` and ``lock_follows_offset``: what the profile takes and refuses (m5 §30.13 D66)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from smc.hardware.errors import ProfileError
from smc.hardware.profile import MAX_WELL_PLANE_UM, Profile, SampleSection
from smc.testing.sample_stand import sample_lines

DEMO_SAMPLE = Path(__file__).resolve().parents[2] / "profiles" / "demo-sample.toml"


def test_a_section_without_the_keys_is_one_flat_plane_and_the_demos_lock() -> None:
    section = SampleSection()

    assert section.well_plane_um == {}
    assert section.lock_follows_offset is False
    assert "one flat plane at z = 0" in sample_lines(section)[1]
    assert len(sample_lines(section)) == 3


def test_the_wells_are_normalised_and_kept_with_their_planes() -> None:
    section = SampleSection(well_plane_um={"b03": 15.0, "H12": -40})

    assert section.well_plane_um == {"B3": 15.0, "H12": -40.0}


@pytest.mark.parametrize(
    ("planes", "words"),
    [
        ({"Z99": 1.0}, "which is not a well of the 96-well plate"),
        ({"B3": 1.0, "b03": 2.0}, "B3"),
        ({"B3": MAX_WELL_PLANE_UM + 1.0}, "200"),
        ({"B3": -MAX_WELL_PLANE_UM - 1.0}, "200"),
        ({"B3": math.inf}, "B3"),
        ({"B3": True}, "B3"),
        ({"B3": "high"}, "B3"),
    ],
)
def test_a_plane_that_is_not_a_well_or_not_a_number_within_200_is_refused(
    planes: dict[str, Any], words: str
) -> None:
    with pytest.raises(ValidationError, match=words):
        SampleSection(well_plane_um=planes)


def test_the_limit_is_200_um_and_its_edge_is_taken() -> None:
    assert MAX_WELL_PLANE_UM == 200.0
    assert SampleSection(well_plane_um={"A1": 200.0}).well_plane_um == {"A1": 200.0}


def test_a_lock_that_follows_with_no_factor_is_refused_naming_both_keys(
    tmp_path: Path,
) -> None:
    text = DEMO_SAMPLE.read_text(encoding="utf-8").replace(
        "# lock_follows_offset = false", "lock_follows_offset = true\n#"
    )
    path = tmp_path / "lock-without-factor.toml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ProfileError) as refused:
        Profile.load(path)

    assert "[sample] lock_follows_offset" in str(refused.value)
    assert "[autofocus] offset_per_um" in str(refused.value)


def test_the_shipped_demo_sample_leaves_both_keys_off() -> None:
    sample = Profile.load(DEMO_SAMPLE).sample

    assert sample is not None
    assert sample.well_plane_um == {}
    assert sample.lock_follows_offset is False


def test_sample_lines_name_the_planes_and_the_lock_when_set() -> None:
    lines = sample_lines(
        SampleSection(well_plane_um={"B3": 15.0}, lock_follows_offset=True)
    )

    assert "each well's cells at the Z of well_plane_um" in lines[1]
    assert lines[3] == "  the wells' planes: B3 +15.0 µm"
    assert lines[4].startswith("  the autofocus's lock holds Z at its offset")
    for line in lines:
        line.encode("cp1252")
