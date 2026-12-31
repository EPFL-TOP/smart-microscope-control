"""Where the plate lies on a stand whose XY restarts at each power-on (timelapse §4.5, #1153).

A centre written in the profile is not used there, the place the operator shows lives on the
connection and dies with it, and what was measured in XY before the connection is refused on the
page and warned of on the console. Every test here is on the fake core: no adapter is loaded.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import re
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import smc
from smc.drive import recipe_stand_side
from smc.hardware import Microscope
from smc.hardware.capabilities import XYStage
from smc.hardware.profile import HolderSection, Profile, SampleSection
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.errors import PluginRunError, UpstreamError
from smc.plugins.goto_point import GotoPointPlugin
from smc.plugins.goto_well import GotoWellParams, GotoWellPlugin, GotoWellResult
from smc.plugins.plate_walls import plugin as walls_plugin
from smc.plugins.plate_walls.choice import chosen_line
from smc.plugins.plate_walls.plugin import PlateWallsParams
from smc.plugins.registry import GROUP
from smc.plugins.runner import NOT_A_PLACE, before_the_connection, run_plugin
from smc.plugins.slots.plate import well_geometry
from smc.plugins.timelapse.plan import TimelapseParams
from smc.plugins.timelapse.plugin import TimelapsePlugin
from smc.recipes import PlacePlate, Recipe, RecipeFacts, Run, Step
from smc.recipes.plate_to_timelapse import PLATE_NOT_PLACED, place_is_lost
from smc.run import (
    Mark,
    RunDocument,
    StageRecord,
    StageStatus,
    write_marks,
    write_stage,
)
from smc.run.document import RecipeEvent, RecipeTimeline, RunDocumentError
from smc.testing import FakeCore
from smc.testing.sample_stand import sample_refs
from smc.ui.controller import PlatePage
from smc.ui.guide import (
    GOTO_UNPLACED_RESTARTS,
    MARK_PLACED_BEFORE,
    captured_before,
    goto_row_text,
    map_title,
    measured_before,
    well_under,
)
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
                    name="reads-route", value=f"{__name__}:ReadsRoute", group=GROUP
                ),
                EntryPoint(
                    name="makes-route", value=f"{__name__}:MakesRoute", group=GROUP
                ),
                EntryPoint(
                    name="timelapse",
                    value="smc.plugins.timelapse.plugin:TimelapsePlugin",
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

    assert measured_before("plate", "Registration", own=False) in _outcome(session)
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

    assert measured_before("plate", "Registration", own=False) in _outcome(session)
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

    assert measured_before("drives", "drives", own=True) in _outcome(session)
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
        assert measured_before("plate", "Registration", own=False) in _outcome(
            page.session
        )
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


# --- after a refusal, a reconnection or a new plate (timelapse §4.5.5, #1202) ---------------------


def test_a_place_withdrawn_is_nowhere_until_it_is_given_back() -> None:
    # D73: what smc judged wrong is put aside, and only the operator's *Try again* gives it back.
    stand = _stand()
    stand.withdraw_plate_place()  # nothing held, nothing put aside
    assert stand.restore_plate_place() is False
    assert stand.plate_centre_um is None

    stand.place_plate_um(*SHOWN_UM)
    assert stand.plate_was_shown
    stand.withdraw_plate_place()
    assert stand.plate_centre_um is None
    assert not stand.plate_was_shown
    stand.withdraw_plate_place()  # a second one keeps what is aside

    assert stand.restore_plate_place() is True
    assert stand.plate_centre_um == SHOWN_UM
    assert stand.plate_was_shown
    assert stand.restore_plate_place() is False  # it is in use, not given back
    assert stand.plate_centre_um == SHOWN_UM
    stand.close()


def test_a_new_place_forgets_the_one_put_aside() -> None:
    stand = _stand()
    stand.place_plate_um(1.0, 2.0)
    stand.withdraw_plate_place()
    stand.place_plate_um(*SHOWN_UM)

    stand.restore_plate_place()

    assert stand.plate_centre_um == SHOWN_UM
    stand.close()


def test_a_place_withdrawn_where_xy_keeps_its_origin_leaves_the_holders() -> None:
    stand = _stand(restarts=False)
    stand.place_plate_um(*SHOWN_UM)
    stand.withdraw_plate_place()
    assert stand.plate_centre_um == WRITTEN_UM
    assert not stand.plate_was_shown
    stand.close()


WRONG_WELL = "smc found no well of row D"


def _judged(places: list[tuple[float, float] | None]) -> Recipe:
    """A recipe of one step whose check refuses the plate's place, and notes the place each reading of the facts held: at the press, then at the check."""

    def at_the_press(facts: RecipeFacts) -> None:
        places.append(facts.holder_centre_um)

    def closed(facts: RecipeFacts) -> str:
        places.append(facts.holder_centre_um)
        return WRONG_WELL

    return Recipe(
        name="judged",
        version=1,
        title="The place judged",
        steps=(
            Step(
                "register",
                lambda f: "The plate registered",
                (),
                closed,
                skip_when=at_the_press,
                misplaced=lambda f: True,
            ),
        ),
    )


