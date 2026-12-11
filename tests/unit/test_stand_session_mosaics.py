"""The stand session builds the wells' mosaics while the recipe's map scan goes (m5 §30.11 D37, D42, D48, #927).

``StandSession`` hands the scan's frames to a ``WellMosaics`` builder beside the page's frame
holder, writes the pictures and their records when the scan ends, seeds a resumed scan with the
wells it already finished, and reads the pictures back from the run document for a service that
restarted. The scan is a stub that shows the planned fields' frames and saves the checkpoint the
real one saves (its token and the wells it finished); the pictures themselves are proved in
``test_well_mosaic.py``. Threads meet on ``threading.Event`` with a bound, never on a sleep
(FM-44), and nothing imports the page.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import numpy as np
import pytest
from PIL import Image
from pydantic import BaseModel
from test_well_mosaic import _hold_png

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext, ShownFrame
from smc.plugins.geometry import footprint
from smc.plugins.registry import GROUP
from smc.plugins.scan_plan.algorithm import plan_fields
from smc.plugins.slots import PlannedField, PlateResult, ScanPlanResult, well_geometry
from smc.recipes import Recipe, Run, Step
from smc.run import (
    MosaicField,
    RunDocument,
    StageRecord,
    StageStatus,
    WellMosaicRecord,
    write_mosaic,
    write_stage,
)
from smc.testing import FakeCore
from smc.ui.guide import MOSAIC_LISTENER_DROPPED, MOSAIC_NO_PLAN
from smc.ui.session import (
    StandSession,
    _checkpoint_of,
    _recorded_by_the_checkpoint,
    _scan_token_of,
)
from smc.ui.well_mosaic import WellMosaics

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0
SHAPE = (60, 80)
TOKEN = "0123456789ab"
OFFSETS_UM = (-300.0, 0.0, 300.0)


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class ScanCheckpoint(BaseModel):
    """What the real scan saves at the end of each well, as far as the session reads it."""

    token: str
    wells_done: list[str]


def _mosaic_plan() -> ScanPlanResult:
    """Two wells of the 96-well plate, three fields along X in each, for a 400 x 300 um frame."""
    matrix = ((5.0, 0.0), (0.0, -5.0))
    plate = PlateResult(
        plate="96-well",
        a1_center_xy_um=(14380.0, 11240.0),
        rotation_deg=0.0,
        method="seed",
        residual_um=None,
        scale_error=None,
        n_refs=0,
    )
    wells = ("B2", "B3")
    plate_plan, _ = plan_fields(
        plate,
        list(wells),
        fov_um=(400.0, 300.0),
        footprint_of=lambda x, y: footprint(x, y, matrix=matrix, image_shape_px=SHAPE),
        rows=1,
        columns=1,
        overlap=0.0,
        clip_to_well=False,
    )
    fields = [
        PlannedField(
            well=well,
            index=k,
            name=f"{well}_{k:04d}",
            x_um=well_geometry(plate_plan, well).center_um[0] + dx,
            y_um=well_geometry(plate_plan, well).center_um[1],
        )
        for well in wells
        for k, dx in enumerate(OFFSETS_UM)
    ]
    return ScanPlanResult(
        plate_plan=plate_plan,
        wells=wells,
        objective="2-Plan Fluor 10x",
        pixel_size_um=5.0,
        matrix_um_per_px=matrix,
        matrix_source="parameter",
        image_shape_px=SHAPE,
        fov_um=(400.0, 300.0),
        overlap=0.0,
        rows=1,
        columns=len(OFFSETS_UM),
        fields=tuple(fields),
        estimate_s=None,
    )


class ShowingScan:
    """The 10x scan as the session meets it: a frame for each field, a checkpoint at the end of each well.

    ``how`` is ``done``, ``stop_after_first_well`` (it saves its first well's checkpoint, says it
    started, waits for the test's STOP and ends stopped, as the real scan ends at a STOP between
    two wells) or ``stop_inside_second_well`` (the same after the first frame of the second well,
    whose checkpoint is not saved yet). A resumed run shows only the wells its checkpoint does
    not list. ``skipped`` are fields whose frame never arrives (a field that failed: the scan
    reports it and shows nothing), and the well is saved in the checkpoint all the same.
    """

    name = provides = "scan"
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    summary = "A test stand-in for the 10x scan."

    plan: ClassVar[ScanPlanResult]
    how: ClassVar[str] = "done"
    skipped: ClassVar[tuple[str, ...]] = ()
    resumed: ClassVar[list[bool]] = []
    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        saved = ctx.checkpoint(ScanCheckpoint)
        ShowingScan.resumed.append(saved is not None)
        finished = [] if saved is None else list(saved.wells_done)
        for well in ShowingScan.plan.wells:
            if well in finished:
                continue
            for field in (f for f in ShowingScan.plan.fields if f.well == well):
                if field.name in ShowingScan.skipped:
                    continue
                ctx.show_frame(
                    np.full(SHAPE, 1000, dtype=np.uint16),
                    xy_um=(field.x_um, field.y_um),
                    label=field.name,
                    file=f"scan/{TOKEN}/{well}/{field.name}.tif",
                )
                if (
                    ShowingScan.how == "stop_inside_second_well"
                    and saved is None
                    and field.name == f"{ShowingScan.plan.wells[1]}_0000"
                ):
                    ShowingScan.started.set()
                    ShowingScan.release.wait(WAIT_S)
                    ctx.raise_if_stopped()
            finished.append(well)
            ctx.save_checkpoint(ScanCheckpoint(token=TOKEN, wells_done=finished))
            if ShowingScan.how == "stop_after_first_well" and saved is None:
                ShowingScan.started.set()
                ShowingScan.release.wait(WAIT_S)
                ctx.raise_if_stopped()
        return NoResult()


@pytest.fixture(autouse=True)
def _fresh_scan() -> Iterator[None]:
    ShowingScan.plan = _mosaic_plan()
    ShowingScan.how = "done"
    ShowingScan.skipped = ()
    ShowingScan.resumed = []
    ShowingScan.started = threading.Event()
    ShowingScan.release = threading.Event()
    try:
        yield
    finally:
        ShowingScan.release.set()


def _map(*, mosaic: bool = True) -> Recipe:
    """One step that runs the scan: the map's, which draws a mosaic, or another's, which does not."""
    return Recipe(
        name="session-map",
        version=1,
        title="A map of the session",
        steps=(
            Step(
                "map",
                lambda f: "The map",
                (Run("scan", mosaic=mosaic),),
                lambda f: f.unusable("scan"),
            ),
        ),
    )


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


def _session(run_doc: Path, *, dry_run: bool = False) -> StandSession:
    stand = Microscope.from_core(
        cast("Any", FakeCore.demo_like()), Profile.demo(), dry_run=dry_run
    )
    return StandSession(
        stand,
        run_doc,
        entry_points=[
            EntryPoint(name="scan", value=f"{__name__}:ShowingScan", group=GROUP)
        ],
    )


@pytest.fixture
def session(run_doc: Path) -> Iterator[StandSession]:
    held = _session(run_doc)
    try:
        yield held
    finally:
        ShowingScan.release.set()
        held.close()


def _write_the_plan(run_doc: Path) -> None:
    """The ``scan-plan`` record the recipe's scan reads, as the plan tool leaves it."""
    then = datetime.now(timezone.utc) - timedelta(minutes=1)
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan-plan",
            provides="scan-plan",
            attempt="plan",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile=Profile.demo().microscope.name,
            dry_run=False,
            smc_version="0",
            params={},
            result=ShowingScan.plan.model_dump(mode="json"),
            reads={},
        ),
    )


