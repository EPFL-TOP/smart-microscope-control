"""``fields-edit`` turns the proposal and the hand edits into the slot ``route``, and ``nis-export`` writes it (m5 §36.2 D4).

A seeded run document: a ``scan``, an ``objective-shift`` and a ``route`` record, a cells
record and its file. No stand is opened: both plugins run offline.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins import run_plugin
from smc.plugins.errors import PluginRunError, UpstreamError
from smc.plugins.fields_edit.algorithm import EDITED_LINE, NOT_EDITED_LINE, edited_route
from smc.plugins.fields_edit.plugin import (
    EDITS_OF_ANOTHER_CHOICE,
    FieldsEditParams,
    FieldsEditPlugin,
)
from smc.plugins.nis_export.format import decode
from smc.plugins.nis_export.plugin import NisExportParams, NisExportPlugin
from smc.plugins.slots import (
    Cell,
    CellsFile,
    CellsResult,
    NisExportResult,
    ObjectiveShiftResult,
    RoutePosition,
    RouteResult,
    ScanResult,
    ShiftWell,
)
from smc.run import (
    FieldEdit,
    FieldEdits,
    ReadRecord,
    RunDocument,
    StageRecord,
    StageStatus,
    write_field_edits,
    write_stage,
)

TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
SHIFT = (16.25, -40.5)
THEN = datetime(2026, 12, 18, 9, 30, tzinfo=timezone.utc)


def _stop(order: int, name: str, x: float, y: float, well: str = "B2") -> RoutePosition:
    return RoutePosition(
        order=order,
        well=well,
        name=name,
        x_um=x,
        y_um=y,
        z_um=None,
        pfs_offset=None,
        counts={"single": 1},
    )


def _route() -> RouteResult:
    return RouteResult(
        objective=FORTY,
        matrix_um_per_px=((0.25, 0.0), (0.0, -0.25)),
        image_shape_px=(512, 512),
        fov_um=(128.0, 128.0),
        labels=("single",),
        positions=(
            _stop(0, "B2_r000", -40_500.0, 22_500.0),
            _stop(1, "B2_r001", -40_200.0, 22_500.0),
            _stop(2, "C3_r000", -31_500.0, 13_500.0, well="C3"),
        ),
        uncovered={"B2": 0, "C3": 0},
        distance_um=0.0,
        travel_s=None,
    )


CELLS = (
    Cell(
        well="B2",
        x_um=-40_500.0,
        y_um=22_500.0,
        label="single",
        score=0.9,
        frame=0,
        box_px=(0, 0, 1, 1),
    ),
    Cell(
        well="B2",
        x_um=-40_200.0,
        y_um=22_500.0,
        label="single",
        score=0.9,
        frame=0,
        box_px=(0, 0, 1, 1),
    ),
    Cell(
        well="C3",
        x_um=-31_500.0,
        y_um=13_500.0,
        label="single",
        score=0.9,
        frame=0,
        box_px=(0, 0, 1, 1),
    ),
)


def _cells(run_dir: Path) -> CellsResult:
    (run_dir / "cells").mkdir(exist_ok=True)
    (run_dir / "cells" / "c.json").write_text(
        CellsFile(cells=CELLS).model_dump_json(), encoding="utf-8"
    )
    return CellsResult(
        file="cells/c.json",
        model="blobs",
        model_sha256="0" * 64,
        classes=("single",),
        device="cpu",
        score_threshold=0.5,
        merge_radius_um=5.0,
        frames=1,
        counts={"B2": {"single": 2}, "C3": {"single": 1}},
        merged=0,
        seconds_per_frame=None,
    )


def _scan() -> ScanResult:
    return ScanResult(
        folder="scan/abc",
        objective=TEN,
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        image_shape_px=(512, 512),
        exposure_ms=10.0,
        frames=(),
        failed=(),
    )


def _shift() -> ObjectiveShiftResult:
    well = ShiftWell(
        well="B2",
        edges=(),
        origin_centre_xy_um=None,
        target_centre_xy_um=None,
        radius_um=None,
        rms_um=None,
        shift_xy_um=SHIFT,
        problem=None,
    )
    return ObjectiveShiftResult(
        origin=TEN,
        target=FORTY,
        wells=(well,),
        shift_xy_um=SHIFT,
        spread_um=0.0,
        max_spread_um=5.0,
        problem=None,
        profile_xy_um=None,
        calibration_origin="the run document",
        calibration_target="calibrations/position-0.json",
        frames=8,
        folder=None,
        elapsed_s=1.0,
        measured_from="texture",
    )


def _record(
    plugin: str, provides: str, result: dict[str, Any], minute: int, attempt: str = ""
) -> StageRecord:
    at = THEN.replace(minute=minute)
    return StageRecord(
        plugin=plugin,
        provides=provides,
        attempt=attempt or f"{plugin}-1",
        status=StageStatus.done,
        started_utc=at,
        finished_utc=at,
        profile="demo",
        dry_run=False,
        smc_version="0",
        params={"wall_margin_um": 0.0},
        result=result,
    )


def _seed(tmp_path: Path) -> Path:
    run_doc = tmp_path / "run.json"
    write_stage(run_doc, _record("scan", "scan", _scan().model_dump(mode="json"), 1))
    write_stage(
        run_doc, _record("cells", "cells", _cells(tmp_path).model_dump(mode="json"), 2)
    )
    write_stage(
        run_doc,
        _record(
            "objective-shift", "objective-shift", _shift().model_dump(mode="json"), 3
        ),
    )
    write_stage(run_doc, _record("route", "route", _route().model_dump(mode="json"), 4))
    return run_doc


EDITS = (
    FieldEdit(
        kind="delete",
        name="B2_r001",
        well="B2",
        utc=THEN,
        from_um=(-40_200.0, 22_500.0),
    ),
    FieldEdit(
        kind="move",
        name="C3_r000",
        well="C3",
        utc=THEN,
        from_um=(-31_500.0, 13_500.0),
        to_um=(-31_490.0, 13_480.0),
    ),
    FieldEdit(
        kind="add",
        name="B2_a001",
        well="B2",
        utc=THEN,
        to_um=(-40_000.0, 22_600.0),
        after="B2_r000",
    ),
)


def _edits(attempt: str = "route-1") -> FieldEdits:
    return FieldEdits(
        proposal=ReadRecord(plugin="route", attempt=attempt),
        done=EDITS,
        added_given={"B2": 1},
    )


def _run(plugin: Any, params: Any, run_doc: Path) -> StageRecord:
    return run_plugin(plugin, Microscope.offline(Profile.demo()), params, run_doc)


def test_nis_export_writes_the_edited_list_plus_the_measured_shift(
    tmp_path: Path,
) -> None:
    run_doc = _seed(tmp_path)
    write_field_edits(run_doc, _edits())

    edited = _run(FieldsEditPlugin(), FieldsEditParams(), run_doc)
    assert edited.status is StageStatus.done, edited.error
    exported = _run(NisExportPlugin(), NisExportParams(), run_doc)
    assert exported.status is StageStatus.done, exported.error

    route = RouteResult.model_validate(edited.result)
    expected = edited_route(_route(), EDITS, cells=CELLS)
    assert route.positions == expected.positions
    assert EDITED_LINE.format(deleted=1, moved=1, added=1) in route.assumed
    result = NisExportResult.model_validate(exported.result)
    assert result.offset_um == SHIFT
    points = decode((tmp_path / result.file).read_bytes())
    assert [(p.x_um, p.y_um) for p in points] == [
        (p.x_um + SHIFT[0], p.y_um + SHIFT[1]) for p in expected.positions
    ]
    assert [(p.x_um, p.y_um) for p in points] == [
        (-40_483.75, 22_459.5),
        (-39_983.75, 22_559.5),
        (-31_473.75, 13_439.5),
    ]
    # nis-export read fields-edit's record; the proposal's record is unchanged.
    document = RunDocument.load(run_doc)
    assert exported.reads["route"] == ReadRecord(
        plugin="fields-edit", attempt=edited.attempt
    )
    assert document.stages["route"].result == _route().model_dump(mode="json")
    assert document.stages["route"].attempt == "route-1"


def test_no_edit_gives_the_proposal_and_says_so(tmp_path: Path) -> None:
    run_doc = _seed(tmp_path)

    edited = _run(FieldsEditPlugin(), FieldsEditParams(), run_doc)

    assert edited.status is StageStatus.done, edited.error
    route = RouteResult.model_validate(edited.result)
    assert route.positions == _route().positions
    assert route.uncovered == _route().uncovered
    assert NOT_EDITED_LINE in route.assumed


def test_edits_of_another_attempt_of_route_are_refused_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    run_doc = _seed(tmp_path)
    write_field_edits(run_doc, _edits(attempt="route-0"))

    with pytest.raises(PluginRunError, match=EDITS_OF_ANOTHER_CHOICE):
        _run(FieldsEditPlugin(), FieldsEditParams(), run_doc)

    edited = RunDocument.load(run_doc).stages["fields-edit"]
    assert edited.status is StageStatus.failed
    assert edited.result is None
    # The latest provider of `route` failed: nothing to export from, nothing written.
    with pytest.raises(UpstreamError):
        _run(NisExportPlugin(), NisExportParams(), run_doc)
    assert not (tmp_path / "nis-export").exists()


def test_fields_edit_reads_the_route_and_not_its_own_previous_record(
    tmp_path: Path,
) -> None:
    run_doc = _seed(tmp_path)
    write_field_edits(run_doc, _edits())
    first = _run(FieldsEditPlugin(), FieldsEditParams(), run_doc)
    assert first.status is StageStatus.done, first.error

    # Run again: it reads `route`'s record (m3 §24 D8), not its own, so the delete of
    # B2_r001 applies to the proposal again and does not fail on a list without it.
    second = _run(FieldsEditPlugin(), FieldsEditParams(), run_doc)

    assert second.status is StageStatus.done, second.error
    assert second.reads["route"] == ReadRecord(plugin="route", attempt="route-1")
    assert (
        RouteResult.model_validate(second.result).positions
        == RouteResult.model_validate(first.result).positions
    )


def test_a_route_run_after_fields_edit_is_the_provider_again(tmp_path: Path) -> None:
    run_doc = _seed(tmp_path)
    edited = _run(FieldsEditPlugin(), FieldsEditParams(), run_doc)
    assert edited.status is StageStatus.done, edited.error
    assert RunDocument.load(run_doc).provider("route") is not None
    assert RunDocument.load(run_doc).provider("route").plugin == "fields-edit"  # type: ignore[union-attr]

    # Choose again: a new attempt of `route`, started after fields-edit's.
    again = _record(
        "route", "route", _route().model_dump(mode="json"), 50, attempt="route-2"
    )
    later = edited.started_utc + timedelta(minutes=1)
    write_stage(run_doc, again.model_copy(update={"started_utc": later}))

    document = RunDocument.load(run_doc)
    provider = document.provider("route")
    assert provider is not None
    assert (provider.plugin, provider.attempt) == ("route", "route-2")
    assert document.is_stale("fields-edit")


def test_the_overlaps_left_are_said_and_do_not_block(tmp_path: Path) -> None:
    run_doc = _seed(tmp_path)
    # B2_a001 added 50 um from B2_r000: the frame is 128 um wide, so they overlap.
    edits = FieldEdits(
        proposal=ReadRecord(plugin="route", attempt="route-1"),
        done=(
            FieldEdit(
                kind="add",
                name="B2_a001",
                well="B2",
                utc=THEN,
                to_um=(-40_450.0, 22_500.0),
            ),
        ),
        added_given={"B2": 1},
    )
    write_field_edits(run_doc, edits)

    edited = _run(FieldsEditPlugin(), FieldsEditParams(), run_doc)

    assert edited.status is StageStatus.done, edited.error
    route = RouteResult.model_validate(edited.result)
    assert any(
        line.startswith("1 pair of fields overlaps") and "B2_r000 and B2_a001" in line
        for line in route.assumed
    )


def test_an_edit_of_a_field_not_in_the_list_fails_the_step_with_its_sentence(
    tmp_path: Path,
) -> None:
    run_doc = _seed(tmp_path)
    edits = FieldEdits(
        proposal=ReadRecord(plugin="route", attempt="route-1"),
        done=(
            FieldEdit(
                kind="delete",
                name="B9_r042",
                well="B9",
                utc=THEN,
                from_um=(0.0, 0.0),
            ),
        ),
    )
    write_field_edits(run_doc, edits)

    with pytest.raises(PluginRunError, match="B9_r042 names a field that is not"):
        _run(FieldsEditPlugin(), FieldsEditParams(), run_doc)

    edited = RunDocument.load(run_doc).stages["fields-edit"]
    assert edited.status is StageStatus.failed
    assert edited.result is None
    assert "B9_r042" in (edited.error or "")
