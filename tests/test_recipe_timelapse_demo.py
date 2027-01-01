"""The recipe from the plate to a tracked time-lapse, end to end on the demo-sample stand (timelapse §4, #861).

The page's own calls with the operator's answers supplied by the test: the plate and the wells
B2, B3, the lock at the map objective, B3's plane (the two asks the shared steps of
``PLATE_TO_NIS`` carry), then the marks, which are placed on each well's mosaic from the fields
the map's scan recorded, and a last press that runs the ``timelapse`` plugin on them. The stand is
``demo-sample`` with the demo stage's ``Velocity`` raised, opened by the page's own Connect, the
recipe's first step; the kept calibrations come first, as ``test_recipe_demo.py`` has them. The
stand-ins of the recipe walk are not needed: no step of this recipe reads objects.

What this proves that the unit tests cannot: that the marks become the plugin's positions with
the Z the map's scan read, that the profile's suggestion, a preset and the recipe's own pair
reach the plugin in the order of D31, that the files are LiLiTTool's layout with both companions,
and that a STOP inside the time-lapse ends its step ``stopped`` and a press continues it from its
checkpoint.

``demo-zeiss`` is walked too (timelapse §4.3, #1067): the Zeiss-shaped stand's autofocus
focuses one shot at a time, so the recipe takes its eye's path there, with the operator's focus
by eye, no lock, and the two wells scanned whole at that focus, ``autofocus=off``. The walk goes
from Connect to a mark on each well and a drive to one, with the page's own calls, and then to
the time-lapse (timelapse §4.10, #1073): brightfield and GFP, a stack in each, followed by the
synthetic tracker, with a sample that drifts between two time points and a STOP and the press
that continues it.
"""

from __future__ import annotations

import json
import logging
import math
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile

from smc.hardware import Microscope
from smc.hardware.capabilities import Camera, ObjectiveTurret, XYStage, ZStage
from smc.hardware.profile import Profile
from smc.plugins.scan import plugin as scan_plugin
from smc.plugins.slots import (
    ScanPlanResult,
    ScanResult,
    TimelapseResult,
    WellObjectsResult,
)
from smc.plugins.slots.timelapse import TimelapseCheckpoint, Visit
from smc.plugins.timelapse.companion import COMPANION_NAME
from smc.plugins.timelapse.writer import LiLiTToolLayout
from smc.recipes import PLATE_TO_TIMELAPSE, timeline_summary
from smc.recipes.plate_to_nis import (
    ASK_FOCUS_MAP,
    ASK_PLATE_ON,
    CONFIRM_PLANE,
)
from smc.recipes.plate_to_timelapse import (
    ASK_FOCUS_EYE,
    ASK_MARKS,
    NO_TICK,
    NOT_AT_THE_MAP,
    SKIP_CALIBRATION,
    SKIP_EYE,
    SKIP_LOCK,
)
from smc.run import (
    Mark,
    RecipeEvent,
    RunDocument,
    RunDocumentError,
    StageStatus,
    ordered_marks,
    write_stage,
)
from smc.testing import fake_mtb as fake_mtb_module
from smc.testing.fake_mtb import FakeMTB
from smc.testing.sample_stand import StandSampleCamera
from smc.ui.controller import PlatePage
from smc.ui.guide import RECIPE_DRY_RUN_END_TIMELAPSE, SCAN_HALTED
from smc.ui.marks import MAX_MARKS, TOO_MANY_MARKS
from test_recipe_demo import (
    DEMO_SAMPLE,
    DEMO_ZEISS,
    FORTY,
    LOWER,
    TEN,
    WAIT_S,
    _keep_calibrations,
    _lock_by_hand,
    _lower_profile,
    _open,
)
from test_well_objects_demo import TOLERANCE_UM, _embryos_by_well

pytestmark = [
    pytest.mark.demo,
    # The detector's repeated detections are read from the process's memo (#1206).
    pytest.mark.usefixtures("contrast_memo"),
]

CHANNELS = ("DAPI", "FITC")
#: What each ask says as a sentence: the strip's and the timeline's words (m5 §30.15 D100).
ASKS = {
    "plate-on": ASK_PLATE_ON.format(turns=f"turns to {TEN}").sentence(),
    "focus-map": ASK_FOCUS_MAP.format(well="B2", map=TEN).sentence(),
    "well-plane": CONFIRM_PLANE.format(
        well="B3", map=TEN, dz="+0.0", first="B2"
    ).sentence(),
    "marks": ASK_MARKS.format().sentence(),
}


@pytest.fixture
def make_page(mm_available: bool, tmp_path: Path) -> Iterator[Callable[..., PlatePage]]:
    """A page over a new run document (or over ``over``, a restarted process's) that follows the time-lapse recipe; the calibrations kept first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json")
    pages: list[PlatePage] = []
    opened: list[Microscope] = []

    def make(*, over: Path | None = None) -> PlatePage:
        run_doc = tmp_path / "run" / "run.json" if over is None else over
        if over is None:
            run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open()
            opened.append(stand)
            return stand

        page = PlatePage.closed(Profile.load(DEMO_SAMPLE), run_doc, opener=opener)
        assert page.choose_recipe(PLATE_TO_TIMELAPSE.name) == ""
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in opened:
            stand.close()


def _click(page: PlatePage) -> str:
    page.run_recipe()
    assert page.join(WAIT_S), "the recipe did not end"
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


def _events(page: PlatePage) -> list[RecipeEvent]:
    timeline = RunDocument.load(page.run_doc).recipe
    assert timeline is not None
    return list(timeline.events)


def _to_the_marks(page: PlatePage) -> None:
    """The four clicks to the marks question: the plate, the lock at the map objective, B3's plane, the map."""
    assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
    assert page.connected
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASKS['focus-map']}"
    _lock_by_hand(page)
    assert _click(page) == f"Run the recipe: {ASKS['well-plane']}"
    assert _click(page) == f"Run the recipe: {ASKS['marks']}"


