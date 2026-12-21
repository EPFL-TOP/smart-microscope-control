"""The second recipe, ``PLATE_TO_TIMELAPSE``: its shared steps, its asks, its checks and its pairs (timelapse §4, #861).

Pure, as ``test_recipe_plate_to_nis.py`` is: the facts are built by hand and the run document is
written in memory. The stand's labels are the Ti2-E's, so that the asks are measured at the
length the operator reads.
"""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import smc.recipes.plate_to_timelapse as plate_to_timelapse_module
from smc.hardware.profile import Profile, RecipeSection
from smc.plugins.slots import CameraCalibration, TimelapseResult
from smc.plugins.timelapse.companion import COMPANION_NAME
from smc.recipes import (
    AUTOFOCUS_HOLDS,
    HOLDER_CENTRE,
    MAP_OBJECTIVE,
    PLATE_TO_NIS,
    PLATE_TO_TIMELAPSE,
    SCAN_OBJECTIVE,
    Ask,
    Connect,
    RecipeFacts,
    Run,
    StandSide,
    lacks,
    merge_pairs,
    next_position,
    pending_ask,
)
from smc.recipes.plate_to_nis import ASK_PLATE_ON, NO_PLATE, NO_WELLS
from smc.recipes.plate_to_timelapse import (
    ASK_MARKS,
    NO_MAP_OBJECTIVE,
    NO_MARK,
    NOT_AT_THE_MAP,
    ROOT_COMPANION,
    SHARED_STEPS,
    SKIP_CALIBRATION,
    timelapse_companion,
    timelapse_notes,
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


def _mark(well: str, number: int, x_um: float, y_um: float, z_um: float) -> Mark:
    return Mark(
        name=f"{well}_{number}",
        well=well,
        x_um=x_um,
        y_um=y_um,
        z_um=z_um,
        field=f"{well}_0001",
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


def _document(*records: StageRecord, marks: tuple[Mark, ...] = ()) -> RunDocument:
    return RunDocument(
        created_utc=T0, stages={r.plugin: r for r in records}, marks=marks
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
    folder: str = "timelapse/abc123", assumed: tuple[str, ...] = ()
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
    ).model_dump(mode="json")


def _step(key: str) -> Any:
    return next(step for step in PLATE_TO_TIMELAPSE.steps if step.key == key)


def test_the_shared_steps_are_plate_to_nis_version_10s_own_objects() -> None:
    # D29: the seven shared steps are ``PLATE_TO_NIS``'s own objects. A change of one of them
    # is a change of this recipe, so the version of the recipe they come from is pinned: the
    # developer who raises it reads every shared step's title, ask and check against this
    # recipe (none may name the scan objective) and raises this recipe's version.
    assert PLATE_TO_NIS.version == 10, (
        "plate-to-nis changed: check the steps plate-to-timelapse shares, and raise its version"
    )
    own = {step.key: step for step in PLATE_TO_NIS.steps}
    assert [step.key for step in PLATE_TO_TIMELAPSE.steps] == [
        "stand",
        "plate-on",
        *SHARED_STEPS,
        "marks",
        "timelapse",
    ]
    for key in SHARED_STEPS:
        assert _step(key) is own[key], key
    # The two it owns are not its shared ones'.
    assert _step("stand") is not own["stand"]
    assert _step("plate-on") is not own["plate-on"]
    assert (PLATE_TO_TIMELAPSE.name, PLATE_TO_TIMELAPSE.version) == (
        "plate-to-timelapse",
        1,
    )


def test_plate_to_timelapse_declares_the_map_objective_the_holder_and_an_autofocus_that_holds() -> (
    None
):
    # m5 §35 D2: it shares `focus-map` and `map`, whose Engage a one-shot autofocus refuses,
    # and `register`'s holder; it never turns to the scan objective, so it needs none (and a
    # stand that names the map objective alone is not refused for the scan's).
    assert PLATE_TO_TIMELAPSE.needs == (MAP_OBJECTIVE, HOLDER_CENTRE, AUTOFOCUS_HOLDS)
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


def test_the_marks_step_is_closed_only_with_a_mark() -> None:
    marks = _step("marks")
    [ask] = marks.actions
    assert isinstance(ask, Ask)
    assert ask.key == MARKS_ASK
    # m5 §30.15 D101: the marks' question in parts, and its sentence derived from them.
    assert ask.request is not None
    assert ask.request(_facts()) == ASK_MARKS.format()
    assert ask.request(_facts()) == AskText(
        headline="Mark the objects to follow",
        steps=(
            "click each object to follow on its well's mosaic",
            "with Drive on, a click on a mark takes the stage to it",
        ),
    )
    assert ask.text(_facts()) == ASK_MARKS.format().sentence()
    assert len(ask.text(_facts())) <= RECIPE_TEXT_CHARS

    none = _facts()
    one = _facts(document=_document(marks=(_mark("B2", 1, 10.0, 20.0, 30.0),)))

    assert marks.closed(none) == NO_MARK
    assert marks.closed(one) is None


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
    assert [ask.key for ask in asks] == ["plate-on", "focus-map", MARKS_ASK]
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


def test_the_timelapse_pairs_are_one_position_per_mark_in_order_with_its_z() -> None:
    document = _document(
        marks=(
            _mark("B3", 2, -1000.5, 2000.25, 111.5),
            _mark("B2", 1, 10.0, 20.0, 30.0),
            _mark("B2", 3, 11.0, 21.0, 31.0),
        )
    )

    pairs = _pairs(_facts(document=document))

    assert isinstance(pairs, tuple)
    [pair] = pairs
    key, _, value = pair.partition("=")
    assert key == "positions"
    # The document's order, not the wells' or the names': the plan visits them as given.
    assert json.loads(value) == [
        {"name": "B3_2", "x_um": -1000.5, "y_um": 2000.25, "z_um": 111.5},
        {"name": "B2_1", "x_um": 10.0, "y_um": 20.0, "z_um": 30.0},
        {"name": "B2_3", "x_um": 11.0, "y_um": 21.0, "z_um": 31.0},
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


def test_the_timelapse_refuses_with_no_mark() -> None:
    assert _pairs(_facts()) == NO_MARK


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
    # The marks come after the map: a dry run's map takes no frame, so there is nothing to mark.
    assert keys.index("marks") == keys.index("map") + 1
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
        "the autofocus was switched off",
        "2 of 6 visits had a problem",
    )
    assert timelapse_companion(document) == f"timelapse/abc123/{ROOT_COMPANION}"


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
        "json",
        "typing",
        "pydantic",
        "smc.plugins.slots",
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
