"""``nis-export`` adds the plate's measured shift between objectives to the list, and only it (m3 §34 D10).

The positions of a route are where the cells were found, at the scan's objective (the map's 10X);
the list is imaged at the route's (the 40X). ``offset_for`` decides, in its order of rules, whether
``objective-shift``'s value applies; the written list's X and Y move by it, the route's record does
not. The records are built here; every expected number is written out (FM-124). No stand is
opened: ``nis-export`` runs offline (``Microscope.offline``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import pytest

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins import run_plugin
from smc.plugins.nis_export.format import decode
from smc.plugins.nis_export.plugin import (
    NisExportParams,
    NisExportPlugin,
    offset_for,
)
from smc.plugins.slots import (
    NisExportResult,
    ObjectiveShiftResult,
    RoutePosition,
    RouteResult,
    ScanResult,
    ShiftWell,
)
from smc.run import RunDocument, StageRecord, StageStatus, write_stage

TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
TWENTY = "Nikon 20X Plan Fluor ELWD"
SHIFT = (16.25, -40.5)


def _route(objective: str | None = FORTY) -> RouteResult:
    return RouteResult(
        objective=objective,
        matrix_um_per_px=((0.25, 0.0), (0.0, -0.25)),
        image_shape_px=(512, 512),
        fov_um=(128.0, 128.0),
        labels=("single",),
        positions=(
            RoutePosition(
                order=0,
                well="B2",
                name="B2_r000",
                x_um=-40_500.5,
                y_um=22_500.25,
                z_um=None,
                pfs_offset=None,
                counts={"single": 1},
            ),
            RoutePosition(
                order=1,
                well="C3",
                name="C3_r000",
                x_um=-31_499.75,
                y_um=13_500.0,
                z_um=None,
                pfs_offset=None,
                counts={"single": 2},
            ),
        ),
        uncovered={},
        distance_um=0.0,
        travel_s=None,
    )


def _scan(objective: str | None = TEN) -> ScanResult:
    return ScanResult(
        folder="scan/abc",
        objective=objective,
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        image_shape_px=(512, 512),
        exposure_ms=10.0,
        frames=(),
        failed=(),
    )


def _well(well: str, shift: tuple[float, float] | None) -> ShiftWell:
    return ShiftWell(
        well=well,
        edges=(),
        origin_centre_xy_um=None,
        target_centre_xy_um=None,
        radius_um=None,
        rms_um=None,
        shift_xy_um=shift,
        problem=None if shift is not None else "no wall on the +Y side",
    )


def _shift(
    origin: str = TEN,
    target: str = FORTY,
    shift: tuple[float, float] | None = SHIFT,
    problem: str | None = None,
    measured_from: Literal["texture"] | None = "texture",
) -> ObjectiveShiftResult:
    """A record of the shift; by default as this code writes it, measured from the texture (m3 §34.8 D16): ``measured_from=None`` is one written before #1043."""
    return ObjectiveShiftResult(
        origin=origin,
        target=target,
        wells=(_well("B2", shift), _well("C3", shift)),
        shift_xy_um=shift,
        spread_um=0.0,
        max_spread_um=5.0,
        problem=problem,
        profile_xy_um=None,
        calibration_origin="the run document",
        calibration_target="calibrations/position-0.json",
        frames=8,
        folder=None,
        elapsed_s=1.0,
        measured_from=measured_from,
    )


