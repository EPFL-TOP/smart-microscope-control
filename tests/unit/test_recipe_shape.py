"""The shape of a recipe and the reading of its timeline (m5 §28.3, ADR-0012): pure, no stand, no browser.

A recipe of four small steps stands in for any recipe; the timelines are written by hand, stamp
by stamp, as the worker would write them, so that each rule of ``next_position``,
``pending_ask`` and ``timeline_summary`` is read on events whose order the test chose.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timedelta, timezone
from typing import Any, get_args

import pytest

from smc.recipes import (
    Action,
    Ask,
    Connect,
    Engage,
    GoTo,
    Position,
    Recipe,
    RecipeFacts,
    Run,
    Step,
    StepTime,
    Turn,
    action_name,
    merge_pairs,
    next_position,
    pending_ask,
    timeline_summary,
)
from smc.run import RecipeEvent, RecipeTimeline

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
    assert names[-2:] == ["autofocus_locked", "focus_map_problem"]
    defaults = {f.name: f.default for f in fields(RecipeFacts)}
    assert defaults["autofocus_locked"] is False
    assert defaults["focus_map_problem"] is None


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