def _later(run_doc: Path) -> None:
    """Move the document's modification time two seconds on.

    The session tells that a document changed by its ``(st_mtime_ns, st_size)``, and two
    rewrites of one size a few milliseconds apart are one clock tick on NTFS (about 15.6 ms):
    the test says "it changed" with a stamp that does change, whatever the file system's clock
    (FM-197).
    """
    stat = run_doc.stat()
    os.utime(run_doc, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))


def _click(session: StandSession, recipe: Recipe | None = None) -> str:
    """*Run the recipe* and its end; the strip's outcome."""
    session.run_recipe(_map() if recipe is None else recipe)
    assert session.join(WAIT_S), "the recipe did not end"
    status = session.status()
    assert status.running is None
    assert status.outcome is not None
    return status.outcome


def _scan_texts(run_doc: Path) -> list[str]:
    """What the scan action said when it ended, in the recipe's timeline."""
    timeline = RunDocument.load(run_doc).recipe
    assert timeline is not None
    return [
        e.text or ""
        for e in timeline.events
        if e.action == "scan" and e.kind == "ended"
    ]


def test_the_maps_scan_builds_the_wells_mosaics_and_the_run_document_records_them(
    session: StandSession, run_doc: Path
) -> None:
    _write_the_plan(run_doc)

    outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    built = session.mosaics()
    assert built is not None
    assert (built.wells(), built.ended(), built.dropped) == (("B2", "B3"), "done", 0)
    records = RunDocument.load(run_doc).mosaics
    assert [r.well for r in records] == ["B2", "B3"]
    for record in records:
        assert (run_doc.parent / record.file).is_file()
        assert record.file == f"scan/{TOKEN}/mosaic/{record.well}.png"
        assert [f.name for f in record.fields] == [
            f"{record.well}_{k:04d}" for k in range(len(OFFSETS_UM))
        ]
        assert record.missing == ()
    # The page's own frame holder went on getting the frames beside the builder.
    assert session.frame() is not None
    # A scan the builder took in whole has nothing to say of its mosaic (#960).
    assert not [t for t in _scan_texts(run_doc) if "well mosaic" in t]


