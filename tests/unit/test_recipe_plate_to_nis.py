"""The first recipe, ``PLATE_TO_NIS``: session 7's chain, its asks, its references and its checks (m5 §28.3, #772).

Pure: the facts are built by hand, the run document is written in memory, and nothing runs. The
stand's labels are the Ti2-E's (``profiles/nikon-ti2.toml``), so the asks are measured at the
length the operator reads at the stand.
"""

from __future__ import annotations

import ast
import json
import math
import os
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import smc.recipes.needs as needs_module
import smc.recipes.plate_to_nis as plate_to_nis_module
import smc.recipes.plate_to_timelapse as plate_to_timelapse_module
import smc.recipes.shape as shape_module
import smc.recipes.times as times_module
from smc.plugins.slots import (
    CameraCalibration,
    CellsResult,
    FocusState,
    ObjectiveShiftResult,
    ScanFrame,
    ScanResult,
    holder_estimate,
    well_geometry,
)
from smc.recipes import (
    AUTOFOCUS_HOLDS,
    HOLDER_CENTRE,
    MAP_OBJECTIVE,
    PLATE_TO_NIS,
    SCAN_OBJECTIVE,
    Ask,
    Connect,
    Engage,
    GoTo,
    RecipeFacts,
    Run,
    RunFailure,
    Turn,
    registration_refs,
)
from smc.recipes.plate_to_nis import (
    ASK_CHOICE,
    ASK_FOCUS_AGAIN,
    ASK_FOCUS_LEFT_OUT,
    ASK_FOCUS_MAP,
    ASK_FOCUS_SCAN,
    ASK_PLATE_ON,
    CHECK_ON_THE_BENCH,
    DETECTOR,
    FOCUS_AT_THE_FLOOR,
    FOCUS_PLANE_BY_HAND,
    MAP_AGAIN,
    NO_FIELD_ON_PLATE,
    NO_HOLDER,
    NO_OBJECT_ON_PLATE,
    NO_OBJECTS_FOUND,
    NO_PLATE,
    NO_RECIPE_OBJECTIVES,
    NO_WELLS,
    PLANES_MISSING,
    PLATE_UNLOCKED_SHARE,
    REFOCUS_PAIRS,
    ROUTE_ON_THE_BENCH,
    SELECTOR,
    SHIFT_AGAIN,
    SHIFT_NOT_ON_TEXTURE,
    SKIP_AT_THE_SCAN,
    SKIP_CALIBRATE_MAP,
    SKIP_PLANES,
    SKIP_SHIFT,
    WALL_MARGIN_UM,
    Z_MOVED_UNLOCKED,
    asked_plane,
    asked_well,
    fields_pairs,
    map_turns,
    wells_named,
)
from smc.recipes.shape import CHOICE_ASK, AskFor, AskTemplate, asked_for
from smc.run import RECIPE_TEXT_CHARS, AskText, RunDocument, StageRecord, StageStatus
from smc.ui.guide import FOCUS_MAP_NONE, MAP_NO_LOCKED_FRAME, MAP_NOT_COPIED

FOUR_X = "1-Plan Fluor 4x"
TEN_X = "2-Plan Fluor 10x"
FORTY_X = "3-Plan Apo LmbdD0.25 40x"
LABELS = (FOUR_X, TEN_X, FORTY_X, "4-", "5-", "6-")
T0 = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
#: The prefix the strip puts before an ask (m5 §28.3's outcomes).
STRIP = "Run the recipe: "
#: The first ask's clause for the shift step's turns (m3 §34 D9).
SHIFT_TURNS = (
    f", turning between {TEN_X} and {FORTY_X} to measure the shift between them"
)


def _facts(**overrides: Any) -> RecipeFacts:
    values: dict[str, Any] = {
        "connected": True,
        "dry_run": False,
        "document": RunDocument(created_utc=T0),
        "plate": "96-well",
        "orientation": "not-turned",
        "wells": ("B2", "B3"),
        "holder_centre_um": (0.0, 0.0),
        "reachable_corners": ("A1", "A12", "H1"),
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


def _record(
    plugin: str,
    *,
    minute: int = 0,
    result: dict[str, Any] | None = None,
    status: StageStatus = StageStatus.done,
    profile: str = "nikon-ti2",
    provides: str | None = None,
) -> StageRecord:
    then = T0 + timedelta(minutes=minute)
    return StageRecord(
        plugin=plugin,
        provides=provides or plugin,
        attempt=f"{plugin}-{minute}",
        status=status,
        started_utc=then,
        finished_utc=then,
        profile=profile,
        dry_run=False,
        smc_version="0",
        params={},
        result=({} if result is None else result)
        if status is StageStatus.done
        else None,
    )


def _document(*records: StageRecord) -> RunDocument:
    return RunDocument(created_utc=T0, stages={r.plugin: r for r in records})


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


def _shift_result(
    *, on_texture: bool = True, shift: tuple[float, float] | None = (16.0, -40.0)
) -> dict[str, Any]:
    """An ``objective-shift`` record's result; ``on_texture=False`` as the code before #1043 wrote it, no ``measured_from``; ``shift=None`` a run that measured none."""
    return ObjectiveShiftResult(
        origin=TEN_X,
        target=FORTY_X,
        wells=(),
        shift_xy_um=shift,
        spread_um=None,
        max_spread_um=5.0,
        problem=None if shift is not None else "no well gave a shift",
        profile_xy_um=None,
        calibration_origin="the run document",
        calibration_target="calibrations/position-3.json",
        frames=8,
        folder=None,
        elapsed_s=1.0,
        measured_from="texture" if on_texture else None,
    ).model_dump(mode="json")


def _step(key: str) -> Any:
    return next(step for step in PLATE_TO_NIS.steps if step.key == key)


#: Version 9's seventeen keys, in order (m5 §28.12 D31; m3 §34 D9; m5 §30.12 D50, D51; §34 D1; §30.14 D71).
KEYS = [
    "stand",
    "plate-on",
    "map-objective",
    "focus-map",
    "calibrate-map",
    "register-objective",
    "calibrate-register",
    "register",
    "map",
    "scan-objective",
    "focus-scan",
    "calibrate-scan",
    "shift",
    "objects",
    "fields",
    "choice",
    "export",
]


def test_version_10_measures_each_wells_plane_before_the_map() -> None:
    # Session 7's chain, with the focus map after the registration (m5 §28.8); version 4
    # locks at the head of the map's own step, so that a restart of it locks again (m5
    # §28.10 D20); version 5 registers at the rule's objective and maps at the map objective
    # (m5 §28.12 D31); version 6 measures the shift between the map and the scan objectives
    # (m3 §34 D9); version 7 reads the objects on the map's frames and chooses the scan
    # objective's fields among them, and smc scans nothing at the 40x (m5 §30.12 D50);
    # version 8 stops between the fields and the list for the operator to check them (§34 D1);
    # version 9 asks for the focus at the scan objective before its check and the shift
    # (§30.14 D71): the turn lands Z away from the 40x's plane of cells; version 10 takes
    # each well's plane as an offset before the map's scan (§30.13 D69); version 11 runs
    # fields-edit before nis-export, so the list carries the edits made at the 40x (§36 D4).
    assert (PLATE_TO_NIS.name, PLATE_TO_NIS.version) == ("plate-to-nis", 11)
    assert PLATE_TO_NIS.title == "From the plate to the NIS list"
    # A dry-run scan writes no frame, so no map is kept (D14).
    assert PLATE_TO_NIS.dry_run_ends_after == "map"
    assert [step.key for step in PLATE_TO_NIS.steps] == KEYS
    for gone in ("lay-out", "scan", "results"):
        assert gone not in KEYS
    keys = [step.key for step in PLATE_TO_NIS.steps]
    assert keys.index("scan-objective") + 1 == keys.index("focus-scan")
    assert keys.index("focus-scan") + 1 == keys.index("calibrate-scan")
    facts = _facts(register_objective=FOUR_X)
    assert [(step.key, step.title(facts)) for step in PLATE_TO_NIS.steps] == [
        ("stand", "The stand"),
        ("plate-on", "The plate and the wells"),
        ("map-objective", f"{TEN_X} in place"),
        ("focus-map", f"The focus at {TEN_X}"),
        ("calibrate-map", f"The camera at {TEN_X}"),
        ("register-objective", f"{FOUR_X} in place"),
        ("calibrate-register", f"The camera at {FOUR_X}"),
        ("register", f"The plate registered at {FOUR_X}"),
        ("map", f"The focus map at {TEN_X}"),
        ("scan-objective", f"{FORTY_X} in place"),
        ("focus-scan", f"The focus at {FORTY_X}"),
        ("calibrate-scan", f"The camera at {FORTY_X}"),
        ("shift", f"The shift between {TEN_X} and {FORTY_X}"),
        ("objects", f"The objects on the {TEN_X} frames"),
        ("fields", f"The {FORTY_X} fields and their route"),
        ("choice", "The fields checked on each well"),
        ("export", "The list for NIS-Elements"),
    ]
    kinds = [
        tuple(
            a.plugin if isinstance(a, Run) else type(a).__name__ for a in step.actions
        )
        for step in PLATE_TO_NIS.steps
    ]
    assert kinds == [
        ("Connect",),
        ("Ask",),
        ("Turn",),
        ("GoTo", "Ask"),
        ("camera-calibration",),
        ("Turn",),
        ("camera-calibration",),
        ("plate-walls",),
        ("Turn", "GoTo", "Engage", "well-planes", "scan-plan", "scan"),
        ("Turn",),
        ("GoTo", "Ask"),
        ("camera-calibration",),
        ("objective-shift", "GoTo"),
        ("cells",),
        ("route",),
        ("Ask",),
        ("fields-edit", "nis-export"),
    ]
    turns = [
        a for step in PLATE_TO_NIS.steps for a in step.actions if isinstance(a, Turn)
    ]
    assert [turn.to for turn in turns] == ["map", "register", "map", "scan"]
    runs = {
        step.key: step.actions[0]
        for step in PLATE_TO_NIS.steps
        if isinstance(step.actions[0], Run)
    }
    # Every calibration is the stand's kept one (D4): the registration objective's into the
    # run document, the map's and the 40x's into their objectives' own; the registration
    # is a dry run's plate-registration (D9).
    assert runs["calibrate-map"].pairs(facts) == ("from_kept=true",)
    assert runs["calibrate-map"].into == "objective-doc"
    assert runs["calibrate-register"].pairs(facts) == ("from_kept=true",)
    assert runs["calibrate-register"].into == "run-doc"
    assert runs["calibrate-scan"].pairs(facts) == ("from_kept=true",)
    assert runs["calibrate-scan"].into == "objective-doc"
    assert runs["register"].in_dry_run == "plate-registration"
    assert [type(a) for a in _step("stand").actions] == [Connect]
    # No Run counts cells as it scans: the map's scan does not, and no other scan is left.
    assert not any(
        action.count_cells
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Run)
    )
    assert len(PLATE_TO_NIS.steps) == 17


def test_the_focus_at_the_scan_objective_drives_to_the_first_well_then_asks() -> None:
    # m5 §30.14 D71: version 6's step and words. The GoTo brings Live over cells in the first
    # well clicked, then the question; no lock (the lock stays the map's), and no check: the
    # answer is the operator's and `calibrate-scan` is the check that follows.
    step = _step("focus-scan")
    goto, ask = step.actions
    assert isinstance(goto, GoTo)
    assert isinstance(ask, Ask)
    assert ask.key == "focus-scan"
    facts = _facts(wells=("B12", "B2"))
    assert ask.request is not None
    assert ask.request(facts) == AskText(
        headline=f"Focus on the cells in B12 at {FORTY_X}",
        steps=(
            "focus up from below to the first sharp plane of cells, with Live and the "
            "Z buttons",
        ),
        why=(
            "The camera check and the shift between the objectives are measured at this "
            "focus."
        ),
    )
    assert ask.text(facts) == ask.request(facts).sentence()
    assert ask.text(facts) == ASK_FOCUS_SCAN.format(well="B12", scan=FORTY_X).sentence()
    assert step.title(facts) == f"The focus at {FORTY_X}"
    assert step.closed(facts) is None
    assert step.closed(_facts(document=_document())) is None
    # With no well clicked the question still reads (the plate's step refuses that earlier).
    assert "the first well clicked" in ask.text(_facts(wells=()))


