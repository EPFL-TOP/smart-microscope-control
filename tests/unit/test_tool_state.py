"""Which screen the operator's tool draws and what its one button says: pure, no stand, no browser (m5 §30, #782).

The recipe is the real ``PLATE_TO_NIS``, so that a step's key and its asks are the ones the tool
reads at the stand; the timelines are written by hand, stamp by stamp, as the worker writes them.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from typing import Any

import pytest

from smc.recipes import PLATE_TO_NIS, Ask, Recipe, Step
from smc.recipes.plate_to_nis import MAP_AGAIN
from smc.recipes.plate_to_timelapse import Z_BEFORE_THE_PLATE
from smc.recipes.shape import CHOICE_ASK, MARKS_ASK
from smc.run.document import AskText, RecipeEvent, RecipeTimeline
from smc.ui.guide import RUN_THE_RECIPE, TRY_AGAIN
from smc.ui.tool import (
    CHOICE_NOT_USABLE,
    LABEL_BEGIN,
    LABEL_CONNECT,
    LABEL_FOCUSED,
    LABEL_MARKED,
    LABEL_PLATE_ON,
    LABEL_SAVE_LIST,
    LABEL_TRY_AGAIN,
    LIVE_ACTIVITY,
    NO_TICK_YET,
    ToolState,
    folder_is_open,
    request_card,
    short_folder,
    tool_state,
    xy_arrows,
)

T0 = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
KEYS = [step.key for step in PLATE_TO_NIS.steps]


class Stamps:
    """The events of a timeline, one second apart, each written as the recipe's worker writes it."""

    def __init__(self) -> None:
        self.events: list[RecipeEvent] = []

    def add(
        self, kind: str, step: str, action: str | None = None, **fields: Any
    ) -> Stamps:
        at = T0 + timedelta(seconds=len(self.events))
        self.events.append(
            RecipeEvent(utc=at, kind=kind, step=step, action=action, **fields)  # type: ignore[arg-type]
        )
        return self

    def done(self, *steps: str) -> Stamps:
        """Each step started and ended ``done``."""
        for step in steps:
            self.add("started", step).add("ended", step, how="done")
        return self

    def timeline(self) -> RecipeTimeline:
        return RecipeTimeline(
            recipe=PLATE_TO_NIS.name,
            version=PLATE_TO_NIS.version,
            events=tuple(self.events),
        )


def state(
    timeline: RecipeTimeline | None,
    *,
    connected: bool = True,
    dry_run: bool = False,
    running: str | None = None,
    recipe_pressed: bool = True,
    lacking: bool = False,
    place_lost: bool = False,
) -> ToolState:
    return tool_state(
        PLATE_TO_NIS,
        timeline,
        connected=connected,
        dry_run=dry_run,
        running=running,
        recipe_pressed=recipe_pressed,
        lacking=lacking,
        place_lost=place_lost,
    )


def before(step: str) -> Stamps:
    """Every step before ``step`` ended ``done``."""
    return Stamps().done(*KEYS[: KEYS.index(step)])


def asking(step: str, ask: str, *before_it: tuple[str, str | None]) -> RecipeTimeline:
    """The steps before ``step`` done, ``step`` started, its ``before_it`` actions ended done, then ``ask`` asked."""
    stamps = before(step).add("started", step)
    for action, _how in before_it:
        stamps.add("started", step, action).add("ended", step, action, how="done")
    return stamps.add("asked", step, f"ask {ask}", text="Do it.").timeline()


def test_a_closed_stand_is_the_plate_screen_with_connect() -> None:
    assert state(None, connected=False) == ToolState(
        "plate", "stand", None, LABEL_CONNECT
    )


def test_a_held_stand_with_no_stamp_and_no_question_says_begin() -> None:
    # Open, with nothing stamped and nothing asked: the first press only reaches the plate's
    # question and answers nothing, so it must not say that the plate is on (m5 §30.10 D29).
    assert state(None) == ToolState("plate", "stand", None, LABEL_BEGIN)
    assert state(Stamps().timeline()) == ToolState("plate", "stand", None, LABEL_BEGIN)
    # The closed stand's first press connects, whatever the document holds.
    assert state(None, connected=False).label == LABEL_CONNECT
    # A plate screen with a stamp and no question waiting keeps its old label: the press
    # there is not the recipe's first.
    stand_done = Stamps().done("stand").timeline()
    assert state(stand_done) == ToolState("plate", "plate-on", None, LABEL_PLATE_ON)
    # The question asked: the press answers it.
    assert state(asking("plate-on", "plate-on")).label == LABEL_PLATE_ON