def test_what_smc_judged_wrong_is_withdrawn_and_the_next_press_measures_from_it_again(
    tmp_path: Path,
) -> None:
    # D73: neither the bench, nor a tool, nor a console may read the place or the record; the
    # press after it is the operator saying that the well was the right one.
    stand = _stand()
    stand.place_plate_um(*SHOWN_UM)
    run_doc = tmp_path / "run.json"
    page = PlatePage(stand, run_doc)
    places: list[tuple[float, float] | None] = []
    record = _plate_record(stand.opened_utc + timedelta(seconds=1))
    try:
        for _press in range(2):
            write_stage(run_doc, record)
            page.session.run_recipe(_judged(places), page=page._hooks)
            assert WRONG_WELL in _outcome(page.session)

            assert stand.plate_centre_um is None
            left = RunDocument.load(run_doc).provider("plate")
            assert left == record.model_copy(
                update={
                    "status": StageStatus.failed,
                    "result": None,
                    "error": WRONG_WELL,
                }
            )
        assert set(places) == {SHOWN_UM}
    finally:
        page.close()


def _measured(skipped: list[str]) -> Recipe:
    """A recipe of one step with one action, whose check refuses the plate's place at its first press and passes after it."""
    checks: list[str | None] = [WRONG_WELL]

    return Recipe(
        name="measured",
        version=1,
        title="The place measured",
        steps=(
            Step(
                "register",
                lambda f: "The plate registered",
                (Run("reads-plate", lambda f: ()),),
                lambda f: checks.pop() if checks else None,
                skip_when=lambda f: skipped[0] if skipped else None,
                misplaced=lambda f: True,
            ),
        ),
    )


@pytest.mark.parametrize(
    "end",
    [
        "stopped",
        "failed",
        "refused",
        "raises",
        "unreadable",
        "unchecked",
        "done",
        "skipped",
    ],
)
def test_a_place_given_back_is_put_aside_at_every_end_but_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, end: str
) -> None:
    # D89: *Try again* gives the place back for one measure. One that ends with no verdict left it
    # in use, and the bench drove one row off from it.
    stand = _stand()
    stand.place_plate_um(*SHOWN_UM)
    page = PlatePage(stand, tmp_path / "run.json")
    held: list[tuple[float, float] | None] = []
    ends = ["done", end, "done"]

    def act(_session: StandSession, *_args: Any, **_kwargs: Any) -> tuple[str, str]:
        held.append(stand.plate_centre_um)
        how = ends.pop(0)
        if how == "raises":
            raise RuntimeError("the action broke")
        if how == "unchecked":
            # The measure is done, and the document cannot be read for the step's check.
            unread.append("the file is held")
            return "done", "the measure done"
        return how, f"the measure {how}"

    real_facts = StandSession._recipe_facts
    unread: list[str] = []

    def facts(session: StandSession) -> RecipeFacts | str:
        return unread.pop() if unread else real_facts(session)

    skipped: list[str] = []
    recipe = _measured(skipped)
    monkeypatch.setattr(StandSession, "_recipe_action", act)
    monkeypatch.setattr(StandSession, "_recipe_facts", facts)
    try:
        page.session.run_recipe(recipe, page=page._hooks)
        assert WRONG_WELL in _outcome(page.session)
        assert stand.plate_centre_um is None

        with monkeypatch.context() as patched:
            if end == "unreadable":

                def unreadable(session: StandSession) -> RecipeFacts | str:
                    # Once the place was given back: the needs read the facts before it.
                    if stand.plate_centre_um is None:
                        return real_facts(session)
                    held.append(stand.plate_centre_um)
                    return "the file is held"

                patched.setattr(StandSession, "_recipe_facts", unreadable)
            if end == "skipped":
                skipped.append("measured already")
            page.session.run_recipe(recipe, page=page._hooks)
            said = _outcome(page.session)

        if end in ("done", "skipped"):
            assert stand.plate_centre_um == SHOWN_UM, said
            return
        expected = {
            "raises": "the action broke",
            "unreadable": "the file is held",
            "unchecked": "the file is held",
        }.get(end, f"the measure {end}")
        assert expected in said
        # It was in use during the measure, and is not after it.
        assert held[-1] == SHOWN_UM
        assert stand.plate_centre_um is None

        # The next press gives it back again, and a measure that ends done keeps it.
        ends[:] = ["done"]
        page.session.run_recipe(recipe, page=page._hooks)
        _outcome(page.session)
        assert held[-1] == SHOWN_UM
        assert stand.plate_centre_um == SHOWN_UM
    finally:
        page.close()


def test_a_place_never_judged_wrong_is_kept_through_a_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand = _stand()
    stand.place_plate_um(*SHOWN_UM)
    page = PlatePage(stand, tmp_path / "run.json")
    monkeypatch.setattr(
        StandSession, "_recipe_action", lambda *_a, **_k: ("stopped", "stopped")
    )
    try:
        recipe = _measured([])
        page.session.run_recipe(recipe, page=page._hooks)
        assert "stopped" in _outcome(page.session)
        assert stand.plate_centre_um == SHOWN_UM
    finally:
        page.close()


def test_a_plate_record_that_cannot_be_written_leaves_no_place_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The place first: a run document held by a sync client leaves the record, never the place.
    stand = _stand()
    stand.place_plate_um(*SHOWN_UM)
    run_doc = tmp_path / "run.json"
    write_stage(run_doc, _plate_record(stand.opened_utc + timedelta(seconds=1)))
    page = PlatePage(stand, run_doc)

    def held(path: Path, _record: StageRecord) -> None:
        raise RunDocumentError(path, "the file is held")

    monkeypatch.setattr("smc.ui.session.write_stage", held)
    try:
        page.session.run_recipe(_judged([]), page=page._hooks)

        # The refusal is read all the same, and what is left in the document is said.
        said = _outcome(page.session)
        assert WRONG_WELL in said
        assert (
            "The run document could not be written: this registration is not used, and is "
            "taken out of it before the next tool runs"
        ) in said
        assert stand.plate_centre_um is None
    finally:
        page.close()