def test_the_scan_objectives_question_is_one_line_under_the_bound_with_the_ti2_labels() -> (
    None
):
    # FM-205: the timeline keeps one line of RECIPE_TEXT_CHARS, with the Ti2-E's 40x and the
    # plate's widest names; every part is one line, so the card never guesses a step's end.
    ask = _step("focus-scan").actions[1]
    assert isinstance(ask, Ask)
    assert ask.request is not None
    for well in ("C5", "H12"):
        facts = _facts(wells=(well,))
        text = ask.text(facts)
        parts = ask.request(facts)
        assert "\n" not in text
        assert all(
            "\n" not in part for part in (parts.headline, *parts.steps, parts.why)
        )
        assert len(text) <= RECIPE_TEXT_CHARS, (len(text), text)
    # Measured with the widest well (the sentence the strip and the bench show).
    assert len(ask.text(_facts(wells=("H12",)))) == 220


def test_the_first_ask_names_the_same_turns_as_version_9() -> None:
    # FM-14: the operator's first answer confirms every turn the recipe makes. The step that
    # brings the focus back turns nothing, nor does the wells' planes' run (m5 §30.13 D69),
    # so the turns and the first ask are version 8's and 9's.
    turns = [
        a.to for step in PLATE_TO_NIS.steps for a in step.actions if isinstance(a, Turn)
    ]
    assert turns == ["map", "register", "map", "scan"]
    ask = _step("plate-on").actions[0]
    assert isinstance(ask, Ask)
    assert (
        ask.text(_facts())
        == ASK_PLATE_ON.format(
            turns=f"turns to {TEN_X} and later to {FORTY_X}{SHIFT_TURNS}"
        ).sentence()
    )
    assert not any(isinstance(a, Turn) for a in _step("focus-scan").actions)
    assert [type(a) for a in _step("map").actions].count(Turn) == 1


def _cells_document(classes: tuple[str, ...] = ("x", "y")) -> RunDocument:
    found = CellsResult(
        file="cells/0123456789ab.json",
        model=DETECTOR,
        model_sha256="0" * 64,
        classes=classes,
        device="cpu",
        score_threshold=0.1,
        merge_radius_um=5.0,
        frames=4,
        counts={"B2": dict.fromkeys(classes, 1)},
        merged=0,
        seconds_per_frame=None,
    )
    return _document(_record("cells", result=found.model_dump(mode="json")))


def test_objects_runs_dark_objects_with_only_the_recipes_pairs() -> None:
    # m5 §30.12 D51-D53: the detector by its registered name, and neither the profile's
    # suggestion nor a preset's pairs.
    step = _step("objects")
    (run,) = step.actions
    assert isinstance(run, Run)
    assert run.plugin == "cells"
    assert DETECTOR == "dark-objects"
    assert run.pairs(_facts()) == ("detector=dark-objects",)
    assert run.own_pairs_only is True
    assert run.count_cells is False
    # Closed on a usable cells record.
    assert step.closed(_facts()) is not None
    assert step.closed(_facts(document=_cells_document())) is None


def test_fields_runs_low_mag_survey_at_the_scan_objective_with_the_wall_margin_and_the_records_classes() -> (
    None
):
    step = _step("fields")
    (run,) = step.actions
    assert isinstance(run, Run)
    assert run.plugin == "route"
    assert run.own_pairs_only is True
    assert (SELECTOR, WALL_MARGIN_UM) == ("low-mag-survey", 800.0)
    # The labels are the record's classes, never a name the recipe knows (D51).
    assert run.pairs(_facts(document=_cells_document(("x", "y")))) == (
        "selector=low-mag-survey",
        f"objective={FORTY_X}",
        "wall_margin_um=800",
        'labels=["x", "y"]',
    )
    assert run.pairs(_facts(document=_cells_document(("dark-object",))))[-1] == (  # type: ignore[index]
        'labels=["dark-object"]'
    )
    # Closed on a usable route record.
    assert step.closed(_facts()) is not None
    assert step.closed(_facts(document=_document(_record("route")))) is None


def test_export_runs_fields_edit_then_nis_export() -> None:
    # m5 §36 D4: the list nis-export writes is the latest provider of `route`, which
    # fields-edit makes of the proposal and the edits; with no edit, the proposal.
    step = _step("export")
    assert [a.plugin for a in step.actions if isinstance(a, Run)] == [
        "fields-edit",
        "nis-export",
    ]
    assert all(isinstance(a, Run) for a in step.actions)
    assert PLATE_TO_NIS.version == 11


def test_a_failed_fields_edit_reopens_neither_the_fields_nor_the_choice() -> None:
    # The steps close on the proposal: a fields-edit that failed at `export` (edits made on
    # another choice) must not run `route` again over the operator's edits.
    failed = _record(
        "fields-edit", minute=5, status=StageStatus.failed, provides="route"
    )
    document = _document(_record("route", minute=1), failed)
    assert _facts(document=document).unusable("route") is not None
    for key in ("fields", "choice"):
        assert _step(key).closed(_facts(document=document)) is None
        assert _step(key).closed(_facts(document=_document(failed))) is not None


def test_the_choice_step_asks_between_fields_and_export() -> None:
    # m5 §34 D1: the one question of the recipe's end, after the fields and before the list.
    keys = [step.key for step in PLATE_TO_NIS.steps]
    assert keys.index("fields") + 1 == keys.index("choice") == keys.index("export") - 1
    step = _step("choice")
    (ask,) = step.actions
    assert isinstance(ask, Ask)
    assert ask.key == CHOICE_ASK == "choice"
    assert "choice" not in {
        a.key
        for s in PLATE_TO_NIS.steps
        if s is not step
        for a in s.actions
        if isinstance(a, Ask)
    }
    assert ask.text(_facts()) == ASK_CHOICE.format(scan=FORTY_X).sentence()
    assert ask.request is not None
    assert ask.request(_facts()) == AskText(
        headline=f"Check the {FORTY_X} fields on each well",
        steps=(
            "look at the fields drawn on each well",
            "change the band along the wall if needed",
        ),
    )
    # ASCII (FM-20), one line; the button the card closes with is the tool's own (*Save the
    # list for NIS-Elements*, from its state), never typed in the recipe's words.
    assert ask.text(_facts()).isascii()
    assert "\n" not in ask.text(_facts())
    assert "save the list" not in ask.text(_facts())
    # Closed on a usable route record, as the fields step is: a choice that stopped or failed is
    # the latest record, and the list is not exported from it.
    assert step.closed(_facts()) is not None
    assert step.closed(_facts(document=_document(_record("route")))) is None
    failed = _document(_record("route", status=StageStatus.failed))
    assert step.closed(_facts(document=failed)) is not None


def test_fields_pairs_with_a_band_differ_from_the_steps_by_the_band_only() -> None:
    # m5 §34 D4: one function makes the step's pairs and the screen's, so that *Choose again*
    # cannot run the algorithm with anything but the band changed.
    facts = _facts(document=_cells_document(("x", "y")))
    (run,) = _step("fields").actions
    assert isinstance(run, Run)
    step_pairs = run.pairs(facts)
    assert isinstance(step_pairs, tuple)

    default = fields_pairs(facts)
    assert default == step_pairs
    assert "wall_margin_um=800" in default

    again = fields_pairs(facts, wall_margin_um=650.0)
    assert isinstance(again, tuple)
    assert "wall_margin_um=650" in again
    assert [p for p in again if not p.startswith("wall_margin_um=")] == [
        p for p in step_pairs if not p.startswith("wall_margin_um=")
    ]
    # The same refusals, in the same words.
    assert fields_pairs(_facts(), wall_margin_um=650.0) == NO_OBJECTS_FOUND
    assert (
        fields_pairs(
            _facts(document=_cells_document(), scan_objective=None),
            wall_margin_um=650.0,
        )
        == NO_RECIPE_OBJECTIVES
    )
    # A band that is not a whole number of microns is written as it is.
    odd = fields_pairs(facts, wall_margin_um=612.5)
    assert isinstance(odd, tuple)
    assert "wall_margin_um=612.5" in odd


def _counted_document(counts: dict[str, dict[str, int]]) -> RunDocument:
    """A ``done`` cells record whose counts are ``counts``, over the classes ``x`` and ``y``."""
    found = CellsResult(
        file="cells/0123456789ab.json",
        model=DETECTOR,
        model_sha256="0" * 64,
        classes=("x", "y"),
        device="cpu",
        score_threshold=0.1,
        merge_radius_um=5.0,
        frames=4,
        counts=counts,
        merged=0,
        seconds_per_frame=None,
    )
    return _document(_record("cells", result=found.model_dump(mode="json")))


def test_fields_without_a_usable_cells_record_is_refused_in_words() -> None:
    run = _step("fields").actions[0]
    assert isinstance(run, Run)
    # m5 §30.14 D74: *Try again* reads the same record, so the words say what to do instead.
    assert NO_OBJECTS_FOUND == (
        "the objects found on this plate cannot be read: start a new plate, and an expert "
        "looks at the cells record on the bench"
    )
    # No cells record, a failed one, a record with no class.
    assert run.pairs(_facts()) == NO_OBJECTS_FOUND
    failed = _document(_record("cells", status=StageStatus.failed))
    assert run.pairs(_facts(document=failed)) == NO_OBJECTS_FOUND
    assert run.pairs(_facts(document=_cells_document(()))) == NO_OBJECTS_FOUND
    # A record that does not validate is said, never raised (FM-125).
    broken = _document(_record("cells", result={"classes": ["x"]}))
    said = run.pairs(_facts(document=broken))
    assert isinstance(said, str)
    assert said.startswith("cells: result does not validate: ")


def test_fields_without_a_scan_objective_is_refused() -> None:
    run = _step("fields").actions[0]
    assert isinstance(run, Run)
    facts = _facts(document=_cells_document(), scan_objective=None)
    assert run.pairs(facts) == NO_RECIPE_OBJECTIVES


def test_a_plate_with_no_object_is_refused_before_the_route_with_its_wells() -> None:
    # m5 §30.14 D74: a `done` record whose counts are all zero leaves `route` nothing to choose
    # among, and its own refusal would end with *Try again*, which runs it on the same record.
    run = _step("fields").actions[0]
    assert isinstance(run, Run)
    empty = _counted_document({"B2": {"x": 0, "y": 0}, "B3": {"x": 0, "y": 0}})

    said = run.pairs(_facts(document=empty))

    assert said == NO_OBJECT_ON_PLATE.format(map=TEN_X, scan=FORTY_X, wells="B2 and B3")
    assert said == (
        f"no object was found on the {TEN_X} frames of B2 and B3, so no {FORTY_X} field "
        "can be chosen: start a new plate, after checking on the bench that the wells hold "
        "cells and that the map is in focus"
    )
    # *Choose again* builds its pairs with the same function: the same refusal.
    assert fields_pairs(_facts(document=empty), wall_margin_um=650.0) == said
    # One object in one well gives route its pairs.
    one = _counted_document({"B2": {"x": 0, "y": 0}, "B3": {"x": 0, "y": 1}})
    pairs = run.pairs(_facts(document=one))
    assert isinstance(pairs, tuple)
    assert len(pairs) == 4
    # The counts are summed over every well and every class.
    other_class = _counted_document({"B2": {"x": 0, "y": 0}, "B3": {"x": 1, "y": 0}})
    assert isinstance(run.pairs(_facts(document=other_class)), tuple)
    # A record with no well counted at all holds no object either.
    assert run.pairs(_facts(document=_counted_document({}))) == said


def test_the_objects_that_cannot_be_read_never_say_try_again() -> None:
    # D74: no refusal of `fields` sends the operator to a button that reads the same record.
    for text in (NO_OBJECTS_FOUND, NO_OBJECT_ON_PLATE, NO_FIELD_ON_PLATE):
        assert "Try again" not in text
        assert "start a new plate" in text
        assert text.isascii()


