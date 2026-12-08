"""Which screen the operator's tool draws and what its one button says: pure, no stand, no browser (m5 §30, #782).

The recipe is the real ``PLATE_TO_NIS``, so that a step's key and its asks are the ones the tool
reads at the stand; the timelines are written by hand, stamp by stamp, as the worker writes them.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from smc.recipes import PLATE_TO_NIS
from smc.recipes.plate_to_nis import MAP_AGAIN
from smc.run.document import RecipeEvent, RecipeTimeline
from smc.ui.guide import RUN_THE_RECIPE, TRY_AGAIN
from smc.ui.tool import (
    LABEL_CONNECT,
    LABEL_FOCUSED,
    LABEL_PLATE_ON,
    LABEL_TRY_AGAIN,
    ToolState,
    tool_state,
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
) -> ToolState:
    return tool_state(
        PLATE_TO_NIS,
        timeline,
        connected=connected,
        dry_run=dry_run,
        running=running,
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
    # Open, with nothing asked yet: the first press only reaches the plate's question.
    assert state(None) == ToolState("plate", "stand", None, LABEL_PLATE_ON)


def test_the_plate_ask_is_the_plate_screen_with_the_plate_is_on() -> None:
    timeline = asking("plate-on", "plate-on")

    assert state(timeline) == ToolState("plate", "plate-on", "plate-on", LABEL_PLATE_ON)


@pytest.mark.parametrize(
    ("step", "ask", "key"),
    [
        ("focus-register", "focus-register", "focus-register"),
        ("focus-scan", "focus-scan", "focus-scan"),
        # The scan's question names the well it waits for (m5 §28.9): the key says which.
        ("scan", "focus-well B3", "focus-well B3"),
    ],
)
def test_a_focus_ask_is_the_focus_screen_and_names_its_ask(
    step: str, ask: str, key: str
) -> None:
    if step == "scan":
        timeline = (
            before(step)
            .add("started", step)
            .add("started", step, "scan")
            .add("ended", step, "scan", how="failed", text="waits for B3")
            .add("started", step, "goto-well")
            .add("ended", step, "goto-well", how="done")
            .add("asked", step, f"ask {ask}", text="Focus in B3.")
            .timeline()
        )
    else:
        timeline = asking(step, ask, ("goto-well", None))

    assert state(timeline) == ToolState("focus", step, key, LABEL_FOCUSED)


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
    focus = asking("focus-register", "focus-register", ("goto-well", None))

    assert state(plate, running="snap").blocked == "snap is running"
    assert state(plate, running="snap").label == LABEL_PLATE_ON
    assert state(focus, running="snap").blocked == "snap is running"
    assert state(plate).blocked == ""
    # A closed stand that is opening: the button waits for it.
    assert state(None, connected=False, running="connect") == ToolState(
        "plate", "stand", None, LABEL_CONNECT, "connect is running"
    )


def test_live_does_not_disable_the_focus_button() -> None:
    focus = asking("focus-register", "focus-register", ("goto-well", None))
    plate = asking("plate-on", "plate-on")

    assert state(focus, running="live") == ToolState(
        "focus", "focus-register", "focus-register", LABEL_FOCUSED, ""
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
        step="focus-scan",
        action="ask focus-scan",
    )
    asked = asking("focus-scan", "focus-scan", ("goto-well", None))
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
    focus = asking("focus-register", "focus-register", ("goto-well", None))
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


def test_a_closed_stand_after_a_restart_asks_to_connect_before_any_answer() -> None:
    # The service restarted at the focus question: the press must connect, not answer it.
    focus = asking("focus-register", "focus-register", ("goto-well", None))

    found = state(focus, connected=False)

    assert (found.screen, found.step, found.ask) == (
        "focus",
        "focus-register",
        "focus-register",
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
