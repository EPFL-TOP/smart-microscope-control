"""The second recipe, ``PLATE_TO_TIMELAPSE``: its shared steps, its asks, its checks and its pairs (timelapse §4, #861).

Pure, as ``test_recipe_plate_to_nis.py`` is: the facts are built by hand and the run document is
written in memory. The stand's labels are the Ti2-E's, so that the asks are measured at the
length the operator reads.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import smc.recipes.plate_to_timelapse as plate_to_timelapse_module
from smc.hardware.errors import HardwareError
from smc.hardware.profile import Profile, RecipeSection
from smc.plugins.errors import PluginRunError
from smc.plugins.scan.plugin import _refuse_autofocus_on, _refuse_periodic_mode_on
from smc.plugins.slots import CameraCalibration, PlateResult, TimelapseResult
from smc.plugins.slots.plate import holder_estimate, well_geometry
from smc.plugins.timelapse.companion import COMPANION_NAME
from smc.recipes import (
    AUTOFOCUS_HOLDS,
    LACK_AUTOFOCUS_HOLDS,
    LACK_HOLDER_CENTRE,
    LACK_HOLDER_CENTRE_RESTARTS,
    MAP_OBJECTIVE,
    PLATE_PLACE,
    PLATE_TO_NIS,
    PLATE_TO_TIMELAPSE,
    SCAN_OBJECTIVE,
    Ask,
    Connect,
    GoTo,
    RecipeFacts,
    Run,
    StandSide,
    Turn,
    lacks,
    merge_pairs,
    next_position,
    pending_ask,
)
from smc.recipes.plate_to_nis import ASK_PLATE_ON, NO_PLATE, NO_WELLS
from smc.recipes.plate_to_timelapse import (
    ASK_FIND_PLATE,
    ASK_FOCUS_EYE,
    ASK_MARKS,
    EYE_STEPS,
    FOCUS_NOT_AT_THE_MAP,
    MAP_EYE_AGAIN,
    NO_IMAGE_TAKEN,
    NO_MAP_OBJECTIVE,
    NO_TICK,
    NOT_AT_THE_MAP,
    PLATE_NOT_AT_THE_MAP,
    PROPOSALS_AGAIN,
    ROOT_COMPANION,
    SHARED_STEPS,
    SKIP_CALIBRATION,
    SKIP_EYE,
    SKIP_FIND,
    SKIP_LOCK,
    Z_BEFORE_THE_PLATE,
    Z_NOT_SET,
    edges_missed,
    place_is_lost,
    plate_centre_shown,
    question_well,
    timelapse_companion,
    timelapse_ended_title,
    timelapse_notes,
    tracker_line,
)
from smc.recipes.shape import MARKS_ASK
from smc.run import (
    RECIPE_TEXT_CHARS,
    AskText,
    Mark,
    RecipeEvent,
    RecipeTimeline,
    RunDocument,
    StageRecord,
    StageStatus,
)
from smc.ui.guide import page_words

FOUR_X = "1-Plan Fluor 4x"
TEN_X = "2-Plan Fluor 10x"
FORTY_X = "3-Plan Apo LmbdD0.25 40x"
LABELS = (FOUR_X, TEN_X, FORTY_X, "4-", "5-", "6-")
T0 = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)


def _facts(**overrides: Any) -> RecipeFacts:
    values: dict[str, Any] = {
        "connected": True,
        "dry_run": False,
        "document": RunDocument(created_utc=T0),
        "plate": "24-well",
        "orientation": "not-turned",
        "wells": ("B2", "B3"),
        "holder_centre_um": (0.0, 0.0),
        "reachable_corners": ("A1", "D6"),
        "objective": TEN_X,
        "map_objective": TEN_X,
        "register_objective": TEN_X,
        "scan_objective": FORTY_X,
        "scan_calibration_problem": None,
        "profile": "nikon-ti2",
        "objective_labels": LABELS,
    }
    values.update(overrides)
    return RecipeFacts(**values)


def _mark(
    well: str,
    number: int,
    x_um: float,
    y_um: float,
    z_um: float,
    *,
    ticked: bool = True,
    proposed: bool = False,
) -> Mark:
    return Mark(
        name=f"{well}_{number}",
        well=well,
        x_um=x_um,
        y_um=y_um,
        z_um=z_um,
        field=f"{well}_0001",
        ticked=ticked,
        proposed=proposed,
    )


def _record(
    plugin: str,
    result: dict[str, Any] | None,
    *,
    status: StageStatus = StageStatus.done,
    profile: str = "nikon-ti2",
) -> StageRecord:
    return StageRecord(
        plugin=plugin,
        provides=plugin,
        attempt=f"{plugin}-0",
        status=status,
        started_utc=T0,
        finished_utc=T0,
        profile=profile,
        dry_run=False,
        smc_version="0",
        params={},
        result=result,
    )


def _document(
    *records: StageRecord,
    marks: tuple[Mark, ...] = (),
    proposed_from: str | None = None,
) -> RunDocument:
    return RunDocument(
        created_utc=T0,
        stages={r.plugin: r for r in records},
        marks=marks,
        marks_proposed_from=proposed_from,
    )


def _calibration(objective: str | None) -> dict[str, Any]:
    return CameraCalibration(
        objective=objective,
        image_shape_px=(1200, 1200),
        matrix_um_per_px=((1.1, 0.0), (0.0, 1.1)),
        pixel_size_um=1.1,
        rotation_deg=0.0,
        mirrored=False,
        residual_um=0.5,
        response=0.9,
        return_error_um=None,
        step_um=300.0,
    ).model_dump(mode="json")


def _lapse(
    folder: str = "timelapse/abc123", assumed: tuple[str, ...] = (), **fields: Any
) -> dict[str, Any]:
    return TimelapseResult(
        folder=folder,
        positions=("B2_1",),
        channels=("DAPI",),
        time_points_planned=3,
        time_points_done=3,
        overruns=(),
        drift_um={"B2_1": (0.0, 0.0, 0.0)},
        tracker="synthetic",
        tracker_identity="synthetic",
        tracked={"B2_1": "tracking"},
        pixel_size_um=1.0,
        calibration_objective=TEN_X,
        assumed=assumed,
        **fields,
    ).model_dump(mode="json")


def _step(key: str) -> Any:
    return next(step for step in PLATE_TO_TIMELAPSE.steps if step.key == key)


def test_the_shared_steps_are_plate_to_nis_version_11s_own_objects() -> None:
    # D29, amended by timelapse §4.3 D38: the seven shared steps are ``PLATE_TO_NIS``'s own
    # objects, four of them the very steps, two (``focus-map``, ``map``) copies with a skip and one
    # (``register``) with the check of a stand whose XY restarts (timelapse §4.5 D59); the two are copies
    # whose ``actions`` and ``closed`` are the same objects. A change of one of them is a change
    # of this recipe, so the version of the recipe they come from is pinned: the developer who
    # raises it reads every shared step's title, ask and check against this recipe (none may name
    # the scan objective) and raises this recipe's version.
    # Version 11 (#1074) changed `fields`, `choice` and `export` only, none of them shared.
    assert PLATE_TO_NIS.version == 11, (
        "plate-to-nis changed: check the steps plate-to-timelapse shares, and raise its version"
    )
    own = {step.key: step for step in PLATE_TO_NIS.steps}
    assert [step.key for step in PLATE_TO_TIMELAPSE.steps] == [
        "stand",
        "plate-on",
        "map-objective",
        "find-plate",
        "focus-map",
        "focus-eye",
        "calibrate-map",
        "register-objective",
        "calibrate-register",
        "register",
        "map-eye",
        "map",
        "proposals",
        "marks",
        "timelapse",
    ]
    assert set(SHARED_STEPS) == {
        "map-objective",
        "focus-map",
        "calibrate-map",
        "register-objective",
        "calibrate-register",
        "register",
        "map",
    }
    assert EYE_STEPS == ("focus-eye", "map-eye")
    replaced = {"focus-map", "map"}
    for key in SHARED_STEPS:
        if key == "register":
            # The walls' run is theirs but for what a refusal and a failure do (D59).
            assert _step(key).title is own[key].title
            assert _step(key).skip_when is own[key].skip_when
            [mine], [theirs] = _step(key).actions, own[key].actions
            assert isinstance(theirs, Run)
            assert mine == replace(
                theirs,
                rerun_unless_closed=True,
                failed_words=mine.failed_words,
            )
        elif key in replaced:
            # The step carries the skip; what it does and when it is closed are theirs.
            assert _step(key) is not own[key], key
            assert _step(key).actions is own[key].actions, key
            assert _step(key).closed is own[key].closed, key
            assert _step(key).title is own[key].title, key
            assert own[key].skip_when is None, key
        else:
            assert _step(key) is own[key], key
    # The two it owns are not its shared ones'.
    assert _step("stand") is not own["stand"]
    assert _step("plate-on") is not own["plate-on"]
    # The wells' scan plans its fields with the map's own run, not a copy of its pairs.
    map_runs = [a for a in own["map"].actions if isinstance(a, Run)]
    [own_plan] = [a for a in map_runs if a.plugin == "scan-plan"]
    eye_runs = [a for a in _step("map-eye").actions if isinstance(a, Run)]
    assert [a.plugin for a in eye_runs] == ["scan-plan", "scan"]
    assert eye_runs[0] is own_plan
    assert (PLATE_TO_TIMELAPSE.name, PLATE_TO_TIMELAPSE.version) == (
        "plate-to-timelapse",
        4,
    )


def test_plate_to_timelapse_declares_the_map_objective_and_the_holder() -> None:
    # m5 §35 D2, amended by timelapse §4.3 D41: where the autofocus does not hold focus the
    # eye's path runs, so no autofocus that holds is needed; it never turns to the scan
    # objective, so it needs none (a stand that names the map objective alone is not refused for
    # the scan's).
    assert PLATE_TO_TIMELAPSE.needs == (MAP_OBJECTIVE, PLATE_PLACE)
    assert AUTOFOCUS_HOLDS not in PLATE_TO_TIMELAPSE.needs
    assert SCAN_OBJECTIVE not in PLATE_TO_TIMELAPSE.needs
    # Both recipes are judged on one stand value, and only the scan objective tells them apart.
    stand = StandSide(
        connected=True,
        map_objective=TEN_X,
        scan_objective=None,
        holder_centre_um=(0.0, 0.0),
        autofocus_can_engage=True,
    )
    assert lacks(PLATE_TO_TIMELAPSE.needs, stand) == ()
    assert lacks(PLATE_TO_NIS.needs, stand) == (SCAN_OBJECTIVE.lacking,)
    # A one-shot autofocus lacks nothing for this recipe; the NIS recipe still lacks it.
    one_shot = StandSide(
        connected=True,
        map_objective=TEN_X,
        scan_objective=FORTY_X,
        holder_centre_um=(0.0, 0.0),
        autofocus_can_engage=False,
    )
    assert lacks(PLATE_TO_TIMELAPSE.needs, one_shot) == ()
    assert lacks(PLATE_TO_NIS.needs, one_shot) == (LACK_AUTOFOCUS_HOLDS,)
    # timelapse §4.5 D61: a place is needed, or a stand whose XY restarts, where it is asked. The
    # NIS recipe asks nothing, and does not tell anybody to write a key that is not used.
    nowhere = replace(stand, scan_objective=FORTY_X, holder_centre_um=None)
    assert lacks(PLATE_TO_TIMELAPSE.needs, nowhere) == (LACK_HOLDER_CENTRE,)
    restarts = replace(nowhere, xy_restarts=True)
    assert lacks(PLATE_TO_TIMELAPSE.needs, restarts) == ()
    assert lacks(PLATE_TO_NIS.needs, restarts) == (LACK_HOLDER_CENTRE_RESTARTS,)


def test_a_one_shot_stand_skips_the_lock_steps_and_a_holding_stand_skips_the_eye_steps() -> (
    None
):
    # D38: the capability chooses the path, read as the page reads it at each press.
    one_shot = _facts(autofocus_can_engage=False)
    holding = _facts(autofocus_can_engage=True)
    for key in ("focus-map", "map"):
        skip = _step(key).skip_when
        assert skip is not None, key
        assert skip(one_shot) == SKIP_LOCK, key
        assert skip(holding) is None, key
    for key in EYE_STEPS:
        skip = _step(key).skip_when
        assert skip is not None, key
        assert skip(one_shot) is None, key
        assert skip(holding) == SKIP_EYE, key
    # The words are ASCII (FM-20), as the tool's card and the timeline say them.
    assert SKIP_LOCK.isascii()
    assert SKIP_EYE.isascii()
    assert SKIP_LOCK == (
        "this stand's autofocus does not hold focus: the wells are scanned at the "
        "operator's focus"
    )
    assert SKIP_EYE == (
        "this stand's autofocus holds focus: the wells are mapped under its lock"
    )
    # The five other steps have no skip of their own: the objects are PLATE_TO_NIS's.
    assert [
        step.key for step in PLATE_TO_TIMELAPSE.steps if step.skip_when is not None
    ] == ["find-plate", "focus-map", "focus-eye", "map-eye", "map"]


def test_a_closed_stand_skips_neither_path() -> None:
    # The press opens the stand before any step (m5 §35 D5): a stand that is not connected has no
    # autofocus to read, and unknown is not lacking.
    closed = _facts(connected=False, autofocus_can_engage=False)
    for key in ("focus-map", "focus-eye", "map-eye", "map"):
        skip = _step(key).skip_when
        assert skip is not None, key
        assert skip(closed) is None, key
    closed_holding = _facts(connected=False, autofocus_can_engage=True)
    for key in ("focus-map", "focus-eye", "map-eye", "map"):
        skip = _step(key).skip_when
        assert skip is not None, key
        assert skip(closed_holding) is None, key


def test_the_eye_focus_question_names_the_first_well_and_the_map_objective_and_no_lock() -> (
    None
):
    # D39: the question of the focus by eye, in the first well clicked at the map objective.
    step = _step("focus-eye")
    assert step.title(_facts()) == f"The focus at {TEN_X}"
    assert isinstance(step.actions[0], GoTo)
    ask = step.actions[1]
    assert isinstance(ask, Ask)
    assert ask.key == "focus-eye"
    assert ask.request is not None
    parts = ask.request(_facts(wells=("B3", "B2")))

    assert parts == ASK_FOCUS_EYE.format(well="B3", map=TEN_X)
    assert parts == AskText(
        headline=f"Focus on the cells in B3 at {TEN_X}",
        steps=("find the cells with Live and the Z buttons",),
        why="smc scans the wells at this focus.",
    )
    assert (
        ask.text(_facts())
        == AskText(
            headline=f"Focus on the cells in B2 at {TEN_X}",
            steps=("find the cells with Live and the Z buttons",),
            why="smc scans the wells at this focus.",
        ).sentence()
    )
    assert len(ask.text(_facts())) <= RECIPE_TEXT_CHARS
    # No part says to lock: the autofocus is not held here, and the tool draws no button for it.
    for part in (parts.headline, *parts.steps, parts.why):
        assert "lock" not in part.lower(), part
    # The check is the answer itself, as ``focus-map``'s.
    assert step.closed(_facts()) is None
    assert step.closed(_facts(connected=False)) is None
    # With no well clicked yet, the words still read.
    assert "the first well clicked" in ask.text(_facts(wells=()))


def test_the_eye_focus_answer_is_refused_while_the_turret_reads_another_objective() -> (
    None
):
    # D39, FM-169: read at the click, so that a focus made at another objective is not taken as
    # the focus the wells are scanned at.
    ask = _step("focus-eye").actions[1]
    assert isinstance(ask, Ask)
    assert ask.refuse_when is not None

    other = ask.refuse_when(_facts(objective=FORTY_X))
    unread = ask.refuse_when(_facts(objective=None))
    closed = ask.refuse_when(_facts(connected=False))
    at_the_map = ask.refuse_when(_facts(objective=TEN_X))

    assert other == FOCUS_NOT_AT_THE_MAP.format(
        why=f"the turret reads {FORTY_X}, not {TEN_X}", well="B2", map=TEN_X
    )
    assert other == (
        f"the turret reads {FORTY_X}, not {TEN_X}: focus on the cells in B2 at {TEN_X}, "
        "then go on"
    )
    assert unread == FOCUS_NOT_AT_THE_MAP.format(
        why=f"the turret reads no objective, not {TEN_X}", well="B2", map=TEN_X
    )
    assert closed == FOCUS_NOT_AT_THE_MAP.format(
        why="the stand is not connected", well="B2", map=TEN_X
    )
    assert at_the_map is None
    # A dry run focuses nothing, turns no turret and refuses nothing.
    assert ask.refuse_when(_facts(objective=FORTY_X, dry_run=True)) is None
    assert ask.refuse_when(_facts(connected=False, dry_run=True)) is None
    assert FOCUS_NOT_AT_THE_MAP.isascii()


def _wells_scan() -> Run:
    run = _step("map-eye").actions[-1]
    assert isinstance(run, Run)
    assert run.plugin == "scan"
    return run


def test_the_wells_scan_runs_with_the_autofocus_off_in_a_real_run_and_a_dry_run() -> (
    None
):
    # D40: on a one-shot autofocus the scan uses none in either mode, and the wells and the
    # objective are the map's own ``scan-plan``'s. It is the map's scan in every other respect.
    run = _wells_scan()

    assert run.pairs(_facts()) == ("autofocus=off",)
    assert run.pairs(_facts(dry_run=True)) == ("autofocus=off",)
    assert run.mosaic is True
    assert run.rerun_unless_closed is True
    # The step turns to the map objective first, then plans, then scans: no drive of its own and
    # no engage (nothing moves Z between the focus and the scan, D37).
    kinds = [type(action).__name__ for action in _step("map-eye").actions]
    assert kinds == ["Turn", "Run", "Run"]
    assert _step("map-eye").actions[0] == Turn("map")


def _scan_record(
    objective: str | None, *, status: StageStatus = StageStatus.done
) -> StageRecord:
    result = {} if objective is None else {"objective": objective}
    return _record("scan", result, status=status)


def test_the_wells_step_is_refused_when_its_scan_is_not_at_the_map_objective() -> None:
    # D40, FM-166, FM-236: a ``scan`` from before the step, at another objective, is not the
    # wells' map; the step does not close on it, and the next click scans again.
    step = _step("map-eye")
    at_the_map = _facts(document=_document(_scan_record(TEN_X)))
    elsewhere = _facts(document=_document(_scan_record(FORTY_X)))
    unnamed = _facts(document=_document(_scan_record(None)))
    none = _facts()
    failed = _facts(document=_document(_scan_record(TEN_X, status=StageStatus.failed)))

    assert step.closed(at_the_map) is None
    assert step.closed(elsewhere) == MAP_EYE_AGAIN.format(map=TEN_X)
    assert step.closed(unnamed) == MAP_EYE_AGAIN.format(map=TEN_X)
    assert MAP_EYE_AGAIN.format(map=TEN_X) == (
        f"the wells were not scanned at {TEN_X}: press Try again to scan them again"
    )
    # A scan that is not usable at all says why, in the layer's words.
    assert step.closed(none) == none.unusable("scan")
    assert step.closed(none) is not None
    assert step.closed(failed) == failed.unusable("scan")
    assert step.closed(failed) is not None
    # A dry run takes no frame: it asks only that the scan is usable, as the map's own check
    # does (D14), whatever objective the record names.
    dry = _facts(dry_run=True, document=_document(_scan_record(FORTY_X)))
    assert dry.unusable("scan") is None
    assert step.closed(dry) is None
    assert step.closed(_facts(dry_run=True)) == _facts(dry_run=True).unusable("scan")
    assert step.closed(_facts(dry_run=True)) is not None


class _AutofocusAsked:
    """A one-shot autofocus as the scan's refusals read it: its periodic mode, or a fault."""

    def __init__(self, *, fault: Exception | None = None) -> None:
        self._fault = fault

    def is_engaged(self) -> bool:
        if self._fault is not None:
            raise self._fault
        return True