def test_the_plate_ask_is_the_plate_screen_with_the_plate_is_on() -> None:
    timeline = asking("plate-on", "plate-on")

    assert state(timeline) == ToolState("plate", "plate-on", "plate-on", LABEL_PLATE_ON)


def test_a_focus_ask_is_the_focus_screen_and_names_its_ask() -> None:
    # Version 9 asks two focuses: at the map objective (m5 §30.12 D50) and, back since #988
    # (m5 §30.14 D71), at the scan objective; both are the focus screen with the same button.
    timeline = asking("focus-map", "focus-map", ("goto-well", None))

    assert state(timeline) == ToolState(
        "focus", "focus-map", "focus-map", LABEL_FOCUSED
    )
    at_the_scan_objective = asking("focus-scan", "focus-scan", ("goto-well", None))

    assert state(at_the_scan_objective) == ToolState(
        "focus", "focus-scan", "focus-scan", LABEL_FOCUSED
    )


def test_the_recipe_running_is_going_with_no_button() -> None:
    assert state(None, running=RUN_THE_RECIPE) == ToolState(
        "going", "stand", None, None
    )
    midway = before("register").timeline()
    assert state(midway, running=RUN_THE_RECIPE) == ToolState(
        "going", "register", None, None
    )


def test_going_wins_over_a_step_that_ended_failed() -> None:
    # The click that retries a failed step: the activity begins before the worker's first stamp.
    failed = (
        before("register")
        .add("started", "register")
        .add("ended", "register", how="failed", text="it failed")
    )

    assert state(failed.timeline()).screen == "ended"
    assert state(failed.timeline(), running=RUN_THE_RECIPE).screen == "going"


@pytest.mark.parametrize("how", ["failed", "stopped", "refused"])
def test_a_step_that_ended_failed_stopped_or_refused_is_ended_with_try_again(
    how: str,
) -> None:
    timeline = (
        before("map")
        .add("started", "map")
        .add("ended", "map", how=how, text="why")  # type: ignore[arg-type]
        .timeline()
    )

    assert state(timeline) == ToolState("ended", "map", None, LABEL_TRY_AGAIN)


@pytest.mark.parametrize("how", ["failed", "stopped", "refused"])
@pytest.mark.parametrize("step", ["stand", "plate-on"])
def test_a_plate_step_that_ended_not_done_is_ended_not_the_plate_screen(
    step: str, how: str
) -> None:
    # The plate screen is the first question's: a step of it that stopped is *Try again*'s.
    timeline = (
        before(step)
        .add("started", step)
        .add("ended", step, how=how, text="why")  # type: ignore[arg-type]
        .timeline()
    )

    assert state(timeline) == ToolState("ended", step, None, LABEL_TRY_AGAIN)


@pytest.mark.parametrize("how", ["failed", "stopped", "refused"])
def test_a_dry_run_whose_map_step_did_not_end_done_is_not_done(how: str) -> None:
    # A dry run ends after the map *when the map is done*: a map that failed, was stopped
    # or refused is the ended screen with its button, never a recipe with nothing to press.
    timeline = (
        before("map")
        .add("started", "map")
        .add("ended", "map", how=how, text="why")  # type: ignore[arg-type]
        .timeline()
    )

    assert state(timeline, dry_run=True) == ToolState(
        "ended", "map", None, LABEL_TRY_AGAIN
    )


@pytest.mark.parametrize("step", ["stand", "plate-on", "register", "map"])
def test_a_step_started_with_nothing_running_is_ended(step: str) -> None:
    # The process ended in the middle of the step (a restart, a crash).
    timeline = before(step).add("started", step).timeline()

    assert state(timeline) == ToolState("ended", step, None, LABEL_TRY_AGAIN)


def test_no_next_position_is_done() -> None:
    timeline = Stamps().done(*KEYS).timeline()

    assert state(timeline) == ToolState("done", None, None, None)
    # An activity of the bench on a finished recipe changes nothing of the screen.
    assert state(timeline, running="snap").screen == "done"