@pytest.mark.parametrize(
    ("route", "scan", "shift", "line"),
    [
        # 1. Found at the objective they are imaged at, or no objective to image at.
        (
            _route(TEN),
            _scan(TEN),
            _shift(),
            f"the positions were found at {TEN}, the objective they are imaged at: no "
            "shift between objectives applies",
        ),
        # Two rules false at once (FM-43): rule 1 comes before rule 3, as at version 6
        # with the shift skipped (route and scan at the 40x, no record).
        (
            _route(FORTY),
            _scan(FORTY),
            None,
            f"the positions were found at {FORTY}, the objective they are imaged at: no "
            "shift between objectives applies",
        ),
        (
            _route(None),
            _scan(TEN),
            _shift(),
            "the route names no objective it is imaged at: no shift between objectives "
            "is applied to the list",
        ),
        # 2. Not known where they were found.
        (
            _route(),
            None,
            _shift(),
            "no scan record says which objective the positions were found at: the list "
            f"is not corrected for the shift to {FORTY}",
        ),
        (
            _route(),
            _scan(None),
            _shift(),
            "no scan record says which objective the positions were found at: the list "
            f"is not corrected for the shift to {FORTY}",
        ),
        # 3. Not measured on this plate.
        (
            _route(),
            _scan(),
            None,
            f"the shift between {TEN} and {FORTY} was not measured on this plate "
            "(objective-shift): the list is not corrected for it",
        ),
        # 4. Measured between two other objectives.
        (
            _route(),
            _scan(),
            _shift(origin=TWENTY),
            f"objective-shift measured the shift between {TWENTY} and {FORTY}, not "
            f"between {TEN} and {FORTY}: the list is not corrected for it",
        ),
        (
            _route(),
            _scan(),
            _shift(target=TWENTY),
            f"objective-shift measured the shift between {TEN} and {TWENTY}, not "
            f"between {TEN} and {FORTY}: the list is not corrected for it",
        ),
        # Rule 4 before rule 5: between two other objectives, and no shift either.
        (
            _route(),
            _scan(),
            _shift(origin=TWENTY, shift=None, problem="no well gave a shift"),
            f"objective-shift measured the shift between {TWENTY} and {FORTY}, not "
            f"between {TEN} and {FORTY}: the list is not corrected for it",
        ),
        # 5. Measured from the walls' edges alone (a record of before #1043): the
        # Ti2-E's (-48.1, +51.2) um, where the texture gave (+17, -38), was applied.
        (
            _route(),
            _scan(),
            _shift(shift=(-48.1, 51.2), measured_from=None),
            f"the shift between {TEN} and {FORTY} in this run document was measured from "
            "the walls' edges alone, which the two objectives do not see at one place: "
            "the list is not corrected for it; run objective-shift again",
        ),
        # Rule 4 before rule 5, and rule 5 before rule 6: no shift either.
        (
            _route(),
            _scan(),
            _shift(origin=TWENTY, measured_from=None),
            f"objective-shift measured the shift between {TWENTY} and {FORTY}, not "
            f"between {TEN} and {FORTY}: the list is not corrected for it",
        ),
        (
            _route(),
            _scan(),
            _shift(
                shift=None,
                problem="the wells do not agree on the shift",
                measured_from=None,
            ),
            f"the shift between {TEN} and {FORTY} in this run document was measured from "
            "the walls' edges alone, which the two objectives do not see at one place: "
            "the list is not corrected for it; run objective-shift again",
        ),
        # 6. Measured from the texture and not given.
        (
            _route(),
            _scan(),
            _shift(shift=None, problem="the wells do not agree on the shift"),
            f"the shift between {TEN} and {FORTY} was not measured: the wells do not "
            "agree on the shift; the list is not corrected for it",
        ),
    ],
)
def test_offset_for_follows_its_rules_in_order(
    route: RouteResult,
    scan: ScanResult | None,
    shift: ObjectiveShiftResult | None,
    line: str,
) -> None:
    assert offset_for(route, scan, shift) == (None, line)


def test_a_shift_measured_from_the_walls_alone_is_not_applied() -> None:
    # The first run at the Ti2-E (2026-12-15) wrote (-48.1, +51.2) um from the walls and
    # `nis-export` moved the list by it, 110 um off. A record of that code has no
    # `measured_from`: it loads, and no position moves by its value.
    walls = _shift(shift=(-48.1, 51.2), measured_from=None)

    offset, line = offset_for(_route(), _scan(), walls)

    assert offset is None
    assert "measured from the walls' edges alone" in line
    assert "run objective-shift again" in line


def test_offset_for_gives_the_measured_shift_and_names_it() -> None:
    # 7. Every rule passed.
    assert offset_for(_route(), _scan(), _shift()) == (
        (16.25, -40.5),
        f"every position is moved by the plate's shift (+16.25, -40.50) µm between "
        f"{TEN}, where the cells were found, and {FORTY}, measured by objective-shift "
        "on B2, C3",
    )


def test_the_shifts_line_names_only_the_wells_that_gave_it() -> None:
    one_lost = _shift().model_copy(
        update={"wells": (_well("B2", None), _well("C3", SHIFT))}
    )

    offset, line = offset_for(_route(), _scan(), one_lost)

    assert offset == SHIFT
    assert line.endswith("measured by objective-shift on C3")


# -- through the runner, offline -----------------------------------------------------

THEN = datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc)


