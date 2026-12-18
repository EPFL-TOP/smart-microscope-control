"""A recipe's ``Run`` with ``failed_words`` ends its step in the recipe's words (m5 §30.14 D72).

Through the session, as *Run the recipe* runs it. A stand-in registered as ``cells`` ends the
way the test says (it raises ``PluginRunError``, or it asks for STOP and stops on a move); the
recipe has one step whose ``Run`` carries the hook. The plugin's sentences are written for the
bench and the tool's operator has one button, so the step's ``ended`` event and the strip say
what to do there, while the action's own ``ended`` event keeps the plugin's words.
"""

from __future__ import annotations

from collections.abc import Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.errors import MotionStoppedError
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.errors import PluginRunError
from smc.plugins.registry import GROUP
from smc.recipes import AskFor, Recipe, RecipeFacts, Run, Step
from smc.run import RecipeEvent, RunDocument, StageStatus
from smc.testing import FakeCore
from smc.ui.session import StandSession

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0
#: What the stand-in says when it fails: a plugin's sentence, written for the bench.
PLUGIN_SAYS = "the check could not read this field: move to a field with cells"
#: What the hook adds: the recipe's words for the tool.
RECIPE_SAYS = "ask an expert on the bench"


class ProbeParams(PluginParams):
    pass


class ProbeResult(PluginResult):
    pass


class Probe:
    """A stand-in for a stage that fails, or is stopped on a move, as ``mode`` says."""

    name = provides = "cells"
    Params = ProbeParams
    Result = ProbeResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    summary = "A test stand-in that fails."
    #: ``fail`` or ``stop``: the test sets it before the recipe runs.
    mode: ClassVar[str] = "fail"
    #: The session whose STOP the ``stop`` mode presses, set by the fixture.
    held: ClassVar[StandSession | None] = None

    def run(self, microscope: Any, params: ProbeParams, ctx: RunContext) -> ProbeResult:
        if self.mode == "stop":
            assert self.held is not None
            self.held.stop()
            raise MotionStoppedError("xy_stage XY")
        raise PluginRunError("cells", PLUGIN_SAYS)