def test_a_route_that_failed_says_the_wells_and_keeps_its_words() -> None:
    # D74 item 3: what to do first (m5 §28.8 D13), route's own sentence last, whatever it is.
    # D113: only when route chose no field. D114: the wells named are the counted ones.
    run = _step("fields").actions[0]
    assert isinstance(run, Run)
    assert run.failed_words is not None
    seven = _counted_document({"B2": {"x": 3, "y": 4}})
    route_said = (
        "selector low-mag-survey chose no field in any well (7 x cells found); check its "
        "parameters, or choose another selector"
    )

    said = run.failed_words(_facts(document=seven, run_failure="no-field"), route_said)

    assert said == NO_FIELD_ON_PLATE.format(
        scan=FORTY_X, n=7, map=TEN_X, wells="B2", words=route_said
    )
    assert said.startswith(
        f"no {FORTY_X} field was chosen on this plate (7 objects on "
    )
    assert said.endswith(f"route said: {route_said}")
    # A cells record that cannot be read counts 0 (FM-125), names the wells clicked (D114) and
    # the line still says what to do.
    unread = _document(_record("cells", result={"classes": ["x"]}))
    line = run.failed_words(_facts(document=unread, run_failure="no-field"), route_said)
    assert f"(0 objects on the {TEN_X} frames of B2 and B3)" in line
    assert "start a new plate" in run.failed_words(
        _facts(run_failure="no-field"), route_said
    )
    # D113: any other failure of route is the profile's, the records' or the code's: the plate
    # and its map are kept and the bench is where to look. The full stop of the sentence is
    # dropped before the ``;``.
    assert ROUTE_ON_THE_BENCH == (
        "{words}; the map is kept: on this tool, ask an expert to look at this on the "
        "bench, then press Try again"
    )
    for failure in (None, "plugin-refusal"):
        other = run.failed_words(
            _facts(document=seven, run_failure=failure), f"{route_said}."
        )
        assert other == ROUTE_ON_THE_BENCH.format(words=route_said), failure
        assert "new plate" not in other
    # No other step of the recipe has the hook for its route: only the fields' Run.
    assert [
        (step.key, action.plugin)
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Run) and action.failed_words is not None
    ] == [
        ("calibrate-map", "camera-calibration"),
        ("calibrate-register", "camera-calibration"),
        ("calibrate-scan", "camera-calibration"),
        ("fields", "route"),
    ]


def test_the_three_calibration_steps_say_what_to_do_on_the_tool_when_the_check_fails() -> (
    None
):
    # m5 §30.14 D72: the plugin's sentences end with what an expert does on the bench, and the
    # tool's ended screen has one button.
    plugin_said = (
        f"no camera calibration is kept for nikon-ti2 at {FORTY_X}: an expert runs "
        "camera-calibration there, on a field with cells"
    )
    refusal = _facts(run_failure="plugin-refusal")
    for key in ("calibrate-map", "calibrate-register", "calibrate-scan"):
        (run,) = _step(key).actions
        assert isinstance(run, Run)
        assert run.failed_words is not None, key
        said = run.failed_words(refusal, plugin_said)
        assert said == CHECK_ON_THE_BENCH.format(words=plugin_said), key
        assert said.startswith(plugin_said)
        assert said.endswith("then press Try again")
        assert "on this tool, ask an expert to do that on the bench" in said
    assert CHECK_ON_THE_BENCH == (
        "{words}; on this tool, ask an expert to do that on the bench, then press Try again"
    )
    # A sentence that ends with a full stop does not leave `.;`.
    (run,) = _step("calibrate-scan").actions
    assert isinstance(run, Run)
    assert run.failed_words is not None
    assert run.failed_words(refusal, "move to a field with cells. ").startswith(
        "move to a field with cells; on this tool"
    )


@pytest.mark.parametrize("failure", [None, "no-field"])
def test_the_calibrations_advice_needs_the_plugins_own_refusal(
    failure: RunFailure | None,
) -> None:
    # D112: "ask an expert to do that" points at nothing when the plugin refused nothing: a
    # halted stand says press Resume, a folder not made says so, a camera's fault says its own.
    halted = (
        "Camera calibration failed: the microscope was stopped; press Resume to "
        "continue."
    )
    for key in ("calibrate-map", "calibrate-register", "calibrate-scan"):
        (run,) = _step(key).actions
        assert isinstance(run, Run)
        assert run.failed_words is not None, key
        assert run.failed_words(_facts(run_failure=failure), halted) == halted, key


def _map_scan(focus: tuple[FocusState, ...]) -> dict[str, Any]:
    """A map ``scan`` record's result with one frame of B2 for each focus state."""
    frames = tuple(
        ScanFrame(
            well="B2",
            index=index,
            name=f"B2_{index:03d}",
            file=f"B2_{index:03d}.tif",
            x_um=0.0,
            y_um=0.0,
            z_um=None,
            focus=state,
            pfs_offset=None,
            t_s=float(index),
        )
        for index, state in enumerate(focus)
    )
    return ScanResult(
        folder="scan",
        objective=TEN_X,
        pixel_size_um=1.1,
        matrix_um_per_px=((1.1, 0.0), (0.0, 1.1)),
        image_shape_px=(1200, 1200),
        exposure_ms=10.0,
        frames=frames,
        failed=(),
    ).model_dump(mode="json")


def _empty_plate(*records: StageRecord) -> RunDocument:
    """A document of a ``cells`` record that counts no object in B2 and B3, and ``records``."""
    empty = _counted_document({"B2": {"x": 0, "y": 0}, "B3": {"x": 0, "y": 0}})
    return _document(empty.stages["cells"], *records)


@pytest.mark.parametrize(
    ("focus", "share"),
    [
        pytest.param(("locked", "off", "none"), "", id="none"),
        pytest.param(
            ("unlocked", "locked", "locked"),
            "; 1 of the plate's 3 2-Plan Fluor 10x frames was not read: the autofocus "
            "was not locked on it",
            id="one",
        ),
        pytest.param(
            ("unlocked", "unlocked", "locked"),
            "; 2 of the plate's 3 2-Plan Fluor 10x frames were not read: the autofocus "
            "was not locked on them",
            id="several",
        ),
        pytest.param(
            ("unlocked", "unlocked", "unlocked"),
            "; 3 of the plate's 3 2-Plan Fluor 10x frames were not read: the autofocus "
            "was not locked on them",
            id="all",
        ),
    ],
)
def test_an_empty_plate_says_how_many_frames_were_not_read(
    focus: tuple[FocusState, ...], share: str
) -> None:
    # D114 (FM-154): the cells stage reads no `unlocked` frame, so "no object" is of the others.
    document = _empty_plate(_record("scan", result=_map_scan(focus)))

    said = fields_pairs(_facts(document=document))

    assert said == (
        NO_OBJECT_ON_PLATE.format(map=TEN_X, scan=FORTY_X, wells="B2 and B3") + share
    )


def test_an_empty_plate_adds_nothing_of_a_scan_record_that_cannot_be_read() -> None:
    # FM-125: a record that does not validate says nothing of the frames, and is not raised.
    plain = NO_OBJECT_ON_PLATE.format(map=TEN_X, scan=FORTY_X, wells="B2 and B3")
    broken = _record("scan", result={"frames": [{"focus": "unlocked"}]})
    failed = _record("scan", status=StageStatus.failed)
    for scan in (broken, failed):
        assert fields_pairs(_facts(document=_empty_plate(scan))) == plain
    assert fields_pairs(_facts(document=_empty_plate())) == plain


def test_an_empty_plate_names_the_wells_the_cells_record_counts() -> None:
    # D114: B4 was clicked but no record counts it, so the line does not say it holds nothing.
    # The wells come in the record's order (B3 first here), not sorted.
    clicked = ("B2", "B3", "B4")
    counted = _counted_document({"B3": {"x": 0, "y": 0}, "B2": {"x": 0, "y": 0}})
    assert fields_pairs(_facts(wells=clicked, document=counted)) == (
        NO_OBJECT_ON_PLATE.format(map=TEN_X, scan=FORTY_X, wells="B3 and B2")
    )
    # A record that counts no well names the clicked ones.
    assert fields_pairs(_facts(wells=clicked, document=_counted_document({}))) == (
        NO_OBJECT_ON_PLATE.format(map=TEN_X, scan=FORTY_X, wells="B2, B3 and B4")
    )


def test_wells_are_named_up_to_six() -> None:
    # D74: one line on the screen of a 24-well plate, so past six the first five and a count.
    assert wells_named(("B2",)) == "B2"
    assert wells_named(("B2", "B3")) == "B2 and B3"
    assert wells_named(("B2", "B3", "B4")) == "B2, B3 and B4"
    assert wells_named(("B2", "B3", "B4", "B5", "B6", "B7")) == (
        "B2, B3, B4, B5, B6 and B7"
    )
    assert wells_named(("B2", "B3", "B4", "B5", "B6", "B7", "B8")) == (
        "B2, B3, B4, B5, B6 and 2 more"
    )
    # The click order is kept.
    assert wells_named(("C5", "B2")) == "C5 and B2"
    many = tuple(f"{row}{col}" for row in "ABCDEFGH" for col in range(1, 13))
    assert wells_named(many) == "A1, A2, A3, A4, A5 and 91 more"
    assert wells_named(()) == "the wells clicked"


def test_the_words_of_the_failed_steps_fit_the_timelines_cut_with_the_ti2_labels() -> (
    None
):
    # FM-205: the timeline keeps one line of `RECIPE_TEXT_CHARS`, and cuts a longer one in the
    # middle. The longest of the new words, with seven wells clicked (six named at most) and a
    # plugin's sentence as long as the ones seen, fits whole: what to do first and the
    # plugin's sentence last both survive, and the strip's prefix and title are before them.
    wells = ("B2", "B3", "B4", "B5", "B6", "B7", "B8")
    counted = _counted_document({well: {"x": 99, "y": 99} for well in wells})
    facts = _facts(wells=wells, document=counted, run_failure="no-field")
    refused = (
        NO_OBJECT_ON_PLATE.format(map=TEN_X, scan=FORTY_X, wells=wells_named(wells))
        + "; "
        + PLATE_UNLOCKED_SHARE.format(k=999, n=999, map=TEN_X)
    )
    (fields,) = _step("fields").actions
    assert isinstance(fields, Run)
    assert fields.failed_words is not None
    route_said = (
        "selector low-mag-survey chose no field in any well (198 x cells found); check "
        "its parameters, or choose another selector"
    )
    no_field = fields.failed_words(facts, route_said)
    kept = fields.failed_words(replace(facts, run_failure=None), route_said)
    (calibrate,) = _step("calibrate-scan").actions
    assert isinstance(calibrate, Run)
    assert calibrate.failed_words is not None
    bench = calibrate.failed_words(
        replace(facts, run_failure="plugin-refusal"),
        f"Camera calibration failed: camera-calibration: no camera calibration is kept "
        f"for nikon-ti2 at {FORTY_X}: an expert runs camera-calibration there, on a "
        "field with cells",
    )
    assert bench.endswith("then press Try again")
    title = f"The {FORTY_X} fields and their route"
    for said in (refused, no_field, kept, bench):
        assert "\n" not in said
        assert len(f"{STRIP}stopped at {title}: {said}") < RECIPE_TEXT_CHARS
    assert "B2, B3, B4, B5, B6 and 2 more" in refused
    assert "B2, B3, B4, B5, B6 and 2 more" in no_field


def test_only_the_two_new_runs_take_their_own_pairs_only() -> None:
    # D52: nothing else in the recipe sets the flag.
    own = [
        (step.key, action.plugin)
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Run) and action.own_pairs_only
    ]
    assert own == [("objects", "cells"), ("fields", "route")]
    assert Run("cells").own_pairs_only is False


def test_on_a_stand_registered_at_the_map_the_titles_are_version_fours() -> None:
    # D26: with nothing lower, the register and map objectives are one.
    facts = _facts()
    titles = {step.key: step.title(facts) for step in PLATE_TO_NIS.steps}
    assert titles["register-objective"] == f"{TEN_X} in place"
    assert titles["register"] == f"The plate registered at {TEN_X}"
    assert titles["map"] == f"The focus map at {TEN_X}"


def test_only_calibrate_map_and_the_shift_have_a_skip() -> None:
    skipping = [
        (step.key, action.plugin)
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Run) and action.skip_when is not None
    ]
    # Version 10: a dry run measures no well's plane (m5 §30.13).
    assert skipping == [
        ("calibrate-map", "camera-calibration"),
        ("map", "well-planes"),
        ("shift", "objective-shift"),
    ]


def test_calibrate_map_is_skipped_when_register_is_the_map() -> None:
    step = _step("calibrate-map")
    (run,) = step.actions
    assert isinstance(run, Run)
    assert run.skip_when is not None
    # D32's text, word for word.
    assert SKIP_CALIBRATE_MAP == (
        "the plate is registered at {map}, whose calibration the registration measures"
    )
    assert run.skip_when(_facts()) == (
        f"the plate is registered at {TEN_X}, whose calibration the registration "
        "measures"
    )
    # Closed on nothing to check, whatever the map objective's own document says.
    assert step.closed(_facts(map_calibration_problem="no document")) is None
    # No rerun_unless_closed, as calibrate-scan.
    assert run.rerun_unless_closed is False


