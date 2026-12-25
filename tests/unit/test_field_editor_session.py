"""The session's side of the field editor at the 40x: visits, edits, refusals (m5 §36.2 D5, D6, D11, D14).

Over the fake demo stand (``FakeCore.demo_like``): every visit is one absolute move to the
stop plus the measured shift and one frame; a recentre is one relative move under the jog
limit; an edit is written only when its move reached; nothing touches Z, a channel or the
light.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import XY, Shutter, XYStage
from smc.hardware.errors import MotionStoppedError
from smc.hardware.profile import Profile, RecipeSection
from smc.plugins.geometry import footprint
from smc.plugins.scan_plan.algorithm import plan_fields
from smc.plugins.slots import (
    Cell,
    CellsFile,
    CellsResult,
    ObjectiveShiftResult,
    PlannedField,
    PlateResult,
    RoutePosition,
    RouteResult,
    ScanPlanResult,
    ScanResult,
    ShiftWell,
    well_geometry,
)
from smc.recipes import PLATE_TO_NIS
from smc.recipes.shape import CHOICE_ASK
from smc.run import (
    RecipeEvent,
    RunDocument,
    StageRecord,
    StageStatus,
    append_recipe_event,
    write_stage,
)
from smc.testing import FakeCore
from smc.ui.field_editor import (
    DRY_RUN_NO_WALK,
    EDITS_WOULD_BE_LOST,
    END_LIVE_FIRST,
    FIELD_ACTIVITY,
    FIELD_CHANGED,
    FRAME_CHANGED,
    NO_FIELD_LEFT,
    NOT_AT_THE_FIELDS,
    NOT_IN_THE_WELL,
    NOT_THERE,
    NOTHING_TO_UNDO,
)
from smc.ui.guide import SCAN_HALTED
from smc.ui.session import StandSession

WAIT_S = 10.0
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
KEYS = [step.key for step in PLATE_TO_NIS.steps]
THEN = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
SHIFT = (16.25, -40.5)
MATRIX = ((0.25, 0.0), (0.0, -0.25))
SHAPE = (512, 512)
PLATE = PlateResult(
    plate="96-well",
    a1_center_xy_um=(14380.0, 11240.0),
    rotation_deg=0.0,
    method="seed",
    residual_um=None,
    scale_error=None,
    n_refs=0,
)


def _profile() -> Profile:
    return Profile.demo().model_copy(
        update={
            "recipe": RecipeSection(
                map_objective=TEN, register_objective=TEN, scan_objective=FORTY
            )
        }
    )


def _plan() -> ScanPlanResult:
    plate_plan, _ = plan_fields(
        PLATE,
        ["B2", "B3"],
        fov_um=(400.0, 300.0),
        footprint_of=lambda x, y: footprint(
            x, y, matrix=((1.0, 0.0), (0.0, -1.0)), image_shape_px=(300, 400)
        ),
        rows=1,
        columns=1,
        overlap=0.0,
        clip_to_well=False,
    )
    fields = tuple(
        PlannedField(
            well=well,
            index=0,
            name=f"{well}_0000",
            x_um=well_geometry(plate_plan, well).center_um[0],
            y_um=well_geometry(plate_plan, well).center_um[1],
        )
        for well in ("B2", "B3")
    )
    return ScanPlanResult(
        plate_plan=plate_plan,
        wells=("B2", "B3"),
        objective=TEN,
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        matrix_source="parameter",
        image_shape_px=(300, 400),
        fov_um=(400.0, 300.0),
        overlap=0.0,
        rows=1,
        columns=1,
        fields=fields,
        estimate_s=None,
    )


PLAN = _plan()
B2 = well_geometry(PLAN.plate_plan, "B2").center_um
B3 = well_geometry(PLAN.plate_plan, "B3").center_um


def _stop(order: int, name: str, x: float, y: float, well: str) -> RoutePosition:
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


STOPS = (
    _stop(0, "B2_r000", B2[0] - 300.0, B2[1], "B2"),
    _stop(1, "B2_r001", B2[0], B2[1], "B2"),
    _stop(2, "B2_r002", B2[0] + 300.0, B2[1], "B2"),
    _stop(3, "B3_r000", B3[0], B3[1], "B3"),
)


def _route() -> RouteResult:
    return RouteResult(
        objective=FORTY,
        matrix_um_per_px=MATRIX,
        image_shape_px=SHAPE,
        fov_um=(128.0, 128.0),
        labels=("single",),
        positions=STOPS,
        uncovered={"B2": 0, "B3": 0},
        distance_um=0.0,
        travel_s=None,
    )


def _cells(run_dir: Path) -> CellsResult:
    cells = tuple(
        Cell(
            well=s.well,
            x_um=s.x_um,
            y_um=s.y_um,
            label="single",
            score=0.9,
            frame=0,
            box_px=(0, 0, 1, 1),
        )
        for s in STOPS
    )
    (run_dir / "cells").mkdir(exist_ok=True)
    (run_dir / "cells" / "c.json").write_text(
        CellsFile(cells=cells).model_dump_json(), encoding="utf-8"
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
        counts={"B2": {"single": 3}, "B3": {"single": 1}},
        merged=0,
        seconds_per_frame=None,
    )


def _shift() -> ObjectiveShiftResult:
    return ObjectiveShiftResult(
        origin=TEN,
        target=FORTY,
        wells=(
            ShiftWell(
                well="B2",
                edges=(),
                origin_centre_xy_um=None,
                target_centre_xy_um=None,
                radius_um=None,
                rms_um=None,
                shift_xy_um=SHIFT,
                problem=None,
            ),
        ),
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


def _record(plugin: str, result: Any, minute: int) -> StageRecord:
    at = THEN + timedelta(minutes=minute)
    return StageRecord(
        plugin=plugin,
        provides=plugin,
        attempt=f"{plugin}-1",
        status=StageStatus.done,
        started_utc=at,
        finished_utc=at,
        profile=_profile().microscope.name,
        dry_run=False,
        smc_version="0",
        params={"wall_margin_um": 0.0},
        result=result.model_dump(mode="json"),
    )


def _stamp(
    run_doc: Path, kind: str, step: str, action: str | None = None, **fields: Any
) -> None:
    append_recipe_event(
        run_doc,
        recipe=PLATE_TO_NIS.name,
        version=PLATE_TO_NIS.version,
        event=RecipeEvent(
            utc=datetime.now(timezone.utc),
            kind=kind,  # type: ignore[arg-type]
            step=step,
            action=action,
            **fields,
        ),
    )


def _at_the_choice(run_dir: Path, *, ask: bool = True) -> Path:
    run_doc = run_dir / "run.json"
    write_stage(run_doc, _record("scan-plan", PLAN, 0))
    write_stage(run_doc, _record("scan", _scan(), 1))
    write_stage(run_doc, _record("cells", _cells(run_dir), 2))
    write_stage(run_doc, _record("objective-shift", _shift(), 3))
    write_stage(run_doc, _record("route", _route(), 4))
    for key in KEYS[: KEYS.index("choice")]:
        _stamp(run_doc, "started", key)
        _stamp(run_doc, "ended", key, how="done")
    if ask:
        _stamp(run_doc, "started", "choice")
        _stamp(
            run_doc, "asked", "choice", f"ask {CHOICE_ASK}", text="Check the fields."
        )
    return run_doc


@pytest.fixture
def core() -> FakeCore:
    return FakeCore.demo_like()


@pytest.fixture
def stand(core: FakeCore) -> Iterator[Microscope]:
    microscope = Microscope.from_core(cast("Any", core), _profile(), dry_run=False)
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def session(stand: Microscope, tmp_path: Path) -> Iterator[StandSession]:
    held = StandSession(stand, _at_the_choice(tmp_path), entry_points=[])
    try:
        yield held
    finally:
        held.join(WAIT_S)
        held.close()


def _done(session: StandSession) -> None:
    assert session.join(WAIT_S), "the field's activity did not end"


def _at(stop: RoutePosition, dx: float = 0.0, dy: float = 0.0) -> tuple[float, float]:
    return (stop.x_um + dx + SHIFT[0], stop.y_um + dy + SHIFT[1])


def _xy_moves(core: FakeCore) -> list[str]:
    return [line for line in core.log if line.startswith("setXYPosition")]


def _visit(session: StandSession, name: str) -> None:
    session.visit_field(name)
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.name == name, visit
    assert visit.problem == "", visit.problem


def _edits(session: StandSession) -> Any:
    edits, unreadable = session.field_edits()
    assert unreadable is None
    return edits


def test_a_visit_moves_to_the_stop_plus_the_shift_and_takes_one_frame(
    session: StandSession, core: FakeCore
) -> None:
    core.log.clear()
    _visit(session, "B2_r001")

    visit = session.field_visit()
    assert visit is not None
    assert visit.target_um == pytest.approx(_at(STOPS[1]))
    assert visit.reached_um is not None
    assert visit.reached_um == pytest.approx(_at(STOPS[1]), abs=0.1)
    assert len(_xy_moves(core)) == 1
    assert [line for line in core.log if line.startswith("snapImage")] == [
        "snapImage()"
    ]
    frame = session.frame()
    assert frame is not None
    assert frame.number == visit.frame_number
    assert frame.xy_um == visit.reached_um
    # A visit writes nothing.
    assert _edits(session) is None


def test_a_visit_keeps_the_stamp_the_view_gave_it(session: StandSession) -> None:
    session.visit_field("B2_r000", asked_s=12.5)
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.asked_s == 12.5

    before = time.monotonic()
    session.visit_field("B2_r001")
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.asked_s >= before  # without one, stamped when it is asked


def test_a_visit_keeps_the_auto_shutter_it_took_its_frame_under(
    session: StandSession,
    stand: Microscope,
    core: FakeCore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def read(name: str) -> bool | None:
        _visit(session, name)
        visit = session.field_visit()
        assert visit is not None
        return visit.auto_shutter

    assert read("B2_r000") is True
    core.setAutoShutter(False)
    assert read("B2_r001") is False

    def raising() -> bool:
        raise RuntimeError("Core: the shutter does not answer")

    # A read that raises is "unknown", never "on" (the editor's light line).
    monkeypatch.setattr(stand.get(Shutter), "auto_shutter", raising)
    assert read("B2_r000") is None


def test_a_visit_is_refused_while_an_activity_runs_under_live_off_the_choice_and_in_a_dry_run(
    stand: Microscope, core: FakeCore, tmp_path: Path
) -> None:
    held = StandSession(stand, _at_the_choice(tmp_path), entry_points=[])
    try:
        held.live(True)
        with pytest.raises(RuntimeError) as refused:
            held.visit_field("B2_r000")
        assert str(refused.value) == END_LIVE_FIRST
        held.live(False)
        _done(held)

        _visit(held, "B2_r000")
        moves = len(_xy_moves(core))
        held.visit_field("B2_r001")
        with pytest.raises(RuntimeError, match=f"{FIELD_ACTIVITY} is running"):
            held.visit_field("B2_r002")
        _done(held)
        assert len(_xy_moves(core)) == moves + 1
    finally:
        held.join(WAIT_S)
        held.close()

    off = tmp_path / "off"
    off.mkdir()
    away = StandSession(stand, _at_the_choice(off, ask=False), entry_points=[])
    try:
        before = len(_xy_moves(core))
        away.visit_field("B2_r000")
        assert away.status().outcome == NOT_AT_THE_FIELDS
        assert len(_xy_moves(core)) == before
    finally:
        away.close()

    dry_stand = Microscope.from_core(
        cast("Any", FakeCore.demo_like()), _profile(), dry_run=True
    )
    dry = tmp_path / "dry"
    dry.mkdir()
    dried = StandSession(dry_stand, _at_the_choice(dry), entry_points=[])
    try:
        dried.visit_field("B2_r000")
        assert dried.status().outcome == DRY_RUN_NO_WALK
        assert dried.field_visit() is None
    finally:
        dried.close()
        dry_stand.close()


def test_an_engaged_autofocus_is_switched_off_before_the_move_and_a_failed_switch_off_moves_nothing(
    session: StandSession, core: FakeCore
) -> None:
    core.enableContinuousFocus(True)
    core.log.clear()
    _visit(session, "B2_r000")
    off = core.log.index("enableContinuousFocus(False)")
    move = next(
        k for k, line in enumerate(core.log) if line.startswith("setXYPosition")
    )
    assert off < move
    assert not core.isContinuousFocusEnabled()

    core.enableContinuousFocus(True)
    core.failing[core.getAutoFocusDevice()] = RuntimeError("the PFS does not answer")
    core.log.clear()
    session.visit_field("B2_r001")
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert "autofocus could not be switched off" in visit.problem
    assert _xy_moves(core) == []


def test_no_visit_or_edit_moves_z_or_touches_a_channel_or_the_light(
    session: StandSession, core: FakeCore
) -> None:
    core.log.clear()
    _visit(session, "B2_r000")
    session.recentre_field("B2_r000", 5.0, -5.0, frame_number=None)
    _done(session)
    session.add_field_here()
    _done(session)
    session.retake_field()
    _done(session)
    session.undo_field_edit()
    _done(session)
    session.delete_field(_visited(session))
    _done(session)

    touched = [
        line
        for line in core.log
        if line.startswith(
            ("setPosition", "setConfig", "setShutterOpen", "setProperty", "setState")
        )
    ]
    assert touched == []


def _visited(session: StandSession) -> str:
    visit = session.field_visit()
    assert visit is not None
    assert visit.name is not None
    return visit.name


def test_a_recentre_is_one_relative_move_and_the_jog_limit_refuses_it_with_no_edit(
    session: StandSession, core: FakeCore
) -> None:
    _visit(session, "B2_r001")
    core.log.clear()
    session.recentre_field("B2_r001", 25.0, -0.02, frame_number=None)
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.problem == ""
    assert visit.reached_um == pytest.approx(_at(STOPS[1], 25.0, -0.02), abs=0.1)
    assert len(_xy_moves(core)) == 1
    edits = _edits(session)
    assert [(e.kind, e.name, e.from_um, e.to_um) for e in edits.done] == [
        (
            "move",
            "B2_r001",
            (STOPS[1].x_um, STOPS[1].y_um),
            (STOPS[1].x_um + 25.0, STOPS[1].y_um - 0.02),
        )
    ]

    core.log.clear()
    session.recentre_field("B2_r001", 6000.0, 0.0, frame_number=None)
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert "jog" in visit.problem.lower(), visit.problem
    assert _xy_moves(core) == []
    assert len(_edits(session).done) == 1


def test_a_move_that_did_not_reach_writes_no_edit(
    session: StandSession, stand: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    _visit(session, "B2_r001")
    xy = stand.require(XYStage)
    real = xy.move_by_um

    def short(dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        landed = real(dx_um, dy_um, force=force)
        return XY(landed.x_um - 3.0, landed.y_um)

    monkeypatch.setattr(xy, "move_by_um", short)
    session.recentre_field("B2_r001", 10.0, 0.0, frame_number=None)
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert "no edit was written" in visit.problem
    assert _edits(session) is None


def test_a_click_on_a_frame_the_stage_left_is_refused(
    session: StandSession, core: FakeCore
) -> None:
    _visit(session, "B2_r001")
    visit = session.field_visit()
    assert visit is not None
    assert visit.frame_number is not None
    core.log.clear()
    session.recentre_field("B2_r001", 5.0, 0.0, frame_number=visit.frame_number - 1)
    assert session.status().outcome == FRAME_CHANGED
    assert _xy_moves(core) == []
    assert _edits(session) is None

    session.recentre_field("B2_r001", 5.0, 0.0, frame_number=visit.frame_number)
    _done(session)
    assert len(_edits(session).done) == 1


def test_an_edit_of_a_field_another_tab_moved_away_from_is_refused(
    session: StandSession, core: FakeCore
) -> None:
    _visit(session, "B2_r000")
    # Another tab went on to the next field.
    _visit(session, "B2_r001")
    core.log.clear()
    session.delete_field("B2_r000")
    assert session.status().outcome == FIELD_CHANGED
    session.recentre_field("B2_r000", 5.0, 0.0, frame_number=None)
    assert session.status().outcome == FIELD_CHANGED
    assert _xy_moves(core) == []
    assert _edits(session) is None


def test_delete_visits_the_next_field_and_the_last_the_previous(
    session: StandSession,
) -> None:
    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)
    assert _visited(session) == "B2_r002"
    assert [e.name for e in _edits(session).done] == ["B2_r001"]

    _visit(session, "B3_r000")
    session.delete_field("B3_r000")
    _done(session)
    assert _visited(session) == "B2_r002"

    session.delete_field("B2_r002")
    _done(session)
    assert _visited(session) == "B2_r000"
    session.delete_field("B2_r000")
    assert session.status().outcome == NO_FIELD_LEFT
    assert len(_edits(session).done) == 3


def test_add_here_takes_the_readback_less_the_shift_in_the_well_that_holds_it(
    session: StandSession, stand: Microscope
) -> None:
    _visit(session, "B2_r000")
    point = (B2[0] - 150.0, B2[1] + 40.0)
    session.visit_point("B2", *point)
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.name is None
    session.add_field_here()
    _done(session)

    at = stand.require(XYStage).position_um()
    added = _edits(session).done[-1]
    assert added.kind == "add"
    assert added.name == "B2_a001"
    assert added.well == "B2"
    assert added.to_um == pytest.approx((at.x_um - SHIFT[0], at.y_um - SHIFT[1]))
    assert added.to_um == pytest.approx(point, abs=0.1)
    # Off every field: after that well's last field.
    assert added.after == "B2_r002"
    assert _visited(session) == "B2_a001"

    # Outside every well: said, nothing written.
    session.visit_point("B2", B2[0] + 20_000.0, B2[1])
    assert session.status().outcome == NOT_IN_THE_WELL
    stand.require(XYStage).move_to_um(0.0, 0.0)
    session.add_field_here()
    _done(session)
    assert session.status().outcome == NOT_IN_THE_WELL
    assert len(_edits(session).done) == 1


def test_undo_and_redo_visit_the_field_they_touch(session: StandSession) -> None:
    session.undo_field_edit()
    assert session.status().outcome == NOTHING_TO_UNDO

    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)
    assert _visited(session) == "B2_r002"

    session.undo_field_edit()
    _done(session)
    assert _visited(session) == "B2_r001"
    edits = _edits(session)
    assert edits.done == ()
    assert [e.name for e in edits.undone] == ["B2_r001"]

    _visit(session, "B3_r000")
    session.redo_field_edit()
    _done(session)
    # The field deleted again is in the list no more, and the edit names no `after`:
    # the stage stays where it was.
    assert _visited(session) == "B3_r000"
    assert [e.name for e in _edits(session).done] == ["B2_r001"]


def test_a_new_edit_empties_redo(session: StandSession) -> None:
    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)
    session.undo_field_edit()
    _done(session)
    assert len(_edits(session).undone) == 1

    session.recentre_field("B2_r001", 5.0, 0.0, frame_number=None)
    _done(session)
    edits = _edits(session)
    assert edits.undone == ()
    assert [e.kind for e in edits.done] == ["move"]


def test_choose_again_with_edits_is_refused_unless_drop_edits_which_empties_them(
    session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _visit(session, "B2_r001")
    session.delete_field("B2_r001")
    _done(session)
    ran: list[str] = []
    monkeypatch.setattr(
        session, "run", lambda name, pairs, *, page=None: ran.append(name)
    )

    session.choose_again(400.0)
    assert session.status().outcome == EDITS_WOULD_BE_LOST.format(n=1)
    assert ran == []
    assert len(_edits(session).done) == 1

    session.choose_again(400.0, drop_edits=True)
    assert ran == ["route"]
    assert _edits(session) is None
    assert "field_edits" not in RunDocument.load(tmp_path / "run.json").model_dump(
        exclude_none=True
    )


def test_a_halted_stand_refuses_every_edit_and_writes_nothing(
    session: StandSession, core: FakeCore
) -> None:
    _visit(session, "B2_r001")
    session.stop()
    core.log.clear()

    session.delete_field("B2_r001")
    assert session.status().outcome == SCAN_HALTED
    session.add_field_here()
    assert session.status().outcome == SCAN_HALTED
    session.recentre_field("B2_r001", 5.0, 0.0, frame_number=None)
    assert session.status().outcome == SCAN_HALTED
    assert _xy_moves(core) == []
    assert _edits(session) is None

    session.resume()
    session.delete_field("B2_r001")
    _done(session)
    assert [e.name for e in _edits(session).done] == ["B2_r001"]


def test_a_field_the_visit_did_not_reach_is_neither_deleted_nor_recentred(
    session: StandSession, stand: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    _visit(session, "B2_r000")
    xy = stand.require(XYStage)

    def stopped(x_um: float, y_um: float) -> XY:
        raise MotionStoppedError("xy_stage XY")

    monkeypatch.setattr(xy, "move_to_um", stopped)
    session.visit_field("B2_r001")
    _done(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.name == "B2_r001"
    assert visit.problem
    monkeypatch.undo()

    session.delete_field("B2_r001")
    assert session.status().outcome == NOT_THERE.format(name="B2_r001")
    session.recentre_field("B2_r001", 5.0, 0.0, frame_number=None)
    assert session.status().outcome == NOT_THERE.format(name="B2_r001")
    assert _edits(session) is None


def test_a_recentre_after_the_stage_was_moved_by_hand_moves_nothing_and_writes_nothing(
    session: StandSession, stand: Microscope, core: FakeCore
) -> None:
    _visit(session, "B2_r001")
    stand.require(XYStage).move_by_um(50.0, 0.0)
    core.log.clear()

    session.recentre_field("B2_r001", 5.0, 0.0, frame_number=None)
    _done(session)

    visit = session.field_visit()
    assert visit is not None
    assert "the stage was moved since the field was shown" in visit.problem
    assert _xy_moves(core) == []
    assert _edits(session) is None


def test_two_adds_take_two_names_and_their_undos_visit_the_field_each_followed(
    session: StandSession,
) -> None:
    # On a field of the well: the added one follows the field visited.
    _visit(session, "B2_r000")
    session.add_field_here()
    _done(session)
    assert _visited(session) == "B2_a001"
    # Off every field: it follows that well's last field.
    session.visit_point("B2", B2[0] - 150.0, B2[1] + 40.0)
    _done(session)
    session.add_field_here()
    _done(session)
    assert _visited(session) == "B2_a002"

    edits = _edits(session)
    assert [(e.kind, e.name, e.after) for e in edits.done] == [
        ("add", "B2_a001", "B2_r000"),
        ("add", "B2_a002", "B2_r002"),
    ]
    assert edits.added_given == {"B2": 2}

    session.undo_field_edit()
    _done(session)
    assert _visited(session) == "B2_r002"
    session.undo_field_edit()
    _done(session)
    assert _visited(session) == "B2_r000"
    assert _edits(session).done == ()