def _record(
    plugin: str, provides: str, result: dict[str, Any], minute: int
) -> StageRecord:
    at = THEN.replace(minute=minute)
    return StageRecord(
        plugin=plugin,
        provides=provides,
        attempt=f"{plugin}-1",
        status=StageStatus.done,
        started_utc=at,
        finished_utc=at,
        profile="demo",
        dry_run=False,
        smc_version="0",
        params={},
        result=result,
    )


def _export(run_doc: Path) -> StageRecord:
    return run_plugin(
        NisExportPlugin(),
        Microscope.offline(Profile.demo()),
        NisExportParams(),
        run_doc,
    )


def test_the_written_positions_move_by_the_offset_and_the_route_record_does_not(
    tmp_path: Path,
) -> None:
    run_doc = tmp_path / "run.json"
    write_stage(run_doc, _record("scan", "scan", _scan().model_dump(mode="json"), 1))
    write_stage(
        run_doc,
        _record(
            "objective-shift", "objective-shift", _shift().model_dump(mode="json"), 2
        ),
    )
    route = _route()
    write_stage(run_doc, _record("route", "route", route.model_dump(mode="json"), 3))

    record = _export(run_doc)

    assert record.status is StageStatus.done, record.error
    result = NisExportResult.model_validate(record.result)
    assert result.offset_um == (16.25, -40.5)
    assert result.assumed[1].startswith("every position is moved by the plate's shift")
    points = decode((tmp_path / result.file).read_bytes())
    # Each stop plus (16.25, -40.5), written out.
    assert [(p.x_um, p.y_um) for p in points] == [
        (-40_484.25, 22_459.75),
        (-31_483.5, 13_459.5),
    ]
    # The route's record is the one written, unchanged.
    stored = RunDocument.load(run_doc).stages["route"].result
    assert stored == route.model_dump(mode="json")


def test_an_export_without_the_shift_writes_the_route_and_says_it_is_not_corrected(
    tmp_path: Path,
) -> None:
    run_doc = tmp_path / "run.json"
    write_stage(run_doc, _record("scan", "scan", _scan().model_dump(mode="json"), 1))
    write_stage(run_doc, _record("route", "route", _route().model_dump(mode="json"), 3))

    record = _export(run_doc)

    result = NisExportResult.model_validate(record.result)
    assert result.offset_um is None
    assert record.result is not None
    assert "offset_um" not in record.result
    assert "not corrected" in result.assumed[1]
    points = decode((tmp_path / result.file).read_bytes())
    assert [(p.x_um, p.y_um) for p in points] == [
        (-40_500.5, 22_500.25),
        (-31_499.75, 13_500.0),
    ]


def test_an_export_after_the_walls_shift_of_2026_12_15_writes_the_route_unmoved(
    tmp_path: Path,
) -> None:
    # The run document of the Ti2-E's first run holds `objective-shift`'s record as the code
    # of before #1043 wrote it, no `measured_from`, (-48.1, +51.2) um. Exporting it again
    # must not move the list by that value: it is written as the route has it, and the
    # line says to run objective-shift again.
    run_doc = tmp_path / "run.json"
    write_stage(run_doc, _record("scan", "scan", _scan().model_dump(mode="json"), 1))
    older = _shift(shift=(-48.1, 51.2), measured_from=None).model_dump(mode="json")
    assert "measured_from" not in older
    write_stage(run_doc, _record("objective-shift", "objective-shift", older, 2))
    write_stage(run_doc, _record("route", "route", _route().model_dump(mode="json"), 3))

    record = _export(run_doc)

    assert record.status is StageStatus.done, record.error
    result = NisExportResult.model_validate(record.result)
    assert result.offset_um is None
    assert "run objective-shift again" in result.assumed[1]
    points = decode((tmp_path / result.file).read_bytes())
    assert [(p.x_um, p.y_um) for p in points] == [
        (-40_500.5, 22_500.25),
        (-31_499.75, 13_500.0),
    ]


def test_a_record_without_offset_um_loads_and_none_is_left_out_of_the_dump() -> None:
    older = {
        "file": "nis-export/a.xml",
        "positions": 2,
        "z_mode": "none",
        "assumed": [],
    }

    loaded = NisExportResult.model_validate(older)

    assert loaded.offset_um is None
    assert "offset_um" not in loaded.model_dump(mode="json")
    given = NisExportResult(
        file="nis-export/a.xml", positions=2, z_mode="none", offset_um=(1.0, -2.0)
    )
    assert given.model_dump(mode="json")["offset_um"] == [1.0, -2.0]
