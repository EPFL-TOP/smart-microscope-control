"""The shape of a recipe and the reading of its timeline (m5 §28.3, ADR-0012): pure, no stand, no browser.

A recipe of four small steps stands in for any recipe; the timelines are written by hand, stamp
by stamp, as the worker would write them, so that each rule of ``next_position``,
``pending_ask`` and ``timeline_summary`` is read on events whose order the test chose.
"""

from __future__ import annotations

from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from typing import Any, get_args

import pytest

from smc.recipes import (
    Action,
    Ask,
    AskFor,
    AskTemplate,
    AskText,
    Connect,
    Engage,
    GoTo,
    ObjectiveRole,
    Position,
    Recipe,
    RecipeFacts,
    Run,
    StandSide,
    Step,
    StepTime,
    Turn,
    action_name,
    ask_after,
    asked_for,
    merge_pairs,
    next_position,
    parts_ask,
    parts_ask_for,
    pending_ask,
    timeline_summary,
)
from smc.run import RecipeEvent, RecipeTimeline, RunDocument

T0 = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


def _closed(facts: Any) -> None:
    return None


RECIPE = Recipe(
    name="test",
    version=1,
    title="A test recipe",
    steps=(
        Step("stand", lambda f: "The stand", (Connect(),), _closed),
        Step(
            "plate-on",
            lambda f: "The plate",
            (Ask("plate-on", lambda f: "Put it on."),),
            _closed,
        ),
        Step(
            "focus",
            lambda f: "The focus",
            (
                GoTo(),
                Ask("focus", lambda f: "Focus."),
                Run("camera-calibration"),
                Run("plate-walls"),
            ),
            _closed,
        ),
        Step("turn", lambda f: "The turn", (Turn("scan"),), _closed),
    ),
)


class Clock:
    """Stamps one ``seconds`` apart, so a summary's minutes are the test's arithmetic."""

    def __init__(self) -> None:
        self.at = T0

    def event(
        self,
        kind: str,
        step: str,
        action: str | None = None,
        *,
        seconds: float = 60.0,
        **fields: Any,
    ) -> RecipeEvent:
        self.at += timedelta(seconds=seconds)
        return RecipeEvent(utc=self.at, kind=kind, step=step, action=action, **fields)  # type: ignore[arg-type]


def _timeline(*events: RecipeEvent) -> RecipeTimeline:
    return RecipeTimeline(recipe="test", version=1, events=events)


def _done(clock: Clock, step: str, *actions: str) -> list[RecipeEvent]:
    """A step that ran each action to ``done`` and ended ``done``."""
    events = [clock.event("started", step)]
    for action in actions:
        events += [
            clock.event("started", step, action),
            clock.event("ended", step, action, how="done"),
        ]
    events.append(clock.event("ended", step, how="done"))
    return events


def test_action_names_are_what_the_timeline_and_the_strip_say() -> None:
    assert [
        action_name(a) for a in (Connect(), GoTo(), Turn("register"), Turn("scan"))
    ] == [
        "connect",
        "goto-well",
        "turn register",
        "turn scan",
    ]
    assert action_name(Ask("focus-scan", lambda f: "")) == "ask focus-scan"
    assert action_name(Run("nis-export")) == "nis-export"


