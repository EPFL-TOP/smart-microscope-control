"""scripts/dev/crop_shift_frames.py finds the 40x's calibration document of a run, however the stand typed its path (#1043)."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def crop() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "crop_shift_frames_script", ROOT / "scripts" / "dev" / "crop_shift_frames.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "typed",
    [
        "calibrations/position-3.json",
        "calibrations\\position-3.json",
        "C:\\Users\\lab\\scans\\t3\\calibrations\\position-3.json",
    ],
    ids=["posix", "windows-relative", "windows-absolute"],
)
def test_a_calibration_path_typed_on_windows_is_found_under_the_run_folder(
    crop: ModuleType, tmp_path: Path, typed: str
) -> None:
    # The record keeps the path as the stand's operator typed it; the run folder was then
    # copied to a machine whose Path does not split on a backslash.
    document = tmp_path / "calibrations" / "position-3.json"
    document.parent.mkdir()
    document.write_text("{}", encoding="utf-8")

    assert crop._calibration_document(typed, tmp_path) == document


def test_a_calibration_document_that_is_not_under_the_run_folder_stops_the_script(
    crop: ModuleType, tmp_path: Path
) -> None:
    with pytest.raises(SystemExit, match="is not under"):
        crop._calibration_document("calibrations\\position-9.json", tmp_path)
