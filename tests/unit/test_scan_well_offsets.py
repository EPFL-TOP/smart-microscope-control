"""``ScanParams.well_offsets``: what the scan takes and refuses before it runs (m5 §30.13 D68)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from smc.plugins import parse_params
from smc.plugins.scan.plugin import ScanParams


def test_the_offsets_are_json_of_wells_normalised() -> None:
    params = parse_params(
        ScanParams, ['well_offsets={"b02": 0, "B3": 150.5}', "autofocus=required"]
    )

    assert params.well_offsets == {"B2": 0.0, "B3": 150.5}


def test_no_offsets_is_the_default() -> None:
    assert ScanParams().well_offsets is None


def test_offsets_with_the_autofocus_off_are_refused() -> None:
    with pytest.raises(
        ValidationError, match="autofocus=required or autofocus=if-engaged"
    ):
        ScanParams(autofocus="off", well_offsets={"B2": 0.0})


@pytest.mark.parametrize("autofocus", ["required", "if-engaged"])
def test_offsets_are_taken_with_an_autofocus_the_scan_uses(autofocus: str) -> None:
    params = ScanParams(autofocus=autofocus, well_offsets={"B2": 0.0})  # type: ignore[arg-type]

    assert params.well_offsets == {"B2": 0.0}


def test_offsets_with_a_focus_on_the_cells_are_refused() -> None:
    with pytest.raises(ValidationError, match="cell_focus=off"):
        ScanParams(cell_focus="per-field", well_offsets={"B2": 0.0})


def test_a_well_named_twice_is_refused() -> None:
    with pytest.raises(ValidationError, match="names B2 twice"):
        ScanParams(well_offsets={"B2": 0.0, "b02": 1.0})


def test_an_offset_that_is_not_a_number_is_refused() -> None:
    with pytest.raises(ValidationError):
        ScanParams(well_offsets={"B2": float("nan")})