def test_engage_is_an_action_and_the_new_facts_default_to_unknown() -> None:
    # m5 §28.8.3: a sixth action, and two facts last with defaults, so that a recipe of
    # version 1's shape builds its facts as before.
    assert action_name(Engage()) == "engage"
    assert Engage in get_args(Action)
    names = [f.name for f in fields(RecipeFacts)]
    # m5 §28.12.3: version 5's two facts with defaults follow them; m3 §34 D9: version 6's
    # three after those; m5 §28.13 D86: the autofocus's continuous way, after its lock;
    # m3 §35 D9: the stand's layout; timelapse §4.5 D57: whether its XY restarts;
    # timelapse §4.9 D84: whether the frame of its Z is in doubt;
    # m5 §28.13.5: a lock held at the offset's floor, after the autofocus's continuous way;
    # m5 §30.14 D111: what kind of failure ended the run a hook words, last.
    assert names[-13:] == [
        "autofocus_locked",
        "autofocus_can_engage",
        "autofocus_at_floor",
        "focus_map_problem",
        "register_why",
        "map_calibration_problem",
        "map_calibration_document",
        "scan_calibration_document",
        "measure_objective_shift",
        "mirrored",
        "xy_restarts",
        "z_in_doubt",
        "run_failure",
    ]
    defaults = {f.name: f.default for f in fields(RecipeFacts)}
    # Facts read for anything but a failed run say nothing of a failure.
    assert defaults["run_failure"] is None
    # A stand that does not say, or a recipe built before it, places the estimate as useq does.
    assert defaults["mirrored"] is False
    assert defaults["xy_restarts"] is False
    assert defaults["z_in_doubt"] is False
    assert defaults["autofocus_locked"] is False
    assert defaults["autofocus_can_engage"] is False
    assert defaults["autofocus_at_floor"] is False
    assert defaults["focus_map_problem"] is None
    assert defaults["register_why"] == ""
    assert defaults["map_calibration_problem"] is None
    assert defaults["map_calibration_document"] is None
    assert defaults["scan_calibration_document"] is None
    assert defaults["measure_objective_shift"] is True
    # The map objective is a required fact, beside the two others.
    assert names.index("map_objective") < names.index("register_objective")


def test_the_facts_stand_side_carries_the_five_facts_the_needs_read() -> None:
    # m5 §35 D3: the worker judges a recipe's needs on what its facts hold, as the tool and
    # the command do on the profile and the stand, so each of the five is read from its own
    # field: five distinct values, none taken from another.
    facts = RecipeFacts(
        connected=True,
        dry_run=False,
        document=RunDocument(created_utc=T0),
        plate=None,
        orientation="not-turned",
        wells=(),
        holder_centre_um=(12.5, -7.0),
        reachable_corners=(),
        objective="the turret's own",
        map_objective="the map's",
        register_objective="the registration's",
        scan_objective="the scan's",
        scan_calibration_problem=None,
        profile="a-profile",
        objective_labels=(),
        autofocus_can_engage=True,
    )

    assert facts.stand_side() == StandSide(
        connected=True,
        map_objective="the map's",
        scan_objective="the scan's",
        holder_centre_um=(12.5, -7.0),
        autofocus_can_engage=True,
    )
    # Each fact follows its field when it changes.
    closed = replace(
        facts,
        connected=False,
        map_objective=None,
        scan_objective=None,
        holder_centre_um=None,
        autofocus_can_engage=False,
    )
    assert closed.stand_side() == StandSide(
        connected=False,
        map_objective=None,
        scan_objective=None,
        holder_centre_um=None,
        autofocus_can_engage=False,
    )


def test_a_recipe_declares_no_need_and_a_step_skips_nothing_until_told() -> None:
    # A recipe of a third party, or of before #868, is judged as it was (m5 §35 D1), and a
    # step skips whole only with its own ``skip_when`` (D8). Nor does its refusal withdraw the
    # plate's place until told (timelapse D73): each is the last field of its day.
    assert RECIPE.needs == ()
    assert all(step.skip_when is None for step in RECIPE.steps)
    # timelapse §4.9 D83: what a recipe that sends Z asks before the plate goes on.
    assert RECIPE.z_first is None
    assert [f.name for f in fields(Recipe)][-2:] == ["needs", "z_first"]
    assert all(step.misplaced is None for step in RECIPE.steps)
    assert [f.name for f in fields(Step)][-2:] == ["skip_when", "misplaced"]


def test_merge_pairs_lets_the_later_layer_win_and_keeps_order() -> None:
    suggested = ["coverage=0.4", "overlap=0.1", "detector=blobs"]
    preset = ["overlap=0.2", "malformed"]
    recipe = ["wells=B2,B3", "coverage=1.0"]

    assert merge_pairs(suggested, preset, recipe) == [
        "detector=blobs",
        "overlap=0.2",
        "malformed",
        "wells=B2,B3",
        "coverage=1.0",
    ]
    # A value with an "=" of its own is keyed by the text before the first one.
    assert merge_pairs(['refs=[{"a": 1}]'], ["refs=[]"]) == ["refs=[]"]
    # A malformed item is never dropped and drops nothing; a key twice in one layer stays.
    assert merge_pairs(["x"], ["x"]) == ["x", "x"]
    assert merge_pairs(["a=1", "a=2"]) == ["a=1", "a=2"]
    assert merge_pairs() == []


