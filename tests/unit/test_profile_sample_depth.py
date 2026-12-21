"""``[sample] depth_of_field_um``: what the profile takes and refuses (m1 §8 D9, #1070)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from smc.hardware.profile import MAX_DEPTH_OF_FIELD_UM, Profile, SampleSection
from smc.testing.sample_stand import sample_lines

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
FORTY = "Nikon 40X Plan Fluor ELWD"


def test_a_section_without_the_key_has_no_depth_of_field_and_says_nothing_of_it() -> (
    None
):
    section = SampleSection()

    assert section.depth_of_field_um == {}
    assert len(sample_lines(section)) == 3
    assert not any("depth" in line for line in sample_lines(section))


def test_a_depth_of_field_is_kept_per_objective_as_a_float() -> None:
    section = SampleSection(depth_of_field_um={FORTY: 3, "Nikon 10X S Fluor": 12.5})

    assert section.depth_of_field_um == {FORTY: 3.0, "Nikon 10X S Fluor": 12.5}
    assert all(isinstance(v, float) for v in section.depth_of_field_um.values())


@pytest.mark.parametrize(
    "depth",
    [
        pytest.param(0.0, id="zero"),
        pytest.param(-3.0, id="negative"),
        pytest.param(math.nan, id="nan"),
        pytest.param(math.inf, id="inf"),
        pytest.param(-math.inf, id="minus-inf"),
        pytest.param(MAX_DEPTH_OF_FIELD_UM + 0.5, id="above-the-bound"),
        pytest.param(True, id="a-bool"),
        pytest.param(False, id="false"),
        pytest.param("3", id="a-text"),
    ],
)
def test_depth_of_field_refuses_zero_negative_nan_inf_above_1000_a_bool_and_a_text(
    depth: Any,
) -> None:
    with pytest.raises(ValidationError, match="depth_of_field_um"):
        SampleSection(depth_of_field_um={FORTY: depth})


def test_depth_of_field_refuses_an_empty_label() -> None:
    for label in ("", "   "):
        with pytest.raises(ValidationError, match="depth_of_field_um must name"):
            SampleSection(depth_of_field_um={label: 3.0})


def test_the_bound_is_1000_um_and_its_edge_is_taken() -> None:
    assert MAX_DEPTH_OF_FIELD_UM == 1000.0
    section = SampleSection(depth_of_field_um={FORTY: 1000.0})
    assert section.depth_of_field_um == {FORTY: 1000.0}


def test_depth_of_field_is_empty_by_default_and_demo_sample_does_not_change() -> None:
    # The kind stand keeps one blur law for every objective (D9): the table is for
    # the rough stand's catalogue, never for demo-sample.toml.
    for name in ("demo-sample", "demo-zeiss", "demo-sample-rough"):
        sample = Profile.load(PROFILES / f"{name}.toml").sample
        assert sample is not None
        assert sample.depth_of_field_um == {}, name