def test_a_registration_judged_wrong_that_cannot_be_written_drives_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # D92: the file still says ``done``, and the bench drove from it: the line asked the operator
    # not to press.
    page = _capture_page(tmp_path / "run.json")

    def held(path: Path, _record: StageRecord) -> None:
        raise RunDocumentError(path, "the file is held")

    def in_the_file() -> StageStatus:
        record = RunDocument.load(page.run_doc).provider("plate")
        assert record is not None
        return record.status

    try:
        _capture(page, "A1")
        _capture(page, "D6")
        assert "Registration done" in _register(page)
        stand = page.session._stand()
        stage = stand.require(XYStage)
        stage.move_to_um(10.0, 20.0)
        with monkeypatch.context() as patched:
            patched.setattr("smc.ui.session.write_stage", held)
            page.session.run_recipe(_judged([]), page=page._hooks)
            assert WRONG_WELL in _outcome(page.session)

            assert in_the_file() is StageStatus.done
            judged = page.session.document()[0].provider("plate")
            assert judged is not None
            assert (judged.status, judged.error) == (StageStatus.failed, WRONG_WELL)
            with pytest.raises(
                ValueError, match=f"^{re.escape(GOTO_UNPLACED_RESTARTS)}$"
            ):
                page.goto("B2")
            page.run("goto-well", ["well=B2"])
            said = _outcome(page.session)
            assert said.startswith("Go to: run document: "), said
            assert "the file is held" in said
            assert in_the_file() is StageStatus.done

        # Released: the record is written before the tool reads the file.
        page.run("goto-well", ["well=B2"])
        assert "the file is held" not in _outcome(page.session)
        assert in_the_file() is StageStatus.failed
        at = stage.position_um()
        assert (at.x_um, at.y_um) == (10.0, 20.0)
    finally:
        page.close()