def test_next_position_starts_at_the_first_step_not_done() -> None:
    clock = Clock()
    assert next_position(RECIPE, None) == Position(0, 0)
    assert next_position(RECIPE, _timeline()) == Position(0, 0)

    events = _done(clock, "stand", "connect")
    assert next_position(RECIPE, _timeline(*events)) == Position(1, 0)

    events += [
        clock.event("started", "plate-on"),
        clock.event("asked", "plate-on", "ask plate-on", text="Put it on."),
    ]
    # Asked and not answered: the ask is where the recipe stands.
    assert next_position(RECIPE, _timeline(*events)) == Position(1, 0)
    events.append(clock.event("answered", "plate-on", "ask plate-on"))
    # Answered and the step still open: only its check is left.
    assert next_position(RECIPE, _timeline(*events)) == Position(1, 1)
    events.append(clock.event("ended", "plate-on", how="done"))
    assert next_position(RECIPE, _timeline(*events)) == Position(2, 0)

    # A step left open inside (the recipe waited at its ask, or the process ended): it goes on
    # after the actions that ended done since its start, past the answered ask.
    events += [
        clock.event("started", "focus"),
        clock.event("started", "focus", "goto-well"),
        clock.event("ended", "focus", "goto-well", how="done"),
        clock.event("asked", "focus", "ask focus"),
        clock.event("answered", "focus", "ask focus"),
        clock.event("started", "focus", "camera-calibration"),
    ]
    # An action started and never ended (the process died) is run again.
    assert next_position(RECIPE, _timeline(*events)) == Position(2, 2)
    events.append(clock.event("ended", "focus", "camera-calibration", how="done"))
    assert next_position(RECIPE, _timeline(*events)) == Position(2, 3)
    events += [
        clock.event("started", "focus", "plate-walls"),
        clock.event("ended", "focus", "plate-walls", how="done"),
        clock.event("ended", "focus", how="done"),
    ]
    assert next_position(RECIPE, _timeline(*events)) == Position(3, 0)
    events += _done(clock, "turn", "turn scan")
    assert next_position(RECIPE, _timeline(*events)) is None


def test_a_failed_step_restarts_at_its_first_action_that_is_not_an_ask() -> None:
    clock = Clock()
    events = [
        *_done(clock, "stand", "connect"),
        *_done(clock, "plate-on"),
        clock.event("started", "focus"),
        clock.event("started", "focus", "goto-well"),
        clock.event("ended", "focus", "goto-well", how="done"),
        clock.event("asked", "focus", "ask focus"),
        clock.event("answered", "focus", "ask focus"),
        clock.event("started", "focus", "camera-calibration"),
        clock.event("ended", "focus", "camera-calibration", how="done"),
        clock.event("started", "focus", "plate-walls"),
        clock.event("ended", "focus", "plate-walls", how="refused", text="no"),
        clock.event("ended", "focus", how="refused", text="no"),
    ]
    # The step ended refused: its actions run again from the first that is not an ask (the
    # drive), and the answer it was given stands. What ended done before the end is not kept.
    assert next_position(RECIPE, _timeline(*events)) == Position(2, 0)

    # Once its new start is written and the drive is done, the answered ask is skipped.
    events += [
        clock.event("started", "focus"),
        clock.event("started", "focus", "goto-well"),
        clock.event("ended", "focus", "goto-well", how="done"),
    ]
    assert next_position(RECIPE, _timeline(*events)) == Position(2, 2)

    # A step whose only action is an answered ask restarts at its check.
    plate = [
        *_done(clock, "stand", "connect"),
        clock.event("started", "plate-on"),
        clock.event("asked", "plate-on", "ask plate-on"),
        clock.event("answered", "plate-on", "ask plate-on"),
        clock.event("ended", "plate-on", how="failed", text="choose the plate"),
    ]
    assert next_position(RECIPE, _timeline(*plate)) == Position(1, 1)