def test_a_dry_run_whose_map_step_ended_done_is_done() -> None:
    timeline = Stamps().done(*KEYS[: KEYS.index("map") + 1]).timeline()

    assert state(timeline, dry_run=True) == ToolState("done", None, None, None)


def test_a_real_run_whose_map_step_ended_done_is_not_done() -> None:
    timeline = Stamps().done(*KEYS[: KEYS.index("map") + 1]).timeline()

    found = state(timeline, dry_run=False)

    # The next step has not started and nothing is asked: the worker has not stamped it, and
    # nothing runs, so *Try again* is the press that goes on (never a question's screen).
    assert found == ToolState("ended", "scan-objective", None, LABEL_TRY_AGAIN)


def test_a_dry_run_that_did_not_reach_the_map_is_not_done() -> None:
    timeline = Stamps().done(*KEYS[: KEYS.index("map")]).timeline()

    assert state(timeline, dry_run=True) == ToolState(
        "ended", "map", None, LABEL_TRY_AGAIN
    )


def test_another_activity_disables_the_button_with_its_name() -> None:
    plate = asking("plate-on", "plate-on")
    focus = asking("focus-map", "focus-map", ("goto-well", None))

    assert state(plate, running="snap").blocked == "snap is running"
    assert state(plate, running="snap").label == LABEL_PLATE_ON
    assert state(focus, running="snap").blocked == "snap is running"
    assert state(plate).blocked == ""


def test_a_stand_that_is_being_opened_is_going_on_every_screen() -> None:
    # #1204 D5: a connection takes 60 s at a Zeiss whose login hangs, and the page read
    # `smc is waiting for you` over a disabled button all that time.
    ended = (
        before("register")
        .add("started", "register")
        .add("ended", "register", how="failed", text="it failed")
        .timeline()
    )
    screens = {
        "plate": asking("plate-on", "plate-on"),
        "focus": asking("focus-map", "focus-map", ("goto-well", None)),
        "choice": asking("choice", CHOICE_ASK),
        "ended": ended,
    }
    for screen, timeline in screens.items():
        assert state(timeline, connected=False).screen == screen
        opening = state(timeline, connected=False, running="connect")
        assert (opening.screen, opening.label) == ("going", None), screen
    # The marks question is a step of its own recipe (below).
    assert _at_the_marks(marked=True, connected=False).screen == "marks"
    at_marks = _at_the_marks(marked=True, connected=False, running="connect")
    assert (at_marks.screen, at_marks.label) == ("going", None)
    # Before anything is stamped, too.
    assert state(None, connected=False, running="connect") == ToolState(
        "going", "stand", None, None
    )


def test_live_does_not_disable_the_focus_button() -> None:
    focus = asking("focus-map", "focus-map", ("goto-well", None))
    plate = asking("plate-on", "plate-on")

    assert state(focus, running="live") == ToolState(
        "focus", "focus-map", "focus-map", LABEL_FOCUSED, ""
    )
    # Elsewhere Live holds the stand, and the button says so.
    assert state(plate, running="live").blocked == "live is running"


def test_the_actions_the_worker_runs_are_going_though_they_name_the_activity() -> None:
    # Measured on the demo stand: the activity is named for each action (``scan-plan``,
    # ``scan``, ``turn scan``), and ``Run the recipe`` only until the first one.
    timeline = (
        before("map").add("started", "map").add("started", "map", "scan").timeline()
    )
    assert state(timeline, running="scan") == ToolState("going", "map", None, None)

    between = (
        before("map")
        .add("started", "map")
        .add("started", "map", "scan-plan")
        .add("ended", "map", "scan-plan", how="done")
        .timeline()
    )
    assert state(between, running="scan-plan").screen == "going"
    # The first stamp after a question is the answer.
    answered = RecipeEvent(
        utc=T0 + timedelta(hours=1),
        kind="answered",
        step="focus-map",
        action="ask focus-map",
    )
    asked = asking("focus-map", "focus-map", ("goto-well", None))
    timeline = RecipeTimeline(
        recipe="plate-to-nis", version=4, events=(*asked.events, answered)
    )
    assert state(timeline, running="camera-calibration").screen == "going"


def test_between_two_steps_with_an_action_named_the_screen_does_not_flicker() -> None:
    # A step ended ``done`` and the next has not stamped its start: the activity is still
    # named for the last action (``scan``), and the screen is not *Try again*'s.
    timeline = before("register").timeline()

    assert state(timeline, running="scan") == ToolState("going", "register", None, None)