def test_a_scan_that_is_not_the_maps_builds_no_mosaic(
    session: StandSession, run_doc: Path
) -> None:
    # The 40x scan and any other scan are not the map's: the flag is the recipe's, not the plugin's.
    _write_the_plan(run_doc)

    outcome = _click(session, _map(mosaic=False))

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert ShowingScan.resumed == [False]
    assert session.mosaics() is None
    assert RunDocument.load(run_doc).mosaics == ()


def test_a_dry_run_takes_no_frame_and_draws_no_mosaic(run_doc: Path) -> None:
    _write_the_plan(run_doc)
    dry = _session(run_doc, dry_run=True)
    try:
        _click(dry)
        built = dry.mosaics()
    finally:
        dry.close()

    assert ShowingScan.resumed == [False]
    assert built is None
    assert RunDocument.load(run_doc).mosaics == ()


def test_a_scan_with_no_readable_plan_draws_nothing_and_says_so(
    session: StandSession, run_doc: Path
) -> None:
    # The scan was checked a moment ago: only a document changed between the check and the
    # click can have no plan. The scan is the data and goes on; the sentence says what is missing.
    outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert [t for t in _scan_texts(run_doc) if MOSAIC_NO_PLAN in t]
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done
    assert session.mosaics() is None


def test_a_mosaic_listener_that_raises_is_dropped_and_the_scan_ends_done(
    session: StandSession,
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A bug of the builder costs the mosaic and nothing else (FM-98): the frame holder gets every
    # frame, the scan ends done, the log has the exception's text and no traceback.
    _write_the_plan(run_doc)
    calls: list[str] = []

    def raising(self: WellMosaics, shown: ShownFrame) -> None:
        calls.append(shown.label)
        raise RuntimeError("the builder broke")

    monkeypatch.setattr(WellMosaics, "put", raising)
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert calls == ["B2_0000"], "the listener is dropped at its first failure"
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done
    assert RunDocument.load(run_doc).mosaics == ()
    assert session.frame() is not None
    failed = [r for r in caplog.records if "a frame listener failed" in r.getMessage()]
    assert len(failed) == 1
    assert "RuntimeError: the builder broke" in failed[0].getMessage()
    assert failed[0].exc_info is None


def test_a_builder_that_cannot_finish_costs_the_scan_nothing_and_the_log_has_its_text_only(
    session: StandSession,
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _write_the_plan(run_doc)

    def broken(self: WellMosaics, ended: str, doc_path: Path) -> tuple[str, ...]:
        raise RuntimeError("the pictures could not be finished")

    monkeypatch.setattr(WellMosaics, "finish", broken)
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done
    failed = [r for r in caplog.records if "were not finished" in r.getMessage()]
    assert len(failed) == 1
    assert "RuntimeError: the pictures could not be finished" in failed[0].getMessage()
    assert failed[0].exc_info is None


def test_a_builder_that_cannot_take_the_checkpoint_costs_the_scan_nothing_and_the_log_has_its_text_only(
    session: StandSession,
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The checkpoint's wells are an addition to what ``finish`` writes (#960): a bug there costs
    # only the extra wells, never the scan's outcome nor the wells that are whole.
    _write_the_plan(run_doc)

    def broken(self: WellMosaics, wells: object) -> None:
        raise RuntimeError("the checkpoint's wells could not be taken")

    monkeypatch.setattr(WellMosaics, "mark_checkpointed", broken)
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done
    assert [r.well for r in RunDocument.load(run_doc).mosaics] == ["B2", "B3"]
    failed = [
        r for r in caplog.records if "could not take the checkpoint" in r.getMessage()
    ]
    assert len(failed) == 1
    assert "RuntimeError: the checkpoint's wells could not be taken" in (
        failed[0].getMessage()
    )
    assert failed[0].exc_info is None


def test_a_checkpoint_that_cannot_be_read_is_said_in_the_log_and_marks_no_well(
    session: StandSession, run_doc: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # An unreadable document at the scan's end (a sweep holds it) loses the well whose last
    # field failed: nothing else says so, so the log does (FM-98, FM-125).
    run_doc.write_text("{not a run document\nat all", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        assert session._checkpointed_wells() == ()

    (line,) = [
        r
        for r in caplog.records
        if "could not read the scan's checkpoint" in r.getMessage()
    ]
    assert "\n" not in line.getMessage()
    assert "a well whose last field failed is not drawn" in line.getMessage()
    assert line.exc_info is None


def test_the_listener_sentence_comes_first_in_what_the_end_of_the_scan_says(
    session: StandSession, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The dropped listener explains the other sentences (half-fed wells): it is said first.
    monkeypatch.setattr(
        WellMosaics,
        "finish",
        lambda self, ended, doc_path: ("the mosaic of B3 was not written",),
    )
    builder = WellMosaics(run_doc.parent, ShowingScan.plan)

    said = session._finish_mosaics(builder, "done", listener_dropped=True)

    assert said == (MOSAIC_LISTENER_DROPPED, "the mosaic of B3 was not written")
    assert session._finish_mosaics(builder, "done") == (
        "the mosaic of B3 was not written",
    )


def test_what_the_builder_could_not_write_is_said_in_the_scans_outcome_and_the_step_is_done(
    session: StandSession, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D42: a picture that could not be written is a sentence of the map step's outcome, never a
    # failure of the step (a note about a scan's end never costs it its outcome).
    _write_the_plan(run_doc)
    sentence = "the mosaic of B3 was not written: No space left on device"
    seen: list[str] = []

    def said(self: WellMosaics, ended: str, doc_path: Path) -> tuple[str, ...]:
        seen.append(ended)
        return (sentence,)

    monkeypatch.setattr(WellMosaics, "finish", said)

    outcome = _click(session)

    assert seen == ["done"]
    assert outcome.startswith("Run the recipe: done in "), outcome
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done
    assert any(sentence in text for text in _scan_texts(run_doc)), _scan_texts(run_doc)


@pytest.mark.parametrize(
    ("how", "drawn"),
    [
        # Between two wells: the checkpoint lists B2, which is whole and recorded.
        ("stop_after_first_well", ("B2",)),
        # Inside B3: B2 is whole and recorded; B3 is a picture for the view, not recorded, since
        # the resume scans it again from its first field.
        ("stop_inside_second_well", ("B2", "B3")),
    ],
)
def test_a_stopped_map_scan_keeps_the_wells_it_finished_and_the_resume_goes_on_from_them(
    session: StandSession, run_doc: Path, how: str, drawn: tuple[str, ...]
) -> None:
    _write_the_plan(run_doc)
    ShowingScan.how = how

    session.run_recipe(_map())
    assert ShowingScan.started.wait(WAIT_S)
    session.stop()
    ShowingScan.release.set()
    assert session.join(WAIT_S)

    stopped = session.mosaics()
    assert stopped is not None
    assert (stopped.wells(), stopped.ended()) == (drawn, "stopped")
    first = RunDocument.load(run_doc).mosaics
    assert [r.well for r in first] == ["B2"]

    session.resume()
    ShowingScan.how = "done"
    outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert ShowingScan.resumed == [False, True]
    resumed = session.mosaics()
    assert resumed is not None
    assert resumed is not stopped
    assert (resumed.wells(), resumed.ended()) == (("B2", "B3"), "done")
    # The finished well is the stopped run's own picture, read back and not drawn again.
    assert resumed.picture("B2") is not None
    after = RunDocument.load(run_doc).mosaics
    assert [r.well for r in after] == ["B2", "B3"]
    assert after[0].made_utc == first[0].made_utc


def test_a_stop_after_a_well_whose_last_field_failed_keeps_its_picture_and_its_record_and_the_resume_does_not_redo_it(
    session: StandSession, run_doc: Path
) -> None:
    # B2's last field failed: the scan reports it and saves B2 in its checkpoint all the same, so
    # the resume never scans B2 again. The STOP comes before B3's first frame, when no later
    # frame would finish B2 and the builder's own count says it is not whole (#960).
    _write_the_plan(run_doc)
    ShowingScan.how = "stop_after_first_well"
    ShowingScan.skipped = ("B2_0002",)

    session.run_recipe(_map())
    assert ShowingScan.started.wait(WAIT_S)
    session.stop()
    ShowingScan.release.set()
    assert session.join(WAIT_S)

    (first,) = RunDocument.load(run_doc).mosaics
    assert (first.well, first.missing) == ("B2", ("B2_0002",))
    assert [f.name for f in first.fields] == ["B2_0000", "B2_0001"]
    assert (run_doc.parent / first.file).is_file()
    stopped = session.mosaics()
    assert stopped is not None
    assert (stopped.wells(), stopped.ended()) == (("B2",), "stopped")

    session.resume()
    ShowingScan.how = "done"
    outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    # The scan went on from its checkpoint (B2 was not shown again): only B3 was imaged.
    assert ShowingScan.resumed == [False, True]
    resumed = session.mosaics()
    assert resumed is not None
    assert (resumed.wells(), resumed.ended()) == (("B2", "B3"), "done")
    seeded = resumed.picture("B2")
    assert seeded is not None
    assert (seeded.placed, seeded.planned, seeded.imaging) == (2, 3, False)
    assert [f.name for f in seeded.missing] == ["B2_0002"]
    after = RunDocument.load(run_doc).mosaics
    assert [r.well for r in after] == ["B2", "B3"]
    # The recorded well is the stopped run's own, not written again.
    assert after[0].made_utc == first.made_utc
    assert after[1].missing == ()


def test_a_plan_whose_frame_shape_is_not_the_cameras_says_so_in_the_outcome_and_the_step_is_done(
    session: StandSession, run_doc: Path
) -> None:
    # Every frame is dropped, no well opens and the radio never appears: before #960 the step's
    # outcome said nothing, and the operator looked for a picture that was never going to come.
    ShowingScan.plan = ShowingScan.plan.model_copy(
        update={"image_shape_px": (SHAPE[0] + 1, SHAPE[1])}
    )
    _write_the_plan(run_doc)

    outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done
    sentence = (
        "the well mosaic left out 6 frames of the scan (the first: B2_0000 is not a "
        "frame of the plan: uint16 (60, 80), the plan's is (61, 80)); its pictures lack "
        "those fields, the frames themselves are saved"
    )
    assert [t for t in _scan_texts(run_doc) if sentence in t], _scan_texts(run_doc)
    built = session.mosaics()
    assert built is not None
    assert (built.wells(), built.dropped) == ((), 6)
    assert RunDocument.load(run_doc).mosaics == ()


def test_a_mosaic_listener_dropped_part_way_is_said_in_the_outcome_and_its_half_fed_well_lists_what_is_missing(
    session: StandSession,
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The runner's guard drops a listener that raises for the rest of the run: B2 got its first
    # frame and none after, and the scan ended done, so B2 was recorded with its fields missing
    # and no word said why (#960).
    _write_the_plan(run_doc)
    calls: list[str] = []
    real_put = WellMosaics.put

    def raising_at_the_second(self: WellMosaics, shown: ShownFrame) -> None:
        calls.append(shown.label)
        if len(calls) == 2:
            raise RuntimeError("the builder broke")
        real_put(self, shown)

    monkeypatch.setattr(WellMosaics, "put", raising_at_the_second)
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        outcome = _click(session)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert calls == ["B2_0000", "B2_0001"]
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done
    (record,) = RunDocument.load(run_doc).mosaics
    assert [f.name for f in record.fields] == ["B2_0000"]
    assert record.missing == ("B2_0001", "B2_0002")
    assert [t for t in _scan_texts(run_doc) if MOSAIC_LISTENER_DROPPED in t], (
        _scan_texts(run_doc)
    )
    assert MOSAIC_LISTENER_DROPPED.startswith("the well mosaic stopped receiving")
    assert (
        len([r for r in caplog.records if "a frame listener failed" in r.getMessage()])
        == 1
    )


def _record(well: str, file: str) -> WellMosaicRecord:
    return WellMosaicRecord(
        well=well,
        objective=None,
        file=file,
        x_min_um=0.0,
        y_max_um=0.0,
        um_per_px=1.0,
        width_px=4,
        height_px=4,
        reduction=1,
        matrix_um_per_px=((5.0, 0.0), (0.0, -5.0)),
        image_shape_px=SHAPE,
        fields=(MosaicField(name=f"{well}_0000", x_um=0.0, y_um=0.0, file=""),),
        missing=(),
        made_utc=datetime(2026, 12, 9, 9, 30, tzinfo=timezone.utc),
    )


def _stopped_scan(checkpoint: dict[str, Any] | None) -> StageRecord:
    now = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
    return StageRecord(
        plugin="scan",
        provides="scan",
        attempt="a",
        status=StageStatus.stopped,
        started_utc=now,
        finished_utc=now,
        profile="demo",
        dry_run=False,
        smc_version="0",
        params={},
        result=None,
        reads={},
        checkpoint=checkpoint,
    )


def _document(
    records: tuple[WellMosaicRecord, ...], checkpoint: dict[str, Any] | None
) -> RunDocument:
    """A document whose scan stopped with ``checkpoint`` and that holds ``records``."""
    return RunDocument(
        created_utc=datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc),
        stages={"scan": _stopped_scan(checkpoint)},
        mosaics=records,
    )


def test_only_the_wells_the_checkpoint_lists_and_this_scan_made_are_the_pictures_to_resume() -> (
    None
):
    # The resume scans every well the checkpoint does not list again, from its first field: an
    # older scan's record of such a well is not a picture of this one, nor a record under
    # another token.
    doc = _document(
        (
            _record("B2", f"scan/{TOKEN}/mosaic/B2.png"),
            _record("B3", f"scan/{TOKEN}/mosaic/B3.png"),
            _record("C2", "scan/ffffffffffff/mosaic/C2.png"),
        ),
        {"token": TOKEN, "wells_done": ["B2", "C2"]},
    )

    assert [m.well for m in _recorded_by_the_checkpoint(doc)] == ["B2"]


@pytest.mark.parametrize(
    "checkpoint",
    [
        None,
        {},
        {"token": TOKEN},
        {"wells_done": ["B2"]},
        {"token": 12, "wells_done": ["B2"]},
        {"token": TOKEN, "wells_done": "B2"},
    ],
    ids=["none", "empty", "no-wells", "no-token", "token-not-text", "wells-not-a-list"],
)
def test_a_checkpoint_not_read_the_way_it_is_written_seeds_nothing(
    checkpoint: dict[str, Any] | None,
) -> None:
    doc = _document((_record("B2", f"scan/{TOKEN}/mosaic/B2.png"),), checkpoint)

    assert _recorded_by_the_checkpoint(doc) == ()
    assert _checkpoint_of(doc) is None


def test_a_checkpoint_is_read_as_its_token_and_the_wells_it_lists() -> None:
    doc = _document((), {"token": TOKEN, "wells_done": ["B2", "C2"], "frames": []})

    assert _checkpoint_of(doc) == (TOKEN, ("B2", "C2"))
    assert _scan_token_of(doc) == TOKEN
    # A document with no scan record has no checkpoint and no token.
    empty = RunDocument(created_utc=datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc))
    assert (_checkpoint_of(empty), _scan_token_of(empty)) == (None, None)


def _done_scan(result: dict[str, Any] | None) -> StageRecord:
    """A scan that ended ``done``: no checkpoint (the runner keeps it for a stopped or failed stage only), a result."""
    return _stopped_scan(None).model_copy(
        update={"status": StageStatus.done, "result": result}
    )


@pytest.mark.parametrize(
    ("result", "token"),
    [
        ({"folder": f"scan/{TOKEN}", "frames": []}, TOKEN),
        ({"folder": "somewhere/else"}, None),
        ({"folder": f"scan/{TOKEN}/deeper"}, None),
        ({"folder": 12}, None),
        ({}, None),
        (None, None),
    ],
    ids=["folder", "not-scan", "too-deep", "not-text", "no-folder", "no-result"],
)
def test_the_token_of_a_done_scan_is_its_results_folder_and_nothing_else(
    result: dict[str, Any] | None, token: str | None
) -> None:
    doc = RunDocument(
        created_utc=datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc),
        stages={"scan": _done_scan(result)},
    )

    assert _scan_token_of(doc) == token


def _restart_with(
    run_doc: Path,
    *,
    scan: StageRecord | None,
    wells: tuple[tuple[str, str], ...],
    plan: bool = True,
) -> None:
    """A run document as a service finds it after a restart: the plan, the ``scan`` record, and one mosaic record (with its PNG) for each ``(well, file)``."""
    if plan:
        _write_the_plan(run_doc)
    if scan is not None:
        write_stage(run_doc, scan)
    for well, file in wells:
        path = run_doc.parent / file
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(np.zeros((4, 4), dtype=np.uint8)).save(path)
        write_mosaic(run_doc, _record(well, file))


OLD = "ffffffffffff"


@pytest.mark.parametrize(
    ("scan", "plan", "records", "offered"),
    [
        pytest.param(
            _done_scan({"folder": f"scan/{TOKEN}"}),
            True,
            (("B2", TOKEN), ("B3", TOKEN), ("C4", TOKEN)),
            ("B2", "B3"),
            id="a-well-of-an-older-plan-is-left-out",
        ),
        pytest.param(
            _done_scan({"folder": f"scan/{TOKEN}"}),
            True,
            (("B2", TOKEN), ("B3", OLD)),
            ("B2",),
            id="a-record-of-another-scan-is-left-out-by-the-done-scans-folder",
        ),
        pytest.param(
            _stopped_scan({"token": TOKEN, "wells_done": ["B2"]}),
            True,
            (("B2", TOKEN), ("B3", OLD)),
            ("B2",),
            id="a-record-of-another-scan-is-left-out-by-the-checkpoints-token",
        ),
        pytest.param(
            _stopped_scan(None),
            True,
            (("B2", TOKEN), ("C4", TOKEN)),
            ("B2",),
            id="with-no-token-the-plan-alone-decides",
        ),
        pytest.param(
            _stopped_scan(None),
            False,
            (("B2", TOKEN), ("B3", OLD), ("C4", TOKEN)),
            ("B2", "B3", "C4"),
            id="with-no-token-and-no-plan-every-record-is-offered-as-before",
        ),
    ],
)
def test_a_restarted_service_offers_only_the_wells_of_the_current_plan_and_scan(
    run_doc: Path,
    scan: StageRecord,
    plan: bool,
    records: tuple[tuple[str, str], ...],
    offered: tuple[str, ...],
) -> None:
    # One record a well stays in the document until a newer scan replaces it: a map planned again
    # leaves the old wells beside the new ones (#960). Each case holds a record that only one of
    # the two rules leaves out, and the last two a rule whose input cannot be read.
    _restart_with(
        run_doc,
        scan=scan,
        plan=plan,
        wells=tuple(
            (well, f"scan/{token}/mosaic/{well}.png") for well, token in records
        ),
    )
    restarted = _session(run_doc)
    try:
        read = restarted.mosaics()
        assert read is not None
        assert (read.wells(), read.ended()) == (offered, "done")
    finally:
        restarted.close()


def test_a_plan_made_again_under_a_running_service_changes_the_wells_it_offers(
    run_doc: Path,
) -> None:
    # No mosaic record changes when the map is planned again: the kept records do (#960), and the
    # builder cached for the document's earlier state must not be served for the new plan.
    _restart_with(
        run_doc,
        scan=_done_scan({"folder": f"scan/{TOKEN}"}),
        wells=tuple((w, f"scan/{TOKEN}/mosaic/{w}.png") for w in ("B2", "B3")),
    )
    restarted = _session(run_doc)
    try:
        first = restarted.mosaics()
        assert first is not None
        assert first.wells() == ("B2", "B3")

        ShowingScan.plan = ShowingScan.plan.model_copy(
            update={
                "wells": ("B2",),
                "fields": tuple(f for f in ShowingScan.plan.fields if f.well == "B2"),
            }
        )
        _write_the_plan(run_doc)
        _later(run_doc)

        second = restarted.mosaics()
        assert second is not None
        assert second.wells() == ("B2",)
    finally:
        restarted.close()


def test_a_png_locked_at_the_restarts_first_read_is_read_again_at_the_next_tick(
    run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An indexer holds B3's PNG at the first read: the builder is cached with the document's
    # stamp, and the well stayed a gap until the document changed (#960).
    _restart_with(
        run_doc,
        scan=_done_scan({"folder": f"scan/{TOKEN}"}),
        wells=tuple((w, f"scan/{TOKEN}/mosaic/{w}.png") for w in ("B2", "B3")),
    )
    held = {"B3.png"}
    _hold_png(monkeypatch, held)
    restarted = _session(run_doc)
    try:
        read = restarted.mosaics()
        assert read is not None
        assert (read.wells(), read.unread()) == (("B2",), ("B3",))
        # The next tick, the document unchanged and the file still held: the same builder, still a gap.
        assert restarted.mosaics() is read
        assert read.wells() == ("B2",)

        held.clear()
        # The next tick, the document still unchanged: the same builder has the well.
        again = restarted.mosaics()
        assert again is read
        assert (read.wells(), read.unread()) == (("B2", "B3"), ())
        picture = read.picture("B3")
        assert picture is not None
        assert picture.placed == 1
    finally:
        restarted.close()


def test_a_restarted_service_reads_the_mosaics_back_once_per_document_state(
    run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_the_plan(run_doc)
    first = _session(run_doc)
    try:
        _click(first)
    finally:
        first.close()
    assert RunDocument.load(run_doc).mosaics

    again = _session(run_doc)
    reads: list[int] = []
    document = again.document

    def counted() -> Any:
        reads.append(1)
        return document()

    monkeypatch.setattr(again, "document", counted)
    try:
        read = again.mosaics()
        assert read is not None
        assert (read.wells(), read.ended(), read.imaging()) == (
            ("B2", "B3"),
            "done",
            None,
        )
        assert read.picture("B2") is not None
        assert len(reads) == 1

        # A tick that finds the document unchanged reads nothing (FM-145).
        assert again.mosaics() is read
        assert len(reads) == 1

        # A document that changed in other ways is read again, and the pictures are kept: the
        # records say they are the same.
        _write_the_plan(run_doc)
        _later(run_doc)
        assert again.mosaics() is read
        assert len(reads) == 2

        # A record made again is another picture, read back.
        record = RunDocument.load(run_doc).mosaics[0]
        write_mosaic(
            run_doc,
            record.model_copy(
                update={"made_utc": record.made_utc + timedelta(hours=1)}
            ),
        )
        _later(run_doc)
        changed = again.mosaics()
        assert changed is not None
        assert changed is not read
        assert changed.picture("B2") is not None
    finally:
        again.close()


def test_a_document_with_no_mosaic_has_none_and_a_new_run_drops_the_last_plates(
    session: StandSession, run_doc: Path, tmp_path: Path
) -> None:
    assert session.mosaics() is None
    _write_the_plan(run_doc)
    _click(session)
    assert session.mosaics() is not None

    session.new_run(tmp_path / "next" / "run.json")

    assert session.mosaics() is None