def test_a_pending_ask_is_found_only_when_it_is_the_last_event() -> None:
    clock = Clock()
    assert pending_ask(RECIPE, None) is None
    events = [
        *_done(clock, "stand", "connect"),
        clock.event("started", "plate-on"),
        clock.event("asked", "plate-on", "ask plate-on"),
    ]
    found = pending_ask(RECIPE, _timeline(*events))
    assert isinstance(found, Ask)
    assert found.key == "plate-on"

    # Answered: nothing is pending any more.
    answered = [*events, clock.event("answered", "plate-on", "ask plate-on")]
    assert pending_ask(RECIPE, _timeline(*answered)) is None
    # An ask that is not the last event (a hand-edited or another writer's) is not pending.
    later = [*events, clock.event("ended", "plate-on", how="stopped")]
    assert pending_ask(RECIPE, _timeline(*later)) is None
    # A step at an action that is not an ask has no pending ask.
    assert pending_ask(RECIPE, _timeline(*_done(clock, "stand", "connect"))) is None


def test_timeline_summary_counts_minutes_and_operator_actions() -> None:
    clock = Clock()
    events = [
        clock.event("started", "stand", seconds=0),
        clock.event("started", "stand", "connect", seconds=30),
        clock.event("ended", "stand", "connect", how="done", seconds=30),
        clock.event("ended", "stand", how="done", seconds=60),  # 2 min
        clock.event("started", "plate-on", seconds=0),
        clock.event("asked", "plate-on", "ask plate-on", seconds=6),
        clock.event("answered", "plate-on", "ask plate-on", seconds=180),  # 3 min
        clock.event("ended", "plate-on", how="failed", seconds=6),  # 3.2 min
        clock.event("started", "plate-on", seconds=60),
        clock.event("ended", "plate-on", how="done", seconds=60),  # 1 min
    ]
    summary = timeline_summary(_timeline(*events))

    assert summary.steps == (
        StepTime("stand", pytest.approx(2.0), 0.0, ("done",)),  # type: ignore[arg-type]
        StepTime(
            "plate-on",
            pytest.approx(4.2),  # type: ignore[arg-type]
            pytest.approx(3.0),  # type: ignore[arg-type]
            ("failed", "done"),
        ),
    )
    assert summary.operator_actions == 1
    # The first event to the last step's "ended done": 2 + 0 + 3.2 + 1 + 1 minutes.
    assert summary.total_minutes == pytest.approx(7.2)


def test_an_interval_with_no_end_is_not_counted_and_the_total_waits_for_the_end() -> (
    None
):
    clock = Clock()
    events = [
        *_done(clock, "stand", "connect"),
        clock.event("started", "plate-on"),
        clock.event("asked", "plate-on", "ask plate-on"),
    ]
    summary = timeline_summary(_timeline(*events))

    assert summary.steps[1] == StepTime("plate-on", 0.0, 0.0, ())
    assert summary.operator_actions == 0
    assert summary.total_minutes is None
    assert timeline_summary(_timeline()) == timeline_summary(_timeline())
    assert timeline_summary(_timeline()).total_minutes is None


def test_a_recipe_whose_last_step_ended_otherwise_has_no_total() -> None:
    # A recipe that stopped failed is not a time against the budget (ADR-0012): the total
    # waits for the last step's "ended done".
    clock = Clock()
    events = [
        *_done(clock, "stand", "connect"),
        clock.event("started", "plate-on"),
        clock.event("ended", "plate-on", how="failed", text="choose the plate"),
    ]
    summary = timeline_summary(_timeline(*events))

    assert summary.steps[1].ends == ("failed",)
    assert summary.steps[1].minutes == pytest.approx(1.0)
    assert summary.total_minutes is None


# --- a Run that ends with a question about one well (m5 §28.9, #804) ---------------------

ASKS = AskFor(
    "focus-well",
    lambda f: None,
    lambda f, well: f"Focus in {well}.",
)
SCAN = Run("scan", asks=ASKS)
ASKING = Recipe(
    name="test",
    version=1,
    title="A test recipe that asks after a run",
    steps=(
        Step("stand", lambda f: "The stand", (Connect(),), _closed),
        Step("scan", lambda f: "The scan", (SCAN,), _closed),
    ),
)


def _scan_waits_for(clock: Clock, well: str) -> list[RecipeEvent]:
    """The scan step as the worker writes it when the scan ends waiting for ``well`` (D17)."""
    return [
        clock.event("started", "scan"),
        clock.event("started", "scan", "scan"),
        clock.event("ended", "scan", "scan", how="failed", text="focus by eye"),
        clock.event("started", "scan", "goto-well"),
        clock.event("ended", "scan", "goto-well", how="done"),
        clock.event(
            "asked", "scan", f"ask focus-well {well}", text=f"Focus in {well}."
        ),
    ]