def test_calibrate_map_runs_and_closes_on_the_maps_document_when_they_differ() -> None:
    step = _step("calibrate-map")
    (run,) = step.actions
    assert isinstance(run, Run)
    assert run.skip_when is not None
    lower = _facts(register_objective=FOUR_X)
    assert run.skip_when(lower) is None
    assert step.closed(lower) is None
    assert step.closed(replace(lower, map_calibration_problem="no document")) == (
        "no document"
    )
    # The scan objective's problem is not the map's.
    assert step.closed(replace(lower, scan_calibration_problem="other")) is None


MAP_DOC = Path("calibrations") / "position-2.json"
SCAN_DOC = Path("calibrations") / "position-3.json"


def test_the_shift_is_measured_after_calibrate_scan_and_before_the_objects() -> None:
    # m3 §34 D9: both objectives' calibrations are known by then, and the fields are chosen
    # (and the list written) after it.
    keys = [step.key for step in PLATE_TO_NIS.steps]
    assert keys.index("calibrate-scan") + 1 == keys.index("shift")
    assert keys.index("shift") + 1 == keys.index("objects")
    step = _step("shift")
    run, back = step.actions
    assert isinstance(run, Run)
    assert run.plugin == "objective-shift"
    # The record goes into the run document, where nis-export reads it.
    assert run.into == "run-doc"
    # The plugin leaves the stage at its last wall frame (D2): the step drives back to the
    # first well clicked, where the operator focused and the scan starts.
    assert isinstance(back, GoTo)
    assert step.title(_facts()) == f"The shift between {TEN_X} and {FORTY_X}"


def test_the_shift_pairs_give_both_documents_unless_the_plate_is_registered_at_the_map() -> (
    None
):
    run = _step("shift").actions[0]
    assert isinstance(run, Run)
    documents = {
        "map_calibration_document": MAP_DOC,
        "scan_calibration_document": SCAN_DOC,
    }
    head = (f"origin={TEN_X}", f"target={FORTY_X}")
    # Registered at the map: its calibration is the run document's own (D9).
    at_map = _facts(wells=("B2", "B3", "C4"), **documents)
    assert run.pairs(at_map) == (
        *head,
        'wells=["B2", "B3"]',
        "confirm_turns=true",
        f"calibrations={json.dumps([str(SCAN_DOC)])}",
    )
    # Registered lower: the map objective's position document comes first.
    lower = _facts(register_objective=FOUR_X, wells=("B2",), **documents)
    assert run.pairs(lower) == (
        *head,
        'wells=["B2"]',
        "confirm_turns=true",
        f"calibrations={json.dumps([str(MAP_DOC), str(SCAN_DOC)])}",
    )
    # A document whose position is unknown refuses the run, with the problem when known.
    assert run.pairs(_facts(scan_calibration_document=None)) == (
        f"the turret position of {FORTY_X} is not known, so its calibration document "
        "cannot be named: an expert checks the turret's labels"
    )
    assert (
        run.pairs(_facts(scan_calibration_problem="no scan document"))
        == "no scan document"
    )
    assert run.pairs(
        _facts(register_objective=FOUR_X, scan_calibration_document=SCAN_DOC)
    ) == (
        f"the turret position of {TEN_X} is not known, so its calibration document "
        "cannot be named: an expert checks the turret's labels"
    )
    assert run.pairs(_facts(scan_objective=None, **documents)) == NO_RECIPE_OBJECTIVES
    assert run.pairs(_facts(wells=(), **documents)) == NO_WELLS


def test_the_shift_is_skipped_when_the_profile_says_so_and_the_step_closes_without_a_record() -> (
    None
):
    step = _step("shift")
    run = step.actions[0]
    assert isinstance(run, Run)
    assert run.skip_when is not None
    skipped = _facts(measure_objective_shift=False)
    assert SKIP_SHIFT == (
        "the profile's [recipe] measure_objective_shift is false, so the list is not "
        "corrected for the shift between {map} and {scan}"
    )
    assert run.skip_when(skipped) == SKIP_SHIFT.format(map=TEN_X, scan=FORTY_X)
    assert step.closed(skipped) is None
    # Measured: the step runs, and is closed only by a usable record.
    assert run.skip_when(_facts()) is None
    assert step.closed(_facts()) is not None
    measured = _document(_record("objective-shift", result=_shift_result()))
    assert step.closed(_facts(document=measured)) is None
    failed = _document(_record("objective-shift", status=StageStatus.failed))
    assert step.closed(_facts(document=failed)) is not None


def test_the_shift_step_takes_only_a_record_measured_on_the_texture() -> None:
    # m3 §34.10 D24: a record of before #1043 (no `measured_from`), whose value is the walls'
    # fit, and one that does not read as a shift close nothing: the step measures it again.
    step = _step("shift")
    measured = _document(_record("objective-shift", result=_shift_result()))
    assert step.closed(_facts(document=measured)) is None
    # A run on the texture that measured no shift closes too (m5 §30.12 D57): the list is
    # written uncorrected and says so. Refused, each press would turn the turret again.
    none = _document(_record("objective-shift", result=_shift_result(shift=None)))
    assert step.closed(_facts(document=none)) is None
    assert step.actions[0].not_taken(_facts(document=none)) is None
    again = SHIFT_AGAIN.format(words=SHIFT_NOT_ON_TEXTURE)
    assert again == (
        "the shift kept in this run document was not read on the texture both objectives "
        "show, so it is not used; press Try again to measure it again"
    )
    walls = _shift_result(on_texture=False)
    assert "measured_from" not in walls
    for result in (walls, {}):
        document = _document(_record("objective-shift", result=result))
        assert step.closed(_facts(document=document)) == again
    # Skipped, the step closes without reading the record.
    skipped = _facts(
        document=_document(_record("objective-shift", result=walls)),
        measure_objective_shift=False,
    )
    assert step.closed(skipped) is None
    # No record, or one that failed: the document's own words, not the texture's.
    for facts in (
        _facts(),
        _facts(
            document=_document(_record("objective-shift", status=StageStatus.failed))
        ),
    ):
        assert step.closed(facts) == facts.unusable("objective-shift")


def test_the_shift_run_says_why_it_does_not_take_a_kept_record() -> None:
    run = _step("shift").actions[0]
    assert isinstance(run, Run)
    assert run.not_taken is not None
    walls = _document(
        _record("objective-shift", result=_shift_result(on_texture=False))
    )
    assert run.not_taken(_facts(document=walls)) == SHIFT_NOT_ON_TEXTURE
    assert (
        run.not_taken(_facts(document=_document(_record("objective-shift", result={}))))
        == SHIFT_NOT_ON_TEXTURE
    )
    texture = _document(_record("objective-shift", result=_shift_result()))
    failed = _document(_record("objective-shift", status=StageStatus.failed))
    # A texture's record, none, a failed one: nothing to say, the run does what it does.
    for facts in (_facts(document=texture), _facts(), _facts(document=failed)):
        assert run.not_taken(facts) is None
    assert run.not_taken(_facts(document=walls, measure_objective_shift=False)) is None


def test_plate_to_nis_declares_both_objectives_the_holder_and_an_autofocus_that_holds() -> (
    None
):
    # m5 §35 D2: what the recipe reads of a stand, truthfully and in the order the page
    # says it: the registration's holder, the map's engage and the focus map's question.
    assert PLATE_TO_NIS.needs == (
        MAP_OBJECTIVE,
        SCAN_OBJECTIVE,
        HOLDER_CENTRE,
        AUTOFOCUS_HOLDS,
    )
    assert PLATE_TO_NIS.version == 11


SCAN_STEPS = ("scan-objective", "focus-scan", "calibrate-scan")


def test_the_three_steps_at_the_scan_objective_are_skipped_when_the_shift_is_not_measured() -> (
    None
):
    # m5 §35 D8, §30.14 D76: with the shift not measured nothing reads the turn, the focus
    # or the calibration at the scan objective; ``shift`` alone was skipped before.
    skipped = _facts(measure_objective_shift=False)
    words = SKIP_AT_THE_SCAN.format(scan=FORTY_X)
    assert words == (
        f"the profile's [recipe] measure_objective_shift is false, so nothing is "
        f"measured at {FORTY_X}"
    )
    for key in SCAN_STEPS:
        step = _step(key)
        assert step.skip_when is not None, key
        assert step.skip_when(skipped) == words, key
        # Measured, they run.
        assert step.skip_when(_facts()) is None, key
    # No other step is skipped whole: the objects, the fields and the list still run.
    others = [s.key for s in PLATE_TO_NIS.steps if s.skip_when is not None]
    assert others == list(SCAN_STEPS)


def test_the_first_ask_names_no_turn_to_the_scan_objective_when_the_shift_is_not_measured() -> (
    None
):
    # FM-14: the ask names the turns the recipe makes and no more. With the key false the
    # recipe never turns to the scan objective, and says what the time-lapse says, at the map
    # objective and at another one the plate is registered at.
    ask = _step("plate-on").actions[0]
    assert isinstance(ask, Ask)
    at_the_map = _facts(measure_objective_shift=False)
    assert ask.text(at_the_map).endswith(
        f"Going on confirms every turn the recipe makes: it turns to {TEN_X}."
    )
    assert map_turns(at_the_map) == f"turns to {TEN_X}"
    elsewhere = _facts(measure_objective_shift=False, register_objective=FOUR_X)
    assert map_turns(elsewhere) == (
        f"turns to {TEN_X}, to {FOUR_X} to register the plate and back to {TEN_X}"
    )
    assert ask.text(elsewhere).endswith(f"it {map_turns(elsewhere)}.")
    assert FORTY_X not in ask.text(elsewhere)
    # Measured, the ask is as before: the turn to the scan objective and the shift's.
    assert f"later to {FORTY_X}" in ask.text(_facts())


def test_map_turns_back_to_the_map_objective_first() -> None:
    # m5 §28.12 D31: a restart of map after anything left another objective in place turns
    # to the map objective, then goes to the first well and locks.
    step = _step("map")
    turn, goto, engage, planes, plan, scan = step.actions
    assert isinstance(turn, Turn)
    assert turn.to == "map"
    assert isinstance(goto, GoTo)
    assert isinstance(engage, Engage)
    assert isinstance(planes, Run)
    assert planes.plugin == "well-planes"
    assert isinstance(plan, Run)
    assert plan.plugin == "scan-plan"
    assert isinstance(scan, Run)
    assert scan.plugin == "scan"
    # The map-objective step turns to the same role.
    assert _step("map-objective").actions == (Turn("map"),)
    assert _step("register-objective").actions == (Turn("register"),)


def test_map_pairs_use_the_map_objective_never_the_registrations() -> None:
    plan = _step("map").actions[4]
    assert isinstance(plan, Run)
    facts = _facts(register_objective=FOUR_X)
    assert plan.pairs(facts) == ("wells=B2,B3", f"objective={TEN_X}")
    assert plan.pairs(replace(facts, map_objective=None)) == NO_RECIPE_OBJECTIVES


def test_map_pairs_refuse_without_the_map_objectives_document_after_a_registration_elsewhere() -> (
    None
):
    # The facts are read again at every action: the map's scan-plan never falls back to the
    # profile's pixel size and an upright camera (the adversarial review of #846).
    plan = _step("map").actions[4]
    assert isinstance(plan, Run)
    problem = "no calibration document at the map objective"
    facts = _facts(register_objective=FOUR_X, map_calibration_problem=problem)
    assert plan.pairs(facts) == problem
    # Registered at the map objective, the run document's own calibration is the map's.
    at_the_map = replace(facts, register_objective=TEN_X)
    assert plan.pairs(at_the_map) == ("wells=B2,B3", f"objective={TEN_X}")