class Hook:
    """``failed_words`` that remembers what it was given: how many times, and the record it saw."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.records: list[StageStatus | None] = []

    def __call__(self, facts: RecipeFacts, words: str) -> str:
        self.calls.append(words)
        record = facts.document.provider("cells")
        self.records.append(None if record is None else record.status)
        return f"{RECIPE_SAYS}; the plugin said: {words}"


def _recipe(
    hook: Hook,
    *,
    pairs: Any = lambda f: (),
    asks: AskFor | None = None,
    failed_words: Any = "hook",
) -> Recipe:
    return Recipe(
        name="failed-words",
        version=1,
        title="The failed words",
        steps=(
            Step(
                "check",
                lambda f: "The check",
                (
                    Run(
                        "cells",
                        pairs,
                        asks=asks,
                        failed_words=hook if failed_words == "hook" else failed_words,
                    ),
                ),
                lambda f: f.unusable("cells"),
            ),
        ),
    )


@pytest.fixture
def session(tmp_path: Path) -> Iterator[StandSession]:
    stand = Microscope.from_core(cast("Any", FakeCore.demo_like()), Profile.demo())
    held = StandSession(
        stand,
        tmp_path / "run.json",
        entry_points=[EntryPoint(name="cells", value=f"{__name__}:Probe", group=GROUP)],
    )
    Probe.mode = "fail"
    Probe.held = held
    try:
        yield held
    finally:
        Probe.held = None
        held.close()


def _run(session: StandSession, tmp_path: Path, recipe: Recipe) -> list[RecipeEvent]:
    session.run_recipe(recipe)
    assert session.join(WAIT_S), "the recipe did not end"
    timeline = RunDocument.load(tmp_path / "run.json").recipe
    assert timeline is not None
    return list(timeline.events)


def _ended(events: list[RecipeEvent], *, action: str | None) -> RecipeEvent:
    found = [e for e in events if e.kind == "ended" and e.action == action]
    assert len(found) == 1, [(e.kind, e.action, e.how) for e in events]
    return found[0]


def test_a_failed_run_ends_its_step_with_the_recipes_words_and_its_action_with_the_plugins(
    session: StandSession, tmp_path: Path
) -> None:
    hook = Hook()

    events = _run(session, tmp_path, _recipe(hook))

    action = _ended(events, action="cells")
    step = _ended(events, action=None)
    assert action.how == "failed"
    assert step.how == "failed"
    # The action's event keeps what the plugin said, the bench's sentence and nothing else.
    assert PLUGIN_SAYS in action.text
    assert RECIPE_SAYS not in action.text
    # The step's event, and the strip, say what to do on the tool, the plugin's words kept.
    assert step.text == f"{RECIPE_SAYS}; the plugin said: {hook.calls[0]}"
    assert PLUGIN_SAYS in step.text
    line = session.status().recipe
    assert line is not None
    assert RECIPE_SAYS in line.text


def test_the_words_are_read_from_the_facts_after_the_run(
    session: StandSession, tmp_path: Path
) -> None:
    hook = Hook()

    _run(session, tmp_path, _recipe(hook))

    # The facts the hook got were read after the run: they hold the record the run wrote,
    # which the facts before the action could not.
    assert hook.records == [StageStatus.failed]


def test_a_refused_run_keeps_its_own_words(
    session: StandSession, tmp_path: Path
) -> None:
    hook = Hook()

    events = _run(
        session, tmp_path, _recipe(hook, pairs=lambda f: "choose the wells first")
    )

    step = _ended(events, action=None)
    assert step.how == "refused"
    assert step.text.endswith("choose the wells first")
    assert hook.calls == []


def test_a_stopped_run_keeps_its_own_words(
    session: StandSession, tmp_path: Path
) -> None:
    Probe.mode = "stop"
    hook = Hook()

    events = _run(session, tmp_path, _recipe(hook))

    step = _ended(events, action=None)
    assert step.how == "stopped"
    assert "stopped by STOP" in step.text
    assert hook.calls == []


def test_a_run_that_ends_asking_is_the_asks_branchs_and_not_the_hooks(
    session: StandSession, tmp_path: Path
) -> None:
    hook = Hook()
    asking = AskFor("probe", lambda f: "B2", lambda f, well: f"focus in {well}")

    events = _run(session, tmp_path, _recipe(hook, asks=asking))

    # The ask's drive to the well came first (it was tried: the stand has no plate to drive
    # on, so it ended the step in its own words), and the hook was not consulted.
    assert [e.action for e in events if e.kind == "started"] == [
        None,
        "cells",
        "goto-well",
    ]
    assert RECIPE_SAYS not in _ended(events, action=None).text
    assert hook.calls == []


def test_without_the_hook_the_step_ends_with_the_plugins_words(
    session: StandSession, tmp_path: Path
) -> None:
    events = _run(session, tmp_path, _recipe(Hook(), failed_words=None))

    action = _ended(events, action="cells")
    step = _ended(events, action=None)
    assert step.text == action.text
    assert PLUGIN_SAYS in step.text


def test_a_hook_that_raises_keeps_the_plugins_words(
    session: StandSession, tmp_path: Path
) -> None:
    # A bug in a recipe's words must not end the recipe with no line: the plugin's words are
    # true, and the step still ends (FM-98).
    def broken(facts: RecipeFacts, words: str) -> str:
        raise ValueError("the hook is wrong")

    events = _run(session, tmp_path, _recipe(Hook(), failed_words=broken))

    action = _ended(events, action="cells")
    step = _ended(events, action=None)
    assert step.how == "failed"
    assert step.text == action.text


def test_a_hook_that_is_given_no_facts_keeps_the_plugins_words(
    session: StandSession, tmp_path: Path
) -> None:
    # Facts that cannot be read after the run (the run document held for longer than the
    # retries, FM-24) leave the plugin's words: the step still ends, in what it has.
    hook = Hook()
    original = session._recipe_facts
    reads = {"n": 0}

    def facts_then_none() -> Any:
        reads["n"] += 1
        # The press reads the facts once for the recipe's needs (m5 §35 D5), then the loop
        # reads them at the step's start, at the action, and once after the run: the fourth
        # read is the one the hook is given.
        return original() if reads["n"] < 4 else "run document: held by another process"

    session._recipe_facts = facts_then_none  # type: ignore[method-assign]

    events = _run(session, tmp_path, _recipe(hook))

    action = _ended(events, action="cells")
    step = _ended(events, action=None)
    assert hook.calls == []
    assert step.text == action.text