def _refused_by(refuse: Callable[[Any], None], af: _AutofocusAsked) -> str:
    """The line a step's ``ended`` event and the strip arrive with: the plugin's own refusal, in the page's words."""
    with pytest.raises(PluginRunError) as raised:
        refuse(af)
    return f"Scan failed: {page_words(' '.join(str(raised.value).split()))}"


@pytest.mark.parametrize(
    ("refuse", "af", "way"),
    [
        (
            _refuse_periodic_mode_on,
            _AutofocusAsked(),
            "an expert presses Autofocus off on the bench, then press Try again",
        ),
        (
            _refuse_periodic_mode_on,
            _AutofocusAsked(fault=HardwareError("unreadable")),
            "an expert presses Autofocus off on the bench, then press Try again",
        ),
        (
            _refuse_autofocus_on,
            _AutofocusAsked(fault=HardwareError("unreadable")),
            "switch it off at the stand, then press Try again",
        ),
    ],
    ids=["mode-on", "mode-unreadable", "off-unreadable"],
)
def test_a_refused_wells_scan_says_what_the_operators_tool_offers(
    refuse: Callable[[Any], None], af: _AutofocusAsked, way: str
) -> None:
    # #1191: the tool has *Try again* and no *Scan* button, and no *Autofocus off* of its own.
    # The words are built by the scan's own refusals and ``page_words``, as the recipe meets
    # them, so that a rewording in either fails here (FM-254).
    [run] = [
        a for a in _step("map-eye").actions if isinstance(a, Run) and a.plugin == "scan"
    ]
    assert run.failed_words is not None

    said = run.failed_words(_facts(), _refused_by(refuse, af))

    assert said.endswith(way), said
    assert "run the scan again" not in said
    assert "smc " not in said
    # A failure that names neither is the plugin's own words.
    other = "Scan failed: scan: the camera reports 2 µm per pixel"
    assert run.failed_words(_facts(), other) == other