def _mark_two_objects_in_each_well(page: PlatePage) -> tuple[Mark, ...]:
    """Two marks on each of B2 and B3, on fields the map's scan recorded, as the tool's taps place them (D26)."""
    doc = RunDocument.load(page.run_doc)
    for well in ("B2", "B3"):
        record = next(r for r in doc.mosaics if r.well == well)
        for field in (record.fields[len(record.fields) // 3], record.fields[-5]):
            line = page.session.place_mark(well, field.x_um, field.y_um)
            assert " marked at " in line, line
    marks = page.marks()
    assert [m.name for m in marks] == ["B2_1", "B2_2", "B3_1", "B3_2"]
    return marks


def _lapse(page: PlatePage) -> TimelapseResult:
    record = RunDocument.load(page.run_doc).stages["timelapse"]
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return TimelapseResult.model_validate(record.result)


def test_the_recipe_runs_from_connect_to_the_files_on_disk(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    _to_the_marks(page)
    # D49: the step between the map and the marks ran, and found no embryo on a plate that holds
    # none (``demo-sample``'s cells are bright): its record is ``done``, with no object, and the
    # session wrote no mark from it but named its attempt (D47).
    found = RunDocument.load(page.run_doc)
    assert found.stages["well-objects"].status is StageStatus.done
    assert (
        WellObjectsResult.model_validate(found.stages["well-objects"].result).objects
        == ()
    )
    assert found.marks == ()
    assert found.marks_proposed_from == found.stages["well-objects"].attempt
    placed = _mark_two_objects_in_each_well(page)
    # One of the four is not ticked: the time-lapse images the ticked ones only (D49).
    assert page.session.tick_mark("B2_2", False) == "B2_2 will not be imaged"
    marks = tuple(m for m in placed if m.name != "B2_2")

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert " min, 4 operator actions: the time-lapse in timelapse/" in outcome, outcome
    doc = RunDocument.load(page.run_doc)
    result = _lapse(page)
    # The ticked marks are the plugin's positions, in the plate's order (D51), with the Z of
    # their frames.
    assert result.positions == tuple(m.name for m in marks) == ("B2_1", "B3_1", "B3_2")
    params = doc.stages["timelapse"].params
    assert [
        {key: p[key] for key in ("name", "x_um", "y_um", "z_um")}
        for p in params["positions"]
    ] == [
        {"name": m.name, "x_um": m.x_um, "y_um": m.y_um, "z_um": m.z_um} for m in marks
    ]
    # The profile's suggestion is the rest: its channels, its stack and its tracker.
    assert result.channels == CHANNELS
    assert (result.time_points_planned, result.time_points_done) == (3, 3)
    assert result.tracker == "synthetic"
    assert params["z_planes"] == 5
    # LiLiTTool's layout: a folder for each mark, three time points of both channels, each a
    # stack of the five planes, and the companions that read them as one dataset (D33).
    folder = page.run_doc.parent / result.folder
    stacks = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.tif"))
    assert stacks == [
        f"{m.name}/t{t:04d}_{channel}.tif"
        for m in marks
        for t in range(3)
        for channel in CHANNELS
    ]
    for stack in stacks:
        pixels = tifffile.imread(folder / stack)
        assert pixels.shape == (5, 512, 512)
        assert pixels.dtype == np.uint16
    for mark in marks:
        assert (folder / mark.name / COMPANION_NAME).is_file()
    assert not (folder / "B2_2").exists()
    assert (folder / COMPANION_NAME).is_file()
    # The camera calibration of the map objective is the registration's: none was measured again.
    assert result.calibration_objective == TEN
    calibration = [
        e.text
        for e in _events(page)
        if e.step == "timelapse"
        and e.action == "camera-calibration"
        and e.kind == "ended"
    ]
    assert len(calibration) == 1
    assert calibration[0].endswith(SKIP_CALIBRATION.format(map=TEN)), calibration
    # Fourteen steps, each ended done once; the four answers are the operator's actions. The
    # two steps of the eye's path are skipped whole, the autofocus holding focus here (D42).
    timeline = doc.recipe
    assert timeline is not None
    assert (timeline.recipe, timeline.version) == ("plate-to-timelapse", 4)
    summary = timeline_summary(timeline)
    assert [step.step for step in summary.steps] == [
        s.key for s in PLATE_TO_TIMELAPSE.steps
    ]
    assert all(step.ends == ("done",) for step in summary.steps), summary.steps
    assert summary.operator_actions == 4
    for key in ("focus-eye", "map-eye"):
        [ended] = [
            e.text
            for e in _events(page)
            if e.step == key and e.action is None and e.kind == "ended"
        ]
        assert ended == f"not needed: {SKIP_EYE}", (key, ended)
    # The locked path is version 1's: nothing was skipped at the lock steps.
    for key in ("focus-map", "map"):
        [ended] = [
            e.text
            for e in _events(page)
            if e.step == key and e.action is None and e.kind == "ended"
        ]
        assert SKIP_LOCK not in ended, (key, ended)
    asked = [e.action for e in _events(page) if e.kind == "asked"]
    assert asked == [
        "ask plate-on",
        "ask focus-map",
        "ask well-plane B3",
        "ask marks",
    ]
    # The scan is the map's alone, at the map objective, and the run document holds no export.
    scan = ScanResult.model_validate(doc.stages["scan"].result)
    assert scan.objective == TEN
    assert "nis-export" not in doc.stages
    # The turret stayed at the map objective: the time-lapse made no turn of its own.
    assert page.session.turret_reading()[0] == TEN


# --- the Zeiss-shaped stand: the eye's path (timelapse §4.3, #1067) ---------------------------

#: The Zeiss-shaped demo's map objective, the 10x of the fake turret (``profiles/demo-zeiss.toml``).
ZEISS_TEN = "Fluar 10x/0.50"
#: Its channels (the profile's ``[suggest.timelapse]``; BF first, the channel tracked), and how
#: far the walks' sample moves between two time points, in um (timelapse §4.10).
ZEISS_CHANNELS = ("BF", "GFP")
ZEISS_DRIFT_UM = (12.0, -7.0)
#: What each ask says on ``demo-zeiss``: the plate registered at the map objective, and the focus
#: by eye in the first well, with no lock.
ZEISS_ASKS = {
    "plate-on": ASK_PLATE_ON.format(turns=f"turns to {ZEISS_TEN}").sentence(),
    "focus-eye": ASK_FOCUS_EYE.format(well="B2", map=ZEISS_TEN).sentence(),
    "marks": ASK_MARKS.format().sentence(),
}
#: What the Z buttons did between the question of the focus and its answer: the operator's focus.
EYE_FOCUS_JOG_UM = -3.0


@pytest.fixture
def make_zeiss_page(
    mm_available: bool, tmp_path: Path
) -> Iterator[Callable[..., tuple[PlatePage, list[Microscope]]]]:
    """A page on ``demo-zeiss`` over a new run document, following the time-lapse recipe; the 10x's camera calibration kept first (the registration reads it)."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(
        tmp_path / "scratch.json", profile=DEMO_ZEISS, labels=(ZEISS_TEN,)
    )
    pages: list[PlatePage] = []
    opened: list[Microscope] = []

    def make(
        *, dry_run: bool = False, run_doc: Path | None = None
    ) -> tuple[PlatePage, list[Microscope]]:
        if run_doc is None:
            run_doc = tmp_path / "run" / "run.json"
            run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(profile=DEMO_ZEISS, dry_run=dry_run)
            opened.append(stand)
            return stand

        # A document that already follows the recipe (a reload) is not asked to choose it again:
        # the page says so, and that is what the reload test relies on.
        followed = run_doc.exists() and RunDocument.load(run_doc).recipe is not None
        page = PlatePage.closed(
            Profile.load(DEMO_ZEISS), run_doc, dry_run=dry_run, opener=opener
        )
        if not followed:
            assert page.choose_recipe(PLATE_TO_TIMELAPSE.name) == ""
        pages.append(page)
        return page, opened

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in opened:
            stand.close()


def _zeiss_to_the_marks(
    page: PlatePage, opened: list[Microscope], wells: str = "B2,B3"
) -> float:
    """The three presses from Connect to the marks question; the Z the operator focused at.

    The plate and the wells, then the focus by eye (the Z buttons, no lock: a Zeiss-shaped
    stand's autofocus holds none), then the registration and the wells' scan in one press.
    """
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['plate-on']}"
    assert page.connected
    page.choose_plate("24-well")
    page.select_text(wells)
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['focus-eye']}"
    page.jog_z(EYE_FOCUS_JOG_UM)
    assert page.join(WAIT_S), "the Z jog did not end"
    focus_um = opened[-1].require(ZStage).position_um()
    assert focus_um == pytest.approx(EYE_FOCUS_JOG_UM, abs=0.01)
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['marks']}"
    return focus_um


def _shown(page: PlatePage) -> list[tuple[str, bool, bool]]:
    """What the page shows of its marks: the name, the tick and whether smc proposed it."""
    return [(m.name, m.ticked, m.proposed) for m in ordered_marks(page.marks())]


#: The one walk to the marks that four tests of this module start from, in this process: its run
#: folder as it was left, and what the walking page showed (#1206). Whichever test runs first
#: fills it, and two workers may each walk once: no claim depends on the order.
_WALKED_ZEISS: list[tuple[Path, list[tuple[str, bool, bool]]]] = []

#: What ``walked_zeiss`` gives: a maker of closed pages on a copy of the walk, and what the
#: walking page showed.
Walked = tuple[
    Callable[..., tuple[PlatePage, list[Microscope]]], list[tuple[str, bool, bool]]
]


@pytest.fixture
def walked_zeiss(
    make_zeiss_page: Callable[..., tuple[PlatePage, list[Microscope]]],
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> Walked:
    """A copy of one walk from Connect to the marks question, for the tests of what comes after it.

    The walk is what costs, and the adoption of the proposals reads only what it left in the run
    document: it is walked once, its folder kept, and each test gets a copy of its own. ``make()``
    is a closed page on that copy, ``make(run_doc=...)`` a second page on a document. The scan's
    frames are left out, 905 of the folder's 961 MiB, which no test here reads and the copies
    would multiply (FM-392).
    """
    if not _WALKED_ZEISS:
        page, opened = make_zeiss_page()
        assert page.load_preset("zeiss-embryos").mismatches == ()
        _zeiss_to_the_marks(page, opened)
        shown = _shown(page)
        kept = tmp_path_factory.mktemp("walked-zeiss") / "run"
        shutil.copytree(
            page.run_doc.parent, kept, ignore=shutil.ignore_patterns("scan")
        )
        page.close()
        opened[-1].close()
        _WALKED_ZEISS.append((kept, shown))
    kept, shown = _WALKED_ZEISS[0]
    copy = Path(shutil.copytree(kept, tmp_path / "copy"))

    def make(*, run_doc: Path | None = None) -> tuple[PlatePage, list[Microscope]]:
        return make_zeiss_page(run_doc=run_doc or copy / "run.json")

    return make, shown


def _step_end(page: PlatePage, step: str) -> list[str]:
    """The text of each ``ended`` event of the step itself, in order."""
    return [
        e.text
        for e in _events(page)
        if e.step == step and e.action is None and e.kind == "ended"
    ]


def test_on_demo_zeiss_the_embryos_are_proposed_visited_ticked_and_given_to_the_timelapse(
    make_zeiss_page: Callable[..., tuple[PlatePage, list[Microscope]]],
) -> None:
    # timelapse §4.3 D37 to D40, D44 (#1067) and §4.4 D45 to D54 (#1068): the autofocus of the
    # Zeiss-shaped stand focuses one shot at a time, so the recipe has the operator focus by eye,
    # with no lock, and scans the two wells whole at that focus with the autofocus off; then
    # ``well-objects`` proposes the three embryos of each well, the operator visits them, ticks
    # two, adds one by a click, and the time-lapse images those three in the plate's order. The
    # coverage is the preset's pair, the page's own layer: the profile's 0.09 serves the
    # photographs, not the image.
    page, opened = make_zeiss_page()
    assert page.load_preset("zeiss-embryos").mismatches == ()

    focus_um = _zeiss_to_the_marks(page, opened)

    # The two steps of the lock were skipped whole and the two of the eye ran: no lock, no
    # engage, no DF2 shot (the autofocus off) anywhere on the path.
    assert _step_end(page, "focus-map") == [f"not needed: {SKIP_LOCK}"]
    assert _step_end(page, "map") == [f"not needed: {SKIP_LOCK}"]
    assert _step_end(page, "focus-eye") == [""]
    assert _step_end(page, "map-eye") == [""]
    assert _step_end(page, "proposals") == [""]
    asked = [e.action for e in _events(page) if e.kind == "asked"]
    assert asked == ["ask plate-on", "ask focus-eye", "ask marks"]
    doc = RunDocument.load(page.run_doc)
    assert doc.stages["scan-plan"].params["coverage"] == 1.0
    scan_record = doc.stages["scan"]
    assert scan_record.params["autofocus"] == "off"
    scan = ScanResult.model_validate(scan_record.result)
    assert scan.objective == ZEISS_TEN
    assert {frame.well for frame in scan.frames} == {"B2", "B3"}
    # Every frame is at the operator's focus: nothing moved Z between the answer and the scan,
    # and no frame claims a lock it did not have (FM-154).
    assert all(frame.focus == "none" for frame in scan.frames)
    assert all(frame.z_um == pytest.approx(focus_um, abs=0.01) for frame in scan.frames)
    # Whole wells: each well's mosaic holds every field the plan made for it.
    plan = ScanPlanResult.model_validate(doc.stages["scan-plan"].result)
    for well in ("B2", "B3"):
        planned = [f.name for f in plan.fields if f.well == well]
        [mosaic] = [m for m in doc.mosaics if m.well == well]
        assert planned, well
        assert sorted(f.name for f in mosaic.fields) == sorted(planned), well
        assert mosaic.missing == ()
        assert mosaic.objective == ZEISS_TEN
    # No lock was asked, and no plane of a second well: three asks, three of the operator's actions.
    assert "well-planes" not in doc.stages
    assert page.session.turret_reading()[0] == ZEISS_TEN

    # The proposals: three a well, each on an embryo of the sample, written as marks that are
    # not ticked, each at the Z of the field it lies on, and the attempt they came from named.
    record = doc.stages["well-objects"]
    assert record.status is StageStatus.done, record.error
    found = WellObjectsResult.model_validate(record.result)
    assert found.detector.name == "dark-objects"
    assert doc.marks_proposed_from == record.attempt
    # The scan visited B3 before B2 (the route's order), so the file holds B3's marks first;
    # the plate's order is the page's and the time-lapse's (D51).
    assert [m.name for m in page.marks()] == [
        "B3_1",
        "B3_2",
        "B3_3",
        "B2_1",
        "B2_2",
        "B2_3",
    ]
    proposed = ordered_marks(page.marks())
    assert [m.name for m in proposed] == [
        "B2_1",
        "B2_2",
        "B2_3",
        "B3_1",
        "B3_2",
        "B3_3",
    ]
    assert all(m.proposed and not m.ticked for m in proposed)
    truth = _embryos_by_well()
    for mark in proposed:
        assert any(
            math.hypot(mark.x_um - x_um, mark.y_um - y_um) <= TOLERANCE_UM
            for x_um, y_um in truth[mark.well]
        ), mark
        frame = next(f for f in scan.frames if f.name == mark.field)
        assert mark.z_um == pytest.approx(frame.z_um, abs=0.01)

    # Nothing is ticked: the question is open, and a press would end at it (D49).
    assert page.session.status().running is None
    assert not any(m.ticked for m in page.marks())

    # The visit: the first proposal under the objective, its X, Y and Z, and the page's current
    # mark (D52); then the focus knob turned away by 3 um and the visit to another, as Next does.
    stand = opened[-1]
    first, second = proposed[0], proposed[4]
    page.visit_mark(first.name)
    assert page.join(WAIT_S), "the visit did not end"
    xy = stand.require(XYStage).position_um()
    assert (xy.x_um, xy.y_um) == pytest.approx((first.x_um, first.y_um), abs=0.02)
    assert stand.require(ZStage).position_um() == pytest.approx(first.z_um, abs=0.01)
    assert page.current_mark() == first.name
    page.jog_z(3.0)
    assert page.join(WAIT_S), "the Z jog did not end"
    page.visit_mark(second.name)
    assert page.join(WAIT_S), "the visit did not end"
    assert stand.require(ZStage).position_um() == pytest.approx(second.z_um, abs=0.01)
    assert page.current_mark() == second.name
    outcome = page.status().outcome
    assert outcome is not None
    assert outcome.startswith("Go to a mark done"), outcome

    # Two ticks, and an object the proposal missed, added by a click on the mosaic: ticked.
    assert page.tick_mark("B3_2", True) == "B3_2 will be imaged"
    assert page.tick_mark("B2_1", True) == "B2_1 will be imaged"
    [mosaic] = [m for m in doc.mosaics if m.well == "B2"]
    field = mosaic.fields[len(mosaic.fields) // 3]
    line = page.click_mark("B2", field.x_um, field.y_um, radius_um=1.0)
    assert " marked at " in line, line
    added = page.marks()[-1]
    assert (added.name, added.ticked, added.proposed) == ("B2_4", True, False)

    # The time-lapse images the three ticked marks, in the plate's order (D51), and not the four
    # proposals nobody ticked.
    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    result = _lapse(page)
    assert result.positions == ("B2_1", "B2_4", "B3_2")
    # The profile's suggestion reached the plugin (timelapse §4.10 D94): BF, the channel
    # tracked, then GFP, and the synthetic tracker.
    assert result.channels == ZEISS_CHANNELS
    assert result.tracker == "synthetic"
    assert set(result.tracked) == set(result.positions)
    folder = page.run_doc.parent / result.folder
    assert sorted(p.name for p in folder.iterdir() if p.is_dir()) == [
        "B2_1",
        "B2_4",
        "B3_2",
    ]
    timeline = RunDocument.load(page.run_doc).recipe
    assert timeline is not None
    assert (timeline.recipe, timeline.version) == ("plate-to-timelapse", 4)
    summary = timeline_summary(timeline)
    assert [s.step for s in summary.steps] == [s.key for s in PLATE_TO_TIMELAPSE.steps]
    assert summary.operator_actions == 3


def test_a_stop_in_the_proposals_ends_the_step_stopped_and_the_next_press_writes_the_marks_once(
    make_zeiss_page: Callable[..., tuple[PlatePage, list[Microscope]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D45, D47, FM-310: STOP pressed after the first well's objects were found ends the step
    # ``stopped`` and writes no mark; the press after Resume runs ``well-objects`` again (the
    # step is ``rerun_unless_closed``), and the session writes the marks, once.
    from smc.plugins.well_objects import find

    real = find.find_objects
    pressed: dict[str, PlatePage] = {}
    calls: list[str] = []

    def stop_after_the_first_well(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        calls.append(kwargs["well"].well)
        page = pressed.pop("page", None)
        if page is not None:
            page.stop()
        return found

    monkeypatch.setattr(find, "find_objects", stop_after_the_first_well)
    page, _opened = make_zeiss_page()
    assert page.load_preset("zeiss-embryos").mismatches == ()
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['plate-on']}"
    page.choose_plate("24-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['focus-eye']}"
    pressed["page"] = page

    outcome = _click(page)

    title = f"The objects found at {ZEISS_TEN}"
    assert outcome.startswith(f"Run the recipe stopped at {title}: "), outcome
    assert "page" not in pressed  # the STOP was pressed, once
    doc = RunDocument.load(page.run_doc)
    assert doc.stages["well-objects"].status is StageStatus.stopped
    assert doc.marks == ()
    assert doc.marks_proposed_from is None
    assert len(calls) == 1
    assert [e.action for e in _events(page) if e.kind == "asked"] == [
        "ask plate-on",
        "ask focus-eye",
    ]

    page.resume()
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['marks']}"

    doc = RunDocument.load(page.run_doc)
    record = doc.stages["well-objects"]
    assert record.status is StageStatus.done, record.error
    assert doc.marks_proposed_from == record.attempt
    result = WellObjectsResult.model_validate(record.result)
    # Both wells were looked at again, and every object found is one mark, written once.
    assert sorted(calls[1:]) == ["B2", "B3"]
    assert [m.name for m in doc.marks] == [
        f"{o.well}_{k}" for o, k in _numbered(result)
    ]
    assert len(doc.marks) == len(result.objects) > 0


def _tick_one_in_each_well(
    walked: Walked,
) -> tuple[PlatePage, Microscope, tuple[Mark, Mark]]:
    """A connected page on a copy of the walk, with ``B2_1`` and ``B3_2`` ticked, and its stand.

    ``walked_zeiss`` gives a page that is not connected, and the last step is refused there:
    the turret is not read. The sample then moves by ``ZEISS_DRIFT_UM`` between two time
    points and never inside one: the camera's clock counts the time points done, by the
    GFP stacks of the last position, which are the last files of each.
    """
    make, _ = walked
    page, opened = make()
    page.connect()
    assert page.join(WAIT_S), "the connection did not end"
    assert page.connected, page.status().outcome
    assert page.tick_mark("B2_1", True) == "B2_1 will be imaged"
    assert page.tick_mark("B3_2", True) == "B3_2 will be imaged"
    ticked = tuple(m for m in ordered_marks(page.marks()) if m.ticked)
    assert [m.name for m in ticked] == ["B2_1", "B3_2"]

    camera = opened[-1].require(Camera)
    assert isinstance(camera, StandSampleCamera)
    written = page.run_doc.parent / "timelapse"
    camera._drift_um_per_s = ZEISS_DRIFT_UM
    camera.clock = lambda: float(len(list(written.glob("*/B3_2/t*_GFP.tif"))))
    return page, opened[-1], (ticked[0], ticked[1])


def _visits(page: PlatePage, result: TimelapseResult) -> dict[tuple[int, str], Visit]:
    """The visits' lines of the result's folder, by ``(t, position)``."""
    path = page.run_doc.parent / result.folder / "visits.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    found = [Visit.model_validate_json(line) for line in lines]
    return {(visit.t, visit.position): visit for visit in found}


def test_on_demo_zeiss_the_time_lapse_takes_two_channels_and_a_stack_and_follows_each_embryo(
    walked_zeiss: Walked,
) -> None:
    # timelapse §4.10 D93 to D95 (#1073): the recipe's last step on two ticked embryos of two
    # wells, three time points of BF and GFP, five planes each, and the synthetic tracker, which
    # measures a sample that drifts (12, -7) um between two time points.
    page, _, marks = _tick_one_in_each_well(walked_zeiss)

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    result = _lapse(page)
    assert result.positions == ("B2_1", "B3_2")
    assert result.channels == ZEISS_CHANNELS
    assert (result.time_points_planned, result.time_points_done) == (3, 3)
    assert result.tracker == "synthetic"
    assert result.tracked == {"B2_1": "tracking", "B3_2": "tracking"}
    assert (result.visits, result.visits_failed) == (6, 0)
    folder = page.run_doc.parent / result.folder
    stacks = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.tif"))
    assert stacks == [
        f"{mark.name}/t{t:04d}_{channel}.tif"
        for mark in marks
        for t in range(3)
        for channel in ZEISS_CHANNELS
    ]
    for stack in stacks:
        assert tifffile.imread(folder / stack).shape == (5, 1200, 1200), stack
    visits = _visits(page, result)
    assert {visit.problem for visit in visits.values()} == {""}
    for mark in marks:
        second, third = visits[(1, mark.name)], visits[(2, mark.name)]
        # Each step is the sample's move, to within one pixel of the 10x (1.1 um).
        for visit in (second, third):
            assert visit.correction is not None, mark.name
            assert visit.correction.step_um[:2] == pytest.approx(
                ZEISS_DRIFT_UM, abs=1.1
            )
        assert second.correction is not None
        # The third target is the mark plus the second visit's correction.
        applied = second.correction.applied_um
        assert third.target_um[:2] == pytest.approx(
            (mark.x_um + applied[0], mark.y_um + applied[1]), abs=0.02
        )
        assert (folder / mark.name / COMPANION_NAME).is_file()
    assert (folder / COMPANION_NAME).is_file()


def test_a_stop_in_the_time_lapse_on_demo_zeiss_ends_stopped_and_the_next_press_continues_with_the_drift(
    walked_zeiss: Walked, monkeypatch: pytest.MonkeyPatch
) -> None:
    # timelapse §2.11, §4.10 (#1073): a STOP in the third time point ends the step ``stopped``
    # with both lamps' shutters closed, and the press after Resume takes the third one again in
    # the same folder at the checkpoint's drift, and writes the first two no second time.
    page, stand, marks = _tick_one_in_each_well(walked_zeiss)
    real = LiLiTToolLayout.write
    pressed: list[str] = []

    def stop_in_the_third(
        writer: LiLiTToolLayout, name: str, t: int, channel: str, planes: Any
    ) -> str:
        relative = real(writer, name, t, channel, planes)
        if t == 2 and not pressed:
            pressed.append(name)
            # The snap's gate has closed its lamp: one left open, as a STOP in the middle
            # of an exposure would find it, is what the STOP has to close.
            stand.core.setShutterOpen("TLShutter", True)
            page.stop()
        return relative

    monkeypatch.setattr(LiLiTToolLayout, "write", stop_in_the_third)

    _click(page)

    assert pressed == ["B2_1"]
    record = RunDocument.load(page.run_doc).stages["timelapse"]
    assert record.status is StageStatus.stopped, record.error
    assert record.checkpoint is not None
    checkpoint = TimelapseCheckpoint.model_validate(record.checkpoint)
    assert (checkpoint.time_points_done, checkpoint.stopped_at) == (2, (2, "B2_1"))
    ended = [
        e.how
        for e in _events(page)
        if e.step == "timelapse" and e.action == "timelapse" and e.kind == "ended"
    ]
    assert ended == ["stopped"]
    assert stand.core.getShutterOpen("TLShutter") is False
    assert stand.core.getShutterOpen("Colibri") is False
    (found,) = sorted((page.run_doc.parent / "timelapse").iterdir())
    taken = {
        p.relative_to(found).as_posix(): p.stat().st_mtime_ns
        for t in (0, 1)
        for p in found.rglob(f"t{t:04d}_*.tif")
    }
    assert len(taken) == len(marks) * 2 * len(ZEISS_CHANNELS)

    page.resume()
    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    result = _lapse(page)
    assert result.folder == f"timelapse/{found.name}"
    assert result.time_points_done == 3
    assert {
        p: (found / p).stat().st_mtime_ns for p in taken
    } == taken  # the first two time points are not written again
    visits = _visits(page, result)
    for mark in marks:
        carried = checkpoint.drift_um[mark.name]
        third = visits[(2, mark.name)]
        assert third.drift_um == carried
        assert third.target_um[:2] == pytest.approx(
            (mark.x_um + carried[0], mark.y_um + carried[1]), abs=0.02
        )
    # The drift carried is the sample's move so far, not zero: one position's third step was
    # measured before the STOP landed, the other's was not.
    assert checkpoint.drift_um["B2_1"][:2] == pytest.approx((24.0, -14.0), abs=1.1)
    assert checkpoint.drift_um["B3_2"][:2] == pytest.approx(ZEISS_DRIFT_UM, abs=1.1)


def _numbered(result: WellObjectsResult) -> list[tuple[Any, int]]:
    """The objects of a result with the number each takes in its well, as the session names the marks (D47)."""
    counts: dict[str, int] = {}
    numbered = []
    for found in result.objects:
        counts[found.well] = counts.get(found.well, 0) + 1
        numbered.append((found, counts[found.well]))
    return numbered


def test_proposals_of_a_new_map_replace_the_unticked_and_keep_the_ticked(
    walked_zeiss: Walked,
) -> None:
    # D47: the session writes the objects of ``well-objects`` as marks; a proposal nobody ticked
    # is dropped when the next ones are written, a mark the operator ticked or placed is kept and
    # its object, found again, is not added a second time. ``_adopt_proposals`` is what the end
    # of the proposals' run calls (the recipe's ``Run(proposes_marks=True)``).
    make, _ = walked_zeiss
    page, _ = make()
    assert [m.name for m in ordered_marks(page.marks())] == [
        "B2_1",
        "B2_2",
        "B2_3",
        "B3_1",
        "B3_2",
        "B3_3",
    ]
    assert page.tick_mark("B2_2", True) == "B2_2 will be imaged"
    [mosaic] = [m for m in RunDocument.load(page.run_doc).mosaics if m.well == "B3"]
    far = mosaic.fields[0]
    assert " marked at " in page.click_mark("B3", far.x_um, far.y_um, radius_um=1.0)
    hand = page.marks()[-1]
    assert (hand.name, hand.ticked) == ("B3_4", True)

    page.session._adopt_proposals()

    after = page.marks()
    ticked = [m.name for m in after if m.ticked]
    assert ticked == ["B2_2", "B3_4"]
    # The ticked proposal and the hand mark are kept as they were, in their order.
    assert next(m for m in after if m.name == "B2_2").proposed
    assert next(m for m in after if m.name == "B3_4").x_um == hand.x_um
    # The five others were dropped and their objects written again, under numbers never given
    # before (D26); the sixth object is B2_2's own, near the kept mark, and is not added twice.
    fresh = [m for m in after if not m.ticked]
    assert len(fresh) == 5
    assert all(m.proposed for m in fresh)
    assert {m.name for m in fresh}.isdisjoint({"B2_1", "B2_3", "B3_1", "B3_2", "B3_3"})
    assert len(after) == 7


def test_a_reloaded_page_shows_the_marks_the_ticks_and_the_detectors_name_and_params_again(
    walked_zeiss: Walked,
) -> None:
    # D48: everything the page shows of the proposals is in the run document: a new page on the
    # same file (the operator closed the browser, or smc was restarted) reads the same marks, the
    # same ticks and the record that says which detector, with which parameters, found them.
    make, shown = walked_zeiss
    page, _ = make()
    assert _shown(page) == shown
    assert page.tick_mark("B3_2", True) == "B3_2 will be imaged"
    before = _shown(page)
    assert len(before) == 6
    assert sum(ticked for _, ticked, _ in before) == 1

    again, _ = make(run_doc=page.run_doc)

    assert _shown(again) == before
    record = RunDocument.load(again.run_doc).stages["well-objects"]
    assert record.result is not None
    found = WellObjectsResult.model_validate(record.result)
    assert found.detector.name == "dark-objects"
    assert found.detector.params["min_contrast"] == 0.15
    assert found.detector.params["background_sigma_um"] == 500
    assert record.params["max_per_well"] == 24
    assert (
        again.session.unusable(RunDocument.load(again.run_doc), "well-objects") is None
    )


def test_a_record_that_cannot_be_adopted_leaves_the_marks_and_the_attempt_as_they_were_and_says_why(
    walked_zeiss: Walked,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D47, FM-125, FM-98, FM-300: the record is read as data. A record that is stale, a document
    # that cannot be read and a write that fails each adopt nothing and say why in the log; the
    # attempt stays unwritten when the write failed, so that the recipe's `proposals` step finds
    # the objects not adopted (`PROPOSALS_AGAIN`) and *Try again* runs the plugin again.
    make, _ = walked_zeiss
    page, _ = make()
    caplog.set_level(logging.WARNING, logger="smc.ui.session")
    before = page.marks()
    attempt = RunDocument.load(page.run_doc).marks_proposed_from
    assert len(before) == 6
    assert attempt is not None
    session = page.session

    # A record that reads its inputs from an earlier run: nothing is written.
    with monkeypatch.context() as stale:
        stale.setattr(
            session,
            "unusable",
            lambda doc, slot, reader=None: "it read its inputs from an earlier run",
        )
        session._adopt_proposals()
    assert page.marks() == before
    assert (
        "the proposals were not adopted: well-objects: it read its inputs from an "
        "earlier run"
    ) in caplog.text

    # A document that cannot be read.
    caplog.clear()
    with monkeypatch.context() as unreadable:
        unreadable.setattr(
            session,
            "document",
            lambda: (RunDocument.load(page.run_doc), "the file is locked"),
        )
        session._adopt_proposals()
    assert page.marks() == before
    assert "the proposals were not adopted: run document: the file is locked" in (
        caplog.text
    )

    # A write that fails: the marks and the attempt stay as they were.
    caplog.clear()

    def refused(path: Path, marks: Any, attempt: str) -> None:
        raise RunDocumentError(path, "the disk is full")

    with monkeypatch.context() as failing:
        failing.setattr("smc.ui.session.write_proposed_marks", refused)
        session._adopt_proposals()
    assert page.marks() == before
    assert RunDocument.load(page.run_doc).marks_proposed_from == attempt
    assert (
        "the proposals were not adopted: the marks were not written: the disk is full"
    ) in caplog.text


def test_a_proposal_within_merge_um_of_a_mark_the_operator_placed_is_not_added(
    walked_zeiss: Walked,
) -> None:
    # D47: the object found again beside a mark the operator placed is that mark, not a second
    # one; the radius is the plugin's `merge_um` as the record holds it. An object 400 um from the
    # hand mark is within 700, one past 700 is added. (The new-map test above places its hand
    # mark far from every object, so it would pass with any radius.)
    make, _ = walked_zeiss
    page, _ = make()
    result = WellObjectsResult.model_validate(
        RunDocument.load(page.run_doc).stages["well-objects"].result
    )
    target = next(o for o in result.objects if o.well == "B3")
    assert " marked at " in page.click_mark(
        "B3", target.x_um + 400.0, target.y_um, radius_um=1.0
    )
    hand = page.marks()[-1]
    assert hand.ticked
    assert not hand.proposed

    page.session._adopt_proposals()

    after = [m for m in page.marks() if m.well == "B3"]
    merge_um = 700.0
    beyond = [
        o
        for o in result.objects
        if o.well == "B3"
        and math.hypot(o.x_um - hand.x_um, o.y_um - hand.y_um) > merge_um
    ]
    within = [o for o in result.objects if o.well == "B3"]
    assert len(beyond) < len(within), "the hand mark is within 700 um of an object"
    proposals = [m for m in after if m.proposed and not m.ticked]
    assert len(proposals) == len(beyond)
    assert all(
        math.hypot(m.x_um - hand.x_um, m.y_um - hand.y_um) > merge_um for m in proposals
    )


def test_a_stop_in_the_wells_scan_on_demo_zeiss_ends_the_step_stopped_and_the_next_click_continues_it(
    make_zeiss_page: Callable[..., tuple[PlatePage, list[Microscope]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D40, FM-236, FM-297: STOP at the start of the second well visited ends ``map-eye`` stopped
    # with a checkpoint; the press after Resume continues the scan, the first well's end checked
    # once, and reaches the marks. The guard that judges a restarted step must let that press
    # through (the wells' scan is ``rerun_unless_closed`` and the step's skip is its own).
    real = scan_plugin._check_well
    pressed: dict[str, PlatePage] = {}
    calls: list[str] = []

    def stop_at_the_second_well(camera: Any, plan: Any, stand: Any, at: str) -> None:
        calls.append(at)
        starts = [call for call in calls if call.startswith(" at well ")]
        page = pressed.get("page")
        if (
            page is not None
            and starts
            and at.startswith(" at well ")
            and at != starts[0]
        ):
            del pressed["page"]
            page.stop()
        real(camera, plan, stand, at)

    monkeypatch.setattr(scan_plugin, "_check_well", stop_at_the_second_well)
    page, _opened = make_zeiss_page()
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['plate-on']}"
    page.choose_plate("24-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['focus-eye']}"
    pressed["page"] = page

    outcome = _click(page)

    title = f"The wells at {ZEISS_TEN}"
    assert outcome == f"Run the recipe stopped at {title}: Scan stopped", outcome
    assert "page" not in pressed  # the STOP was pressed, once
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    assert stopped.status is StageStatus.stopped
    first = calls[0].removeprefix(" at well ")
    assert stopped.checkpoint is not None
    assert stopped.checkpoint["wells_done"] == [first]
    assert "marks" not in {e.step for e in _events(page)}
    assert [e.action for e in _events(page) if e.kind == "asked"] == [
        "ask plate-on",
        "ask focus-eye",
    ]

    # Before Resume: the press is refused with the halted words, and nothing is asked.
    refused = _click(page)
    assert refused == f"Run the recipe stopped at {title}: Scan: {SCAN_HALTED}", refused

    # After Resume the press continues the scan and reaches the marks question.
    page.resume()
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['marks']}"
    assert calls.count(f" at the end of well {first}") == 1, calls
    scans = [
        e.how
        for e in _events(page)
        if e.step == "map-eye" and e.action == "scan" and e.kind == "ended"
    ]
    assert scans == ["stopped", "refused", "done"], scans
    done = ScanResult.model_validate(
        RunDocument.load(page.run_doc).stages["scan"].result
    )
    assert {frame.well for frame in done.frames} == {"B2", "B3"}
    assert all(frame.focus == "none" for frame in done.frames)

    # A further press with no mark ends at the marks, and runs no scan again.
    again = _click(page)
    assert again == f"Run the recipe stopped at The objects to image: {NO_TICK}", again
    after = [
        e.how
        for e in _events(page)
        if e.step == "map-eye" and e.action == "scan" and e.kind == "ended"
    ]
    assert after == scans


def test_a_wells_scan_refused_by_another_programs_periodic_mode_names_what_the_tool_offers(
    make_zeiss_page: Callable[..., tuple[PlatePage, list[Microscope]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # #1191, m4 §11.9 D3: another MTB client switched periodic stabilisation on after the focus.
    # The scan's refusal names the page's *Autofocus off* and ends "run the scan again"; the tool
    # has no such button, only *Try again* and a link to the bench. The action's own event keeps
    # the plugin's words (m5 §30.14 D72), and doing what the step's words say works.
    made: list[FakeMTB] = []

    class Recorded(FakeMTB):
        def __init__(self, **kwargs: float) -> None:
            super().__init__(**kwargs)
            made.append(self)

    # ``fake_mtb_session`` builds its fake from this module's name at call time.
    monkeypatch.setattr(fake_mtb_module, "FakeMTB", Recorded)
    real = scan_plugin._check_autofocus
    once = [True]

    def after_another_program(microscope: Any, params: Any) -> Any:
        if once:
            once.clear()
            made[-1].stabilizer.periodic_on = True
        return real(microscope, params)

    monkeypatch.setattr(scan_plugin, "_check_autofocus", after_another_program)
    page, _opened = make_zeiss_page()
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['plate-on']}"
    page.choose_plate("24-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['focus-eye']}"

    outcome = _click(page)

    way = "an expert presses Autofocus off on the bench, then press Try again"
    assert outcome.endswith(way), outcome
    [ended] = _step_end(page, "map-eye")
    assert ended.endswith(way), ended
    [plugins_own] = [
        e.text
        for e in _events(page)
        if e.step == "map-eye" and e.action == "scan" and e.kind == "ended"
    ]
    assert plugins_own.endswith(
        "press Autofocus off on the bench, then run the scan again"
    ), plugins_own

    page.autofocus(False)
    assert page.join(WAIT_S), "Autofocus off did not end"
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['marks']}"


def test_a_scan_from_before_the_wells_step_is_not_taken_by_it(
    make_zeiss_page: Callable[..., tuple[PlatePage, list[Microscope]]],
    tmp_path: Path,
) -> None:
    # FM-236, FM-300: a ``scan`` the step did not make (another run's, at the same objective, of
    # other wells) is not the wells' map, and the step does not close on it: its own scan is a new
    # attempt over the wells clicked, so a mark is never placed on frames of other wells. What
    # this walk proves is the engine's rule on `map-eye`'s steps (a record older than the step's
    # first stamp is not the step's); `Run.rerun_unless_closed` and the objective half of the
    # step's check are pinned by `tests/unit/test_recipe_plate_to_timelapse.py` (the flag, the
    # check's table), which this page walk cannot tell from the engine's rule (review of #1067).
    first, first_opened = make_zeiss_page()
    _zeiss_to_the_marks(first, first_opened)
    before = RunDocument.load(first.run_doc).stages["scan"]
    assert before.result is not None
    assert {f["well"] for f in before.result["frames"]} == {"B2", "B3"}
    # The stand's MTB session is one per process: the first walk's page and stand are closed
    # before the second opens (both are safe to close again at the fixture's end).
    first.close()
    first_opened[-1].close()
    second_doc = tmp_path / "second" / "run.json"
    second_doc.parent.mkdir()
    write_stage(second_doc, before)
    second, second_opened = make_zeiss_page(run_doc=second_doc)

    _zeiss_to_the_marks(second, second_opened, wells="B2,B5")

    after = RunDocument.load(second_doc).stages["scan"]
    assert after.attempt != before.attempt
    taken = ScanResult.model_validate(after.result)
    assert {frame.well for frame in taken.frames} == {"B2", "B5"}


def test_a_dry_run_on_demo_zeiss_ends_after_the_map_with_no_mark(
    make_zeiss_page: Callable[..., tuple[PlatePage, list[Microscope]]],
) -> None:
    # D40, D14: a dry run takes no frame, so it ends after the map on this path too: the step
    # skipped whole ends ``done``, which is what the end reads.
    page, _opened = make_zeiss_page(dry_run=True)
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['plate-on']}"
    page.choose_plate("24-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['focus-eye']}"

    outcome = _click(page)

    assert outcome == f"Run the recipe: {RECIPE_DRY_RUN_END_TIMELAPSE}", outcome
    done = [
        e.step
        for e in _events(page)
        if e.kind == "ended" and e.action is None and e.how == "done"
    ]
    assert done[-1] == "map"
    assert "map-eye" in done
    assert "proposals" not in done
    assert "marks" not in done
    assert "timelapse" not in RunDocument.load(page.run_doc).stages


def test_a_dry_run_ends_after_the_map_and_asks_for_no_mark(
    mm_available: bool, tmp_path: Path
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json")
    opened: list[Microscope] = []
    run_doc = tmp_path / "run" / "run.json"
    run_doc.parent.mkdir()

    def opener() -> Microscope:
        stand = _open(dry_run=True)
        opened.append(stand)
        return stand

    page = PlatePage.closed(
        Profile.load(DEMO_SAMPLE), run_doc, dry_run=True, opener=opener
    )
    try:
        assert page.choose_recipe(PLATE_TO_TIMELAPSE.name) == ""
        assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
        page.choose_plate("96-well")
        page.select_text("B2,B3")
        assert _click(page) == f"Run the recipe: {ASKS['focus-map']}"
        _lock_by_hand(page)
        outcome = _click(page)

        # B3's plane is measured by sweeping the live focus: a dry run has none to sweep.
        assert outcome == f"Run the recipe: {RECIPE_DRY_RUN_END_TIMELAPSE}", outcome
        done = [
            e.step
            for e in _events(page)
            if e.kind == "ended" and e.action is None and e.how == "done"
        ]
        assert done[-1] == "map"
        assert "proposals" not in done
        assert "marks" not in done
        assert "timelapse" not in done
        assert "well-objects" not in RunDocument.load(run_doc).stages
        assert "timelapse" not in RunDocument.load(run_doc).stages
    finally:
        page.close()
        for stand in opened:
            stand.close()


def test_a_stop_in_the_timelapse_ends_the_step_stopped_and_try_again_continues_it_from_its_checkpoint(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    _to_the_marks(page)
    marks = _mark_two_objects_in_each_well(page)

    # A STOP pressed once the second time point has begun: the plugin ends ``stopped`` with a
    # checkpoint that holds the first, and the step does not end done.
    seen = threading.Event()

    def stop_when_a_stack_is_written() -> None:
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            if any((page.run_doc.parent / "timelapse").rglob("t0001_*.tif")):
                seen.set()
                page.stop()
                return
            time.sleep(0.01)

    stopper = threading.Thread(target=stop_when_a_stack_is_written, daemon=True)
    stopper.start()
    page.run_recipe()
    assert page.join(WAIT_S), "the recipe did not end"
    stopper.join(WAIT_S)
    assert seen.is_set()

    doc = RunDocument.load(page.run_doc)
    record = doc.stages["timelapse"]
    assert record.status is StageStatus.stopped
    assert record.checkpoint is not None
    assert record.checkpoint["time_points_done"] >= 1
    ended = [
        (e.how, e.text)
        for e in _events(page)
        if e.step == "timelapse" and e.action == "timelapse" and e.kind == "ended"
    ]
    assert [how for how, _text in ended] == ["stopped"], ended
    assert not [
        e
        for e in _events(page)
        if e.step == "timelapse"
        and e.action is None
        and e.kind == "ended"
        and e.how == "done"
    ], "the step must not end done after a stop"
    (found,) = sorted((page.run_doc.parent / "timelapse").iterdir())
    token = found.name
    taken = {
        p.relative_to(found).as_posix(): p.stat().st_mtime_ns
        for p in found.rglob("t0000_*.tif")
    }
    assert len(taken) == len(marks) * len(CHANNELS)

    # Resume, then the press: the recipe continues the plugin from its checkpoint, in the folder
    # it began, and does not begin another (D36).
    page.resume()
    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    result = _lapse(page)
    assert result.folder == f"timelapse/{token}"
    assert (result.time_points_planned, result.time_points_done) == (3, 3)
    assert sorted(p.name for p in (page.run_doc.parent / "timelapse").iterdir()) == [
        token
    ]
    after = {
        p.relative_to(found).as_posix(): p.stat().st_mtime_ns
        for p in found.rglob("t0000_*.tif")
    }
    # The first time point was taken before the stop and is not taken again.
    assert after == taken
    assert len(list(found.rglob("t0002_*.tif"))) == len(marks) * len(CHANNELS)


def test_the_profiles_suggestion_a_presets_pair_and_the_recipes_positions_reach_the_timelapse_in_that_order(
    make_page: Callable[..., PlatePage], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The preset keeps ``z_planes=7`` over the profile's 5 and, wrongly, ``positions`` of its
    # own: the recipe's pair wins by key, so the marks are the positions (D31).
    profiles = tmp_path / "profiles"
    (profiles / "presets").mkdir(parents=True)
    kept = json.dumps([{"name": "Z9", "x_um": 1.0, "y_um": 2.0, "z_um": 3.0}])
    (profiles / "presets" / "stack.toml").write_text(
        'stand = "demo-sample"\n\n[params]\n'
        f'timelapse = ["z_planes=7", "time_points=2", \'positions={kept}\']\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("SMC_PROFILES", str(profiles))
    page = make_page()
    loaded = page.load_preset("stack")
    assert loaded.mismatches == ()
    _to_the_marks(page)
    marks = _mark_two_objects_in_each_well(page)

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    record = RunDocument.load(page.run_doc).stages["timelapse"]
    assert record.preset == "stack"
    assert record.params["z_planes"] == 7
    assert record.params["time_points"] == 2
    # The profile's suggestion for what the preset left alone.
    assert record.params["tracker"] == "synthetic"
    assert [p["name"] for p in record.params["positions"]] == [m.name for m in marks]
    result = _lapse(page)
    assert result.positions == tuple(m.name for m in marks)
    folder = page.run_doc.parent / result.folder
    first = tifffile.imread(folder / marks[0].name / "t0000_DAPI.tif")
    assert first.shape == (7, 512, 512)


def test_a_timelapse_from_before_the_step_is_run_again_by_it(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    _to_the_marks(page)
    marks = _mark_two_objects_in_each_well(page)
    # The bench ran the plugin once on its own, with one position and one time point: a record
    # the recipe's step did not make, which the step does not take as its own.
    first = marks[0]
    by_hand = json.dumps(
        [
            {
                "name": first.name,
                "x_um": first.x_um,
                "y_um": first.y_um,
                "z_um": first.z_um,
            }
        ]
    )
    page.run("timelapse", [f"positions={by_hand}", "time_points=1"])
    assert page.join(WAIT_S), "the time-lapse of the bench did not end"
    before = RunDocument.load(page.run_doc).stages["timelapse"]
    assert before.status is StageStatus.done, before.error

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    after = RunDocument.load(page.run_doc).stages["timelapse"]
    assert after.attempt != before.attempt
    result = _lapse(page)
    assert result.positions == tuple(m.name for m in marks)
    assert result.time_points_done == 3


def test_a_49th_mark_is_refused_in_words_and_a_removed_mark_makes_room(
    make_page: Callable[..., PlatePage],
) -> None:
    # The time-lapse takes 48 positions at most (`TimelapseParams.positions`): the marks cannot
    # be edited once the question is answered, so the screen that places them refuses the 49th
    # while it can still be undone, in its words and not the plugin's.
    page = make_page()
    _to_the_marks(page)
    doc = RunDocument.load(page.run_doc)
    for well in ("B2", "B3"):
        record = next(r for r in doc.mosaics if r.well == well)
        for field in record.fields[: MAX_MARKS // 2]:
            line = page.session.place_mark(well, field.x_um, field.y_um)
            assert " marked at " in line, line
    assert len(page.marks()) == MAX_MARKS
    record = next(r for r in doc.mosaics if r.well == "B2")
    over = record.fields[-1]

    refused = page.session.place_mark("B2", over.x_um, over.y_um)

    assert refused == TOO_MANY_MARKS.format(n=MAX_MARKS)
    assert len(page.marks()) == MAX_MARKS
    assert page.session.remove_mark("B2_1") == "B2_1 removed"
    placed = page.session.place_mark("B2", over.x_um, over.y_um)
    assert " marked at " in placed, placed
    assert len(page.marks()) == MAX_MARKS


def test_the_cap_counts_the_ticked_marks_and_a_tick_past_it_is_refused(
    make_page: Callable[..., PlatePage],
) -> None:
    # Timelapse D48: the time-lapse takes 48 positions, so an object that is not ticked does not
    # count, and the 49th tick is refused in the marks screen's words, with nothing written.
    page = make_page()
    _to_the_marks(page)
    doc = RunDocument.load(page.run_doc)
    for well in ("B2", "B3"):
        record = next(r for r in doc.mosaics if r.well == well)
        for field in record.fields[: MAX_MARKS // 2]:
            assert " marked at " in page.session.place_mark(
                well, field.x_um, field.y_um
            )
    assert page.session.tick_mark("B2_1", False) == "B2_1 will not be imaged"
    assert page.session.tick_mark("B2_2", False) == "B2_2 will not be imaged"
    record = next(r for r in doc.mosaics if r.well == "B2")
    over = record.fields[-1]

    placed = page.session.place_mark("B2", over.x_um, over.y_um)

    # 47 ticked beside two that are not: 49 marks, and the cap counted the ticked ones.
    assert " marked at " in placed, placed
    assert len(page.marks()) == MAX_MARKS + 1
    assert page.session.tick_mark("B2_1", True) == "B2_1 will be imaged"
    refused = page.session.tick_mark("B2_2", True)
    assert refused == TOO_MANY_MARKS.format(n=MAX_MARKS)
    assert [m.ticked for m in page.marks()].count(True) == MAX_MARKS
    assert next(m for m in page.marks() if m.name == "B2_2").ticked is False
    # A tick that changes nothing writes nothing and says the same line, whatever the count.
    assert page.session.tick_mark("B3_1", True) == "B3_1 will be imaged"


@pytest.fixture
def make_lower_page(
    mm_available: bool, tmp_path: Path
) -> Iterator[Callable[[], tuple[PlatePage, list[Microscope]]]]:
    """A page on the stand whose registration objective is another than the map's (the Ti2-E's shape), over a new run document that follows the time-lapse recipe; the calibrations kept at the three objectives first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    profile = _lower_profile(tmp_path)
    _keep_calibrations(
        tmp_path / "scratch.json", profile=profile, labels=(FORTY, LOWER, TEN)
    )
    pages: list[PlatePage] = []
    opened: list[Microscope] = []

    def make() -> tuple[PlatePage, list[Microscope]]:
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(profile=profile)
            opened.append(stand)
            return stand

        page = PlatePage.closed(Profile.load(profile), run_doc, opener=opener)
        assert page.choose_recipe(PLATE_TO_TIMELAPSE.name) == ""
        pages.append(page)
        return page, opened

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in opened:
            stand.close()


LOWER_ASKS = {
    **ASKS,
    "plate-on": ASK_PLATE_ON.format(
        turns=f"turns to {TEN}, to {LOWER} to register the plate and back to {TEN}"
    ).sentence(),
}


def _to_the_marks_registered_lower(page: PlatePage) -> None:
    assert _click(page) == f"Run the recipe: {LOWER_ASKS['plate-on']}"
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {LOWER_ASKS['focus-map']}"
    _lock_by_hand(page)
    assert _click(page) == f"Run the recipe: {LOWER_ASKS['well-plane']}"
    assert _click(page) == f"Run the recipe: {LOWER_ASKS['marks']}"


def test_a_stand_that_registers_at_a_lower_objective_has_the_step_calibrate_the_map_objective(
    make_lower_page: Callable[[], tuple[PlatePage, list[Microscope]]],
) -> None:
    # The registration measured the lower objective's calibration, not the map's: the run
    # document holds none of the map objective, `skip_when` skips nothing, and the step takes
    # the stand's kept one by itself (D32). Every other walk registers at the map objective, so
    # this is the one that runs that branch.
    page, _opened = make_lower_page()
    _to_the_marks_registered_lower(page)
    marks = _mark_two_objects_in_each_well(page)

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    doc = RunDocument.load(page.run_doc)
    assert doc.stages["camera-calibration"].result is not None
    assert doc.stages["camera-calibration"].result["objective"] == TEN
    result = _lapse(page)
    assert result.positions == tuple(m.name for m in marks)
    assert result.calibration_objective == TEN
    assert "nothing was tracked" not in " ".join(result.assumed), result.assumed


def test_a_turret_turned_before_the_timelapse_is_refused_before_any_calibration_is_taken_at_it(
    make_lower_page: Callable[[], tuple[PlatePage, list[Microscope]]],
) -> None:
    # FM-300: the calibration the step takes belongs to the objective in place. Taken at the 40x
    # it would be *made by the step*, and the click after the turret was turned back would take
    # it as done and run the time-lapse with a tracker that has no matrix for the map objective.
    page, opened = make_lower_page()
    _to_the_marks_registered_lower(page)
    _mark_two_objects_in_each_well(page)
    stand = opened[-1]
    stand.require(ObjectiveTurret).select(FORTY, confirm=True)

    first = _click(page)

    assert NOT_AT_THE_MAP.format(now=FORTY, map=TEN) in first, first
    calibration = RunDocument.load(page.run_doc).stages["camera-calibration"]
    assert calibration.result is not None
    assert calibration.result["objective"] == LOWER
    stand.require(ObjectiveTurret).select(TEN, confirm=True)

    second = _click(page)

    assert second.startswith("Run the recipe: done in "), second
    doc = RunDocument.load(page.run_doc)
    assert doc.stages["camera-calibration"].result is not None
    assert doc.stages["camera-calibration"].result["objective"] == TEN
    result = _lapse(page)
    assert result.calibration_objective == TEN
    assert "nothing was tracked" not in " ".join(result.assumed), result.assumed


def test_a_timelapse_the_step_made_is_taken_not_run_again_when_the_step_never_ended(
    make_page: Callable[..., PlatePage],
) -> None:
    # The process died between the plugin's `done` and the stamps that say so (FM-236, D36): the
    # next click is on a step whose last action has no end, and whose record it made itself.
    page = make_page()
    _to_the_marks(page)
    _mark_two_objects_in_each_well(page)
    assert _click(page).startswith("Run the recipe: done in ")
    before = RunDocument.load(page.run_doc).stages["timelapse"]
    data = json.loads(page.run_doc.read_text(encoding="utf-8"))
    events = data["recipe"]["events"]
    data["recipe"]["events"] = [
        e
        for e in events
        if not (
            e["step"] == "timelapse"
            and e["kind"] == "ended"
            and e["action"] in (None, "timelapse")
        )
    ]
    assert len(data["recipe"]["events"]) == len(events) - 2
    page.run_doc.write_text(json.dumps(data), encoding="utf-8")

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    after = RunDocument.load(page.run_doc).stages["timelapse"]
    assert after.attempt == before.attempt
    assert sorted(p.name for p in (page.run_doc.parent / "timelapse").iterdir()) == [
        Path(_lapse(page).folder).name
    ]
