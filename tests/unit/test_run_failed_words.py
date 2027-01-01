"""A recipe's ``Run`` with ``failed_words`` ends its step in the recipe's words (m5 §30.14 D72, D111-D113).

Through the session, as *Run the recipe* runs it. Stand-ins registered as ``cells`` and
``camera-calibration`` end the way the test says (they raise, or ask for STOP and stop on a
move); the recipe has one step whose ``Run`` carries the hook. The plugin's sentences are
written for the bench and the tool's operator has one button, so the step's ``ended`` event and
the strip say what to do there, while the action's own ``ended`` event keeps the plugin's words.
The words depend on the cause of the failure, so each cause has a test with the recipe's own hook.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, Literal, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.errors import MicroscopeHaltedError, MotionStoppedError
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.errors import NoFieldError, PluginRunError
from smc.plugins.registry import GROUP
from smc.plugins.slots import CameraCalibration
from smc.recipes import PLATE_TO_NIS, AskFor, Recipe, RecipeFacts, Run, Step
from smc.recipes.plate_to_nis import CHECK_ON_THE_BENCH, ROUTE_ON_THE_BENCH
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


#: An error a stand-in raises, as its class and arguments, so that each run raises a fresh one
#: (a kept instance would keep the stand-in's frames, FM-98).
Raised = tuple[type[BaseException], tuple[Any, ...]]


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
    #: What ``fail`` raises; the plugin's own refusal when the test sets nothing.
    raises: ClassVar[Raised | None] = None
    #: The session whose STOP the ``stop`` mode presses, set by the fixture.
    held: ClassVar[StandSession | None] = None

    def run(self, microscope: Any, params: ProbeParams, ctx: RunContext) -> ProbeResult:
        if self.mode == "stop":
            assert self.held is not None
            self.held.stop()
            raise MotionStoppedError("xy_stage XY")
        kind, args = self.raises or (PluginRunError, ("cells", PLUGIN_SAYS))
        raise kind(*args)


class CalibrationProbe:
    """A stand-in for ``camera-calibration``: it raises ``raises``, or returns a calibration of ``objective``."""

    name = provides = "camera-calibration"
    Params = ProbeParams
    Result = CameraCalibration
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    summary = "A test stand-in for the camera calibration."
    raises: ClassVar[Raised | None] = None
    objective: ClassVar[str | None] = None

    def run(
        self, microscope: Any, params: ProbeParams, ctx: RunContext
    ) -> CameraCalibration:
        if self.raises is not None:
            kind, args = self.raises
            raise kind(*args)
        return CameraCalibration(
            objective=self.objective,
            image_shape_px=(384, 512),
            matrix_um_per_px=((0.5, 0.0), (0.0, -0.5)),
            pixel_size_um=0.5,
            rotation_deg=0.0,
            mirrored=True,
            residual_um=0.01,
            response=0.97,
            return_error_um=None,
            step_um=48.0,
        )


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
        entry_points=[
            EntryPoint(name="cells", value=f"{__name__}:Probe", group=GROUP),
            EntryPoint(
                name="camera-calibration",
                value=f"{__name__}:CalibrationProbe",
                group=GROUP,
            ),
        ],
    )
    Probe.mode = "fail"
    Probe.raises = None
    Probe.held = held
    CalibrationProbe.raises = None
    CalibrationProbe.objective = None
    try:
        yield held
    finally:
        Probe.held = None
        Probe.raises = None
        CalibrationProbe.raises = None
        held.close()


def _recipes_words(step_key: str) -> Callable[[RecipeFacts, str], str]:
    """The hook of ``plate-to-nis``'s own step ``step_key``: what the stand's words are."""
    (step,) = (s for s in PLATE_TO_NIS.steps if s.key == step_key)
    (run,) = (a for a in step.actions if isinstance(a, Run))
    assert run.failed_words is not None
    return run.failed_words


def _one_run(
    plugin: str, step_key: str, into: Literal["run-doc", "objective-doc"] = "run-doc"
) -> Recipe:
    """A recipe of one step that runs ``plugin`` with the words of ``plate-to-nis``'s ``step_key``."""
    return Recipe(
        name="failed-words",
        version=1,
        title="The failed words",
        steps=(
            Step(
                "check",
                lambda f: "The check",
                (Run(plugin, into=into, failed_words=_recipes_words(step_key)),),
                lambda f: None,
            ),
        ),
    )


def _calibration_recipe(
    into: Literal["run-doc", "objective-doc"] = "run-doc",
) -> Recipe:
    return _one_run("camera-calibration", "calibrate-scan", into)


def _route_recipe() -> Recipe:
    # ``fields`` runs ``route``; the ``cells`` stand-in wears its words.
    return _one_run("cells", "fields")


def _latest(events: list[RecipeEvent], *, action: str | None) -> RecipeEvent:
    """The latest ``ended`` event of ``action`` (``None``: the step's own)."""
    return [e for e in events if e.kind == "ended" and e.action == action][-1]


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


# -------------------------------------- one test per cause, with the recipe's own hooks
# m5 §30.14 D111-D113 (#1024): the words depend on what ended the run, read from the facts'
# ``run_failure``, never from the sentence.


