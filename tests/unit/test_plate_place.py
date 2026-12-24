"""Where the plate lies on a stand whose XY restarts at each power-on (timelapse §4.5, #1153).

A centre written in the profile is not used there, the place the operator shows lives on the
connection and dies with it, and what was measured in XY before the connection is refused on the
page and warned of on the console. Every test here is on the fake core: no adapter is loaded.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, cast

import pytest

import smc
from smc.drive import recipe_stand_side
from smc.hardware import Microscope
from smc.hardware.capabilities import XYStage
from smc.hardware.profile import HolderSection, Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.errors import PluginRunError, UpstreamError
from smc.plugins.goto_point import GotoPointPlugin
from smc.plugins.goto_well import GotoWellParams, GotoWellPlugin, GotoWellResult
from smc.plugins.plate_walls import plugin as walls_plugin
from smc.plugins.plate_walls.plugin import PlateWallsParams
from smc.plugins.registry import GROUP
from smc.plugins.runner import NOT_A_PLACE, before_the_connection, run_plugin
from smc.plugins.slots.plate import well_geometry
from smc.recipes import PlacePlate, Recipe, Step
from smc.recipes.plate_to_timelapse import PLATE_NOT_PLACED, place_is_lost
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.run.document import RecipeEvent, RecipeTimeline
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.guide import GOTO_UNPLACED_RESTARTS, MEASURED_BEFORE, captured_before
from smc.ui.plate_page import PlatePageView
from smc.ui.session import StandSession

WAIT_S = 10.0
#: Three places that differ on both axes, none of them the origin: a centre read from the wrong
#: one is seen.
WRITTEN_UM = (400.0, -325.0)
SHOWN_UM = (-1_250.0, 2_075.0)
#: From A1 to the centre of a 96-well plate's grid, not mirrored, by hand: 11 columns and 7 rows
#: of 9 mm, halved.
TO_CENTRE_UM = (49_500.0, -31_500.0)


def _profile(*, restarts: bool) -> Profile:
    return Profile.demo().model_copy(
        update={
            "holder": HolderSection(
                plate_centre_xy_um=WRITTEN_UM,
                measured="a test's holder, written before a power-on",
                xy_restarts_at_power_on=restarts,
            )
        }
    )


def _stand(*, restarts: bool = True) -> Microscope:
    return Microscope.from_core(
        cast("Any", FakeCore.demo_like()), _profile(restarts=restarts)
    )


def _plate_record(finished: datetime | None, **changes: Any) -> StageRecord:
    record = StageRecord(
        plugin="plate-walls",
        provides="plate",
        attempt="plate-walls-0",
        status=StageStatus.done,
        started_utc=datetime(2026, 12, 1, tzinfo=timezone.utc),
        finished_utc=finished,
        profile="demo",
        dry_run=False,
        smc_version="0",
        params={},
        result={"assumed": []},
    )
    return record.model_copy(update=changes)


class _Params(PluginParams):
    pass


class _Result(PluginResult):
    pass


class ReadsPlate:
    """A stand-in for a tool that uses the registered plate."""

    name = provides = "reads-plate"
    summary = "A test stand-in that reads the plate."
    Params = _Params
    Result = _Result
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ("plate",)
    reads_optional: tuple[str, ...] = ()

    def run(self, microscope: Any, params: _Params, ctx: RunContext) -> _Result:
        return _Result()


class ReadsPlateIfAny(ReadsPlate):
    name = provides = "reads-plate-if-any"
    reads = ()
    reads_optional = ("plate",)


# --- one reader of the centre as written ----------------------------------------------------------


def test_no_module_but_the_profile_reads_the_centre_as_written() -> None:
    # D56: whoever reads ``.plate_centre_xy_um`` skips the rule of a stand whose XY restarts, and
    # drives to a place that was true before the last power-on (FM-361). The attribute only: the
    # words that name the key to a person are no read.
    root = Path(str(smc.__file__)).parent
    readers = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if ".plate_centre_xy_um" in path.read_text(encoding="utf-8")
    }

    assert readers == {"hardware/profile.py"}


# --- the place, and the connection ----------------------------------------------------------------


def test_a_place_found_ends_with_the_connection() -> None:
    # One profile object for the two connections, as the page's opener has: a place kept on it
    # would come back after a power-on.
    profile = _profile(restarts=True)
    first = Microscope.from_core(cast("Any", FakeCore.demo_like()), profile)
    assert first.plate_centre_um is None  # the written centre is not used
    first.place_plate_um(*SHOWN_UM)
    assert first.plate_centre_um == SHOWN_UM
    first.close()

    second = Microscope.from_core(cast("Any", FakeCore.demo_like()), profile)

    assert second.plate_centre_um is None
    assert profile.holder.plate_centre_xy_um == WRITTEN_UM
    # Not strict: Windows' clock below Python 3.13 ticks every 15.6 ms (FM-219).
    assert second.opened_utc >= first.opened_utc
    second.close()


def test_a_place_that_is_no_number_is_refused_and_the_last_one_kept() -> None:
    stand = _stand()
    stand.place_plate_um(*SHOWN_UM)
    for x_um, y_um in ((math.nan, 0.0), (0.0, math.inf)):
        with pytest.raises(ValueError, match="two finite numbers"):
            stand.place_plate_um(x_um, y_um)
    assert stand.plate_centre_um == SHOWN_UM
    stand.close()


def test_a_place_found_wins_over_the_centre_of_a_stand_that_keeps_its_origin() -> None:
    stand = _stand(restarts=False)
    assert stand.plate_centre_um == WRITTEN_UM
    stand.place_plate_um(*SHOWN_UM)
    assert stand.plate_centre_um == SHOWN_UM
    stand.close()


def test_goto_well_and_plate_walls_start_from_the_place_found(tmp_path: Path) -> None:
    # The written centre, the place found and the stage's origin all differ: A1 is at the place
    # minus the grid's half, written by hand.
    a1 = (SHOWN_UM[0] - TO_CENTRE_UM[0], SHOWN_UM[1] - TO_CENTRE_UM[1])
    stand = _stand()
    stand.place_plate_um(*SHOWN_UM)

    record = run_plugin(
        GotoWellPlugin(),
        stand,
        GotoWellParams(well="A1", plate="96-well"),
        tmp_path / "run.json",
    )

    result = GotoWellResult.model_validate(record.result)
    assert (result.target_x_um, result.target_y_um) == pytest.approx(a1)
    walls = walls_plugin._holder_estimate(
        stand, PlateWallsParams(plate="96-well"), mirrored=False
    )
    assert well_geometry(walls, "A1").center_um == pytest.approx(a1)
    stand.close()


def test_with_no_place_shown_nobody_is_told_to_write_the_key(tmp_path: Path) -> None:
    # The key is written already, and is not used: words that ask for it send an expert in a ring.
    stand = _stand()
    with pytest.raises(UpstreamError) as goto:
        run_plugin(
            GotoWellPlugin(),
            stand,
            GotoWellParams(well="A1", plate="96-well"),
            tmp_path / "run.json",
        )
    with pytest.raises(PluginRunError) as walls:
        walls_plugin._holder_estimate(
            stand, PlateWallsParams(plate="96-well"), mirrored=False
        )
    for words in (str(goto.value), str(walls.value)):
        assert "XY restarts at each power-on" in words
        assert "plate_centre_xy_um" not in words
    stand.close()


def test_the_bench_follows_the_place_shown_and_its_suggested_rows_do_not(
    tmp_path: Path,
) -> None:
    # D57: the map and the recipes' needs read the place of this connection; the rows of the
    # Plate screen are cut by the profile's, so that they do not move under the operator.
    stand = _stand()
    page = PlatePage(stand, tmp_path / "run.json")
    try:
        page.choose_plate("96-well")
        view = PlatePageView(page)
        with pytest.raises(ValueError, match=f"^{re.escape(GOTO_UNPLACED_RESTARTS)}$"):
            page.goto("A1")
        assert recipe_stand_side(stand.profile, stand).holder_centre_um is None
        unplaced = view._shared_state()

        stand.place_plate_um(*SHOWN_UM)

        assert recipe_stand_side(stand.profile, stand).holder_centre_um == SHOWN_UM
        assert view._shared_state() != unplaced  # the tick draws the map again
        assert page._reach_inputs()[0] is None
    finally:
        page.close()


# --- what was measured before the connection ------------------------------------------------------


@pytest.fixture
def make_session(tmp_path: Path) -> Iterator[Callable[..., StandSession]]:
    held: list[StandSession] = []

    def make(stand: Microscope, record: StageRecord) -> StandSession:
        run_doc = tmp_path / f"run-{len(held)}" / "run.json"
        run_doc.parent.mkdir()
        write_stage(run_doc, record)
        session = StandSession(
            stand,
            run_doc,
            entry_points=[
                EntryPoint(
                    name="reads-plate", value=f"{__name__}:ReadsPlate", group=GROUP
                ),
                EntryPoint(
                    name="drives",
                    value=f"{__name__}:DrivesToItsOwnPlaces",
                    group=GROUP,
                ),
                EntryPoint(
                    name="goto-point",
                    value="smc.plugins.goto_point:GotoPointPlugin",
                    group=GROUP,
                ),
            ],
        )
        held.append(session)
        return session

    try:
        yield make
    finally:
        for session in held:
            session.close()


def _outcome(session: StandSession) -> str:
    assert session.join(WAIT_S), "the run did not end"
    outcome = session.status().outcome
    assert outcome is not None
    return outcome


def test_the_page_refuses_a_plate_registered_before_the_connection(
    make_session: Callable[..., StandSession],
) -> None:
    stand = _stand()
    before = _plate_record(stand.opened_utc - timedelta(minutes=5))
    session = make_session(stand, before)

    session.run("reads-plate", [])

    assert MEASURED_BEFORE.format(slot="plate") in _outcome(session)
    assert "reads-plate" not in RunDocument.load(session.run_doc).stages


def test_the_page_refuses_a_drive_to_a_mark_of_a_plate_registered_before_the_connection(
    make_session: Callable[..., StandSession],
) -> None:
    # ``goto-point`` reads no slot: a mark is a point of the plate's frame all the same.
    stand = _stand()
    stand.require(XYStage).move_to_um(10.0, 20.0)
    session = make_session(
        stand, _plate_record(stand.opened_utc - timedelta(minutes=5))
    )

    session.goto_point(500.0, 600.0, None)

    assert MEASURED_BEFORE.format(slot="plate") in _outcome(session)
    at = stand.require(XYStage).position_um()
    assert (at.x_um, at.y_um) == (10.0, 20.0)


def test_a_plate_registered_on_this_connection_is_used(
    make_session: Callable[..., StandSession],
) -> None:
    stand = _stand()
    session = make_session(
        stand, _plate_record(stand.opened_utc + timedelta(seconds=1))
    )

    session.run("reads-plate", [])
    _outcome(session)
    session.goto_point(500.0, 600.0, None)
    _outcome(session)

    stages = RunDocument.load(session.run_doc).stages
    assert stages["reads-plate"].status is StageStatus.done
    at = stand.require(XYStage).position_um()
    assert (at.x_um, at.y_um) == (500.0, 600.0)


@pytest.mark.parametrize("plugin", [ReadsPlate, ReadsPlateIfAny])
def test_the_runner_warns_and_goes_on_from_the_console(
    plugin: Callable[[], Any], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Every ``smc run`` is a connection of its own: a refusal would forbid two in a row.
    stand = _stand()
    old = _plate_record(stand.opened_utc - timedelta(minutes=5))
    write_stage(tmp_path / "run.json", old)

    with caplog.at_level(logging.WARNING, logger="smc.plugins.runner"):
        record = run_plugin(plugin(), stand, _Params(), tmp_path / "run.json")

    assert record.status is StageStatus.done
    said = [r.getMessage() for r in caplog.records if r.name == "smc.plugins.runner"]
    assert len(said) == 1, said
    assert "plate-walls" in said[0]
    assert "XY restarts at each power-on" in said[0]
    assert old.finished_utc is not None
    assert f"{old.finished_utc:%H:%M:%S}" in said[0]
    stand.close()


class DrivesToItsOwnPlaces(ReadsPlate):
    """As ``timelapse``: it reads no slot, and its places are in its parameters and checkpoint."""

    name = provides = "drives"
    requires: tuple[type, ...] = (XYStage,)
    reads = ()


def _stopped(stand: Microscope, **changes: Any) -> StageRecord:
    stopped: dict[str, Any] = {
        "plugin": "drives",
        "provides": "drives",
        "status": StageStatus.stopped,
        "checkpoint": {"at": 1},
    }
    return _plate_record(stand.opened_utc - timedelta(minutes=5), **(stopped | changes))


def test_a_resume_after_a_new_connection_warns_on_the_console(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A time-lapse stopped before a power-on would drive to its old places and append the
    # frames to the same folders, with no slot read that says so.
    stand = _stand()
    write_stage(tmp_path / "run.json", _stopped(stand))

    with caplog.at_level(logging.WARNING, logger="smc.plugins.runner"):
        run_plugin(
            cast("Any", DrivesToItsOwnPlaces()),
            stand,
            _Params(),
            tmp_path / "run.json",
            resume=True,
        )

    said = [r.getMessage() for r in caplog.records if r.name == "smc.plugins.runner"]
    assert len(said) == 1, said
    assert "drives uses drives" in said[0]
    assert "XY restarts at each power-on" in said[0]
    stand.close()


def test_only_a_resume_of_a_tool_that_drives_from_before_the_connection_is_old() -> (
    None
):
    stand = _stand()

    def old(record: StageRecord, plugin: Any = None, *, resume: bool = True) -> int:
        doc = RunDocument(created_utc=stand.opened_utc, stages={"drives": record})
        judged = plugin or DrivesToItsOwnPlaces()
        return len(before_the_connection(judged, doc, stand, resume=resume))

    class StandsStill(DrivesToItsOwnPlaces):
        requires = ()

    # A killed process left no end: its start is before the connection.
    assert old(_stopped(stand, finished_utc=None)) == 1
    assert old(_stopped(stand), resume=False) == 0
    assert old(_stopped(stand), StandsStill()) == 0
    assert old(_stopped(stand, provides="timings")) == 0
    assert (
        old(_stopped(stand, finished_utc=stand.opened_utc + timedelta(seconds=1))) == 0
    )
    stand.close()


def test_the_page_refuses_a_resume_from_before_the_connection(
    make_session: Callable[..., StandSession],
) -> None:
    stand = _stand()
    session = make_session(stand, _stopped(stand))

    session.run("drives", [], resume=True)

    assert MEASURED_BEFORE.format(slot="drives") in _outcome(session)
    kept = RunDocument.load(session.run_doc).stages["drives"]
    assert kept.status is StageStatus.stopped


def test_an_old_record_the_tool_would_not_read_is_not_said() -> None:
    # A dry run's plate is not usable by a real run: ``goto-well`` goes on without it.
    stand = _stand()
    record = _plate_record(stand.opened_utc - timedelta(minutes=5), dry_run=True)
    doc = RunDocument(created_utc=stand.opened_utc, stages={"plate-walls": record})

    assert before_the_connection(cast("Any", ReadsPlateIfAny()), doc, stand) == ()
    stand.close()


def test_a_dry_run_is_not_judged(tmp_path: Path) -> None:
    # D60 is of a real run on a held stand: a dry run drives nowhere.
    stand = Microscope.from_core(
        cast("Any", FakeCore.demo_like()), _profile(restarts=True), dry_run=True
    )
    before = stand.opened_utc - timedelta(minutes=5)
    write_stage(tmp_path / "run.json", _plate_record(before))
    session = StandSession(stand, tmp_path / "run.json")
    recipe = Recipe(
        name="place",
        version=1,
        title="The place",
        steps=(
            Step("find-plate", lambda f: "The plate", (PlacePlate(),), lambda f: None),
            Step("next", lambda f: "Next", (), lambda f: None),
        ),
    )
    timeline = RecipeTimeline(
        recipe="place",
        version=1,
        events=(
            RecipeEvent(utc=before, kind="started", step="find-plate"),
            RecipeEvent(utc=before, kind="ended", step="find-plate", how="done"),
        ),
    )
    try:
        doc = RunDocument.load(session.run_doc)
        assert before_the_connection(cast("Any", ReadsPlate()), doc, stand) == ()
        goto_point = cast("Any", GotoPointPlugin())
        assert (
            session._measured_before_the_connection(goto_point, doc, resume=False)
            is None
        )
        assert place_is_lost(recipe, timeline, stand.opened_utc)  # but for the dry run
        assert not session.place_lost(recipe, timeline)
    finally:
        session.close()


def test_a_stand_that_keeps_its_origin_is_neither_refused_nor_warned(
    make_session: Callable[..., StandSession],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stand = _stand(restarts=False)
    old = _plate_record(stand.opened_utc - timedelta(minutes=5))
    write_stage(tmp_path / "run.json", old)

    with caplog.at_level(logging.WARNING, logger="smc.plugins.runner"):
        run_plugin(ReadsPlate(), stand, _Params(), tmp_path / "run.json")
    assert [r for r in caplog.records if r.name == "smc.plugins.runner"] == []

    session = make_session(stand, old)
    session.run("reads-plate", [])
    _outcome(session)
    session.goto_point(500.0, 600.0, None)
    _outcome(session)
    assert (
        RunDocument.load(session.run_doc).stages["reads-plate"].status
        is StageStatus.done
    )
    at = stand.require(XYStage).position_um()
    assert (at.x_um, at.y_um) == (500.0, 600.0)


def test_a_slot_that_holds_no_place_is_never_old() -> None:
    # D60: a power-on moves no pixel, no offset between objectives and no timing.
    stand = _stand()

    class Reads(ReadsPlate):
        reads = tuple(sorted(NOT_A_PLACE))

    doc = RunDocument(
        created_utc=stand.opened_utc,
        stages={
            slot: _plate_record(
                stand.opened_utc - timedelta(minutes=5), plugin=slot, provides=slot
            )
            for slot in NOT_A_PLACE
        },
    )

    assert before_the_connection(cast("Any", Reads()), doc, stand) == ()
    assert set(NOT_A_PLACE) == {
        "camera-calibration",
        "objective-offsets",
        "objective-shift",
        "timings",
    }
    stand.close()


# --- the page's own captures from before the connection -------------------------------------------

#: A1, D6 and B2 of a 24-well plate from its A1, by hand: 19 mm apart, rows toward -Y.
PLACES_UM = {"A1": (0.0, 0.0), "D6": (95_000.0, -57_000.0), "B2": (19_000.0, -19_000.0)}


def _capture_page(run_doc: Path, *, restarts: bool = True) -> PlatePage:
    """A page on a held stand, whose *Connect* opens another one: a power-on may lie between."""

    def opener() -> Microscope:
        # Windows' clock ticks every 15.6 ms below Python 3.13 (FM-219): the next connection is
        # later than every capture, as it is at a stand.
        before = datetime.now(timezone.utc)
        while datetime.now(timezone.utc) <= before:
            pass
        return _stand(restarts=restarts)

    # The first stand too: a page reopened on a document is later than its records.
    page = PlatePage(opener(), run_doc, opener=opener)
    page.choose_plate("24-well")
    return page


def _capture(page: PlatePage, well: str, *, moved_um: float = 0.0) -> None:
    x_um, y_um = PLACES_UM[well]
    stage = page.session._stand().require(XYStage)
    stage.move_to_um(x_um + moved_um, y_um)
    page.capture_centre(well)


def _reconnect(page: PlatePage) -> None:
    page.disconnect()
    assert page.join(WAIT_S)
    assert not page.connected
    page.connect()
    assert page.join(WAIT_S)
    assert page.connected


def _register(page: PlatePage, pairs: list[str] | None = None) -> str:
    page.run("plate-registration", pairs or page.page_params("plate-registration"))
    return _outcome(page.session)


def _registered_at(page: PlatePage) -> tuple[float, float]:
    record = RunDocument.load(page.run_doc).provider("plate")
    assert record is not None
    assert record.status is StageStatus.done
    refs = {ref["well"]: ref for ref in record.params["refs"]}
    return refs["A1"]["x_um"], refs["A1"]["y_um"]


def test_centres_captured_before_a_reconnection_do_not_register(tmp_path: Path) -> None:
    # The way round D60: *Go to* is refused with "register the plate again", and the page still
    # held the centres of the frame before, which made a record dated after the connection.
    page = _capture_page(tmp_path / "run.json")
    try:
        _capture(page, "A1")
        _capture(page, "D6")
        drawn = page.page_params("plate-registration")
        assert page.captures_from_before == ()
        assert "Registration done" in _register(page)

        _reconnect(page)
        page.goto("B2")
        assert MEASURED_BEFORE.format(slot="plate") in _outcome(page.session)
        written = page.run_doc.read_bytes()

        refusal = captured_before(["the centre of A1", "the centre of D6"])
        assert _register(page) == f"Registration: {refusal}"
        assert page.run_doc.read_bytes() == written
        assert page.registration_step() == ((), refusal)

        # One captured again is not enough: the other is still of the frame before.
        _capture(page, "A1", moved_um=700.0)
        one_left = captured_before(["the centre of D6"])
        assert _register(page) == f"Registration: {one_left}"
        _capture(page, "D6", moved_um=700.0)
        # A tab that has not redrawn sends the pairs it drew: they are the old captures.
        assert _register(page, drawn) == f"Registration: {refusal}"
        assert page.run_doc.read_bytes() == written

        assert "Registration done" in _register(page)
        assert _registered_at(page) == (700.0, 0.0)
        page.goto("B2")
        _outcome(page.session)
        at = page.session._stand().require(XYStage).position_um()
        assert (at.x_um, at.y_um) == pytest.approx((19_700.0, -19_000.0))
    finally:
        page.close()


def test_a_recapture_at_the_same_place_is_of_this_connection(tmp_path: Path) -> None:
    page = _capture_page(tmp_path / "run.json")
    try:
        _capture(page, "A1")
        _capture(page, "D6")
        _reconnect(page)
        view = PlatePageView(page)
        old = view._shared_state()

        _capture(page, "A1")
        _capture(page, "D6")

        # Nothing else of the captures changed: the other tabs redraw for this (FM-151).
        assert view._shared_state() != old
        assert page.captures_from_before == ()
        assert "Registration done" in _register(page)
    finally:
        page.close()


def test_a_page_reopened_on_the_document_refuses_its_centres(tmp_path: Path) -> None:
    run_doc = tmp_path / "run.json"
    first = _capture_page(run_doc)
    try:
        _capture(first, "A1")
        _capture(first, "D6")
        assert "Registration done" in _register(first)
        # Another page over the stand still held: the run's captures are of this connection.
        assert PlatePage.over(first.session).captures_from_before == ()
    finally:
        first.close()

    page = _capture_page(run_doc)
    try:
        assert [ref.well for ref in page.refs] == ["A1", "D6"]
        written = run_doc.read_bytes()

        refusal = captured_before(["the centre of A1", "the centre of D6"])
        assert _register(page) == f"Registration: {refusal}"
        assert run_doc.read_bytes() == written

        _capture(page, "A1", moved_um=700.0)
        _capture(page, "D6", moved_um=700.0)
        assert "Registration done" in _register(page)
        assert _registered_at(page) == (700.0, 0.0)
    finally:
        page.close()


def test_the_centres_of_a_turned_plate_keep_their_age(tmp_path: Path) -> None:
    page = _capture_page(tmp_path / "run.json")
    try:
        _capture(page, "A1")
        _reconnect(page)
        page._rename_captures()  # the plate turned: A1's position is now named D6

        assert page.captures_from_before == ("the centre of D6",)
    finally:
        page.close()


def test_a_wall_captured_before_a_reconnection_does_not_register(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _capture_page(tmp_path / "run.json")
    monkeypatch.setattr(page, "_stage_side", lambda _side: "-X")
    try:
        page.capture_wall("B2", "left")
        assert page.captures_from_before == ()
        _reconnect(page)
        assert page.captures_from_before == ("a wall of B2",)
        _capture(page, "A1")
        _capture(page, "D6")

        refusal = captured_before(["a wall of B2"])
        assert _register(page) == f"Registration: {refusal}"
        assert not page.run_doc.exists() or not RunDocument.load(page.run_doc).stages

        page.capture_wall("B2", "left")
        assert (
            page._captured_before_refusal(page.page_params("plate-registration"))
            is None
        )
        _reconnect(page)
        page.forget("A1")
        page.forget("D6")
        page._rename_captures()  # the plate turned: B2's wall is now named C5's
        assert page.captures_from_before == ("a wall of C5",)
    finally:
        page.close()


def test_plate_walls_does_not_drive_to_centres_from_before_the_connection(
    tmp_path: Path,
) -> None:
    # It images round the centres it is given: old ones are places to drive to.
    page = _capture_page(tmp_path / "run.json")
    try:
        _capture(page, "A1")
        _capture(page, "D6")
        _reconnect(page)
        stage = page.session._stand().require(XYStage)
        stage.move_to_um(10.0, 20.0)

        page.run("plate-walls", page.page_params("plate-walls"))

        refusal = captured_before(["the centre of A1", "the centre of D6"])
        assert _outcome(page.session).endswith(refusal)
        assert page._walls_step([]) == ([], refusal)
        # The button says it before the click, once the tool has the calibration it reads.
        calibration = _plate_record(
            datetime.now(timezone.utc),
            plugin="camera-calibration",
            provides="camera-calibration",
        )
        write_stage(page.run_doc, calibration)
        assert page.view().blocked["plate-walls"] == refusal
        at = stage.position_um()
        assert (at.x_um, at.y_um) == (10.0, 20.0)
        # The recipe gives no centre: the page's old ones do not stop its registration.
        assert page._hooks.refusal("plate-walls", ["plate=24-well"]) is None
    finally:
        page.close()


def _dumped(*wells: str) -> list[dict[str, Any]]:
    return [
        {"well": w, "x_um": PLACES_UM[w][0], "y_um": PLACES_UM[w][1]} for w in wells
    ]


@pytest.mark.parametrize(
    ("plugin", "walls", "old"),
    [
        ("plate-walls", [], ("the centre of A1", "the centre of D6")),
        (
            "plate-registration",
            [{"well": "B2", "side": "-X", "x_um": 11_000.0, "y_um": -19_000.0}],
            ("the centre of A1", "the centre of D6", "a wall of B2"),
        ),
    ],
)
def test_every_capture_a_document_gives_back_is_judged(
    tmp_path: Path,
    plugin: str,
    walls: list[dict[str, Any]],
    old: tuple[str, ...],
) -> None:
    run_doc = tmp_path / "run.json"
    params = {"plate": "24-well", "refs": _dumped("A1", "D6"), "walls": walls}
    write_stage(
        run_doc,
        _plate_record(
            datetime(2026, 12, 1, 1, tzinfo=timezone.utc), plugin=plugin, params=params
        ),
    )
    page = _capture_page(run_doc)
    try:
        assert page.captures_from_before == old
    finally:
        page.close()


def test_a_place_the_page_did_not_capture_is_not_judged(tmp_path: Path) -> None:
    # The profile's sample, or references typed: nothing says when they were measured.
    page = _capture_page(tmp_path / "run.json")
    try:
        pairs = ["plate=24-well", f"refs={json.dumps(_dumped('A1', 'D6'))}"]
        assert "Registration done" in _register(page, pairs)
    finally:
        page.close()


def test_captures_outlive_a_reconnection_where_xy_keeps_its_origin(
    tmp_path: Path,
) -> None:
    page = _capture_page(tmp_path / "run.json", restarts=False)
    try:
        _capture(page, "A1")
        _capture(page, "D6")
        _reconnect(page)

        assert page.captures_from_before == ()
        assert "Registration done" in _register(page)
    finally:
        page.close()


# --- reading the place ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "said"),
    [(None, "the stage does not answer"), ([math.nan, 0.0], "two finite numbers")],
)
def test_an_xy_that_cannot_be_read_places_nothing_and_try_again_reads_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: list[float] | None,
    said: str,
) -> None:
    # FM-19: the step ends ``failed`` with the layer's words and no place is kept; the next press
    # reads again, and closes the step.
    core = FakeCore.demo_like()
    stand = Microscope.from_core(cast("Any", core), _profile(restarts=True))
    stand.require(XYStage).move_to_um(1_000.0, 2_000.0)
    run_doc = tmp_path / "run.json"
    page = PlatePage(stand, run_doc)
    page.choose_plate("24-well")
    page.select_text("B2,C3")
    recipe = Recipe(
        name="place",
        version=1,
        title="The place",
        steps=(
            Step(
                "find",
                lambda f: "The plate",
                (PlacePlate(),),
                lambda f: None if f.holder_centre_um is not None else PLATE_NOT_PLACED,
            ),
        ),
    )
    real = core.getXYPosition
    reads = {"broken": True}

    def broken(label: str | None = None) -> list[float]:
        if reads["broken"]:
            if answer is not None:
                return answer
            raise RuntimeError("the stage does not answer")
        return real(label)

    monkeypatch.setattr(core, "getXYPosition", broken)
    try:
        page.session.run_recipe(recipe, page=page._hooks)
        failed = _outcome(page.session)

        assert said in failed
        assert stand.plate_centre_um is None

        reads["broken"] = False
        page.session.run_recipe(recipe, page=page._hooks)
        _outcome(page.session)

        # 24 wells, 19 mm apart, rows toward -Y on this profile: B2 is 1.5 columns left of the
        # centre and half a row above it.
        assert stand.plate_centre_um == pytest.approx((29_500.0, -7_500.0))
        timeline = RunDocument.load(run_doc).recipe
        assert timeline is not None
        ends = [
            e.how for e in timeline.events if e.kind == "ended" and e.action is not None
        ]
        assert ends == ["failed", "done"]
    finally:
        page.close()