def test_an_action_that_ended_failed_is_going_until_the_step_is_ended() -> None:
    # The worker writes the action's end, then the step's: in between, the activity is still
    # named and the step is open. Nothing for the operator to press yet.
    timeline = (
        before("register")
        .add("started", "register")
        .add("started", "register", "plate-walls")
        .add("ended", "register", "plate-walls", how="failed", text="why")
        .timeline()
    )

    assert state(timeline, running="plate-walls") == ToolState(
        "going", "register", None, None
    )


def test_an_activity_that_is_the_operators_is_not_the_recipe() -> None:
    # Live at a question and a tool of the bench after a failed step: the worker is not running.
    focus = asking("focus-map", "focus-map", ("goto-well", None))
    failed = (
        before("map")
        .add("started", "map")
        .add("ended", "map", how="failed", text="why")
        .timeline()
    )

    assert state(focus, running="live").screen == "focus"
    assert state(failed, running="scan") == ToolState(
        "ended", "map", None, LABEL_TRY_AGAIN, "scan is running"
    )


@pytest.mark.parametrize("step", ["plate-on", "register", "focus-map", "map"])
def test_an_activity_is_the_operators_when_the_process_never_ran_the_recipe(
    step: str,
) -> None:
    # A restart in the middle of a step, with Live started on the bench: the last stamp is
    # the step's start, but this process has no worker. An activity's name is shared by the
    # worker's actions and the expert's tools, so it is no evidence of one (m5 §30.10 D30).
    timeline = before(step).add("started", step).timeline()

    never = state(timeline, running="live", recipe_pressed=False)

    assert never == ToolState("ended", step, None, LABEL_TRY_AGAIN, "live is running")
    # After the process's first press the same stamps and the same activity are the worker's.
    ran = state(timeline, running="live", recipe_pressed=True)
    assert ran == ToolState("going", step, None, None)


def test_an_answer_stamped_before_a_restart_is_not_the_workers_either() -> None:
    # The last stamp is the answer the worker wrote just before the process ended.
    asked = asking("focus-map", "focus-map", ("goto-well", None))
    answered = RecipeEvent(
        utc=T0 + timedelta(hours=1),
        kind="answered",
        step="focus-map",
        action="ask focus-map",
    )
    timeline = RecipeTimeline(
        recipe="plate-to-nis", version=4, events=(*asked.events, answered)
    )

    ran = state(timeline, running="camera-calibration", recipe_pressed=True)
    never = state(timeline, running="camera-calibration", recipe_pressed=False)

    assert ran.screen == "going"
    assert never.screen == "ended"
    assert never.blocked == "camera-calibration is running"


def test_the_recipe_running_is_going_whether_or_not_it_was_pressed_in_this_process() -> (
    None
):
    # ``Run the recipe`` is the worker itself: nothing but the recipe's own press names it.
    assert state(None, running=RUN_THE_RECIPE, recipe_pressed=False).screen == "going"


def test_a_stand_that_lacks_a_need_has_no_button_on_any_screen_but_going_and_done() -> (
    None
):
    # m5 §35 D6: a stand that lacks something the recipe needs would fail the same way at
    # every press (the profile does not change while the service runs) or write what the
    # operator could not undo, so no screen but the two that are not a place to press has a
    # button, a closed stand included: its *Connect the stand* is the stand's, not the
    # recipe's.
    focus = asking("focus-map", "focus-map", ("goto-well", None))
    ended = (
        before("map")
        .add("started", "map")
        .add("ended", "map", how="failed", text="why")
        .timeline()
    )
    for connected in (True, False):
        for screen, found, plain in (
            ("plate", state(None, connected=connected, lacking=True), state(None)),
            (
                "plate",
                state(
                    asking("plate-on", "plate-on"), connected=connected, lacking=True
                ),
                state(asking("plate-on", "plate-on")),
            ),
            ("focus", state(focus, connected=connected, lacking=True), state(focus)),
            (
                "marks",
                _at_the_marks(marked=True, connected=connected, lacking=True),
                _at_the_marks(marked=True),
            ),
            (
                "choice",
                _at_the_choice(connected=connected, lacking=True),
                _at_the_choice(),
            ),
            ("ended", state(ended, connected=connected, lacking=True), state(ended)),
        ):
            assert found.screen == screen, (screen, connected)
            assert found.label is None, (screen, connected)
            assert found.blocked == "", (screen, connected)
            # The same position with nothing lacking has its button, as before.
            assert plain.label is not None, screen
    # ``going`` and ``done`` are not a place to press and are unchanged.
    assert state(None, running=RUN_THE_RECIPE, lacking=True).screen == "going"
    finished = Stamps().done(*KEYS).timeline()
    assert state(finished, lacking=True).screen == "done"
    # A question that waits keeps its key on the screen that has no button.
    assert state(focus, lacking=True).ask == "focus-map"
    # A held stand that lacks nothing is as before: one press of the recipe, a closed one connects.
    assert state(None).label == LABEL_BEGIN
    assert state(None, connected=False).label == LABEL_CONNECT