def test_a_plugins_own_refusal_of_the_calibration_gets_the_bench_advice(
    session: StandSession, tmp_path: Path
) -> None:
    CalibrationProbe.raises = (PluginRunError, ("camera-calibration", PLUGIN_SAYS))

    events = _run(session, tmp_path, _calibration_recipe())

    action = _ended(events, action="camera-calibration")
    step = _ended(events, action=None)
    assert step.how == "failed"
    assert PLUGIN_SAYS in action.text
    assert step.text == CHECK_ON_THE_BENCH.format(words=action.text)


def test_the_same_refusal_pressed_again_still_gets_the_bench_advice(
    session: StandSession, tmp_path: Path
) -> None:
    # Two identical refusals end in equal ``_Ended`` tuples: only their identity says that the
    # second press ran something, so a comparison by value would drop the advice.
    CalibrationProbe.raises = (PluginRunError, ("camera-calibration", PLUGIN_SAYS))
    recipe = _calibration_recipe()
    _run(session, tmp_path, recipe)

    second = _run(session, tmp_path, recipe)

    action = _latest(second, action="camera-calibration")
    step = _latest(second, action=None)
    assert step.text == CHECK_ON_THE_BENCH.format(words=action.text)


def test_a_halted_stand_keeps_the_words_that_say_resume(
    session: StandSession, tmp_path: Path
) -> None:
    # "ask an expert to do that on the bench" points at nothing after a halt: the operator
    # has a Resume button.
    CalibrationProbe.raises = (MicroscopeHaltedError, ())

    events = _run(session, tmp_path, _calibration_recipe())

    action = _ended(events, action="camera-calibration")
    step = _ended(events, action=None)
    assert step.text == action.text
    assert "press Resume" in step.text
    assert "expert" not in step.text


def test_a_camera_fault_keeps_its_own_words(
    session: StandSession, tmp_path: Path
) -> None:
    CalibrationProbe.raises = (RuntimeError, ("the camera gave no frame",))

    events = _run(session, tmp_path, _calibration_recipe())

    action = _ended(events, action="camera-calibration")
    step = _ended(events, action=None)
    assert step.text == action.text
    assert "the camera gave no frame" in step.text
    assert "expert" not in step.text


def test_a_folder_that_cannot_be_made_keeps_its_words_after_an_earlier_refusal(
    session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The failed run of the first press stays in the session: an action that runs nothing (the
    # folder is not made) must not take its kind, and so the advice of an earlier press.
    CalibrationProbe.raises = (PluginRunError, ("camera-calibration", PLUGIN_SAYS))
    recipe = _calibration_recipe("objective-doc")
    first = _run(session, tmp_path, recipe)
    assert "ask an expert" in _latest(first, action=None).text
    folder = session.calibrations_folder
    shutil.rmtree(folder)
    made = Path.mkdir

    def refuse(self: Path, *args: Any, **kwargs: Any) -> None:
        # A folder the account may not make (a read-only share), and no other.
        if self == folder:
            raise PermissionError(13, "Permission denied", str(self))
        made(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", refuse)

    second = _run(session, tmp_path, recipe)

    action = _latest(second, action="camera-calibration")
    step = _latest(second, action=None)
    assert "could not make" in action.text
    assert step.text == action.text
    assert "expert" not in step.text


def test_a_record_of_another_objective_keeps_its_words(
    session: StandSession, tmp_path: Path
) -> None:
    CalibrationProbe.objective = "not the objective in place"

    events = _run(session, tmp_path, _calibration_recipe("objective-doc"))

    action = _ended(events, action="camera-calibration")
    step = _ended(events, action=None)
    assert action.how == "failed"
    assert "not the objective in place" in action.text
    assert step.text == action.text
    assert "expert to do that" not in step.text


def test_no_field_chosen_says_start_a_new_plate(
    session: StandSession, tmp_path: Path
) -> None:
    Probe.raises = (NoFieldError, ("route", PLUGIN_SAYS))

    events = _run(session, tmp_path, _route_recipe())

    action = _ended(events, action="cells")
    step = _ended(events, action=None)
    assert step.how == "failed"
    assert step.text.startswith("no ")
    assert "start a new plate" in step.text
    assert step.text.endswith(f"route said: {action.text}")


@pytest.mark.parametrize(
    "error",
    [(PluginRunError, ("route", PLUGIN_SAYS)), (RuntimeError, (PLUGIN_SAYS,))],
    ids=["refusal", "code"],
)
def test_a_route_that_failed_for_another_cause_keeps_the_plate(
    session: StandSession, tmp_path: Path, error: Raised
) -> None:
    # A calibration that cannot be read, a selector that raises, a bug in the code: the map is
    # good, and only the bench can change the outcome.
    Probe.raises = error

    events = _run(session, tmp_path, _route_recipe())

    action = _ended(events, action="cells")
    step = _ended(events, action=None)
    assert step.text == ROUTE_ON_THE_BENCH.format(words=action.text)
    assert step.text.endswith(
        "ask an expert to look at this on the bench, then press Try again"
    )
    assert "new plate" not in step.text