def test_map_locks_in_the_first_well_then_scans_at_the_map_objective() -> None:
    # m5 §28.10 D20: the lock is the head of the map's own step, after its turn, so that
    # every restart of it (after a STOP, a failed check, a lock lost) drives to the first
    # well and locks there. In the first well, never across a wall (FM-223): goto-well
    # switches the autofocus off before its move, so the engage comes after it.
    step = _step("map")
    _turn, goto, engage, _planes, plan, scan = step.actions
    assert isinstance(goto, GoTo)
    assert isinstance(engage, Engage)
    assert isinstance(plan, Run)
    assert isinstance(scan, Run)
    # Right after the registration, and no step of its own for the lock any more.
    keys = [s.key for s in PLATE_TO_NIS.steps]
    assert keys.index("map") == keys.index("register") + 1
    assert "lock-register" not in keys
    assert not hasattr(plate_to_nis_module, "NO_LOCK")
    assert not hasattr(plate_to_nis_module, "_locked")
    assert plan.plugin == "scan-plan"
    assert plan.pairs(_facts()) == ("wells=B2,B3", f"objective={TEN_X}")
    # The refusals of the fields' own step.
    assert plan.pairs(_facts(map_objective=None)) == NO_RECIPE_OBJECTIVES
    assert plan.pairs(_facts(wells=())) == NO_WELLS
    # Only locked frames make the map (FM-154), each well at its own offset (m5 §30.13
    # D69); it counts no cells.
    assert scan.plugin == "scan"
    assert scan.pairs(_facts(document=_planes_done())) == (
        "autofocus=required",
        'well_offsets={"B2": 0.0, "B3": 150.0}',
    )
    assert scan.count_cells is False
    # A dry run locks nothing (the engage is commanded, the stand reads it off): its map
    # scan walks the fields with the lock if engaged, and keeps no map (D14).
    assert scan.pairs(_facts(dry_run=True)) == ("autofocus=if-engaged",)
    # Only the scan runs again when the step's check refused what it made (D21): the fields
    # are the slot's own, which a record taken already passes.
    assert scan.rerun_unless_closed is True
    assert plan.rerun_unless_closed is False
    # Closed on the kept map.
    assert step.closed(_facts()) is None


def _plane(well: str, offset: float, **more: Any) -> dict[str, Any]:
    return {
        "well": well,
        "source": "reference" if offset == 0.0 else "sweep",
        "z_um": offset / 10.0,
        "pfs_offset": offset,
        **more,
    }


def _planes_done() -> RunDocument:
    return _document(
        _record(
            "well-planes",
            result={
                "objective": TEN_X,
                "reference": "B2",
                "planes": [_plane("B2", 0.0), _plane("B3", 150.0)],
            },
        )
    )


def _planes_asked(
    asked: str,
    *,
    well: str = "H12",
    dz_um: float | None = -30.0,
    edge: str | None = None,
) -> RunDocument:
    checkpoint: dict[str, Any] = {
        "planes": [_plane("C12", 0.0)],
        "asked_well": well,
        "asked": asked,
        "dz_um": dz_um,
        "left_z_um": 0.0,
        "range_um": 30.0,
    }
    if edge is not None:
        checkpoint["edge"] = edge
    record = _record("well-planes", status=StageStatus.failed)
    return _document(record.model_copy(update={"checkpoint": checkpoint}))


def test_the_wells_planes_run_with_the_wells_clicked_and_ask_in_the_well() -> None:
    # m5 §30.13 D69: after the lock in the first well, before the map's fields.
    planes = _step("map").actions[3]
    assert isinstance(planes, Run)
    assert planes.plugin == "well-planes"
    assert planes.pairs(_facts(wells=("C12", "B2", "H12"))) == (
        'wells=["C12", "B2", "H12"]',
    )
    assert planes.pairs(_facts(wells=())) == NO_WELLS
    assert planes.asks is not None
    assert planes.asks.key == "well-plane"
    assert planes.rerun_unless_closed is False
    assert planes.mosaic is False
    # A dry run measures nothing (D69): the step is skipped, the map at one offset.
    assert planes.skip_when is not None
    assert planes.skip_when(_facts()) is None
    assert planes.skip_when(_facts(dry_run=True)) == (
        "a dry run measures nothing, so the wells are mapped at B2's offset"
    )
    assert planes.skip_when(_facts(dry_run=True)) == SKIP_PLANES.format(first="B2")


def test_the_maps_scan_refuses_without_the_wells_planes() -> None:
    scan = _step("map").actions[5]
    assert isinstance(scan, Run)
    assert scan.pairs(_facts()) == PLANES_MISSING
    assert PLANES_MISSING == "the wells' planes were not measured: press Try again"
    asked = _planes_asked("confirm")
    assert scan.pairs(_facts(document=asked)) == PLANES_MISSING


def test_asked_plane_reads_the_failed_records_checkpoint() -> None:
    assert asked_plane(_planes_asked("confirm")) == "H12"
    assert asked_plane(_document()) is None
    assert asked_plane(_planes_done()) is None
    # A STOP between two wells: no question waits.
    between = _planes_asked("confirm")
    record = between.stages["well-planes"]
    assert record.checkpoint is not None
    quiet = {**record.checkpoint, "asked_well": None, "asked": None}
    assert (
        asked_plane(_document(record.model_copy(update={"checkpoint": quiet}))) is None
    )
    # A checkpoint this smc does not read is no question (FM-125).
    broken = {**record.checkpoint, "planes": "not a list"}
    assert (
        asked_plane(_document(record.model_copy(update={"checkpoint": broken}))) is None
    )


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ("flat", "no peak within 30 µm of C12's plane"),
        ("at-edge", "the sharpest plane at the sweep's edge"),
        ("two-peaks", "two planes of cells"),
        ("no-lock", "the autofocus did not lock there"),
        ("off-target", "the lock did not reach the plane it found"),
    ],
)
def test_a_well_with_no_plane_taken_is_asked_by_hand_with_its_why(
    asked: str, why: str
) -> None:
    planes = _step("map").actions[3]
    assert isinstance(planes, Run)
    assert planes.asks is not None
    facts = _facts(wells=("C12", "H12"), document=_planes_asked(asked, dz_um=None))
    assert planes.asks.subject(facts) == "H12"
    assert planes.asks.request is not None
    parts = planes.asks.request(facts, "H12")
    assert parts == AskText(
        headline=f"Focus on the cells in H12 at {TEN_X}",
        steps=("lock the autofocus", "turn the focus knob until the cells are sharp"),
        why=f"smc found no sharp plane of cells in H12 ({why}).",
    )
    assert parts == FOCUS_PLANE_BY_HAND.format(well="H12", map=TEN_X, why=why)
    # The sentence the strip and the bench show is derived from the parts.
    assert planes.asks.text(facts, "H12") == parts.sentence()


def test_a_well_with_a_peak_is_asked_to_confirm_with_its_signed_difference() -> None:
    planes = _step("map").actions[3]
    assert isinstance(planes, Run)
    assert planes.asks is not None
    facts = _facts(wells=("C12", "H12"), document=_planes_asked("confirm"))
    assert planes.asks.request is not None
    parts = planes.asks.request(facts, "H12")
    assert parts == AskText(
        headline=f"Check the focus in H12 at {TEN_X}",
        steps=(
            "look at the cells with Live",
            "if they are not sharp, lock the autofocus and turn the focus knob until "
            "they are",
        ),
        why=f"smc focused H12 at {TEN_X}, -30.0 µm from C12's plane.",
    )
    assert planes.asks.text(facts, "H12") == parts.sentence()
    up = _facts(wells=("C12", "H12"), document=_planes_asked("confirm", dz_um=4.04))
    assert "+4.0 µm from C12's plane" in planes.asks.request(up, "H12").why
    # A well at the first one's plane, read a few nm below it, is not "-0.0 µm" away: the
    # demo-sample walk asked exactly that before the sign was dropped from a zero.
    level = _facts(
        wells=("C12", "H12"), document=_planes_asked("confirm", dz_um=-0.004)
    )
    assert ", +0.0 µm from C12's plane" in planes.asks.request(level, "H12").why


def test_each_sentence_is_at_most_600_characters_with_the_widest_facts() -> None:
    # FM-205: the timeline keeps one line of RECIPE_TEXT_CHARS, cut by the writer; a question
    # is written whole under it, with the Ti2-E's labels, the widest wells and the worst
    # difference. The strip is not counted: the card has no strip, and the bound is the text's.
    planes = _step("map").actions[3]
    assert isinstance(planes, Run)
    assert planes.asks is not None
    lengths = {}
    for asked in ("confirm", "flat", "at-edge", "two-peaks", "no-lock", "off-target"):
        facts = _facts(wells=("C12", "H12"), document=_planes_asked(asked))
        text = planes.asks.text(facts, "H12")
        assert "\n" not in text
        lengths[asked] = len(text)
    # m5 §30.13.8 D96: at its edge with each side; D91: the first well's question.
    for side in ("up", "down"):
        facts = _facts(
            wells=("C12", "H12"), document=_planes_asked("at-edge", edge=side)
        )
        lengths[f"at-edge {side}"] = len(planes.asks.text(facts, "H12"))
    again = _facts(wells=("H12", "C12"), document=_planes_refocus("H12"))
    lengths["focus again"] = len(planes.asks.text(again, "H12"))
    assert all(length <= RECIPE_TEXT_CHARS for length in lengths.values()), lengths
    # Measured, so that a longer word is seen here first.
    assert max(lengths.values()) == 218, lengths
    assert len(Z_MOVED_UNLOCKED.format(well="H12")) <= RECIPE_TEXT_CHARS


def _planes_refocus(first: str) -> RunDocument:
    """``well-planes`` asking in the first well after a focus again (m5 §30.13.8 D91)."""
    checkpoint = {
        "planes": [_plane(first, 0.0)],
        "asked_well": first,
        "left_z_um": 0.0,
        "range_um": 30.0,
        "refocus": True,
    }
    record = _record("well-planes", status=StageStatus.failed)
    return _document(record.model_copy(update={"checkpoint": checkpoint}))


def _planes_asks() -> AskFor:
    planes = _step("map").actions[3]
    assert isinstance(planes, Run)
    assert planes.asks is not None
    return planes.asks


def test_the_first_wells_question_asks_to_turn_the_knob_there() -> None:
    asks = _planes_asks()
    facts = _facts(wells=("B2", "B3"), document=_planes_refocus("B2"))
    assert asks.subject(facts) == "B2"
    assert asks.request is not None
    assert asks.request(facts, "B2") == ASK_FOCUS_AGAIN.format(first="B2", map=TEN_X)
    assert asks.request(facts, "B2") == AskText(
        headline=f"Focus on the cells in B2 again, at {TEN_X}",
        steps=(
            "lock the autofocus if it is not locked",
            "turn the focus knob until the cells are sharp",
        ),
        why="smc then measures the other wells again from this focus.",
    )
    assert asks.text(facts, "B2") == asks.request(facts, "B2").sentence()
    # The questions start again from the first well, and the press adds refocus_first.
    assert asks.restart is not None
    assert asks.restart(facts) == "B2"
    assert asks.restart(_facts(wells=())) is None
    assert asks.restart_pairs == REFOCUS_PAIRS == ("refocus_first=true",)


def test_the_first_wells_question_refuses_an_answer_without_a_lock() -> None:
    asks = _planes_asks()
    assert asks.refuse_when is not None
    unlocked = _facts(autofocus_can_engage=True, autofocus_locked=False)
    # D92 reads the operator's own lock with no engage: D86's words, before the stamp.
    assert asks.refuse_when(unlocked, "B2") == (
        f"the autofocus does not read locked: lock the autofocus on the cells in B2 at "
        f"{TEN_X}, then go on; smc locks it again only where you locked it"
    )
    locked = _facts(autofocus_can_engage=True, autofocus_locked=True)
    assert asks.refuse_when(locked, "B2") is None
    # Bound to the subject, the Ask the next click answers refuses as an Ask does.
    bound = asked_for(asks, "B2").refuse_when
    assert bound is not None
    assert bound(unlocked) is not None
    assert bound(locked) is None


def test_another_wells_question_refuses_only_a_lock_at_the_floor() -> None:
    # D64 decides on resume, as before, but for a lock at the offset's floor (m5 §28.13.5): the
    # map's scan engages B3 at its own offset, and from the floor it would take a first lock.
    asks = _planes_asks()
    assert asks.refuse_when is not None
    unlocked = _facts(autofocus_can_engage=True, autofocus_locked=False)
    unread = _facts(autofocus_can_engage=True, autofocus_locked=None)
    locked = _facts(autofocus_can_engage=True, autofocus_locked=True)
    for taken in (unlocked, unread, locked, _facts(connected=False)):
        assert asks.refuse_when(taken, "B3") is None
    at_floor = replace(locked, autofocus_at_floor=True)
    # The well asked, B3, and not the first well clicked, B2.
    assert asks.refuse_when(at_floor, "B3") == (
        "the autofocus is locked at its lowest offset, where smc never locks again: turn "
        f"the focus knob until the cells in B3 are sharp at {TEN_X}, then go on"
    )
    assert asks.refuse_when(replace(at_floor, dry_run=True), "B3") is None
    bound = asked_for(asks, "B3").refuse_when
    assert bound is not None
    assert bound(unlocked) is None
    assert bound(at_floor) == FOCUS_AT_THE_FLOOR.format(well="B3", map=TEN_X)