def test_the_wells_step_comes_before_the_map_so_a_dry_run_ends_after_the_map_on_both_paths() -> (
    None
):
    # D38: a step skipped whole ends ``done``, which is what a dry run's end reads, so
    # ``map-eye`` before ``map`` keeps ``dry_run_ends_after="map"`` true on both paths.
    keys = [step.key for step in PLATE_TO_TIMELAPSE.steps]

    assert PLATE_TO_TIMELAPSE.dry_run_ends_after == "map"
    assert (
        keys.index("focus-map") < keys.index("focus-eye") < keys.index("calibrate-map")
    )
    assert keys.index("register") < keys.index("map-eye") < keys.index("map")
    assert keys.index("map") + 1 == keys.index("proposals")
    assert keys.index("proposals") + 1 == keys.index("marks")


def test_the_timelapse_focus_question_refuses_an_answer_without_a_lock() -> None:
    # m5 §28.13 D86: the same step object, so the same refusal, and its words name no scan
    # objective (D29).
    ask = _step("focus-map").actions[1]
    assert isinstance(ask, Ask)
    assert ask.refuse_when is not None
    refused = ask.refuse_when(_facts(autofocus_can_engage=True, autofocus_locked=False))
    assert refused == (
        f"the autofocus does not read locked: lock the autofocus on the cells in B2 at "
        f"{TEN_X}, then go on; smc locks it again only where you locked it"
    )
    assert FORTY_X not in refused
    assert (
        ask.refuse_when(_facts(autofocus_can_engage=True, autofocus_locked=True))
        is None
    )


@pytest.mark.parametrize("register", [TEN_X, FOUR_X])
def test_the_first_ask_names_the_turn_to_the_map_and_never_a_scan_objective(
    register: str,
) -> None:
    # FM-14: the answer to the first ask confirms every turn the recipe makes, and none it does
    # not. This recipe never turns to the scan objective, so no label of it is read in the ask.
    facts = _facts(register_objective=register)
    ask = _step("plate-on").actions[0]
    assert isinstance(ask, Ask)

    assert ask.request is not None
    parts = ask.request(facts)
    text = ask.text(facts)

    assert FORTY_X not in text
    assert text == parts.sentence()
    if register == TEN_X:
        assert parts == ASK_PLATE_ON.format(turns=f"turns to {TEN_X}")
    else:
        assert parts == ASK_PLATE_ON.format(
            turns=f"turns to {TEN_X}, to {FOUR_X} to register the plate and back to "
            f"{TEN_X}"
        )