def test_a_judgement_outlives_a_run_folder_that_is_away_for_one_press(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-24: a share that dropped reads as a new document with no record. The press then forgot
    # the judgement, and the file, back again and still ``done``, was driven from.
    run_doc = tmp_path / "plate" / "run.json"
    run_doc.parent.mkdir()
    away = tmp_path / "away"
    page = _capture_page(run_doc)

    def held(path: Path, _record: StageRecord) -> None:
        raise RunDocumentError(path, "the file is held")

    try:
        _capture(page, "A1")
        _capture(page, "D6")
        assert "Registration done" in _register(page)
        stage = page.session._stand().require(XYStage)
        stage.move_to_um(10.0, 20.0)
        with monkeypatch.context() as patched:
            patched.setattr("smc.ui.session.write_stage", held)
            page.session.run_recipe(_judged([]), page=page._hooks)
            assert WRONG_WELL in _outcome(page.session)

        run_doc.parent.rename(away)
        page.run("goto-well", ["well=B2"])
        _outcome(page.session)
        assert not run_doc.exists()
        away.rename(run_doc.parent)

        page.run("goto-well", ["well=B2"])
        _outcome(page.session)
        record = RunDocument.load(run_doc).provider("plate")
        assert record is not None
        assert (record.status, record.error) == (StageStatus.failed, WRONG_WELL)
        at = stage.position_um()
        assert (at.x_um, at.y_um) == (10.0, 20.0)
    finally:
        page.close()


def test_a_run_into_another_document_does_not_wait_for_the_judgement(
    make_session: Callable[..., StandSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An objective's calibration is written to its own document: the plate's held file is not its.
    stand = _stand()
    record = _plate_record(stand.opened_utc + timedelta(seconds=1))
    session = make_session(stand, record)
    other = tmp_path / "other.json"
    write_stage(other, record)
    session._unwritten = record.model_copy(update={"status": StageStatus.failed})

    def held(path: Path, _record: StageRecord) -> None:
        raise RunDocumentError(path, "the file is held")

    monkeypatch.setattr("smc.ui.session.write_stage", held)

    assert "the file is held" in str(session._prepare("reads-plate", []))
    assert not isinstance(session._prepare("reads-plate", [], doc_path=other), str)


def test_a_registration_measured_again_is_not_taken_for_the_one_judged_wrong(
    make_session: Callable[..., StandSession], tmp_path: Path
) -> None:
    # The judgement is of one attempt: another process may have measured the plate since.
    stand = _stand()
    record = _plate_record(stand.opened_utc + timedelta(seconds=1))
    judged = record.model_copy(update={"status": StageStatus.failed, "result": None})
    again = record.model_copy(update={"attempt": "plate-walls-1"})
    session = make_session(stand, record)
    session._unwritten = judged
    assert session.document()[0].provider("plate") == judged

    write_stage(session.run_doc, again)

    assert session.document()[0].provider("plate") == again
    session.run("reads-plate", [])
    assert "done" in _outcome(session)
    assert RunDocument.load(session.run_doc).provider("plate") == again

    # A new plate's document is not the one it was judged in.
    session._unwritten = judged
    session.new_run(tmp_path / "next" / "run.json")
    write_stage(session.run_doc, record)
    assert session.document()[0].provider("plate") == record


def _scan_record(finished: datetime, **changes: Any) -> StageRecord:
    return _plate_record(
        finished,
        **({"plugin": "scan", "provides": "scan", "attempt": "scan-0"} | changes),
    )


@pytest.mark.parametrize("killed", [False, True])
def test_a_mark_from_before_the_connection_stays_refused_after_the_plate_is_registered_again(
    make_session: Callable[..., StandSession], killed: bool
) -> None:
    # D75: the mark was placed on the scan's mosaic. A plate registered again made it look
    # current, and the stage drove to where the object was before the power-on.
    stand = _stand()
    stand.require(XYStage).move_to_um(10.0, 20.0)
    before = stand.opened_utc - timedelta(minutes=5)
    session = make_session(
        stand, _plate_record(stand.opened_utc + timedelta(seconds=1))
    )
    # A killed scan left no end: its start is as old.
    write_stage(
        session.run_doc,
        _scan_record(before, **({"finished_utc": None} if killed else {})),
    )

    session.goto_point(500.0, 600.0, None)

    said = measured_before("scan", "Scan", own=False)
    assert _outcome(session) == f"Go to a mark: {said}"
    at = stand.require(XYStage).position_um()
    assert (at.x_um, at.y_um) == (10.0, 20.0)

    write_stage(session.run_doc, _scan_record(stand.opened_utc + timedelta(seconds=2)))
    session.goto_point(500.0, 600.0, None)
    _outcome(session)
    at = stand.require(XYStage).position_um()
    assert (at.x_um, at.y_um) == (500.0, 600.0)


def _lapse_positions(x_um: float) -> str:
    return json.dumps([{"name": "B2_1", "x_um": x_um, "y_um": 200.0, "z_um": 30.0}])


def _lapse_params(x_um: float) -> TimelapseParams:
    positions = json.loads(_lapse_positions(x_um))
    return TimelapseParams.model_validate({"positions": tuple(positions)})


def _lapse_record(stand: Microscope) -> StageRecord:
    """A time-lapse done before the connection at x 100 um, its parameters as the runner writes them."""
    params = _lapse_params(100.0)
    return _plate_record(
        stand.opened_utc - timedelta(minutes=5),
        plugin="timelapse",
        provides="timelapse",
        params=params.model_dump(mode="json"),
    )


def _run_lapse_from_the_console(
    stand: Microscope, x_um: float, run_doc: Path, caplog: pytest.LogCaptureFixture
) -> list[str]:
    """What the runner warned of. The run ends at once after it: the stand is halted."""
    caplog.clear()
    stand.stop()
    params = _lapse_params(x_um)
    with (
        caplog.at_level(logging.WARNING, logger="smc.plugins.runner"),
        contextlib.suppress(Exception),
    ):
        run_plugin(TimelapsePlugin(), stand, params, run_doc)
    stand.resume()
    return [r.getMessage() for r in caplog.records if r.name == "smc.plugins.runner"]


def test_a_time_lapse_started_afresh_at_the_old_places_is_refused_on_the_page_and_warned_of_at_the_console(
    make_session: Callable[..., StandSession],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D75: no slot is read and nothing is resumed, and the stage goes to the same old places.
    stand = _stand()
    session = make_session(stand, _lapse_record(stand))
    written = session.run_doc.read_bytes()

    session.run("timelapse", [f"positions={_lapse_positions(100.0)}"])

    said = measured_before("timelapse", "Time-lapse", own=True)
    assert _outcome(session).endswith(f": {said}")
    assert session.run_doc.read_bytes() == written

    run_doc = tmp_path / "console.json"
    write_stage(run_doc, _lapse_record(stand))
    warned = _run_lapse_from_the_console(stand, 100.0, run_doc, caplog)
    assert len([w for w in warned if "before this connection" in w]) == 1
    assert "register the plate and choose its places again then" in warned[0]


def test_a_time_lapse_at_new_places_is_neither(
    make_session: Callable[..., StandSession],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stand = _stand()
    session = make_session(stand, _lapse_record(stand))
    params = _lapse_params(101.0)
    plugin = cast("Any", TimelapsePlugin())
    doc = RunDocument.load(session.run_doc)
    assert (
        session._measured_before_the_connection(
            plugin, doc, resume=False, params=params
        )
        is None
    )

    run_doc = tmp_path / "console.json"
    write_stage(run_doc, _lapse_record(stand))
    warned = _run_lapse_from_the_console(stand, 101.0, run_doc, caplog)
    assert [w for w in warned if "before this connection" in w] == []


def test_a_name_in_places_in_that_is_no_parameter_is_no_silent_pass() -> None:
    # A typo would switch the guard off without a word.
    class Typo(DrivesToItsOwnPlaces):
        places_in = ("position",)

    stand = _stand()
    doc = RunDocument(created_utc=stand.opened_utc, stages={"drives": _stopped(stand)})
    with pytest.raises(AttributeError, match="position"):
        before_the_connection(cast("Any", Typo()), doc, stand, params=_Params())
    stand.close()


class ReadsRoute(ReadsPlate):
    """A stand-in for a tool after two others: it reads what one of them made from the plate."""

    name = provides = "reads-route"
    reads = ("route",)


class MakesRoute(ReadsPlate):
    name = "makes-route"
    provides = "route"


def test_each_refusal_names_what_unblocks_it(
    make_session: Callable[..., StandSession],
) -> None:
    # D74: the words are followed, and the tool then runs. Each used to end "register the plate
    # again", which unblocks the first case only.
    stand = _stand()
    before = stand.opened_utc - timedelta(minutes=5)
    after = stand.opened_utc + timedelta(seconds=1)

    plate = make_session(stand, _plate_record(before))
    plate.run("reads-plate", [])
    assert _outcome(plate) == (
        "reads-plate: the stand was connected again since the plate was measured: it may "
        "have been switched off, and the plate's place is not known any more. Register the "
        "plate again, or start a new plate on the operator's tool"
    )
    write_stage(plate.run_doc, _plate_record(after))
    plate.run("reads-plate", [])
    assert "done" in _outcome(plate)

    route = make_session(stand, _plate_record(before))
    write_stage(
        route.run_doc,
        _plate_record(before, plugin="makes-route", provides="route", attempt="r-0"),
    )
    refusal = (
        "reads-route: the stand was connected again since the route was measured: it may "
        "have been switched off, and the plate's place is not known any more. Register the "
        "plate again, then run again each tool after it, up to makes-route; or start a new "
        "plate on the operator's tool"
    )
    route.run("reads-route", [])
    assert _outcome(route) == refusal
    # The plate alone does not unblock it, and the words do not say that it does.
    write_stage(route.run_doc, _plate_record(after))
    route.run("reads-route", [])
    assert _outcome(route) == refusal
    route.run("makes-route", [])
    assert "done" in _outcome(route)
    route.run("reads-route", [])
    assert "done" in _outcome(route)

    own = make_session(stand, _stopped(stand))
    own.run("drives", [], resume=True)
    assert _outcome(own) == (
        "drives: the stand was connected again since drives ran: it may have been switched "
        "off, and the places it was given are not known any more. It cannot be continued: "
        "start a new plate on the operator's tool, or register the plate again and choose "
        "its places again"
    )


def test_a_refusal_over_several_old_records_names_the_last_one_to_make_again(
    make_session: Callable[..., StandSession],
) -> None:
    # The ordinary reconnection: the plate, the fields and the scan are all from before. The
    # words named the first of them, and the tool was refused again once they were followed.
    stand = _stand()
    before = stand.opened_utc - timedelta(minutes=5)

    def later(slot: str, minutes: int) -> StageRecord:
        return _plate_record(
            before + timedelta(minutes=minutes), plugin=slot, provides=slot
        )

    class ReadsAll(ReadsPlate):
        reads = ("plate", "scan-plan", "scan")

    session = make_session(stand, _plate_record(before))
    for record in (later("scan-plan", 1), later("scan", 2)):
        write_stage(session.run_doc, record)

    def said() -> str | None:
        return session._measured_before_the_connection(
            cast("Any", ReadsAll()), RunDocument.load(session.run_doc), resume=False
        )

    assert said() == measured_before("scan", "Scan", own=False)
    session.goto_point(500.0, 600.0, None)
    assert _outcome(session).endswith(measured_before("scan", "Scan", own=False))

    # A plate registered again before the reconnection is newer than the scan, not after it.
    write_stage(session.run_doc, _plate_record(before + timedelta(minutes=3)))
    assert said() == measured_before("scan", "Scan", own=False)

    after = stand.opened_utc + timedelta(seconds=1)
    write_stage(session.run_doc, _plate_record(after))
    for slot in ("scan-plan", "scan"):
        record = _plate_record(after, plugin=slot, provides=slot)
        write_stage(session.run_doc, record)
    assert said() is None


def test_a_mark_of_before_is_refused_after_the_plate_and_the_scan_are_made_again(
    tmp_path: Path,
) -> None:
    # D75: a new record keeps the marks of the document, so the advice followed (register,
    # scan again) made the old marks look current and the stage drove to them.
    page = _capture_page(tmp_path / "run.json")
    old = Mark(name="B2_1", well="B2", x_um=500.0, y_um=600.0, z_um=10.0, field="f")
    try:
        write_marks(page.run_doc, [old])
        _reconnect(page)
        now = datetime.now(timezone.utc)
        write_stage(page.run_doc, _plate_record(now))
        write_stage(page.run_doc, _scan_record(now))
        stage = page.session._stand().require(XYStage)
        stage.move_to_um(10.0, 20.0)

        with pytest.raises(RuntimeError, match=re.escape(MARK_PLACED_BEFORE)):
            page.visit_mark("B2_1")
        assert (stage.position_um().x_um, stage.position_um().y_um) == (10.0, 20.0)

        # The object marked again has another name, and is of this connection.
        again = old.model_copy(update={"name": "B2_2", "x_um": 700.0})
        write_marks(page.run_doc, [old, again])
        page.visit_mark("B2_2")
        assert page.join(WAIT_S)
        assert (stage.position_um().x_um, stage.position_um().y_um) == (700.0, 600.0)

        # A document that could not be read at the connection vouches for no mark.
        page.session._marks_before = None
        with pytest.raises(RuntimeError, match=re.escape(MARK_PLACED_BEFORE)):
            page.visit_mark("B2_2")
    finally:
        page.close()


def _marked(run_doc: Path, *marks: Mark) -> None:
    """``run_doc`` with ``marks`` and a plate and a scan newer than any connection made before now."""
    now = datetime.now(timezone.utc)
    write_stage(run_doc, _plate_record(now))
    write_stage(run_doc, _scan_record(now))
    write_marks(run_doc, marks)


OLD_MARK = Mark(name="B2_1", well="B2", x_um=500.0, y_um=600.0, z_um=10.0, field="f")
NEW_MARK = OLD_MARK.model_copy(update={"name": "B2_2", "x_um": 700.0})


def _visited(page: PlatePage, name: str) -> tuple[float, float]:
    page.visit_mark(name)
    assert page.join(WAIT_S)
    at = page.session._stand().require(XYStage).position_um()
    return at.x_um, at.y_um


def test_a_new_plate_after_an_unreadable_document_takes_its_own_marks(
    tmp_path: Path,
) -> None:
    # D90: the marks of the next plates were all refused, with the advice to start a new plate.
    run_doc = tmp_path / "run" / "run.json"
    run_doc.parent.mkdir()
    page = _capture_page(run_doc)
    try:
        run_doc.write_text("{", encoding="utf-8")
        _reconnect(page)
        page.new_plate()
        assert page.run_doc != run_doc
        _marked(page.run_doc, NEW_MARK)

        assert _visited(page, "B2_2") == (700.0, 600.0)
    finally:
        page.close()


@pytest.mark.parametrize("restarts", [True, False])
def test_a_page_built_on_an_open_stand_refuses_the_marks_the_document_held(
    tmp_path: Path, restarts: bool
) -> None:
    # D90: a notebook's page connects nothing, so nothing read the marks, and an old one was driven to.
    stand = _stand(restarts=restarts)
    stage = stand.require(XYStage)
    stage.move_to_um(10.0, 20.0)
    run_doc = tmp_path / "run.json"
    _marked(run_doc, OLD_MARK)
    page = PlatePage(stand, run_doc)
    try:
        if restarts:
            with pytest.raises(RuntimeError, match=re.escape(MARK_PLACED_BEFORE)):
                page.visit_mark("B2_1")
            at = stage.position_um()
            assert (at.x_um, at.y_um) == (10.0, 20.0)
        else:
            assert _visited(page, "B2_1") == (500.0, 600.0)
        write_marks(run_doc, [OLD_MARK, NEW_MARK])
        assert _visited(page, "B2_2") == (700.0, 600.0)
    finally:
        page.close()


@pytest.mark.parametrize("taken", ["connected", "given open"])
def test_a_document_that_could_not_be_read_when_the_stand_was_taken_vouches_for_no_mark(
    tmp_path: Path, taken: str
) -> None:
    # The file held then and read again after: nothing says which of its marks are old.
    run_doc = tmp_path / "run.json"
    if taken == "connected":
        page = _capture_page(run_doc)
        run_doc.write_text("{", encoding="utf-8")
        _reconnect(page)
    else:
        run_doc.write_text("{", encoding="utf-8")
        page = PlatePage(_stand(), run_doc)
    try:
        run_doc.unlink()
        _marked(run_doc, OLD_MARK)
        stage = page.session._stand().require(XYStage)
        stage.move_to_um(10.0, 20.0)

        with pytest.raises(RuntimeError, match=re.escape(MARK_PLACED_BEFORE)):
            page.visit_mark("B2_1")

        at = stage.position_um()
        assert (at.x_um, at.y_um) == (10.0, 20.0)
    finally:
        page.close()


def test_a_time_lapse_at_the_place_of_a_mark_from_before_is_refused(
    tmp_path: Path,
) -> None:
    # D91: no record holds these places, and the stage would go to where the object was.
    def positions(*x_um: float) -> list[dict[str, Any]]:
        return [
            {"name": f"B2_{n}", "x_um": x, "y_um": 600.0, "z_um": 10.0}
            for n, x in enumerate(x_um, start=1)
        ]

    def judged(name: str, *, restarts: bool, dry_run: bool, x_um: float) -> str | None:
        stand = Microscope.from_core(
            cast("Any", FakeCore.demo_like()),
            _profile(restarts=restarts),
            dry_run=dry_run,
        )
        run_doc = tmp_path / f"{name}.json"
        _marked(run_doc, OLD_MARK)
        session = StandSession(stand, run_doc)
        params = TimelapseParams.model_validate(
            {"positions": tuple(positions(900.0, x_um))}
        )
        try:
            return session._measured_before_the_connection(
                cast("Any", TimelapsePlugin()),
                RunDocument.load(run_doc),
                resume=False,
                params=params,
            )
        finally:
            session.close()

    assert judged("old", restarts=True, dry_run=False, x_um=500.0) == MARK_PLACED_BEFORE
    assert judged("other", restarts=True, dry_run=False, x_um=501.0) is None
    assert judged("dry", restarts=True, dry_run=True, x_um=500.0) is None
    assert judged("keeps", restarts=False, dry_run=False, x_um=500.0) is None

    # The click: the page's words, and nothing moved or written.
    stand = _stand()
    stand.require(XYStage).move_to_um(10.0, 20.0)
    run_doc = tmp_path / "click.json"
    _marked(run_doc, OLD_MARK)
    session = StandSession(stand, run_doc)
    written = run_doc.read_bytes()
    try:
        session.run("timelapse", [f"positions={json.dumps(positions(900.0, 500.0))}"])
        assert _outcome(session) == f"Time-lapse: {MARK_PLACED_BEFORE}"
        assert run_doc.read_bytes() == written
        at = stand.require(XYStage).position_um()
        assert (at.x_um, at.y_um) == (10.0, 20.0)
    finally:
        session.close()


def test_a_mark_outlives_a_reconnection_where_xy_keeps_its_origin(
    tmp_path: Path,
) -> None:
    page = _capture_page(tmp_path / "run.json", restarts=False)
    mark = Mark(name="B2_1", well="B2", x_um=500.0, y_um=600.0, z_um=10.0, field="f")
    try:
        write_marks(page.run_doc, [mark])
        _reconnect(page)
        page.visit_mark("B2_1")
        assert page.join(WAIT_S)
        at = page.session._stand().require(XYStage).position_um()
        assert (at.x_um, at.y_um) == (500.0, 600.0)
    finally:
        page.close()


def test_a_plate_placed_from_one_well_before_the_connection_draws_no_cross(
    tmp_path: Path,
) -> None:
    page = _capture_page(tmp_path / "run.json")
    try:
        _capture(page, "A1")
        assert "Registration done" in _register(page)
        assert page.view().pose.kind == "seed"
        assert not page.view().pose.from_before
        _reconnect(page)
        assert page.view().pose.kind == "seed"
        assert page.view().pose.from_before
        assert _cross_of(PlatePageView(page)) == NO_CROSS
    finally:
        page.close()


def test_captures_are_named_with_the_view_that_can_forget_them() -> None:
    # *Forget* is drawn in the expert view only.
    assert captured_before(["the centre of A1"]) == (
        "captured before the stand was connected again: the centre of A1. It may have been "
        "switched off since, and XY then counts from another place: capture them again, or "
        "turn on Expert view and press Forget there"
    )


@pytest.mark.parametrize(
    ("shown", "source", "estimate"),
    [
        (True, "the well shown", "the estimate from the well shown"),
        (False, "the stand's holder", "the holder's estimate"),
    ],
)
def test_goto_well_says_the_well_was_shown_and_the_holder_on_a_stand_that_keeps_its_origin(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    shown: bool,
    source: str,
    estimate: str,
) -> None:
    # D78: "the holder's estimate" of a place the operator showed sends a reader to the holder.
    stand = _stand(restarts=shown)
    if shown:
        stand.place_plate_um(*SHOWN_UM)
    x_um, y_um = SHOWN_UM if shown else WRITTEN_UM

    with caplog.at_level(logging.WARNING):
        record = run_plugin(
            GotoWellPlugin(),
            stand,
            GotoWellParams(well="A1", plate="96-well"),
            tmp_path / "run.json",
        )

    result = GotoWellResult.model_validate(record.result)
    assert result.assumed[0] == (
        f"target estimated from {source}, not registered: the 96-well centred at stage "
        f"({x_um:.0f}, {y_um:.0f}) \N{MICRO SIGN}m, not turned"
    )
    assert (
        f"no objective offset applied: {estimate} names no objective" in result.assumed
    )
    [said] = [
        r.getMessage() for r in caplog.records if "not registered" in r.getMessage()
    ]
    assert said.endswith(
        f"driving to A1 of the 96-well estimated from {source}, not registered"
    )
    with pytest.raises(PluginRunError) as wall:
        run_plugin(
            GotoWellPlugin(),
            stand,
            GotoWellParams(well="A1", plate="96-well", side="+X"),
            tmp_path / "run.json",
        )
    assert estimate in str(wall.value)
    stand.close()


def test_the_wells_smc_chose_are_said_to_come_from_the_well_shown_or_the_holder() -> (
    None
):
    assert chosen_line(["A1", "D6"], shown=True) == (
        "wells chosen by smc from the well shown, not centred by eye: A1, D6"
    )
    assert chosen_line(["A1", "D6"]) == (
        "wells chosen by smc from the holder's estimate, not centred by eye: A1, D6"
    )


def test_the_bench_says_the_well_was_shown_on_its_map_its_drive_and_its_row(
    tmp_path: Path,
) -> None:
    for restarts, source, at in (
        (True, "the well shown", "At A1, estimated from the well shown: centre it"),
        (False, "the stand's holder", "At A1, the holder's estimate: centre it"),
    ):
        stand = _stand(restarts=restarts)
        if restarts:
            stand.place_plate_um(*SHOWN_UM)
        page = PlatePage(stand, tmp_path / f"{restarts}.json")
        try:
            page.choose_plate("96-well")
            view = page.view()
            assert view.pose.shown is restarts
            title = map_title(view.plate, view.pose)
            assert title.startswith(
                f"96-well: estimated from {source}, not registered: "
            )
            _, _, going, estimated = page._goto_params("A1", "centre")
            assert estimated
            assert going == (
                "going to A1: estimated from the well shown, not registered; centre it by "
                "eye"
                if restarts
                else "going to A1: the holder's estimate, not registered; centre it by eye"
            )
            page.goto("A1")
            assert page.join(WAIT_S)
            assert goto_row_text(page.goto_answer, "A1").startswith(at)
        finally:
            page.close()


def _cross_of(view: PlatePageView) -> dict[str, list[Any]]:
    """The cross and its label with the stage on A1 of the place written."""
    view.tick()
    view._draw_cross((0.0, 0.0))
    return {key: list(value) for key, value in view.stage_source.data.items()}


NO_CROSS: dict[str, list[Any]] = {"x": [], "y": [], "text": []}


def test_the_bench_draws_no_cross_on_a_plate_nothing_has_placed_or_placed_before_the_connection(
    tmp_path: Path,
) -> None:
    # D78: a cross on a well of a map that says nothing of the stage is steered by.
    page = _capture_page(tmp_path / "run.json")
    try:
        view = PlatePageView(page)
        assert _cross_of(view) == NO_CROSS
        drawn = page.view()
        assert map_title(drawn.plate, drawn.pose) == (
            "24-well: not registered, and this stand's XY restarts at each power-on: "
            "nothing says where the plate is, so the stage is not shown on it"
        )

        _capture(page, "A1")
        _capture(page, "D6")
        assert "Registration done" in _register(page)
        _reconnect(page)
        # The tab drew the map before the connection: its tick draws it again.
        assert _cross_of(view) == NO_CROSS
        drawn = page.view()
        assert drawn.pose.from_before
        assert map_title(drawn.plate, drawn.pose).startswith(
            "24-well: registered before the stand was connected again"
        )
        assert well_under(drawn.wells, drawn.pose, (0.0, 0.0)) is None
    finally:
        page.close()


def test_a_tab_draws_again_when_the_time_places_count_from_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Whatever else a connection changes, the age of the registration is read from this time.
    page = _capture_page(tmp_path / "run.json")
    try:
        view = PlatePageView(page)
        drawn = view._shared_state()
        since = page.session.places_count_from
        assert since is not None
        later = since + timedelta(seconds=1)
        monkeypatch.setattr(
            StandSession, "places_count_from", property(lambda _session: later)
        )
        assert view._shared_state() != drawn
    finally:
        page.close()


def test_a_stand_that_keeps_its_origin_draws_its_cross_as_before(
    tmp_path: Path,
) -> None:
    page = _capture_page(tmp_path / "run.json", restarts=False)
    try:
        _capture(page, "A1")
        _capture(page, "D6")
        assert "Registration done" in _register(page)
        _reconnect(page)

        view = PlatePageView(page)
        assert _cross_of(view) == {"x": [0.0], "y": [0.0], "text": ["over A1"]}
        assert not page.view().pose.from_before
    finally:
        page.close()

    unwritten = Profile.demo().model_copy(update={"holder": HolderSection()})
    stand = Microscope.from_core(cast("Any", FakeCore.demo_like()), unwritten)
    bare = PlatePage(stand, tmp_path / "bare.json")
    try:
        bare.choose_plate("24-well")
        assert bare.view().pose.kind == "unplaced"
        assert _cross_of(PlatePageView(bare))["x"] == [0.0]
    finally:
        bare.close()


def test_a_plate_from_before_the_connection_places_no_wall_and_no_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A jog judged to stay in a well of the frame before would keep the autofocus lock over a
    # wall (FM-223), and a capture of the frame now would be called another well's place.
    page = _capture_page(tmp_path / "run.json")
    placed: list[bool] = []
    monkeypatch.setattr(
        page.session, "jog_xy", lambda _x, _y, *, wells, placed: judged(placed)
    )

    def judged(value: bool) -> None:
        placed.append(value)

    row = cast("Any", SimpleNamespace(captured=True, well="A1"))
    try:
        _capture(page, "A1")
        _capture(page, "D6")
        assert "Registration done" in _register(page)
        page.jog_xy(10.0, 0.0)
        _reconnect(page)
        page.jog_xy(10.0, 0.0)
        assert placed == [True, False]

        view = PlatePageView(page)
        _capture(page, "A1", moved_um=30_000.0)
        drawn = page.view()
        assert view._capture_note_of(row, drawn) == ""
        # The same capture on a plate placed on this connection is far from its well.
        here = replace(drawn, pose=replace(drawn.pose, from_before=False))
        assert view._capture_note_of(row, here) != ""
    finally:
        page.close()


def test_pairs_drawn_before_a_new_plate_keep_their_age(tmp_path: Path) -> None:
    # A tab that has not redrawn sends the pairs of the plate before: a new run document used to
    # empty the captures' times, and a place with no time is not judged.
    page = _capture_page(tmp_path / "run.json")
    try:
        _capture(page, "A1")
        _capture(page, "D6")
        drawn = page.page_params("plate-registration")
        _reconnect(page)
        page.new_plate()
        assert page.refs == ()

        refusal = captured_before(["the centre of A1", "the centre of D6"])
        assert _register(page, drawn) == f"Registration: {refusal}"
    finally:
        page.close()


def test_a_forget_in_another_tab_during_a_turn_raises_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-151: *Forget* between two reads of the captures gave two lists of two lengths.
    page = _capture_page(tmp_path / "run.json")
    try:
        _capture(page, "A1")
        _capture(page, "D6")
        held = {"refs": page.refs}

        def forgotten_after_one_read(_page: PlatePage) -> Any:
            refs, held["refs"] = held["refs"], ()
            return refs

        def keep(_page: PlatePage, refs: Any) -> None:
            held["refs"] = refs

        with monkeypatch.context() as patched:
            patched.setattr(
                PlatePage,
                "refs",
                property(forgotten_after_one_read, keep),
                raising=False,
            )
            page._rename_captures()

        assert [ref.well for ref in held["refs"]] == ["D6", "A1"]
        _reconnect(page)
        page.refs = held["refs"]
        assert page.captures_from_before == ("the centre of D6", "the centre of A1")
    finally:
        page.close()


def test_the_samples_own_references_have_no_age(tmp_path: Path) -> None:
    # D75: the profile says where they are; a run document gives them back with its run's time.
    sample = SampleSection(plate="24-well")
    known = sample_refs(sample)
    typed = known[0].model_copy(update={"x_um": known[0].x_um + 1.0})
    profile = _profile(restarts=True).model_copy(update={"sample": sample})
    for name, refs, old in (
        ("known", known, ()),
        ("typed", (typed, *known[1:]), (f"the centre of {typed.well}",)),
    ):
        run_doc = tmp_path / name / "run.json"
        run_doc.parent.mkdir()
        params = {
            "plate": "24-well",
            "refs": [ref.model_dump(mode="json") for ref in refs],
            "walls": [],
        }
        write_stage(
            run_doc,
            _plate_record(
                datetime(2026, 12, 1, 1, tzinfo=timezone.utc),
                plugin="plate-registration",
                params=params,
            ),
        )
        stand = Microscope.from_core(cast("Any", FakeCore.demo_like()), profile)
        page = PlatePage(stand, run_doc)
        try:
            assert [ref.well for ref in page.refs] == [ref.well for ref in refs]
            assert page.captures_from_before == old
        finally:
            page.close()
