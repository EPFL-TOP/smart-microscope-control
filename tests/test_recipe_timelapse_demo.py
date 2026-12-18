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
checkpoint. ``demo-zeiss`` is not walked: the recipe is refused there before its first step, as
the NIS recipe is (#868); the Zeiss's own walk is #1067's.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest
import tifffile

from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins.slots import ScanResult, TimelapseResult
from smc.plugins.timelapse.companion import COMPANION_NAME
from smc.recipes import (
    LACK_AUTOFOCUS_HOLDS,
    PLATE_TO_TIMELAPSE,
    lacks_line,
    timeline_summary,
)
from smc.recipes.plate_to_nis import (
    ASK_FOCUS_MAP,
    ASK_PLATE_ON,
    CONFIRM_PLANE,
)
from smc.recipes.plate_to_timelapse import (
    ASK_MARKS,
    NOT_AT_THE_MAP,
    SKIP_CALIBRATION,
)
from smc.run import Mark, RecipeEvent, RunDocument, StageStatus
from smc.ui.controller import PlatePage
from smc.ui.guide import RECIPE_DRY_RUN_END_TIMELAPSE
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
    _nothing_stamped,
    _open,
)

pytestmark = pytest.mark.demo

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
    marks = _mark_two_objects_in_each_well(page)

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert " min, 4 operator actions: the time-lapse in timelapse/" in outcome, outcome
    doc = RunDocument.load(page.run_doc)
    result = _lapse(page)
    # The marks are the plugin's positions, in the order placed, with the Z of their frames.
    assert result.positions == tuple(m.name for m in marks)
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
    # Eleven steps, each ended done once; the four answers are the operator's actions.
    timeline = doc.recipe
    assert timeline is not None
    assert (timeline.recipe, timeline.version) == ("plate-to-timelapse", 1)
    summary = timeline_summary(timeline)
    assert [step.step for step in summary.steps] == [
        s.key for s in PLATE_TO_TIMELAPSE.steps
    ]
    assert all(step.ends == ("done",) for step in summary.steps), summary.steps
    assert summary.operator_actions == 4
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


def test_the_timelapse_is_refused_on_demo_zeiss_before_its_first_step(
    mm_available: bool, tmp_path: Path
) -> None:
    # #868, m5 §35 D5: the shared steps lock the autofocus for the map's scan, and the Zeiss-shaped
    # stand's focuses one shot at a time. The press opens the stand and refuses with its words,
    # with nothing stamped (it used to end at the focus map, the seventh action of the step).
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    opened: list[Microscope] = []
    run_doc = tmp_path / "run" / "run.json"
    run_doc.parent.mkdir()

    def opener() -> Microscope:
        stand = _open(profile=DEMO_ZEISS)
        opened.append(stand)
        return stand

    page = PlatePage.closed(Profile.load(DEMO_ZEISS), run_doc, opener=opener)
    try:
        assert page.choose_recipe(PLATE_TO_TIMELAPSE.name) == ""

        outcome = _click(page)

        assert outcome == (
            f"Run the recipe: {lacks_line(PLATE_TO_TIMELAPSE.title, (LACK_AUTOFOCUS_HOLDS,))}"
        )
        assert page.connected
        assert _nothing_stamped(run_doc)
    finally:
        page.close()
        for stand in opened:
            stand.close()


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
        assert "marks" not in done
        assert "timelapse" not in done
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