def test_the_stand_needs_no_scan_objective() -> None:
    stand = _step("stand")
    assert stand.actions == (Connect(),)

    assert stand.closed(_facts(scan_objective=None)) is None
    assert stand.closed(_facts(connected=False)) == (
        "the stand is not connected: press Connect"
    )
    assert stand.closed(_facts(map_objective=None, register_objective=None)) == (
        NO_MAP_OBJECTIVE
    )
    # The turret must hold the objectives the recipe turns to: the map's, and the
    # registration's when it is another.
    assert "the turret has no" in stand.closed(_facts(objective_labels=("4-", "5-")))
    assert FOUR_X in stand.closed(
        _facts(register_objective=FOUR_X, objective_labels=(TEN_X, "4-"))
    )
    assert stand.closed(_facts(register_objective=FOUR_X)) is None
    assert "labels could not be read" in stand.closed(_facts(objective_labels=()))


def test_the_plate_step_is_closed_with_a_plate_and_a_well() -> None:
    plate_on = _step("plate-on")

    assert plate_on.closed(_facts()) is None
    assert plate_on.closed(_facts(plate=None)) == NO_PLATE
    assert plate_on.closed(_facts(wells=())) == NO_WELLS


def _objects_record(
    *, status: StageStatus = StageStatus.done, profile: str = "nikon-ti2"
) -> StageRecord:
    return _record("well-objects", {}, status=status, profile=profile)


def test_the_proposals_step_runs_well_objects_again_unless_the_marks_were_written() -> (
    None
):
    # D45, D47, D49: the session writes the proposed marks at the run's end and names the
    # attempt it wrote them from; a usable record whose attempt is not that one was never adopted.
    step = _step("proposals")
    [run] = step.actions
    assert isinstance(run, Run)
    assert run.plugin == "well-objects"
    assert run.rerun_unless_closed is True
    assert run.proposes_marks is True
    assert step.title(_facts()) == f"The objects found at {TEN_X}"
    record = _objects_record()

    none = _facts()
    adopted = _facts(
        document=_document(
            record,
            marks=(_mark("B2", 1, 1.0, 2.0, 3.0, ticked=False),),
            proposed_from=record.attempt,
        )
    )
    unwritten = _facts(document=_document(record))
    another = _facts(document=_document(record, proposed_from="well-objects-9"))
    failed = _facts(
        document=_document(_objects_record(status=StageStatus.failed)),
    )

    assert step.closed(none) == none.unusable("well-objects")
    assert step.closed(none) is not None
    assert step.closed(failed) == failed.unusable("well-objects")
    assert step.closed(failed) is not None
    assert step.closed(unwritten) == PROPOSALS_AGAIN
    assert step.closed(another) == PROPOSALS_AGAIN
    assert step.closed(adopted) is None


def test_the_proposals_step_in_a_dry_run_asks_only_that_the_record_is_usable() -> None:
    # D14: a dry run ends after the map and reaches no proposals; were it asked, the plugin's
    # own dry-run record is usable and nothing is written as marks.
    step = _step("proposals")
    dry = _facts(dry_run=True, document=_document(_objects_record()))

    assert step.closed(dry) is None
    assert step.closed(_facts(dry_run=True)) == _facts(dry_run=True).unusable(
        "well-objects"
    )


def test_the_marks_step_is_closed_only_with_a_ticked_mark() -> None:
    marks = _step("marks")
    [ask] = marks.actions
    assert isinstance(ask, Ask)
    assert ask.key == MARKS_ASK
    # m5 §30.15 D101: the marks' question in parts, and its sentence derived from them.
    assert ask.request is not None
    assert ask.request(_facts()) == ASK_MARKS.format()
    assert ask.request(_facts()) == AskText(
        headline="Choose the objects to image",
        steps=(
            "the objects found, if any, are circled on each well's mosaic, each with a card",
            "Next and Previous take the stage to each in turn; tick the ones to image",
            "a click on the mosaic adds an object, a click on a circle removes it",
        ),
    )
    assert ask.text(_facts()) == ASK_MARKS.format().sentence()
    assert len(ask.text(_facts())) <= RECIPE_TEXT_CHARS

    none = _facts()
    one = _facts(document=_document(marks=(_mark("B2", 1, 10.0, 20.0, 30.0),)))
    proposed = _facts(
        document=_document(marks=(_mark("B2", 1, 10.0, 20.0, 30.0, ticked=False),))
    )
    mixed = _facts(
        document=_document(
            marks=(
                _mark("B2", 1, 10.0, 20.0, 30.0, ticked=False),
                _mark("B2", 2, 11.0, 21.0, 31.0),
            )
        )
    )

    assert marks.closed(none) == NO_TICK
    assert marks.closed(one) is None
    # D49: an object that is proposed and not ticked is not imaged, so it does not close the step.
    assert marks.closed(proposed) == NO_TICK
    assert marks.closed(mixed) is None
    assert marks.title(_facts()) == "The objects to image"


def test_every_ask_of_the_timelapse_recipe_carries_parts_the_scrub_leaves_alone() -> (
    None
):
    # m5 §30.15 D100: no question is drawn from its sentence alone, and (FM-259) no part holds
    # a slash the scrub of the run document would cut to a last component.
    from smc.data.scrub import scrub_text

    asks = [
        action
        for step in PLATE_TO_TIMELAPSE.steps
        for action in step.actions
        if isinstance(action, Ask)
    ]
    assert [ask.key for ask in asks] == [
        "plate-on",
        "find-plate",
        "focus-map",
        "focus-eye",
        MARKS_ASK,
    ]
    for ask in asks:
        assert ask.request is not None, ask.key
        parts = ask.request(_facts())
        assert ask.text(_facts()) == parts.sentence()
        for part in (parts.headline, *parts.steps, parts.why):
            assert scrub_text(part) == part, (ask.key, part)


def _pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    run = _step("timelapse").actions[1]
    assert isinstance(run, Run)
    assert run.plugin == "timelapse"
    return run.pairs(facts)


def test_the_timelapse_pairs_are_one_position_per_ticked_mark_in_the_plates_order_with_its_z() -> (
    None
):
    document = _document(
        marks=(
            _mark("B3", 2, -1000.5, 2000.25, 111.5),
            _mark("B2", 3, 11.0, 21.0, 31.0),
            _mark("B2", 1, 10.0, 20.0, 30.0),
        )
    )

    pairs = _pairs(_facts(document=document))

    assert isinstance(pairs, tuple)
    [pair] = pairs
    key, _, value = pair.partition("=")
    assert key == "positions"
    # D51: the plate's order and then the mark's number, whatever the order of the file: the
    # sheet, Next and Previous and the time-lapse's visits are one order.
    assert json.loads(value) == [
        {"name": "B2_1", "x_um": 10.0, "y_um": 20.0, "z_um": 30.0},
        {"name": "B2_3", "x_um": 11.0, "y_um": 21.0, "z_um": 31.0},
        {"name": "B3_2", "x_um": -1000.5, "y_um": 2000.25, "z_um": 111.5},
    ]


def test_the_timelapse_images_the_ticked_marks_only() -> None:
    # D49: B3_1 is placed and ticked, B2_2 is ticked, B2_1 is proposed and not ticked.
    document = _document(
        marks=(
            _mark("B3", 1, 3.0, 3.0, 3.0),
            _mark("B2", 2, 2.0, 2.0, 2.0),
            _mark("B2", 1, 1.0, 1.0, 1.0, ticked=False, proposed=True),
        )
    )

    pairs = _pairs(_facts(document=document))

    assert isinstance(pairs, tuple)
    [pair] = pairs
    assert [stop["name"] for stop in json.loads(pair.partition("=")[2])] == [
        "B2_2",
        "B3_1",
    ]