def test_a_closed_stand_after_a_restart_asks_to_connect_before_any_answer() -> None:
    # The service restarted at the focus question: the press must connect, not answer it.
    focus = asking("focus-map", "focus-map", ("goto-well", None))

    found = state(focus, connected=False)

    assert (found.screen, found.step, found.ask) == (
        "focus",
        "focus-map",
        "focus-map",
    )
    assert found.label == LABEL_CONNECT
    failed = (
        before("map").add("started", "map").add("ended", "map", how="failed").timeline()
    )
    assert state(failed, connected=False).label == LABEL_CONNECT


def test_the_texts_that_name_the_next_click_name_the_ended_screens_button() -> None:
    # ``smc.recipes`` imports no UI, so the words it says and the label the tool draws are
    # two constants: this keeps them one (m5 §30 D7).
    assert f"press {LABEL_TRY_AGAIN} " in MAP_AGAIN
    assert TRY_AGAIN == LABEL_TRY_AGAIN


def test_the_folder_is_open_until_the_plate_question_is_answered() -> None:
    # m5 §33 D3: the folder of the plate can be changed while the recipe's next step is one of
    # the plate screen's, and only then.
    assert folder_is_open(PLATE_TO_NIS, None)  # a document with no stamp
    assert folder_is_open(PLATE_TO_NIS, Stamps().timeline())
    stand_failed = (
        Stamps()
        .add("started", "stand")
        .add("ended", "stand", how="failed", text="why")
        .timeline()
    )
    assert folder_is_open(
        PLATE_TO_NIS, stand_failed
    )  # an ended stand step is the plate screen
    stand_done = Stamps().done("stand").timeline()
    assert folder_is_open(PLATE_TO_NIS, stand_done)
    posted = asking("plate-on", "plate-on")
    assert folder_is_open(PLATE_TO_NIS, posted)  # the question is posted, not answered
    answered = Stamps().done("stand", "plate-on").timeline()
    assert not folder_is_open(PLATE_TO_NIS, answered)  # its answer is the next stamp
    later = asking("focus-map", "focus-map", ("goto-well", None))
    assert not folder_is_open(PLATE_TO_NIS, later)
    finished = Stamps().done(*KEYS).timeline()
    assert not folder_is_open(PLATE_TO_NIS, finished)


@pytest.mark.parametrize(
    ("path", "flavour", "expected"),
    [
        (
            "C:/smc/runs/plate-2026-12-11-2",
            PureWindowsPath,
            "...\\runs\\plate-2026-12-11-2",
        ),
        (
            "/srv/smc/runs/plate-2026-12-11-2",
            PurePosixPath,
            ".../runs/plate-2026-12-11-2",
        ),
        ("//server/share/lab/data/plate-1", PureWindowsPath, "...\\data\\plate-1"),
        ("C:/runs/plate-1", PureWindowsPath, "C:\\runs\\plate-1"),
        ("/runs/plate-1", PurePosixPath, "/runs/plate-1"),
        ("C:/plate-1", PureWindowsPath, "C:\\plate-1"),
        ("/", PurePosixPath, "/"),
    ],
)
def test_a_folder_is_shortened_to_its_last_two_components_on_either_flavour(
    path: str, flavour: type[PurePath], expected: str
) -> None:
    # The separator is the folder's own, so that a Windows value is tested on any platform;
    # ``...`` is ASCII (the line is drawn on a PC whose console may not be UTF-8).
    assert short_folder(flavour(path)) == expected
    assert short_folder(flavour(path)).isascii()