def test_at_edge_says_higher_up_or_lower_down() -> None:
    asks = _planes_asks()
    for side, words in (
        ("up", "the cells are likely higher up"),
        ("down", "the cells are likely lower down"),
    ):
        facts = _facts(
            wells=("C12", "H12"), document=_planes_asked("at-edge", edge=side)
        )
        assert asks.request is not None
        assert asks.request(facts, "H12") == FOCUS_PLANE_BY_HAND.format(
            well="H12", map=TEN_X, why=words
        )
        assert f"({words})" in asks.text(facts, "H12")
    # A checkpoint written before #1046 has no side: the old words.
    old = _facts(wells=("C12", "H12"), document=_planes_asked("at-edge"))
    assert "the sharpest plane at the sweep's edge" in asks.text(old, "H12")


def test_only_the_register_calibration_the_map_scan_and_the_shift_rerun_unless_closed() -> (
    None
):
    # m5 §28.10 D21 and m3 §34.10 D24: exactly three Runs. The objects and the fields are not
    # flagged: a record that does not close its step is the operator's Try again, never a
    # silent second run.
    flagged = [
        (step.key, action.plugin)
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Run) and action.rerun_unless_closed
    ]
    assert flagged == [
        ("calibrate-register", "camera-calibration"),
        ("map", "scan"),
        ("shift", "objective-shift"),
    ]
    calibration = _step("calibrate-register").actions[0]
    assert calibration.pairs(_facts()) == ("from_kept=true",)
    assert calibration.into == "run-doc"


def test_only_the_maps_scan_builds_the_mosaic() -> None:
    # m5 §30.11 D37: the one Run with ``mosaic=True`` is the map's scan. Every other Run
    # draws none: a mosaic is a view of the 10x scan the operator picks the wells from, and
    # a second one costs memory.
    drawing = [
        (step.key, action.plugin)
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Run) and action.mosaic
    ]
    assert drawing == [("map", "scan")]
    assert Run("scan").mosaic is False


def test_a_map_problem_ends_with_what_the_next_click_does() -> None:
    # m5 §28.10 D22: the problem without its final full stop, then MAP_AGAIN for the first
    # well clicked.
    # The click is the operator's tool's button on the ended screen, *Try again* (m5 §30 D7).
    assert MAP_AGAIN == (
        "press Try again to lock the autofocus in {well} and scan the wells again"
    )
    step = _step("map")
    assert step.closed(_facts(focus_map_problem=FOCUS_MAP_NONE)) == (
        "No focus map kept yet: scan the wells with the autofocus locked first; the "
        "page keeps that scan as the map; press Try again to lock the autofocus in "
        "B2 and scan the wells again"
    )
    assert step.closed(_facts(focus_map_problem="no map")) == (
        "no map; press Try again to lock the autofocus in B2 and scan the wells again"
    )
    # With no well clicked, the words the other texts use for it.
    assert step.closed(_facts(wells=(), focus_map_problem="no map")) == (
        "no map; press Try again to lock the autofocus in the first well clicked "
        "and scan the wells again"
    )


def test_a_dry_run_map_closes_on_the_scan() -> None:
    # A dry run's scan writes no frame and keeps no map (D14): its step is closed when the
    # scan is usable, whatever the kept map's problem, and says nothing of a next click.
    step = _step("map")
    assert step.closed(_facts(dry_run=True, focus_map_problem="no map")) == (
        "the run document has no scan; smc run --list shows which plugin provides it"
    )
    scanned = _document(_record("scan").model_copy(update={"dry_run": True}))
    assert step.closed(_facts(dry_run=True, document=scanned)) is None
    assert (
        step.closed(_facts(dry_run=True, document=scanned, focus_map_problem="no map"))
        is None
    )


def test_the_map_failure_fits_the_timelines_cut_with_the_ti2_labels() -> None:
    # m5 §28.10 D22: every text the map's check can end with, at the Ti2-E's labels, fits the
    # timeline's cut (RECIPE_TEXT_CHARS), so that the next click's words are never cut off.
    file = "run.focus-map.json"
    problems = [
        FOCUS_MAP_NONE,
        MAP_NO_LOCKED_FRAME.format(register=TEN_X),
        MAP_NOT_COPIED.format(register=TEN_X, file=file),
        f"the kept focus map {file} was scanned at {FORTY_X}, not at {TEN_X}",
    ]
    step = _step("map")
    texts = [
        step.closed(_facts(wells=("B12",), focus_map_problem=problem))
        for problem in problems
    ]
    lengths = [len(text) for text in texts if text is not None]
    assert len(lengths) == len(problems)
    for text in texts:
        assert text is not None
        assert "\n" not in text
        assert text.endswith("in B12 and scan the wells again")
    assert max(lengths) <= RECIPE_TEXT_CHARS
    # m5 §28.10.2 D22 measured 189 at most, with the words of *Run the recipe*; *Try again*
    # (m5 §30 D7) is five characters shorter.
    assert max(lengths) == 184, lengths


def _focus_map(asked: str | None) -> dict[str, Any]:
    """A scan checkpoint's ``focus_map`` that names ``asked`` (m3 §21.12.8 D24)."""
    use: dict[str, Any] = {
        "run_doc": "run-10x.json",
        "scan_attempt": "m1",
        "measured": "2026-12-04T09:40:05+00:00",
        "start_anchor_um": -2.0,
        "anchors": [],
        "start_well": "B2",
    }
    if asked is not None:
        use["asked_well"] = asked
    return use


def _scan_record(status: StageStatus, checkpoint: dict[str, Any] | None) -> RunDocument:
    record = _record("scan", status=status).model_copy(
        update={"checkpoint": checkpoint}
    )
    return _document(record)


def test_version_7_runs_ask_nothing_after_a_failure() -> None:
    # m5 §28.9 D16: version 6's 40x scan asked for the well its checkpoint named; version 7
    # scans nothing at the 40x, so no Run of the recipe asks (m5 §30.12 D50). Version 10's
    # well-planes is the one that asks, for the well its own checkpoint names (m5 §30.13).
    runs = [
        (step.key, action.plugin, action.asks)
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Run)
    ]
    assert runs
    asking = [(key, plugin) for key, plugin, asks in runs if asks is not None]
    assert asking == [("map", "well-planes")]


def _checkpoint(asked: str | None) -> dict[str, Any]:
    return {
        "token": "0123456789ab",
        "wells_done": [],
        "frames": [],
        "failed": [],
        "focus_map": _focus_map(asked),
    }


def test_asked_well_reads_only_a_failed_scans_checkpoint() -> None:
    assert asked_well(_scan_record(StageStatus.failed, _checkpoint("B3"))) == "B3"
    # Not failed: a stopped or a done scan asks nothing.
    assert asked_well(_scan_record(StageStatus.stopped, _checkpoint("B3"))) is None
    assert asked_well(_scan_record(StageStatus.done, _checkpoint("B3"))) is None
    # A failure with no checkpoint, or one that names no well.
    assert asked_well(_scan_record(StageStatus.failed, None)) is None
    assert asked_well(_scan_record(StageStatus.failed, _checkpoint(None))) is None
    # A checkpoint this smc does not read is no question (a key it does not know, no map).
    unread = _checkpoint("B3")
    unread["focus_map"]["bogus"] = 1
    assert asked_well(_scan_record(StageStatus.failed, unread)) is None
    no_map = {**_checkpoint("B3"), "focus_map": None}
    assert asked_well(_scan_record(StageStatus.failed, no_map)) is None
    assert asked_well(RunDocument(created_utc=T0)) is None


def test_the_left_out_question_says_what_to_do_and_why_in_its_parts() -> None:
    # m5 §28.9 D18's words in the parts of m5 §30.15 D101: what to do is the headline and the
    # step, why smc asks is the why; FM-205's bound is the sentence's.
    assert (
        AskTemplate(
            "Focus on the cells in {well} at {scan}",
            (
                "focus up from below to the first sharp plane of cells, with Live and the Z "
                "buttons",
            ),
            "smc did not find the cells in {well}.",
        )
        == ASK_FOCUS_LEFT_OUT
    )
    for well in ("C5", "C12"):
        parts = ASK_FOCUS_LEFT_OUT.format(well=well, scan=FORTY_X)
        assert parts.headline == f"Focus on the cells in {well} at {FORTY_X}"
        assert parts.why == f"smc did not find the cells in {well}."
        text = parts.sentence()
        assert "\n" not in text
        assert len(text) <= RECIPE_TEXT_CHARS, (len(text), text)
        # "then go on" is the card's closing line now, not a part of the question.
        assert "go on" not in text
    # Measured, so that a longer word is seen here first.
    assert len(ASK_FOCUS_LEFT_OUT.format(well="C5", scan=FORTY_X).sentence()) == 171


def test_registration_refs_are_the_clicked_wells_at_the_holders_estimate() -> None:
    # What a dry run's plate-registration gets (m3 §33.7): a real run's registration
    # chooses its own wells.
    facts = _facts(holder_centre_um=(400.0, -325.0), orientation="turned-180")
    plan = holder_estimate("96-well", (400.0, -325.0), "turned-180", mirrored=False)

    refs = registration_refs(facts)

    assert not isinstance(refs, str)
    assert [ref.well for ref in refs] == ["B2", "B3"]
    for ref in refs:
        assert (ref.x_um, ref.y_um) == well_geometry(plan, ref.well).center_um


def test_the_recipe_estimate_on_a_mirrored_stand_lays_row_b_toward_plus_y() -> None:
    # m3 §35 D8: a stand whose rows run toward +Y (the Zeiss) places the dry run's references
    # with its own layout. Written out, not from holder_estimate: the 96-well grid centred at
    # (400, -325), A1 5.5 columns toward -X and 3.5 rows toward -Y of it, rows toward +Y.
    facts = _facts(holder_centre_um=(400.0, -325.0), wells=("A2", "B2"), mirrored=True)

    refs = registration_refs(facts)

    assert not isinstance(refs, str)
    centres = {ref.well: (ref.x_um, ref.y_um) for ref in refs}
    a1 = (400.0 - 5.5 * 9000.0, -325.0 - 3.5 * 9000.0)
    assert centres["A2"] == pytest.approx((a1[0] + 9000.0, a1[1]))
    assert centres["B2"] == pytest.approx((a1[0] + 9000.0, a1[1] + 9000.0))
    # The same clicks on a stand that is not mirrored keep row B toward -Y.
    plain = registration_refs(
        _facts(holder_centre_um=(400.0, -325.0), wells=("A2", "B2"))
    )
    assert not isinstance(plain, str)
    plain_centres = {ref.well: (ref.x_um, ref.y_um) for ref in plain}
    assert plain_centres["B2"][1] - plain_centres["A2"][1] == pytest.approx(-9000.0)


def test_the_registration_in_a_real_run_asks_for_no_refs() -> None:
    # The wells of the registration are smc's (m5 §28.2 D3, m3 §33): the wells clicked are
    # the wells scanned, so the pairs name the plate and how it lies and nothing else.
    facts = _facts(wells=("B2", "B3"), holder_centre_um=(400.0, -325.0))

    pairs = _step("register").actions[0].pairs(facts)

    assert pairs == ("plate=96-well", "orientation=not-turned")
    turned = _facts(orientation="turned-180", wells=("D5",), reachable_corners=())
    assert _step("register").actions[0].pairs(turned) == (
        "plate=96-well",
        "orientation=turned-180",
    )
    # No click is needed to register: the scan's step is the one that asks for wells.
    nothing_clicked = _facts(wells=())
    assert _step("register").actions[0].pairs(nothing_clicked) == (
        "plate=96-well",
        "orientation=not-turned",
    )