def test_the_recipe_gives_positions_and_nothing_else() -> None:
    # D31: the channels, the stack, the time points, the interval and the tracker are the
    # stand's ``[suggest.timelapse]``; the recipe's pairs are the last layer, so a preset's
    # ``positions`` loses to the marks and a preset's ``z_planes`` is not overridden.
    document = _document(marks=(_mark("B2", 1, 10.0, 20.0, 30.0),))
    own = _pairs(_facts(document=document))
    assert isinstance(own, tuple)

    merged = merge_pairs(
        ["z_planes=5", "tracker=synthetic"],
        ['positions=[{"name": "x", "x_um": 0, "y_um": 0, "z_um": 0}]', "z_planes=7"],
        own,
    )

    assert [item.partition("=")[0] for item in own] == ["positions"]
    assert "z_planes=7" in merged
    assert "tracker=synthetic" in merged
    assert [m for m in merged if m.startswith("positions=")] == list(own)


def test_the_timelapse_refuses_with_no_ticked_mark() -> None:
    assert _pairs(_facts()) == NO_TICK
    proposed = _document(
        marks=(_mark("B2", 1, 10.0, 20.0, 30.0, ticked=False, proposed=True),)
    )
    assert _pairs(_facts(document=proposed)) == NO_TICK


def test_the_timelapse_refuses_while_the_turret_reads_another_objective() -> None:
    # Nothing in this recipe turns after the map, so another label was turned by somebody: the
    # marks are the map objective's frames' positions.
    document = _document(marks=(_mark("B2", 1, 10.0, 20.0, 30.0),))

    refused = _pairs(_facts(document=document, objective=FORTY_X))
    unread = _pairs(_facts(document=document, objective=None))
    in_place = _pairs(_facts(document=document, objective=TEN_X))
    dry = _pairs(_facts(document=document, objective=FORTY_X, dry_run=True))

    assert refused == NOT_AT_THE_MAP.format(now=FORTY_X, map=TEN_X)
    assert unread == NOT_AT_THE_MAP.format(now="no objective", map=TEN_X)
    assert isinstance(in_place, tuple)
    # A dry run turns no turret, and the recipe ends after the map there (D14).
    assert isinstance(dry, tuple)


def _calibration_run() -> Run:
    run = _step("timelapse").actions[0]
    assert isinstance(run, Run)
    assert run.plugin == "camera-calibration"
    return run


def test_the_calibration_is_refused_while_the_turret_reads_another_objective() -> None:
    # FM-300: a calibration taken at the objective in place is *made by the step*, so the click
    # after the turret was turned back would take the wrong one as done. The refusal is the
    # plugin's, and in the same words.
    run = _calibration_run()

    refused = run.pairs(_facts(objective=FORTY_X))
    unread = run.pairs(_facts(objective=None))
    in_place = run.pairs(_facts(objective=TEN_X))
    dry = run.pairs(_facts(objective=FORTY_X, dry_run=True))

    assert refused == NOT_AT_THE_MAP.format(now=FORTY_X, map=TEN_X)
    assert unread == NOT_AT_THE_MAP.format(now="no objective", map=TEN_X)
    assert in_place == ("from_kept=true",)
    assert dry == ("from_kept=true",)


def test_the_calibration_is_skipped_when_the_run_document_holds_the_maps() -> None:
    run = _calibration_run()
    assert run.pairs(_facts()) == ("from_kept=true",)
    assert run.skip_when is not None
    held = _facts(
        document=_document(_record("camera-calibration", _calibration(TEN_X)))
    )

    assert run.skip_when(held) == SKIP_CALIBRATION.format(map=TEN_X)


@pytest.mark.parametrize(
    "document",
    [
        _document(),
        _document(_record("camera-calibration", _calibration(FOUR_X))),
        _document(_record("camera-calibration", _calibration(None))),
        _document(
            _record("camera-calibration", _calibration(TEN_X), profile="another-stand")
        ),
        _document(
            _record(
                "camera-calibration", _calibration(TEN_X), status=StageStatus.failed
            )
        ),
        _document(_record("camera-calibration", {"objective": TEN_X})),
    ],
    ids=[
        "none",
        "another objective",
        "no objective",
        "another stand",
        "failed",
        "does not validate",
    ],
)
def test_the_calibration_runs_when_the_run_document_holds_no_usable_one_of_the_map(
    document: RunDocument,
) -> None:
    # The kept calibration of the map objective is then taken, checked on the plate (D32): the
    # skip is a text read from the facts, never a raise on a record this smc does not read.
    run = _calibration_run()
    assert run.skip_when is not None

    assert run.skip_when(_facts(document=document)) is None


def test_the_timelapse_step_is_closed_by_a_usable_timelapse_record() -> None:
    step = _step("timelapse")
    assert step.title(_facts()) == f"The time-lapse at {TEN_X}"

    assert step.closed(_facts()) is not None
    done = _facts(document=_document(_record("timelapse", _lapse())))
    assert step.closed(done) is None
    stopped = _facts(
        document=_document(_record("timelapse", None, status=StageStatus.stopped))
    )
    assert step.closed(stopped) is not None


def test_a_dry_run_ends_after_the_map() -> None:
    keys = [step.key for step in PLATE_TO_TIMELAPSE.steps]

    assert PLATE_TO_TIMELAPSE.dry_run_ends_after == "map"
    # The proposals and the marks come after the map: a dry run's map takes no frame, so there
    # is nothing to find and nothing to tick (D14).
    assert keys[keys.index("map") + 1 :][:2] == ["proposals", "marks"]
    assert keys[-1] == "timelapse"


def test_the_recipe_waits_at_the_marks_after_the_map_and_asks_the_marks_question() -> (
    None
):
    events: list[RecipeEvent] = []
    for step in PLATE_TO_TIMELAPSE.steps:
        if step.key == "marks":
            break
        events.append(
            RecipeEvent(
                utc=T0 + timedelta(seconds=len(events)),
                kind="started",
                step=step.key,
            )
        )
        events.append(
            RecipeEvent(
                utc=T0 + timedelta(seconds=len(events)),
                kind="ended",
                step=step.key,
                how="done",
            )
        )
    events.append(
        RecipeEvent(
            utc=T0 + timedelta(seconds=len(events)), kind="started", step="marks"
        )
    )
    events.append(
        RecipeEvent(
            utc=T0 + timedelta(seconds=len(events)),
            kind="asked",
            step="marks",
            action=f"ask {MARKS_ASK}",
            text=ASK_MARKS.format().sentence(),
            ask=ASK_MARKS.format(),
        )
    )
    timeline = RecipeTimeline(
        recipe=PLATE_TO_TIMELAPSE.name,
        version=PLATE_TO_TIMELAPSE.version,
        events=tuple(events),
    )

    position = next_position(PLATE_TO_TIMELAPSE, timeline)
    asked = pending_ask(PLATE_TO_TIMELAPSE, timeline)

    assert position is not None
    assert PLATE_TO_TIMELAPSE.steps[position.step].key == "marks"
    assert asked is not None
    assert asked.key == MARKS_ASK


def test_the_root_companion_is_the_name_the_plugin_writes() -> None:
    assert ROOT_COMPANION == COMPANION_NAME


def test_the_done_screens_notes_say_where_the_timelapse_is_then_what_it_assumed() -> (
    None
):
    document = _document(
        _record(
            "timelapse",
            _lapse(
                assumed=(
                    "the autofocus was switched off",
                    "2 of 6 visits had a problem",
                )
            ),
        )
    )

    assert timelapse_notes(document) == (
        "The time-lapse is in timelapse/abc123",
        "The objects were followed by the tracker synthetic",
        "the autofocus was switched off",
        "2 of 6 visits had a problem",
    )
    assert timelapse_companion(document) == f"timelapse/abc123/{ROOT_COMPANION}"


