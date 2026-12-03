"""The date a camera calibration was measured on, and the one it was reused on (#735, F15).

A reuse copies the calibration into the run document of another position, and the
runner stamps that record with the time of the copy. The records here are written the
way the two real ones of session 7 were: the 40x measured on 2026-11-24, then copied
into plate 1's ``calibrations/position-3.json`` on 2026-12-01, and what reads a
calibration afterwards must still say 2026-11-24.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from smc.plugins.camera_calibration.plugin import (
    calibration_dated,
    calibration_from,
)
from smc.plugins.errors import PluginRunError
from smc.plugins.slots import CameraCalibration
from smc.run import StageRecord, StageStatus, write_stage
from smc.ui.controller import _read_calibration

OBJECTIVE = "3-Plan Apo LmbdD0.25 40x"
MEASURED = datetime(2026, 11, 24, 11, 7, 13, tzinfo=timezone.utc)
FIRST_REUSE = datetime(2026, 12, 1, 11, 40, 39, tzinfo=timezone.utc)
SECOND_REUSE = datetime(2026, 12, 2, 8, 15, 0, tzinfo=timezone.utc)
MEASURED_TEXT = "2026-11-24T11:07:13+00:00"
FIRST_REUSE_TEXT = "2026-12-01T11:40:39+00:00"
SECOND_REUSE_TEXT = "2026-12-02T08:15:00+00:00"


def _line(source: str, when: str) -> str:
    """The line ``camera-calibration`` writes on a reuse, as a document of session 7 holds it."""
    return f"camera calibration reused from {source}, measured {when}"


def _write(
    path: Path,
    finished: datetime | None,
    *,
    reused_from: str | None = None,
    assumed: tuple[str, ...] = (),
) -> Path:
    result = CameraCalibration(
        objective=OBJECTIVE,
        image_shape_px=(1200, 1200),
        matrix_um_per_px=((0.275, 0.0), (0.0, -0.275)),
        pixel_size_um=0.275,
        rotation_deg=177.0,
        mirrored=False,
        residual_um=0.01,
        response=0.97,
        return_error_um=None if reused_from is not None else 0.2,
        step_um=48.0,
        reused_from=reused_from,
        assumed=assumed,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    write_stage(
        path,
        StageRecord(
            plugin="camera-calibration",
            provides="camera-calibration",
            attempt="a1",
            status=StageStatus.done,
            started_utc=finished or MEASURED,
            finished_utc=finished,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=result.model_dump(mode="json"),
        ),
    )
    return path


def _read(path: Path) -> tuple[str, str | None]:
    dated = calibration_dated("scan-plan", path, profile="demo", dry_run=False)
    return dated.measured, dated.reused


def test_a_measurement_is_dated_by_its_own_record(tmp_path: Path) -> None:
    original = _write(tmp_path / "train" / "position-3.json", MEASURED)

    assert _read(original) == (MEASURED_TEXT, None)


def test_a_reuse_is_dated_by_the_measurement_it_copied_not_by_the_reuse(
    tmp_path: Path,
) -> None:
    # Plate 1's and plate 2's documents of session 7, in the shape the real ones have.
    original = tmp_path / "train" / "position-3.json"
    reuse = _write(
        tmp_path / "p1" / "position-3.json",
        FIRST_REUSE,
        reused_from=original.as_posix(),
        assumed=(_line(original.as_posix(), MEASURED_TEXT),),
    )

    assert _read(reuse) == (MEASURED_TEXT, FIRST_REUSE_TEXT)


def test_a_reuse_of_a_reuse_is_dated_by_the_original_measurement(
    tmp_path: Path,
) -> None:
    # The line of a reuse written after #735 names the measurement's date, so the
    # second step of a chain holds it twice ...
    original = tmp_path / "train" / "position-3.json"
    first = tmp_path / "p1" / "position-3.json"
    second = _write(
        tmp_path / "p2" / "position-3.json",
        SECOND_REUSE,
        reused_from=first.as_posix(),
        assumed=(
            _line(original.as_posix(), MEASURED_TEXT),
            _line(first.as_posix(), MEASURED_TEXT),
        ),
    )
    # ... and one written before it holds the first reuse's time on its second line:
    # the first line is the measurement's, whatever the second says.
    legacy = _write(
        tmp_path / "p3" / "position-3.json",
        SECOND_REUSE,
        reused_from=first.as_posix(),
        assumed=(
            _line(original.as_posix(), MEASURED_TEXT),
            _line(first.as_posix(), FIRST_REUSE_TEXT),
        ),
    )

    assert _read(second) == (MEASURED_TEXT, SECOND_REUSE_TEXT)
    assert _read(legacy) == (MEASURED_TEXT, SECOND_REUSE_TEXT)


@pytest.mark.parametrize(
    "lines",
    [
        (),
        ("the pixel size is the profile's",),
        (f"camera calibration reused from x.json, measured {FIRST_REUSE_TEXT[:-6]}z!",),
        ("camera calibration reused from x.json, measured 2026-13-45T99:00:00+00:00",),
    ],
    ids=["no line", "other line", "not a time", "not a date"],
)
def test_a_reuse_whose_date_cannot_be_read_is_an_unknown_time_never_the_reuse_date(
    lines: tuple[str, ...], tmp_path: Path
) -> None:
    # A hand-edited record is data (FM-125): the page says it does not know, it does not
    # fall back to the time of the copy, which is the mistake of #735.
    reuse = _write(
        tmp_path / "position-3.json",
        FIRST_REUSE,
        reused_from="x.json",
        assumed=lines,
    )

    assert _read(reuse) == ("at an unknown time", FIRST_REUSE_TEXT)


def test_a_reuse_that_says_its_own_unknown_time_stays_an_unknown_time(
    tmp_path: Path,
) -> None:
    reuse = _write(
        tmp_path / "position-3.json",
        FIRST_REUSE,
        reused_from="x.json",
        assumed=(_line("x.json", "at an unknown time"),),
    )

    assert _read(reuse) == ("at an unknown time", FIRST_REUSE_TEXT)


def test_a_chain_whose_original_has_no_time_is_an_unknown_time_not_the_first_copy(
    tmp_path: Path,
) -> None:
    # Written before #735: the original had no ``finished_utc``, so its line says so, and the
    # second line names the first copy's time. The first line is the measurement's, unknown.
    chain = _write(
        tmp_path / "position-3.json",
        SECOND_REUSE,
        reused_from="b.json",
        assumed=(
            _line("a.json", "at an unknown time"),
            _line("b.json", FIRST_REUSE_TEXT),
        ),
    )

    assert _read(chain) == ("at an unknown time", SECOND_REUSE_TEXT)


def test_a_path_that_names_a_measurement_date_does_not_move_the_date(
    tmp_path: Path,
) -> None:
    source = "runs/2020-01-01, measured 2020-01-01T00:00:00+00:00/position-3.json"
    reuse = _write(
        tmp_path / "position-3.json",
        FIRST_REUSE,
        reused_from=source,
        assumed=(_line(source, MEASURED_TEXT),),
    )

    assert _read(reuse) == (MEASURED_TEXT, FIRST_REUSE_TEXT)


def test_calibration_from_keeps_its_two_values_and_the_measurement_date(
    tmp_path: Path,
) -> None:
    # m3 §20.3 fixes this function's shape; ``plate-check`` and the page's older readers
    # unpack two values.
    original = tmp_path / "train" / "position-3.json"
    reuse = _write(
        tmp_path / "p1" / "position-3.json",
        FIRST_REUSE,
        reused_from=original.as_posix(),
        assumed=(_line(original.as_posix(), MEASURED_TEXT),),
    )

    found, measured = calibration_from(
        "scan-plan", reuse, profile="demo", dry_run=False
    )

    assert found.reused_from == original.as_posix()
    assert measured == MEASURED_TEXT


def test_a_record_with_no_time_is_an_unknown_time_both_ways(tmp_path: Path) -> None:
    measured = _write(tmp_path / "a.json", None)
    reuse = _write(
        tmp_path / "b.json",
        None,
        reused_from="a.json",
        assumed=(_line("a.json", "at an unknown time"),),
    )

    assert _read(measured) == ("at an unknown time", None)
    assert _read(reuse) == ("at an unknown time", "at an unknown time")


def test_a_document_that_cannot_be_used_is_refused_with_the_tools_words(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.json"

    with pytest.raises(PluginRunError) as raised:
        calibration_dated("scan-plan", missing, profile="demo", dry_run=False)

    assert missing.as_posix() in raised.value.reason


def test_the_page_reads_a_reuse_with_the_measurement_date_and_the_reuse_date(
    tmp_path: Path,
) -> None:
    # What the Wells screen, the Plate screen block and the held list are built from.
    original = _write(tmp_path / "train" / "position-3.json", MEASURED)
    reuse = _write(
        tmp_path / "p1" / "position-3.json",
        FIRST_REUSE,
        reused_from=original.as_posix(),
        assumed=(_line(original.as_posix(), MEASURED_TEXT),),
    )

    of_the_reuse = _read_calibration(str(reuse), profile="demo", dry_run=False)
    of_the_original = _read_calibration(str(original), profile="demo", dry_run=False)

    assert of_the_reuse.problem is None
    assert (of_the_reuse.measured, of_the_reuse.reused) == (
        MEASURED_TEXT,
        FIRST_REUSE_TEXT,
    )
    assert (of_the_original.measured, of_the_original.reused) == (MEASURED_TEXT, None)