def test_asked_for_names_the_question_by_its_key_and_its_well() -> None:
    ask = asked_for(ASKS, "B3")
    assert ask.key == "focus-well B3"
    assert action_name(ask) == "ask focus-well B3"
    assert ask.text(None) == "Focus in B3."  # type: ignore[arg-type]
    # The Run's own field, before the restart flag (m5 §28.10.3), with no question by default:
    # every Run of version 2 asks nothing. Six fields were added after them (`skip_when`,
    # `mosaic`, `own_pairs_only`, `failed_words`, `proposes_marks`, then `not_taken`), each at
    # the end with its default.
    assert [f.name for f in fields(Run)][-8:-6] == ["asks", "rerun_unless_closed"]
    assert Run("scan").asks is None


def test_run_reruns_nothing_by_default() -> None:
    # m5 §28.10 D21: a record the step made is taken as it is unless the Run says otherwise,
    # so that every Run of version 3 restarts as it did.
    assert [f.name for f in fields(Run)][-7] == "rerun_unless_closed"
    assert Run("scan").rerun_unless_closed is False
    assert Run("scan", rerun_unless_closed=True).rerun_unless_closed is True


def test_skip_when_is_a_field_of_run_after_the_restart_flag_and_none_by_default() -> (
    None
):
    # m5 §28.12 D32: every Run of version 4 runs as it did.
    assert [f.name for f in fields(Run)][-6] == "skip_when"
    assert Run("scan").skip_when is None
    skipping = Run("camera-calibration", skip_when=lambda facts: "not now")
    assert skipping.skip_when is not None
    assert skipping.skip_when(None) == "not now"  # type: ignore[arg-type]


def test_mosaic_is_a_field_of_run_after_skip_when_and_false_by_default() -> None:
    # m5 §30.11 D37 (#927): a scan draws no mosaic unless its step says so, so that every Run of
    # the recipes before it runs as it did; the recipe tests say which one does.
    assert [f.name for f in fields(Run)][-5] == "mosaic"
    assert Run("scan").mosaic is False
    assert Run("scan", mosaic=True).mosaic is True


def test_own_pairs_only_is_a_field_of_run_after_mosaic_and_false_by_default() -> None:
    # m5 §30.12 D52: a Run takes the profile's suggestion and a preset's pairs under its own
    # unless it says otherwise, so that every Run of the recipes before it runs as it did.
    assert [f.name for f in fields(Run)][-4] == "own_pairs_only"
    assert Run("cells").own_pairs_only is False
    assert Run("cells", own_pairs_only=True).own_pairs_only is True


def test_failed_words_is_a_field_of_run_before_proposes_marks_and_none_by_default() -> (
    None
):
    # m5 §30.14 D72: a Run's failed step ends in the plugin's own words unless its recipe says
    # otherwise, so that every Run of the recipes before it ends as it did.
    assert [f.name for f in fields(Run)][-3] == "failed_words"
    assert Run("camera-calibration").failed_words is None
    said = Run("camera-calibration", failed_words=lambda facts, words: f"{words}!")
    assert said.failed_words is not None
    assert said.failed_words(None, "no")  # type: ignore[arg-type]


def test_proposes_marks_is_a_field_of_run_before_not_taken_and_false_by_default() -> (
    None
):
    # Timelapse §4.4 D47 (#1068): a Run's result is adopted as the document's marks only when its
    # step says so, so that every Run of the recipes before it runs as it did.
    assert [f.name for f in fields(Run)][-2] == "proposes_marks"
    assert Run("well-objects").proposes_marks is False
    assert Run("well-objects", proposes_marks=True).proposes_marks is True


def test_not_taken_is_runs_last_field_and_none_by_default() -> None:
    # m3 §34.10 D24: a Run says why a usable record is not taken only when its recipe says how to
    # tell, so that every Run of the recipes before it says nothing new.
    assert [f.name for f in fields(Run)][-1] == "not_taken"
    assert Run("objective-shift").not_taken is None
    said = Run("objective-shift", not_taken=lambda facts: "not this one")
    assert said.not_taken is not None
    assert said.not_taken(None) == "not this one"  # type: ignore[arg-type]