@pytest.mark.parametrize(
    ("tracker", "tracked", "said"),
    [
        (
            "synthetic",
            {"B2_1": "tracking", "B2_4": "waiting", "B3_2": "lost"},
            "The objects were followed by the tracker synthetic",
        ),
        (
            "",
            {"B2_1": "off", "B2_4": "off", "B3_2": "off"},
            "No tracker followed the objects",
        ),
        (
            "synthetic",
            {"B2_1": "off", "B2_4": "off", "B3_2": "off"},
            "The tracker synthetic followed no object",
        ),
        (
            "synthetic",
            {"B2_1": "tracking", "B2_4": "off", "B3_2": "off"},
            "The objects were followed by the tracker synthetic, except B2_4, B3_2",
        ),
    ],
    ids=["all", "none named", "none followed", "some followed"],
)
def test_the_done_screen_says_which_tracker_followed_the_objects(
    tracker: str, tracked: dict[str, str], said: str
) -> None:
    # timelapse §4.10 D95: "lost" and "waiting" are still followed; only "off" is not.
    result = TimelapseResult.model_validate(
        {
            **_lapse(),
            "positions": list(tracked),
            "drift_um": dict.fromkeys(tracked, (0.0, 0.0, 0.0)),
            "tracker": tracker,
            "tracked": tracked,
        }
    )

    assert tracker_line(result) == said


@pytest.mark.parametrize(
    "document",
    [
        _document(),
        # A record that did not end done may still carry a result that validates: the done
        # screen links and says nothing of it (FM-326).
        _document(_record("timelapse", _lapse(), status=StageStatus.failed)),
        _document(_record("timelapse", _lapse(), status=StageStatus.stopped)),
        _document(_record("timelapse", {"folder": "timelapse/x"})),
        _document(_record("timelapse", _lapse(folder="../outside"))),
        _document(_record("timelapse", _lapse(folder="/etc/timelapse"))),
        _document(_record("timelapse", _lapse(folder="timelapse//x"))),
        _document(_record("timelapse", _lapse(folder="timelapse\\x"))),
        _document(_record("timelapse", _lapse(folder="C:/timelapse/x"))),
        _document(_record("timelapse", _lapse(folder=""))),
    ],
    ids=[
        "none",
        "failed",
        "stopped",
        "does not validate",
        "parent",
        "absolute",
        "empty part",
        "backslash",
        "drive",
        "blank",
    ],
)
def test_no_companion_and_no_notes_for_a_record_that_is_not_a_folder_of_the_run(
    document: RunDocument,
) -> None:
    # FM-24, FM-125: the document is data; a folder outside the run folder is no link.
    assert timelapse_companion(document) is None
    assert timelapse_notes(document) == ()


def test_the_recipe_module_imports_no_ui_no_backend_and_no_plugin() -> None:
    tree = ast.parse(
        Path(str(plate_to_timelapse_module.__file__)).read_text(encoding="utf-8")
    )
    found = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }

    assert found <= {
        "__future__",
        "collections.abc",
        "dataclasses",
        "datetime",
        "json",
        "typing",
        "pydantic",
        "smc.plugins.slots",
        "smc.plugins.slots.plate",
        "smc.recipes.needs",
        "smc.recipes.plate_to_nis",
        "smc.recipes.shape",
        "smc.run",
    }, found


def test_a_profile_that_names_only_the_map_objective_still_gives_the_recipe_its_facts(
    tmp_path: Path,
) -> None:
    # ``_recipe_facts`` reads ``scan_objective`` and ``scan_calibration_problem`` for the other
    # recipe; this one reads neither, and the facts of a profile with no scan objective (what the
    # Zeiss's may name) are a ``RecipeFacts``, never a refusal. ``RecipeSection`` itself still
    # names the two together, so the section is built unchecked.
    from smc.ui.session import StandSession

    base = Profile.load(
        Path(__file__).resolve().parents[2] / "profiles" / "demo-sample.toml"
    )
    section = RecipeSection.model_construct(
        register_objective=None,
        map_objective="Nikon 10X S Fluor",
        scan_objective=None,
        measure_objective_shift=True,
        default=None,
    )
    profile = base.model_copy(update={"recipe": section})
    session = StandSession.closed(
        profile, tmp_path / "run.json", dry_run=False, opener=None, entry_points=None
    )
    try:
        facts = session._recipe_facts()
    finally:
        session.close()

    assert isinstance(facts, RecipeFacts)
    assert facts.map_objective == "Nikon 10X S Fluor"
    assert facts.scan_objective is None
    stand = _step("stand")
    # Not connected here; with the stand open and the labels read, it asks nothing of the scan.
    assert (
        stand.closed(
            replace(facts, connected=True, objective_labels=("Nikon 10X S Fluor",))
        )
        is None
    )


# --- version 4: the operator shows smc one well (timelapse §4.5, #1153) ---------------------------


@pytest.mark.parametrize("mirrored", [False, True])
@pytest.mark.parametrize("orientation", ["not-turned", "turned-180"])
@pytest.mark.parametrize("well", ["B2", "A5", "D1"])
def test_the_centre_is_the_position_minus_the_wells_offset(
    well: str, orientation: str, mirrored: bool
) -> None:
    # D58: the centre computed puts the shown well where the stage stands, on every layout. A5
    # and D1 are on no diagonal of the plate, so a swapped or mirrored axis does not cancel.
    facts = _facts(
        wells=(well, "C3"), orientation=orientation, mirrored=mirrored, xy_restarts=True
    )

    centre = plate_centre_shown(facts, 12_345.0, -6_789.0)

    assert not isinstance(centre, str), centre
    plan = holder_estimate(
        "24-well",
        centre,
        orientation,  # type: ignore[arg-type]
        mirrored=mirrored,
    )
    assert well_geometry(plan, well).center_um == pytest.approx((12_345.0, -6_789.0))


def test_the_centre_of_a_mirrored_plate_by_hand() -> None:
    # The Zeiss's layout in numbers written down, not computed by smc: 19 mm pitch, rows toward
    # +Y, so B2 of a 24-well plate (4 x 6) is 1.5 columns left and half a row back of the centre.
    facts = _facts(mirrored=True, xy_restarts=True)

    assert plate_centre_shown(facts, 0.0, 0.0) == pytest.approx((28_500.0, 9_500.0))


def test_the_centre_is_refused_in_words_with_no_plate_no_well_or_a_well_off_the_plate() -> (
    None
):
    assert plate_centre_shown(_facts(plate=None), 0.0, 0.0) == NO_PLATE
    assert plate_centre_shown(_facts(wells=()), 0.0, 0.0) == NO_WELLS
    assert isinstance(plate_centre_shown(_facts(wells=("H12",)), 0.0, 0.0), str)


def test_the_answer_is_refused_with_the_turret_elsewhere() -> None:
    # FM-169: read at the click, in the terms of the focus question.
    [ask, _place] = _step("find-plate").actions
    assert isinstance(ask, Ask)
    assert ask.refuse_when is not None
    good = _facts(xy_restarts=True)
    assert ask.refuse_when(good) is None
    refused = ask.refuse_when(replace(good, objective=FORTY_X))
    assert refused == PLATE_NOT_AT_THE_MAP.format(
        why=f"the turret reads {FORTY_X}, not {TEN_X}", well="B2", map=TEN_X
    )
    closed = ask.refuse_when(replace(good, connected=False))
    assert closed is not None
    assert closed.startswith("the stand is not connected")
    assert ask.refuse_when(replace(good, objective=FORTY_X, dry_run=True)) is None


def test_find_plate_is_skipped_where_xy_keeps_its_origin() -> None:
    step = _step("find-plate")
    assert step.skip_when is not None
    assert step.skip_when(_facts()) == SKIP_FIND
    assert step.skip_when(_facts(xy_restarts=True)) is None
    # Closed by a place, and by nothing else.
    assert step.closed(_facts(xy_restarts=True)) is None
    assert step.closed(_facts(xy_restarts=True, holder_centre_um=None)) is not None


def test_the_find_plate_words_are_ascii_and_name_the_first_well() -> None:
    assert ASK_FIND_PLATE.format(well="B2").headline == "Bring B2 under the objective"
    for words in (ASK_FIND_PLATE.format(well="B2").sentence(), SKIP_FIND):
        assert words.isascii()