def test_the_registration_in_a_dry_run_keeps_the_clicked_wells_as_refs() -> None:
    # A dry run measures nothing: plate-registration runs instead, with the references the
    # page always gave it, at the holder's estimates (D9).
    facts = _facts(
        dry_run=True, holder_centre_um=(400.0, -325.0), orientation="turned-180"
    )
    plan = holder_estimate("96-well", (400.0, -325.0), "turned-180", mirrored=False)
    expected = [
        {"well": well, "x_um": x, "y_um": y}
        for well, (x, y) in (
            (well, well_geometry(plan, well).center_um) for well in ("B2", "B3")
        )
    ]

    pairs = _step("register").actions[0].pairs(facts)

    # The pairs are the page's: plate, refs then orientation, the refs dumped as JSON.
    assert pairs == (
        "plate=96-well",
        f"refs={json.dumps(expected)}",
        "orientation=turned-180",
    )
    assert _step("register").actions[0].in_dry_run == "plate-registration"


def test_the_registration_refuses_without_a_holder_or_a_plate_in_both_runs() -> None:
    for dry_run in (False, True):
        register = _step("register").actions[0]
        # The holder first, then the plate; the dry run's wells last.
        assert register.pairs(_facts(dry_run=dry_run, holder_centre_um=None)) == (
            NO_HOLDER
        )
        assert register.pairs(_facts(dry_run=dry_run, plate=None)) == NO_PLATE
        assert (
            register.pairs(_facts(dry_run=dry_run, holder_centre_um=None, plate=None))
            == NO_HOLDER
        )
    assert (
        _step("register").actions[0].pairs(_facts(dry_run=True, wells=())) == NO_WELLS
    )


def test_one_clicked_well_gets_the_farthest_reachable_corner() -> None:
    plan = holder_estimate("96-well", (0.0, 0.0), "not-turned", mirrored=False)
    facts = _facts(wells=("b2",), reachable_corners=("B2", "A12", "H1", "A1"))

    refs = registration_refs(facts)

    assert not isinstance(refs, str)
    centre = well_geometry(plan, "B2").center_um
    distances = {
        name: math.dist(centre, well_geometry(plan, name).center_um)
        for name in ("A12", "H1", "A1")
    }
    farthest = max(distances, key=lambda name: distances[name])
    assert farthest == "A12"
    assert [ref.well for ref in refs] == ["B2", "A12"]
    # Ties go to the first listed; the clicked well itself is never its own second reference.
    tied = registration_refs(_facts(wells=("B6",), reachable_corners=("A1", "A11")))
    assert not isinstance(tied, str)
    b6 = well_geometry(plan, "B6").center_um
    assert math.dist(b6, well_geometry(plan, "A1").center_um) == pytest.approx(
        math.dist(b6, well_geometry(plan, "A11").center_um)
    )
    assert [ref.well for ref in tied] == ["B6", "A1"]
    alone = registration_refs(_facts(wells=("A1",), reachable_corners=("A1",)))
    assert not isinstance(alone, str)
    assert [ref.well for ref in alone] == ["A1"]


def test_seven_clicked_wells_give_six_refs() -> None:
    wells = ("B2", "B3", "B4", "B5", "B6", "B7", "B8")

    refs = registration_refs(_facts(wells=wells))

    assert not isinstance(refs, str)
    assert [ref.well for ref in refs] == list(wells[:6])


def test_the_wells_keep_the_order_they_were_clicked_in() -> None:
    # Not sorted (FM-204): the first six clicked are the references, and the first one is
    # the well the asks and the drive name; the fields are laid out in the same order.
    wells = ("D5", "B3", "H12", "A1", "C7", "B2", "E6")
    facts = _facts(wells=wells)

    refs = registration_refs(facts)

    assert not isinstance(refs, str)
    assert [ref.well for ref in refs] == ["D5", "B3", "H12", "A1", "C7", "B2"]
    assert _step("map").actions[4].pairs(facts) == (
        "wells=D5,B3,H12,A1,C7,B2,E6",
        f"objective={TEN_X}",
    )
    # The wells' planes are measured in the same order: D5 is the reference (m5 §30.13).
    assert _step("map").actions[3].pairs(facts) == (
        'wells=["D5", "B3", "H12", "A1", "C7", "B2", "E6"]',
    )
    assert "in D5 at" in _step("focus-map").actions[1].text(facts)


def test_no_holder_refuses_the_registration_with_the_expert() -> None:
    assert registration_refs(_facts(holder_centre_um=None)) == NO_HOLDER
    assert "an expert registers the plate on the bench" in NO_HOLDER
    assert registration_refs(_facts(plate=None)) == NO_PLATE
    assert registration_refs(_facts(wells=())) == NO_WELLS
    # A refusal is the Run's refusal, with its text.
    assert (
        _step("register").actions[0].pairs(_facts(holder_centre_um=None)) == NO_HOLDER
    )
    # A well useq does not know is a text, never an exception.
    found = registration_refs(_facts(wells=("Z99",)))
    assert isinstance(found, str)
    assert "Z99" in found


def test_each_step_closes_on_its_check() -> None:
    ok = _facts()
    closed = {step.key: step.closed for step in PLATE_TO_NIS.steps}

    # 1. The stand: connected, the map and scan objectives named and on the turret.
    assert closed["stand"](ok) is None
    assert closed["stand"](_facts(connected=False)) == (
        "the stand is not connected: press Connect"
    )
    assert closed["stand"](_facts(map_objective=None, scan_objective=None)) == (
        NO_RECIPE_OBJECTIVES
    )
    assert closed["stand"](_facts(objective_labels=(TEN_X,))) == (
        f"the turret has no {FORTY_X!r}: an expert corrects [recipe] in the profile"
    )
    # The registration objective too, when it is another (an override the turret lacks).
    assert closed["stand"](_facts(register_objective=FOUR_X)) is None
    assert closed["stand"](
        _facts(register_objective="2.5x", objective_labels=(TEN_X, FORTY_X))
    ) == ("the turret has no '2.5x': an expert corrects [recipe] in the profile")
    # 2. The plate and the wells.
    assert closed["plate-on"](ok) is None
    assert closed["plate-on"](_facts(plate=None)) == NO_PLATE
    assert closed["plate-on"](_facts(wells=())) == NO_WELLS
    # 3 and 8. The turret reads the objective; a dry run says it turns nothing.
    assert closed["register-objective"](ok) is None
    assert closed["scan-objective"](_facts(objective=FORTY_X)) is None
    assert closed["scan-objective"](ok) == (
        f"the turret reads {TEN_X}, not {FORTY_X}: turn it again"
    )
    assert closed["scan-objective"](_facts(dry_run=True)) == (
        f"a dry run turns no turret: {TEN_X} is in place, not {FORTY_X}, so the steps "
        f"from here need the stand"
    )
    assert closed["map-objective"](ok) is None
    assert closed["map-objective"](_facts(objective=FOUR_X)) == (
        f"the turret reads {FOUR_X}, not {TEN_X}: turn it again"
    )
    assert closed["register-objective"](_facts(register_objective=FOUR_X)) == (
        f"the turret reads {TEN_X}, not {FOUR_X}: turn it again"
    )
    # The focus is the operator's: always closed.
    assert closed["focus-map"](ok) is None
    assert closed["focus-scan"](ok) is None
    # 5. The run document's calibration, usable and of the registration objective.
    assert closed["calibrate-register"](ok) == (
        "the run document has no camera-calibration; smc run --list shows which plugin "
        "provides it"
    )
    at_ten = _document(_record("camera-calibration", result=_calibration(TEN_X)))
    at_forty = _document(_record("camera-calibration", result=_calibration(FORTY_X)))
    assert closed["calibrate-register"](_facts(document=at_ten)) is None
    assert closed["calibrate-register"](_facts(document=at_forty)) == (
        f"the camera calibration is of {FORTY_X}, not {TEN_X}"
    )
    # It compares with the chosen registration objective, not the map's (FM-236).
    assert closed["calibrate-register"](
        _facts(document=at_ten, register_objective=FOUR_X)
    ) == (f"the camera calibration is of {TEN_X}, not {FOUR_X}")
    elsewhere = _document(
        _record("camera-calibration", result=_calibration(TEN_X), profile="demo")
    )
    assert closed["calibrate-register"](_facts(document=elsewhere)) == (
        "camera-calibration was run on demo, this is nikon-ti2; run camera-calibration "
        "again on this profile"
    )
    # 6. The plate slot, whoever provides it.
    assert closed["register"](ok) is not None
    walls = _document(_record("plate-walls", provides="plate"))
    assert closed["register"](_facts(document=walls)) is None
    # 10. The scan objective's own document.
    assert closed["calibrate-scan"](ok) is None
    assert closed["calibrate-scan"](_facts(scan_calibration_problem="none")) == "none"
    # 13 to 15. Their slots.
    assert closed["objects"](_facts(document=_document(_record("cells")))) is None
    assert closed["objects"](ok) == (
        "the run document has no cells; smc run --list shows which plugin provides it"
    )
    assert closed["fields"](_facts(document=_document(_record("route")))) is None
    assert closed["fields"](ok) is not None
    assert closed["export"](_facts(document=_document(_record("nis-export")))) is None
    assert closed["export"](ok) is not None


def test_each_check_says_what_it_could_not_read() -> None:
    closed = {step.key: step.closed for step in PLATE_TO_NIS.steps}
    # A turret whose labels could not be read, and one that has neither objective.
    assert closed["stand"](_facts(objective_labels=())) == (
        "the turret's labels could not be read: an expert checks the stand"
    )
    assert closed["stand"](_facts(objective_labels=("4x",))) == (
        f"the turret has no {TEN_X!r} and no {FORTY_X!r}: an expert corrects [recipe] "
        "in the profile"
    )
    # No objective read: the turret is said to read none, not a label it does not read.
    assert closed["register-objective"](_facts(objective=None)) == (
        f"the turret reads no objective, not {TEN_X}: turn it again"
    )
    assert closed["register-objective"](_facts(register_objective=None)) == (
        NO_RECIPE_OBJECTIVES
    )
    # A calibration result that does not validate is said, never raised (FM-125).
    broken = _document(_record("camera-calibration", result={"objective": TEN_X}))
    found = closed["calibrate-register"](_facts(document=broken))
    assert found is not None
    assert found.startswith("camera-calibration: result does not validate: ")
    # The fields need the scan objective (the wells are the map's, in the record).
    fields = _step("fields").actions[0]
    assert fields.pairs(_facts(scan_objective=None)) == NO_RECIPE_OBJECTIVES


def test_the_asks_are_written_in_parts_at_the_ti2_labels() -> None:
    # m5 §30.15 D100, D101: each ask of the recipe carries its parts, and its sentence (the
    # strip's and the timeline's) is derived from them, under FM-205's bound.
    facts = _facts(wells=("B12",))
    asks = {
        action.key: action
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Ask)
    }
    parts = {key: ask.request(facts) for key, ask in asks.items() if ask.request}
    assert set(parts) == set(asks) == {"plate-on", "focus-map", "focus-scan", "choice"}

    assert parts == {
        "plate-on": ASK_PLATE_ON.format(
            turns=f"turns to {TEN_X} and later to {FORTY_X}{SHIFT_TURNS}"
        ),
        "focus-map": ASK_FOCUS_MAP.format(well="B12", map=TEN_X),
        "focus-scan": ASK_FOCUS_SCAN.format(well="B12", scan=FORTY_X),
        "choice": ASK_CHOICE.format(scan=FORTY_X),
    }
    assert parts["choice"] == AskText(
        headline=f"Check the {FORTY_X} fields on each well",
        steps=(
            "look at the fields drawn on each well",
            "change the band along the wall if needed",
        ),
    )
    assert parts["plate-on"].headline == "Put the plate on the stage"
    assert parts["plate-on"].steps == (
        "choose the plate in the list",
        "put it on the stage with A1 at the back left",
        "click the wells to scan on the map",
    )
    assert parts["plate-on"].why == (
        f"Going on confirms every turn the recipe makes: it turns to {TEN_X} and later "
        f"to {FORTY_X}{SHIFT_TURNS}."
    )
    # m5 §28.8.2 D12 with m5 §30.15 D101's words: the lock at the 10x, and the tool's one
    # button ends Live itself, so no ask tells the operator to. Versions 7 and 8 asked for
    # no 40x focus; version 9 asks for it again, before the check and the shift that run
    # there (m5 §30.14 D71), with no lock: that is the map's alone.
    assert parts["focus-scan"] == AskText(
        headline=f"Focus on the cells in B12 at {FORTY_X}",
        steps=(
            "focus up from below to the first sharp plane of cells, with Live and the Z "
            "buttons",
        ),
        why="The camera check and the shift between the objectives are measured at this "
        "focus.",
    )
    assert parts["focus-map"] == AskText(
        headline=f"Focus on the cells in B12 at {TEN_X}",
        steps=(
            "find the cells with Live and the Z buttons",
            "lock the autofocus there",
        ),
        why="smc locks the autofocus again only where you lock it now.",
    )
    for key, ask in asks.items():
        text = ask.text(facts)
        assert text == parts[key].sentence()
        assert "\n" not in text
        # The first ask names every turn (FM-14), so at the Ti2-E's labels it is the longest
        # (D31's words, m3 §34 D9's clause).
        assert len(text) <= RECIPE_TEXT_CHARS, (len(text), text)
        # The bench has no button of that name any more (m5 §30 D7), and the card's last
        # line says what to press, so no part does.
        assert "Run the recipe" not in text
        assert "end Live" not in text
        assert "then go on" not in text