def test_an_ask_refuses_no_answer_by_default() -> None:
    # m5 §28.13 D85: the refusal is a field of Ask after its text (m5 §30.15 D100 added
    # `request` after it), so every question of the recipes before it takes its answer as
    # it did.
    assert [f.name for f in fields(Ask)][-2] == "refuse_when"
    assert Ask("plate-on", lambda f: "Put it on.").refuse_when is None


def test_objective_role_has_three_values() -> None:
    # m5 §28.12 D26: the registration's, the map's and the scan's.
    assert get_args(ObjectiveRole) == ("register", "map", "scan")
    assert action_name(Turn("map")) == "turn map"


def test_ask_after_does_not_ask_a_well_answered_in_the_step() -> None:
    clock = Clock()
    step = ASKING.steps[1]
    events = [*_done(clock, "stand", "connect"), *_scan_waits_for(clock, "B3")]
    # No question to ask: a Run with no asks, or a run that waits for no well.
    assert ask_after(step, Run("scan"), "B3", _timeline(*events)) is None
    assert ask_after(step, SCAN, None, _timeline(*events)) is None
    # Asked and not answered: asked again (a drive that failed is asked again after a drive).
    found = ask_after(step, SCAN, "B3", _timeline(*events))
    assert found is not None
    assert found.key == "focus-well B3"
    assert ask_after(step, SCAN, "B3", None) is not None
    # Answered in this step: the answers stand, and the run's failure is its own.
    events.append(clock.event("answered", "scan", "ask focus-well B3"))
    assert ask_after(step, SCAN, "B3", _timeline(*events)) is None
    # Another well is asked.
    other = ask_after(step, SCAN, "C4", _timeline(*events))
    assert other is not None
    assert other.key == "focus-well C4"
    # An answer in another step is not this step's.
    stand = ASKING.steps[0]
    assert ask_after(stand, SCAN, "B3", _timeline(*events)) is not None


def _planes_after_a_focus_again(clock: Clock) -> list[RecipeEvent]:
    """B3 asked and answered, B4 asked, a focus again: B2 (the restart subject) asked."""
    return [
        *_done(clock, "stand", "connect"),
        *_scan_waits_for(clock, "B3"),
        clock.event("answered", "scan", "ask focus-well B3"),
        clock.event("asked", "scan", "ask focus-well B4", text="Focus in B4."),
        clock.event("asked", "scan", "ask focus-well B2", text="Focus in B2 again."),
    ]


def test_ask_after_counts_only_the_answers_after_the_restart_subjects_latest_question() -> (
    None
):
    # m5 §30.13.8 D94: after a focus again, every well is asked again once.
    clock = Clock()
    step = ASKING.steps[1]
    events = _planes_after_a_focus_again(clock)
    # Without the restart, B3's answer before the focus again stands.
    assert ask_after(step, SCAN, "B3", _timeline(*events)) is None
    found = ask_after(step, SCAN, "B3", _timeline(*events), restart="B2")
    assert found is not None
    assert found.key == "focus-well B3"
    # Answered after B2's question, it stands again: a run that refuses the answer ends the
    # step on its own words rather than ask the same question in a loop.
    events.append(clock.event("answered", "scan", "ask focus-well B3"))
    assert ask_after(step, SCAN, "B3", _timeline(*events), restart="B2") is None
    # A second focus again: only the answers after the latest B2 question stand.
    events.append(clock.event("asked", "scan", "ask focus-well B2", text="Again."))
    assert ask_after(step, SCAN, "B3", _timeline(*events), restart="B2") is not None


def test_ask_after_keeps_the_restart_subjects_own_answer_standing() -> None:
    clock = Clock()
    step = ASKING.steps[1]
    events = _planes_after_a_focus_again(clock)
    # B2's own question, not yet answered, is asked again after a drive that failed.
    assert ask_after(step, SCAN, "B2", _timeline(*events), restart="B2") is not None
    # Its answer comes after its question, so it stands: a run that refuses it (no lock)
    # ends the step on its words.
    events.append(clock.event("answered", "scan", "ask focus-well B2"))
    assert ask_after(step, SCAN, "B2", _timeline(*events), restart="B2") is None