@pytest.mark.parametrize(
    ("wells", "missed"),
    [
        (("A1", "C6"), ("row D",)),
        (("D1", "B6"), ("row A",)),
        (("A1", "D5"), ("column 6",)),
        (("A2", "D6"), ("column 1",)),
        (("B2", "C3"), ("row A", "row D", "column 1", "column 6")),
        (("A1", "D6"), ()),
        (("A1", "D6", "A5"), ()),
    ],
)
def test_edges_missed_names_each_edge_no_well_lies_on(
    wells: tuple[str, ...], missed: tuple[str, ...]
) -> None:
    assert edges_missed("24-well", wells) == missed


def _registered(*wells: str) -> RunDocument:
    result = PlateResult.model_validate(
        {
            "plate": "24-well",
            "a1_center_xy_um": (0.0, 0.0),
            "rotation_deg": 0.0,
            "method": "wall-images",
            "residual_um": 0.02,
            "scale_error": 0.0,
            "n_refs": len(wells),
            "refs": [{"well": well, "x_um": 0.0, "y_um": 0.0} for well in wells],
            "objective": TEN_X,
        }
    ).model_dump(mode="json")
    record = _record("plate-walls", result).model_copy(update={"provides": "plate"})
    return _document(record)


def test_register_does_not_close_on_wells_that_miss_an_edge_of_the_plate() -> None:
    # D59: the plate's two silent rows, measured on the rough stand (A2 named for B2, C2 for B2),
    # and the set a plate where the operator says gives.
    register = _step("register")
    shifted = {("A1", "C6"): "row D", ("D1", "B6"): "row A"}
    for wells, edge in shifted.items():
        facts = _facts(document=_registered(*wells), xy_restarts=True)
        problem = register.closed(facts)
        assert problem is not None, wells
        assert problem.startswith(
            f"smc found no well of {edge}: is the well you brought"
        )
        assert "Start a new plate" in problem
        # Every other stand's check is PLATE_TO_NIS's, and a dry run measures nothing.
        assert register.closed(replace(facts, xy_restarts=False)) is None, wells
    whole = _facts(document=_registered("A1", "D6", "A5"), xy_restarts=True)
    assert register.closed(whole) is None


def test_a_failed_registration_names_the_well_to_check_only_where_xy_restarts() -> None:
    [run] = _step("register").actions
    assert isinstance(run, Run)
    assert run.failed_words is not None
    assert run.failed_words(_facts(), "no well measured") == "no well measured"
    # #1204 D6, F8: the question to ask oneself first, then the way out, then the plugin's
    # words, which came first and buried it.
    assert run.failed_words(_facts(xy_restarts=True), "no well measured") == (
        "is the well you brought under the objective B2? If not, press Start a new plate "
        "and show it again; if it is: no well measured"
    )


def _timeline(*events: tuple[str, str, str | None, str | None, int]) -> RecipeTimeline:
    """``(step, kind, action, how, minutes)`` each."""
    return RecipeTimeline(
        recipe=PLATE_TO_TIMELAPSE.name,
        version=PLATE_TO_TIMELAPSE.version,
        events=tuple(
            RecipeEvent.model_validate(
                {
                    "utc": T0 + timedelta(minutes=minutes),
                    "step": step,
                    "kind": kind,
                    "action": action,
                    "how": how,
                }
            )
            for step, kind, action, how, minutes in events
        ),
    )


def test_a_place_is_lost_once_the_stand_was_opened_after_it_was_found() -> None:
    # D60: before the connection it may be in another frame; after it, never.
    found = _timeline(
        ("find-plate", "answered", "ask find-plate", None, 1),
        ("find-plate", "ended", None, "done", 2),
    )
    assert place_is_lost(PLATE_TO_TIMELAPSE, found, T0 + timedelta(minutes=3))
    assert not place_is_lost(PLATE_TO_TIMELAPSE, found, T0)
    # An answer whose XY was not read yet is as old as the place would be: B2 may not be under
    # the objective any more.
    answered = _timeline(("find-plate", "answered", "ask find-plate", None, 1))
    assert place_is_lost(PLATE_TO_TIMELAPSE, answered, T0 + timedelta(minutes=3))
    # Nothing shown yet, no timeline, another recipe: nothing to lose.
    asked = _timeline(("find-plate", "asked", "ask find-plate", None, 1))
    assert not place_is_lost(PLATE_TO_TIMELAPSE, asked, T0 + timedelta(minutes=3))
    assert not place_is_lost(PLATE_TO_TIMELAPSE, None, T0)
    assert not place_is_lost(PLATE_TO_NIS, found, T0 + timedelta(minutes=3))


# --- after a refusal (timelapse §4.5.5, #1202) ----------------------------------------------------


def _with_question(document: RunDocument, *headlines: str) -> RunDocument:
    """``document`` with one ``find-plate`` question for each headline, in order."""
    events = tuple(
        RecipeEvent(
            utc=T0 + timedelta(minutes=n),
            kind="asked",
            step="find-plate",
            action="ask find-plate",
            text=headline,
            ask=AskText(headline=headline),
        )
        for n, headline in enumerate(headlines)
    )
    if headlines:
        # As a real timeline goes on: the answer, which has no question, and a later one.
        later = T0 + timedelta(hours=1)
        focus = AskText(headline="Bring D6 under the objective")
        events += (
            RecipeEvent(
                utc=later, kind="answered", step="find-plate", action="ask find-plate"
            ),
            RecipeEvent(
                utc=later,
                kind="asked",
                step="focus-eye",
                action="ask focus-eye",
                text=focus.headline,
                ask=focus,
            ),
        )
    timeline = RecipeTimeline(
        recipe=PLATE_TO_TIMELAPSE.name,
        version=PLATE_TO_TIMELAPSE.version,
        events=events,
    )
    return document.model_copy(update={"recipe": timeline})


def test_a_registration_that_failed_is_not_misplaced() -> None:
    # D73: smc judged no place, so nothing is withdrawn; nor off a stand whose XY restarts.
    register = _step("register")
    assert register.misplaced is not None
    assert [s.key for s in PLATE_TO_TIMELAPSE.steps if s.misplaced is not None] == [
        "register"
    ]
    missed = _facts(document=_registered("A1", "C6"), xy_restarts=True)
    assert register.misplaced(missed)
    assert not register.misplaced(replace(missed, xy_restarts=False))
    assert not register.misplaced(replace(missed, dry_run=True))

    failed = _record("plate-walls", None, status=StageStatus.failed).model_copy(
        update={"provides": "plate"}
    )
    for document in (
        _document(failed),
        RunDocument(created_utc=T0),
        _registered("A1", "D6"),
    ):
        facts = _facts(document=document, xy_restarts=True)
        assert not register.misplaced(facts)


@pytest.mark.parametrize("now", ["B3", "C2", "C3"])
def test_the_well_placed_is_the_one_the_question_named(now: str) -> None:
    # D77: the selection changed between the question and the answer, one column, one row, both:
    # the plate was placed whole pitches off, and nothing said so.
    asked = _with_question(RunDocument(created_utc=T0), "Bring B2 under the objective")
    facts = _facts(document=asked, wells=(now, "D5"), xy_restarts=True)

    assert question_well(facts) == "B2"
    # B2 of a 24-well plate, by hand: 1.5 columns left of the centre and half a row above it.
    assert plate_centre_shown(facts, 0.0, 0.0) == pytest.approx((28_500.0, -9_500.0))
    # The wells all taken off the selection change nothing: the question named one.
    assert plate_centre_shown(replace(facts, wells=()), 0.0, 0.0) == pytest.approx(
        (28_500.0, -9_500.0)
    )