def test_a_folder_is_shortened_to_the_parts_asked_for() -> None:
    folder = PurePosixPath("/a/b/c/d")
    assert short_folder(folder, parts=1) == ".../d"
    assert short_folder(folder, parts=3) == ".../b/c/d"
    assert short_folder(folder, parts=4) == "/a/b/c/d"


def _marks_recipe() -> Recipe:
    """``PLATE_TO_NIS``'s steps through ``map``, then a step that asks ``MARKS_ASK`` (timelapse D27)."""
    steps = PLATE_TO_NIS.steps
    at = KEYS.index("map") + 1
    marks = Step(
        "marks",
        lambda f: "The marks",
        (Ask(MARKS_ASK, lambda f: "Mark each embryo."),),
        lambda f: None,
    )
    return dataclasses.replace(
        PLATE_TO_NIS, name="toy-marks", steps=(*steps[:at], marks)
    )


def _at_the_marks(
    *,
    marked: bool,
    running: str | None = None,
    connected: bool = True,
    lacking: bool = False,
) -> ToolState:
    recipe = _marks_recipe()
    keys = [step.key for step in recipe.steps]
    stamps = Stamps().done(*keys[: keys.index("marks")]).add("started", "marks")
    stamps.add("asked", "marks", f"ask {MARKS_ASK}", text="Mark each embryo.")
    timeline = RecipeTimeline(
        recipe=recipe.name, version=recipe.version, events=tuple(stamps.events)
    )
    return tool_state(
        recipe,
        timeline,
        connected=connected,
        dry_run=False,
        running=running,
        marked=marked,
        lacking=lacking,
    )


def test_the_marks_ask_is_the_marks_screen() -> None:
    # Timelapse D27: the question whose key is MARKS_ASK is the marks screen, with its own
    # label; any other question stays the focus screen.
    assert _at_the_marks(marked=True) == ToolState(
        "marks", "marks", MARKS_ASK, LABEL_MARKED
    )
    focus = asking("focus-map", "focus-map", ("goto-well", None))
    assert state(focus).screen == "focus"


def test_the_marks_button_is_blocked_with_no_mark() -> None:
    assert _at_the_marks(marked=False).blocked == NO_TICK_YET
    assert _at_the_marks(marked=True).blocked == ""
    # Live does not block it, as on the focus screen: the tool ends Live for the operator.
    assert _at_the_marks(marked=True, running=LIVE_ACTIVITY).blocked == ""
    # Another activity does, by its name, before the missing mark is said.
    assert _at_the_marks(marked=False, running="scan").blocked == "scan is running"
    # A closed stand connects first, whatever the marks.
    assert _at_the_marks(marked=False, connected=False).label == LABEL_CONNECT


def _at_the_choice(
    *,
    route_problem: str | None = None,
    running: str | None = None,
    connected: bool = True,
    dry_run: bool = False,
    lacking: bool = False,
) -> ToolState:
    """The real ``PLATE_TO_NIS`` at the question of the fields: every step before ``choice`` done, the ask asked."""
    timeline = asking("choice", CHOICE_ASK)
    return tool_state(
        PLATE_TO_NIS,
        timeline,
        connected=connected,
        dry_run=dry_run,
        running=running,
        route_problem=route_problem,
        lacking=lacking,
    )


def test_the_choice_ask_is_the_choice_screen_with_save() -> None:
    # m5 §34 D2: the question whose key is CHOICE_ASK is the choice screen, its button saves
    # the list; the screen is not focus, and no other question became it.
    assert _at_the_choice() == ToolState(
        "choice", "choice", CHOICE_ASK, LABEL_SAVE_LIST
    )
    assert LABEL_SAVE_LIST == "Save the list for NIS-Elements"
    assert (
        state(asking("focus-map", "focus-map", ("goto-well", None))).screen == "focus"
    )
    # A closed stand connects first, whatever the choice: the press after a restart opens it.
    assert _at_the_choice(connected=False).label == LABEL_CONNECT
    assert _at_the_choice(connected=False).screen == "choice"


def test_save_is_blocked_by_a_route_that_is_not_usable() -> None:
    problem = "the last run of route ended stopped; run it again"

    blocked = _at_the_choice(route_problem=problem).blocked

    assert blocked == CHOICE_NOT_USABLE.format(why=problem)
    assert problem in blocked
    # A usable record blocks nothing, and the label is the same either way.
    assert _at_the_choice(route_problem=None).blocked == ""
    assert _at_the_choice(route_problem=problem).label == LABEL_SAVE_LIST
    # The problem is the choice screen's alone: the marks and focus screens never read it.
    focus = tool_state(
        PLATE_TO_NIS,
        asking("focus-map", "focus-map", ("goto-well", None)),
        connected=True,
        dry_run=False,
        running=None,
        route_problem=problem,
    )
    assert focus.blocked == ""