# --- focus-map refuses an answer without the operator's lock (m5 §28.13 D86, #1045) ------


def _focus_map_ask() -> Ask:
    ask = _step("focus-map").actions[1]
    assert isinstance(ask, Ask)
    assert ask.refuse_when is not None
    return ask


def _refusal(**overrides: Any) -> str | None:
    refuse_when = _focus_map_ask().refuse_when
    assert refuse_when is not None
    defaults: dict[str, Any] = {"autofocus_can_engage": True, "autofocus_locked": True}
    return refuse_when(_facts(**{**defaults, **overrides}))


def test_focus_map_refuses_an_answer_while_the_autofocus_does_not_read_locked() -> None:
    assert _refusal(autofocus_locked=False) == (
        f"the autofocus does not read locked: lock the autofocus on the cells in B2 at "
        f"{TEN_X}, then go on; smc locks it again only where you locked it"
    )


def test_focus_map_says_a_lock_that_could_not_be_read() -> None:
    # FM-19, FM-155: a read that failed is not "does not read locked".
    assert _refusal(autofocus_locked=None) == (
        "the autofocus's lock could not be read (the log says why): lock the autofocus on "
        f"the cells in B2 at {TEN_X}, then go on; smc locks it again only where you locked "
        "it"
    )


def test_focus_map_refuses_a_lock_at_the_offsets_floor() -> None:
    # m5 §28.13.5: the map's Engage refuses to repeat it (m2 §12.15 D27), after plate-walls and
    # in other words. The operator has locked: what is left to do is the knob, not a lock.
    assert _refusal(autofocus_at_floor=True) == (
        "the autofocus is locked at its lowest offset, where smc never locks again: turn "
        f"the focus knob until the cells in B2 are sharp at {TEN_X}, then go on"
    )
    # The turret elsewhere is still said first: the knob at the 40x is not the map's focus.
    elsewhere = _refusal(autofocus_at_floor=True, objective=FORTY_X)
    assert elsewhere is not None
    assert elsewhere.startswith(f"the turret reads {FORTY_X}, not {TEN_X}: ")
    assert _refusal(autofocus_at_floor=True, dry_run=True) is None


def test_focus_map_refuses_an_answer_with_the_turret_at_another_objective() -> None:
    # Locked at the 40x is not the lock the map repeats: the turret is said first.
    assert _refusal(objective=FORTY_X) == (
        f"the turret reads {FORTY_X}, not {TEN_X}: lock the autofocus on the cells in B2 "
        f"at {TEN_X}, then go on; smc locks it again only where you locked it"
    )
    assert _refusal(objective=None, autofocus_locked=False) == (
        f"the turret reads no objective, not {TEN_X}: lock the autofocus on the cells in "
        f"B2 at {TEN_X}, then go on; smc locks it again only where you locked it"
    )


def test_focus_map_refuses_an_answer_with_the_stand_not_connected() -> None:
    # Item 2 before item 3: a stand not connected cannot engage either.
    assert _refusal(connected=False, autofocus_can_engage=False) == (
        f"the stand is not connected: lock the autofocus on the cells in B2 at {TEN_X}, "
        "then go on; smc locks it again only where you locked it"
    )


def test_focus_map_takes_an_answer_locked_at_the_map_objective() -> None:
    assert _refusal() is None


def test_focus_map_never_refuses_in_a_dry_run() -> None:
    # The demo never reads locked in a dry run (measured): a rehearsal would stop here.
    assert (
        _refusal(
            dry_run=True,
            connected=False,
            autofocus_locked=False,
            objective=FORTY_X,
        )
        is None
    )


def test_focus_map_does_not_refuse_on_a_stand_whose_autofocus_cannot_hold_focus() -> (
    None
):
    # DF2 holds focus one shot at a time: Engage's own refusal follows at the map.
    assert _refusal(autofocus_can_engage=False, autofocus_locked=False) is None


def test_focus_map_names_the_map_objective_and_the_first_well_when_unnamed() -> None:
    # m5 §28.12 D26: no map label, so no turret clause, and the words name no label.
    assert _refusal(map_objective=None, wells=(), autofocus_locked=False) == (
        "the autofocus does not read locked: lock the autofocus on the cells in the first "
        "well clicked at the map objective, then go on; smc locks it again only where you "
        "locked it"
    )


def test_the_focus_refusals_are_one_line_under_200_characters_with_the_ti2_labels() -> (
    None
):
    # FM-205: said on the focus screen under the button; never stamped (no timeline cut).
    texts = [
        _refusal(autofocus_locked=False, wells=("B12",)),
        _refusal(objective=FORTY_X, wells=("B12",)),
        _refusal(connected=False, wells=("B12",)),
        _refusal(autofocus_locked=None, wells=("B12",)),
        _refusal(autofocus_at_floor=True, wells=("B12",)),
    ]
    for text in texts:
        assert text is not None
        assert "\n" not in text
        assert len(STRIP + text) <= 200, (len(STRIP + text), text)


def test_no_other_question_of_the_recipe_refuses_its_answer() -> None:
    # D86: well-planes guards its own answers (D64); the others rely on no lock.
    refusing = [
        action.key
        for step in PLATE_TO_NIS.steps
        for action in step.actions
        if isinstance(action, Ask) and action.refuse_when is not None
    ]
    assert refusing == ["focus-map"]


def test_the_first_ask_names_every_turn() -> None:
    # m5 §28.12 D31, FM-14: the operator's answer confirms every turn the recipe makes, so
    # the first ask names each: version 4's words when the plate is registered at the map
    # objective, the turn to the registration objective and back otherwise.
    ask = _step("plate-on").actions[0]
    assert isinstance(ask, Ask)
    assert ask.request is not None
    head = "Going on confirms every turn the recipe makes: it "
    assert ask.request(_facts()).why == (
        f"{head}turns to {TEN_X} and later to {FORTY_X}{SHIFT_TURNS}."
    )
    lower_facts = _facts(register_objective=FOUR_X)
    lower = ask.request(lower_facts).why
    assert lower == (
        f"{head}turns to {TEN_X}, to {FOUR_X} to register the plate, back to {TEN_X} "
        f"and later to {FORTY_X}{SHIFT_TURNS}."
    )
    # The sentence the timeline and the first-ask check read holds the turns: one line, and
    # with the Ti2-E's labels the longest of the recipe's (D31's words).
    sentence = ask.text(lower_facts)
    assert lower in sentence
    assert "\n" not in sentence
    assert len(sentence) == 419
    assert len(sentence) <= RECIPE_TEXT_CHARS


def test_the_first_ask_names_the_turns_between_the_map_and_the_scan_objectives() -> (
    None
):
    # m3 §34 D9, FM-14: the shift step turns over the loaded plate, so the operator's first
    # answer confirms those turns too; a profile that skips the step does not name them.
    ask = _step("plate-on").actions[0]
    assert isinstance(ask, Ask)
    named = ask.text(_facts())
    assert named.endswith(
        f", turning between {TEN_X} and {FORTY_X} to measure the shift between them."
    )
    skipped = ask.text(_facts(measure_objective_shift=False))
    assert "shift" not in skipped
    # The three steps at the scan objective are skipped then (m5 §35 D8): the recipe never
    # turns there, so the ask names no turn to it (FM-14).
    assert skipped.endswith(f"turns to {TEN_X}.")
    assert FORTY_X not in skipped
    # The turns are the why's: a headline or a step naming one would be read as an order.
    assert ask.request is not None
    parts = ask.request(_facts())
    assert "turn" not in parts.headline
    assert not any("turn" in step for step in parts.steps)


def _every_request(facts: RecipeFacts) -> dict[str, AskText]:
    """The parts of each question the recipe can ask, the well-planes' six included."""
    found: dict[str, AskText] = {}
    for step in PLATE_TO_NIS.steps:
        for action in step.actions:
            if isinstance(action, Ask):
                assert action.request is not None, action.key
                found[action.key] = action.request(facts)
            elif isinstance(action, Run) and action.asks is not None:
                assert action.asks.request is not None, action.asks.key
                for asked in (
                    "confirm",
                    "flat",
                    "at-edge",
                    "two-peaks",
                    "no-lock",
                    "off-target",
                ):
                    where = _facts(wells=("C12", "H12"), document=_planes_asked(asked))
                    found[f"{action.asks.key}:{asked}"] = action.asks.request(
                        where, "H12"
                    )
                again = _facts(wells=("H12", "C12"), document=_planes_refocus("H12"))
                found[f"{action.asks.key}:again"] = action.asks.request(again, "H12")
    return found


def test_every_ask_of_the_recipe_carries_a_request() -> None:
    # m5 §30.15 D100: a question with no parts is drawn from its sentence, as a headline,
    # which is the form this issue ends. The recipe has none of them left.
    requests = _every_request(_facts(wells=("B12",)))

    assert len(requests) >= 11
    for key, parts in requests.items():
        assert parts.headline, key
        assert parts.headline[0].isupper(), key
        assert not parts.headline.endswith((".", ":")), key
        # What to do is in the headline and the steps; the closing line is the card's.
        assert "then go on" not in parts.sentence(), key
        assert len(parts.sentence()) <= RECIPE_TEXT_CHARS, key
        # A step is a command, at most a short line: it is numbered on the card.
        assert all(step[0].islower() for step in parts.steps), key


def test_no_part_is_changed_by_scrub_text() -> None:
    # FM-259: the run document is scrubbed on its way out; a part holding a slash that the
    # scrub reads as a path would be written as its last component.
    from smc.data.scrub import scrub_text

    for key, parts in _every_request(_facts(wells=("B12",))).items():
        for part in (parts.headline, *parts.steps, parts.why):
            assert scrub_text(part) == part, (key, part)


def test_the_recipe_modules_import_no_ui_and_no_backend() -> None:
    # Their own imports: the standard library, pydantic, smc.run and smc.plugins.slots.
    allowed = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "datetime",
        "json",
        "math",
        "pathlib",
        "typing",
        "pydantic",
        "smc.plugins.slots",
        "smc.plugins.slots.plate",
        "smc.recipes.needs",
        "smc.recipes.plate_to_nis",
        "smc.recipes.shape",
        "smc.run",
    }
    for module in (
        needs_module,
        shape_module,
        plate_to_nis_module,
        plate_to_timelapse_module,
        times_module,
    ):
        tree = ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))
        found = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            node.module or ""
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        assert found <= allowed, (module.__name__, found - allowed)
    # And a fresh interpreter that imports the package loads nothing of the page.
    run = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, smc.recipes; "
            "print(sorted(m for m in sys.modules if m.startswith(('smc.ui', 'panel', 'bokeh'))))",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "[]"


def test_the_recipe_imports_nothing_of_the_algorithm() -> None:
    # m5 §30.12 D53: the detector and the selector are named, never imported, so that the
    # collaborator's code changes nothing of the recipe and a stand-in runs under its name.
    # The child's traceback is UTF-8 whatever the console's code page, so that a path with an
    # accent cannot hide the message (Windows), as in test_tool_state.
    run = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-c",
            "import sys, smc.recipes.plate_to_nis; "
            "print(sorted(m for m in sys.modules "
            "if m.startswith(('smc.selection', 'smc.plugins.cells', 'smc.plugins.route'))))",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
        timeout=120,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "[]"


def test_the_facts_say_a_slot_is_usable_on_their_own_profile_and_dry_run() -> None:
    dry = _document(
        _record("scan-plan").model_copy(update={"dry_run": True}),
    )
    assert _facts(document=dry, dry_run=True).unusable("scan-plan") is None
    assert _facts(document=dry).unusable("scan-plan") == (
        "scan-plan was a dry run; run it without --dry-run"
    )
    assert replace(_facts(), profile="demo").unusable("scan-plan") is not None