@pytest.mark.parametrize(
    ("headlines", "well"),
    [
        ((), "A2"),
        (("Bring C4 under the objective", "Bring AF48 under the objective"), "AF48"),
        (("Bring the first well clicked under the objective",), "A2"),
        (("Bring 2B under the objective",), "A2"),
        (("Bring B under the objective",), "A2"),
        (("Show B2",), "A2"),
        (("Bring  under the objective",), "A2"),
    ],
)
def test_a_question_that_names_no_well_leaves_the_first_one_selected(
    headlines: tuple[str, ...], well: str
) -> None:
    document = _with_question(RunDocument(created_utc=T0), *headlines)
    assert question_well(_facts(document=document, wells=("A2", "B3"))) == well


def test_the_missed_edge_names_the_well_of_the_question() -> None:
    asked = "Bring B2 under the objective"
    facts = _facts(
        document=_with_question(_registered("A1", "C6"), asked),
        wells=("C3",),
        xy_restarts=True,
    )
    problem = _step("register").closed(facts)
    assert problem is not None
    assert "is the well you brought under the objective B2?" in problem
    assert "C3" not in problem
    [run] = _step("register").actions
    assert run.failed_words(facts, "no well measured") == (
        "is the well you brought under the objective B2? If not, press Start a new plate "
        "and show it again; if it is: no well measured"
    )
    [ask, _place] = _step("find-plate").actions
    refused = ask.refuse_when(replace(facts, objective=FORTY_X))
    assert "B2" in refused
    assert "C3" not in refused


# --- a time-lapse that cannot take an image says so (timelapse §4.9, #1233) -------------------

#: What the plugin's run says when no position's Z can be sent, as the session words it.
UNREACHABLE = (
    "Time-lapse failed: timelapse: no image was taken: B2_1: Z target 5000.0 µm is outside "
    "the soft limits: nothing moved"
)


def _timelapse_words(facts: RecipeFacts, words: str) -> str:
    run = _step("timelapse").actions[1]
    assert isinstance(run, Run)
    assert run.failed_words is not None
    return run.failed_words(facts, words)


def test_the_marks_answer_is_refused_while_z_is_in_doubt_and_not_in_a_dry_run() -> None:
    (ask,) = _step("marks").actions
    assert isinstance(ask, Ask)
    assert ask.refuse_when is not None

    assert ask.refuse_when(_facts(z_in_doubt=True)) == Z_NOT_SET
    assert ask.refuse_when(_facts(z_in_doubt=False)) is None
    assert ask.refuse_when(_facts(z_in_doubt=True, dry_run=True)) is None


def test_the_timelapse_step_refuses_in_doubt_before_its_calibration() -> None:
    # A document whose marks were answered before the stand was switched on again: the first
    # action of the step says it, so that no calibration is taken for nothing, and before the
    # objective in place, which a turn on the touch screen may have left elsewhere.
    document = _document(marks=(_mark("B2", 1, 10.0, 20.0, 30.0),))
    refusal = f"{NO_IMAGE_TAKEN}: {Z_NOT_SET}"
    doubt = _facts(document=document, z_in_doubt=True, objective=FORTY_X)

    assert _calibration_run().pairs(doubt) == refusal
    # The calibration may be skipped (the document holds one): the plugin says it too.
    assert _pairs(doubt) == refusal
    dry = replace(doubt, dry_run=True)
    assert _calibration_run().pairs(dry) == ("from_kept=true",)
    assert isinstance(_pairs(dry), tuple)


def test_a_timelapse_that_imaged_nothing_ends_in_the_recipes_words() -> None:
    # In doubt: what to do, never the layer's refusal of one move.
    assert _timelapse_words(_facts(z_in_doubt=True), UNREACHABLE) == (
        f"No image was taken: {Z_NOT_SET}"
    )
    # For another reason: the plugin's.
    assert _timelapse_words(_facts(), UNREACHABLE) == (
        "No image was taken: B2_1: Z target 5000.0 µm is outside the soft limits: "
        "nothing moved"
    )
    assert _timelapse_words(
        _facts(),
        "Time-lapse failed: timelapse: no image was taken at time point 1: B2_1: the "
        "camera did not answer",
    ) == ("No image was taken: at time point 1: B2_1: the camera did not answer")
    # A failure that is not about the images keeps its own words, in doubt or not.
    full = "Time-lapse failed: timelapse: a stack could not be written (OSError: full)"
    assert _timelapse_words(_facts(), full) == full
    assert _timelapse_words(_facts(z_in_doubt=True), full) == full


def test_the_recipes_z_words_name_no_class_no_command_and_no_profile_key() -> None:
    parts = PLATE_TO_TIMELAPSE.z_first
    assert parts is Z_BEFORE_THE_PLATE
    card = parts.format()
    for words in (card.headline, *card.steps, card.why, Z_NOT_SET, NO_IMAGE_TAKEN):
        assert words.isascii(), words
        assert page_words(words) == words
        for foreign in ("Error", "smc z", "smc run", "[safety]", "visits.jsonl", "_um"):
            assert foreign not in words, (foreign, words)
    # The stored text is cut in its middle past the cap (FM-205): the refusal stays whole.
    assert len(f"Camera calibration: {NO_IMAGE_TAKEN}: {Z_NOT_SET}") < RECIPE_TEXT_CHARS


def test_the_first_question_still_names_every_turn_in_doubt() -> None:
    # FM-14: the advice is the card's (D83), so the question the answer confirms is unchanged.
    ask = _step("plate-on").actions[0]
    assert isinstance(ask, Ask)

    assert ask.text(_facts(z_in_doubt=True)) == ask.text(_facts())
    assert TEN_X in ask.text(_facts(z_in_doubt=True))
    first = next(
        action
        for step in PLATE_TO_TIMELAPSE.steps
        for action in step.actions
        if isinstance(action, Ask)
    )
    assert first is ask


def _ended(how: str, text: str, *more: RecipeEvent) -> RunDocument:
    started = RecipeEvent(utc=T0, kind="started", step="timelapse")
    ended = RecipeEvent(utc=T0, kind="ended", step="timelapse", how=how, text=text)  # type: ignore[arg-type]
    return _document().model_copy(
        update={
            "recipe": RecipeTimeline(
                recipe=PLATE_TO_TIMELAPSE.name,
                version=PLATE_TO_TIMELAPSE.version,
                events=(started, ended, *more),
            )
        }
    )


def test_the_end_of_a_timelapse_with_no_image_is_read_from_the_steps_last_words() -> (
    None
):
    none_taken = f"{NO_IMAGE_TAKEN}: {Z_NOT_SET}"
    assert timelapse_ended_title(_ended("failed", none_taken)) == "No image was taken"
    # A press refused in doubt: the worker puts the tool's title before the pairs' words.
    refused = f"Camera calibration: {none_taken}"
    assert timelapse_ended_title(_ended("refused", refused)) == "No image was taken"
    # An end for another reason, a step begun again, one that ended done, and no timeline.
    assert (
        timelapse_ended_title(_ended("failed", "a stack could not be written")) is None
    )
    again = RecipeEvent(utc=T0, kind="started", step="timelapse")
    assert timelapse_ended_title(_ended("failed", none_taken, again)) is None
    assert timelapse_ended_title(_ended("done", none_taken)) is None
    assert timelapse_ended_title(_document()) is None


def test_the_done_screens_line_of_the_failed_visits_is_said_from_the_results_fields() -> (
    None
):
    # D88: the record's own line names a class and a file; the others are as they were.
    line = (
        "2 of 6 visits had a problem, the first at t0001 B2_1: SafetyRefusedError: too "
        "high (each on its line of visits.jsonl)"
    )
    fields: dict[str, Any] = {
        "assumed": ("the autofocus was switched off", line, "the light stayed on"),
        "visits": 6,
        "visits_failed": 2,
        "first_failure": (1, "B2_1", "too high"),
    }

    assert timelapse_notes(_document(_record("timelapse", _lapse(**fields)))) == (
        "The time-lapse is in timelapse/abc123",
        "The objects were followed by the tracker synthetic",
        "the autofocus was switched off",
        "2 of 6 visits had a problem, the first at time point 2, B2_1: too high",
        "the light stayed on",
    )
    # A record of an older smc has no such fields: its line is said as it is.
    old = _record("timelapse", _lapse(assumed=(line,)))
    assert timelapse_notes(_document(old))[2:] == (line,)