def test_ask_after_without_a_restart_question_reads_the_whole_step() -> None:
    # A timeline that never went back reads exactly as before (D97).
    clock = Clock()
    step = ASKING.steps[1]
    events = [
        *_done(clock, "stand", "connect"),
        *_scan_waits_for(clock, "B3"),
        clock.event("answered", "scan", "ask focus-well B3"),
    ]
    assert ask_after(step, SCAN, "B3", _timeline(*events), restart="B2") is None
    assert ask_after(step, SCAN, "B4", _timeline(*events), restart="B2") is not None
    # An answer to B2 with no asked of it is no restart question.
    events.append(clock.event("answered", "scan", "ask focus-well B2"))
    assert ask_after(step, SCAN, "B3", _timeline(*events), restart="B2") is None
    # A B2 question of another step is not this step's.
    events.append(clock.event("asked", "stand", "ask focus-well B2"))
    assert ask_after(step, SCAN, "B3", _timeline(*events), restart="B2") is None


def test_asked_for_binds_refuse_when_to_its_subject() -> None:
    seen: list[tuple[object, str]] = []

    def refuse(facts: object, well: str) -> str | None:
        seen.append((facts, well))
        return "lock first" if well == "B2" else None

    asks = AskFor(
        "focus-well",
        lambda f: None,
        lambda f, well: f"Focus in {well}.",
        refuse_when=refuse,
    )
    b2 = asked_for(asks, "B2")
    b3 = asked_for(asks, "B3")
    assert b2.refuse_when is not None
    assert b3.refuse_when is not None
    assert b2.refuse_when("facts") == "lock first"  # type: ignore[arg-type]
    assert b3.refuse_when("facts") is None  # type: ignore[arg-type]
    assert seen == [("facts", "B2"), ("facts", "B3")]
    # Without one, the Ask refuses nothing; the three fields are AskFor's last, defaulted.
    assert asked_for(ASKS, "B2").refuse_when is None
    assert [f.name for f in fields(AskFor)][-4:-1] == [
        "refuse_when",
        "restart",
        "restart_pairs",
    ]
    assert (ASKS.refuse_when, ASKS.restart, ASKS.restart_pairs) == (None, None, ())


# --- a question in parts (m5 §30.15 D100) ------------------------------------------------


def test_the_sentence_of_a_question_has_its_parts_in_order() -> None:
    parts = AskText(
        headline="Focus on the cells in B3",
        steps=("lock the autofocus", "turn the knob"),
        why="smc found no plane.",
    )
    assert parts.sentence() == (
        "Focus on the cells in B3: lock the autofocus; turn the knob. smc found no plane."
    )
    assert AskText(headline="Mark the objects").sentence() == "Mark the objects."


def test_ask_template_fills_each_part_and_returns_a_part_with_no_placeholder_as_it_is() -> (
    None
):
    template = AskTemplate(
        "Focus on the cells in {well}",
        ("lock the autofocus", "turn the knob at {well} until {{sharp}}"),
        "smc is at {dz} um.",
    )

    parts = template.format(well="B3", dz="+15")

    assert parts == AskText(
        headline="Focus on the cells in B3",
        steps=("lock the autofocus", "turn the knob at B3 until {sharp}"),
        why="smc is at +15 um.",
    )
    # A template with no placeholder needs no keywords, and a part with none is returned
    # as it was written (a closing brace in it is not an escape).
    assert AskTemplate("Mark objects").format() == AskText(headline="Mark objects")
    assert AskTemplate("Mark objects", ("a }} b",)).format().steps == ("a }} b",)
    # A placeholder nobody fills is the recipe's mistake, said at once and not as a blank.
    with pytest.raises(KeyError):
        template.format(well="B3")


def test_parts_ask_derives_its_text_from_its_parts() -> None:
    def request(facts: Any) -> AskText:
        return AskText(headline="Put the plate on", steps=("choose it",), why="Turns.")

    ask = parts_ask("plate-on", request)

    assert (ask.key, ask.request) == ("plate-on", request)
    assert ask.text(None) == request(None).sentence()  # type: ignore[arg-type]
    assert ask.text(None) == "Put the plate on: choose it. Turns."  # type: ignore[arg-type]
    assert ask.refuse_when is None
    refusing = parts_ask("plate-on", request, refuse_when=lambda f: "no")
    assert refusing.refuse_when is not None
    assert refusing.refuse_when(None) == "no"  # type: ignore[arg-type]
    # An Ask written the old way has no parts: its text alone, as before.
    assert Ask("plate-on", lambda f: "Put it on.").request is None
    assert [f.name for f in fields(Ask)][-1] == "request"