def test_save_is_blocked_while_a_choice_is_made() -> None:
    # *Choose again* runs ``route`` as one activity: while it goes, the press is refused with
    # the activity's name, before any problem of the record it replaces is said.
    assert _at_the_choice(running="route").blocked == "route is running"
    assert (
        _at_the_choice(running="route", route_problem="it is running").blocked
        == "route is running"
    )
    # The recipe is not the worker then: the screen stays the choice, not going.
    assert _at_the_choice(running="route").screen == "choice"
    # Live, which ends for the focus and marks screens, does not for the list's save.
    assert (
        _at_the_choice(running=LIVE_ACTIVITY).blocked == f"{LIVE_ACTIVITY} is running"
    )


def test_the_tool_state_imports_without_panel() -> None:
    # A ``None`` in ``sys.modules`` makes any import of the name raise: the pure state is
    # the part of the tool a test (and the algorithm track's tooling) reads with no UI extra.
    code = (
        "import sys\n"
        "sys.modules['panel'] = None\n"
        "sys.modules['bokeh'] = None\n"
        "import smc.ui.tool\n"
    )

    # No `-I`: the interpreter keeps PYTHONPATH, so it imports the code under test
    # (`scripts/dev/mutant.py` puts a copy's `src` there). Its traceback is UTF-8 whatever the
    # console's code page, so that a path with an accent cannot hide the message (Windows).
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
        check=False,
    )

    assert done.returncode == 0, done.stderr


def test_a_lost_place_ends_every_question_with_no_button_and_changes_no_going_nor_done() -> (
    None
):
    # timelapse §4.5 D60: every press of the recipe would be refused, so none is offered.
    asked = asking("focus-map", "focus-map")
    assert state(asked, place_lost=True) == ToolState("ended", "focus-map", None, None)
    going = state(asked, place_lost=True, running=RUN_THE_RECIPE)
    assert going == state(asked, running=RUN_THE_RECIPE)
    over = Stamps().done(*KEYS).timeline()
    assert state(over, place_lost=True) == state(over)


def test_a_stand_that_states_one_side_names_its_axes() -> None:
    # A side nobody measured is never named.
    names = [name for name, _way in xy_arrows("+X", None)]
    assert names == [name for name, _way in xy_arrows(None, None)]
    assert names == ["X -", "X +", "Y -", "Y +"]
    assert dict(xy_arrows("+Y", "+X")) == {
        "Left": (0, -1),
        "Right": (0, 1),
        "Back": (1, 0),
        "Front": (-1, 0),
    }


def test_the_plate_card_says_the_turn_first_while_z_is_in_doubt() -> None:
    # timelapse §4.9 D83: the headline and the why are the turn's, the question's own steps
    # follow, and the button is the state's.
    asked = AskText(
        headline="Put the plate on", steps=("click the wells",), why="Turns."
    )
    waiting = ToolState("plate", "plate-on", "plate-on", LABEL_PLATE_ON)
    first = Z_BEFORE_THE_PLATE.format()

    card = request_card(asked, asked.sentence(), waiting, connected=True, z_first=first)

    assert card.headline == "Before the plate goes on, turn the objective once"
    assert card.steps == (
        "With nothing on the stage, turn to another objective and back on the stand's "
        "touch screen",
        "Close smc and start it again: Disconnect then Connect is not enough",
        "Click the wells",
    )
    assert card.press == f'Press "{LABEL_PLATE_ON}"'
    # FM-14: the press confirms the turns the question names, so they are still said.
    assert card.why == f"Why: {first.why} Turns."
    # Connect and Begin say what they said: nothing waits for an answer there.
    closed = ToolState("plate", "stand", None, LABEL_CONNECT)
    begin = ToolState("plate", "stand", None, LABEL_BEGIN)
    for state_now, connected in ((closed, False), (begin, True)):
        assert request_card(
            None, "", state_now, connected=connected, z_first=first
        ) == request_card(None, "", state_now, connected=connected)