def test_parts_ask_for_derives_its_text_from_its_parts() -> None:
    def request(facts: Any, well: str) -> AskText:
        return AskText(headline=f"Focus in {well}", steps=("lock",))

    asks = parts_ask_for(
        "focus-well",
        lambda f: "B3",
        request,
        refuse_when=lambda f, well: f"no {well}",
        restart=lambda f: "B2",
        restart_pairs=("refocus_first=true",),
    )

    assert asks.text(None, "B3") == "Focus in B3: lock."  # type: ignore[arg-type]
    assert asks.request is request
    assert asks.subject(None) == "B3"  # type: ignore[arg-type]
    assert asks.refuse_when is not None
    assert asks.refuse_when(None, "B3") == "no B3"  # type: ignore[arg-type]
    assert asks.restart is not None
    assert asks.restart(None) == "B2"  # type: ignore[arg-type]
    assert asks.restart_pairs == ("refocus_first=true",)
    # The old way: no parts, and `request` is the field after the three of D94 and D95.
    assert AskFor("k", lambda f: None, lambda f, w: "x").request is None
    assert [f.name for f in fields(AskFor)][-1] == "request"


def test_asked_for_binds_the_request_to_the_subject() -> None:
    def request(facts: Any, well: str) -> AskText:
        return AskText(headline=f"Focus in {well}", steps=("lock",))

    asks = parts_ask_for("focus-well", lambda f: None, request)

    b2 = asked_for(asks, "B2")
    b3 = asked_for(asks, "B3")

    assert b2.request is not None
    assert b3.request is not None
    assert b2.request(None).headline == "Focus in B2"  # type: ignore[arg-type]
    assert b3.request(None).headline == "Focus in B3"  # type: ignore[arg-type]
    assert b3.text(None) == "Focus in B3: lock."  # type: ignore[arg-type]
    # An AskFor with no parts binds none: the Ask's request stays None, its text as before.
    assert asked_for(ASKS, "B2").request is None


def test_pending_ask_returns_the_question_a_run_ended_with() -> None:
    clock = Clock()
    events = [*_done(clock, "stand", "connect"), *_scan_waits_for(clock, "B3")]

    found = pending_ask(ASKING, _timeline(*events))

    assert isinstance(found, Ask)
    assert found.key == "focus-well B3"
    assert found.text(None) == "Focus in B3."  # type: ignore[arg-type]
    # The Run ended failed: it is the action left, and the step stays open.
    assert next_position(ASKING, _timeline(*events)) == Position(1, 0)
    # Answered: nothing is pending, and the recipe goes on at the Run, which resumes.
    answered = [*events, clock.event("answered", "scan", "ask focus-well B3")]
    assert pending_ask(ASKING, _timeline(*answered)) is None
    assert next_position(ASKING, _timeline(*answered)) == Position(1, 0)
    # Another event last: nothing is pending.
    later = [*events, clock.event("ended", "scan", how="stopped")]
    assert pending_ask(ASKING, _timeline(*later)) is None
    # An asked of another key, or with no well, is no question of this Run.
    for action in ("ask other B3", "ask focus-well ", "scan"):
        odd = [*events[:-1], clock.event("asked", "scan", action)]
        assert pending_ask(ASKING, _timeline(*odd)) is None


def test_each_answer_to_a_runs_question_is_an_operator_action() -> None:
    clock = Clock()
    events = [
        *_done(clock, "stand", "connect"),
        *_scan_waits_for(clock, "B3"),
        clock.event("answered", "scan", "ask focus-well B3", seconds=120),
        clock.event("started", "scan", "scan"),
        clock.event("ended", "scan", "scan", how="failed"),
        clock.event("started", "scan", "goto-well"),
        clock.event("ended", "scan", "goto-well", how="done"),
        clock.event("asked", "scan", "ask focus-well C4"),
        clock.event("answered", "scan", "ask focus-well C4", seconds=180),
        clock.event("started", "scan", "scan"),
        clock.event("ended", "scan", "scan", how="done"),
        clock.event("ended", "scan", how="done"),
    ]

    summary = timeline_summary(_timeline(*events))

    assert summary.operator_actions == 2
    assert summary.steps[1].operator_minutes == pytest.approx(5.0)
    # The step's own ended is written once, at its end: no "failed" while it waited.
    assert summary.steps[1].ends == ("done",)
