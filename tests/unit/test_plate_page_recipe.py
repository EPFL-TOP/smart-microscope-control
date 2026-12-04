"""The controller's recipe: *Run the recipe* is one activity from where its timeline stands to its next ask or its end (m5 §28.3, #772).

A recipe of five small steps of the same shape as ``PLATE_TO_NIS`` runs over a fake stand: the
stand, an ask, a turn to the 40X, two stub tools and a calibration into the 40X's own document.
The stubs end as the test says (``done``, ``fail``, ``wait``, ``wait_ignoring_stop``); threads meet
on ``threading.Event`` with a bound, never on a sleep (FM-44). The whole of ``PLATE_TO_NIS``
runs on the demo stand in ``tests/test_recipe_demo.py``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import HolderSection, Profile, RecipeSection
from smc.plugins import PluginRunError
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.plugins.slots import CameraCalibration
from smc.recipes import Ask, Connect, Recipe, RecipeFacts, Run, Step, Turn
from smc.run import RecipeEvent, RunDocument, append_recipe_event
from smc.testing import FakeCore
from smc.ui.controller import PlatePage, RecipeLine
from smc.ui.guide import RECIPE_DRY_RUN_END

WAIT_S = 10.0
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
ASK = "Put the plate on the stage, then press Run the recipe."


class AnyParams(PluginParams):
    x: int = 0


class NoResult(PluginResult):
    pass


class _Stub:
    """A tool of the test recipe that ends as ``_Stub.behaviour`` says for its name."""

    Params = AnyParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    name: str
    provides: str
    summary = "A test stand-in for a recipe's tool."

    behaviour: ClassVar[dict[str, str]] = {}
    ran: ClassVar[list[str]] = []
    started: ClassVar[dict[str, threading.Event]] = {}
    release: ClassVar[dict[str, threading.Event]] = {}

    def run(self, microscope: Any, params: AnyParams, ctx: RunContext) -> NoResult:
        _Stub.ran.append(self.name)
        how = _Stub.behaviour.get(self.name, "done")
        if how == "fail":
            raise PluginRunError(self.name, "it broke: an expert looks at it")
        if how in ("wait", "wait_ignoring_stop"):
            _Stub.started[self.name].set()
            _Stub.release[self.name].wait(WAIT_S)
            if how == "wait":
                ctx.raise_if_stopped()
        return NoResult()


class Alpha(_Stub):
    name = provides = "alpha"


class Beta(_Stub):
    name = provides = "beta"
    reads = ("alpha",)


class CalibrationParams(PluginParams):
    from_kept: bool = False
    step_um: float | None = None
    settle_ms: float = 0.0


class Calibration:
    """``camera-calibration`` as a reuse returns it: the objective in place, nothing moved."""

    name = provides = "camera-calibration"
    Params = CalibrationParams
    Result = CameraCalibration
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    summary = "A test stand-in for the camera calibration."

    def run(
        self, microscope: Any, params: CalibrationParams, ctx: RunContext
    ) -> CameraCalibration:
        _Stub.ran.append(self.name)
        return CameraCalibration(
            objective=microscope.require(ObjectiveTurret).current(),
            image_shape_px=(512, 512),
            matrix_um_per_px=((0.1625, 0.0), (0.0, 0.1625)),
            pixel_size_um=0.1625,
            rotation_deg=0.0,
            mirrored=False,
            residual_um=0.1,
            response=0.9,
            return_error_um=None,
            step_um=50.0,
        )


TOOLS = ("alpha", "beta")
#: When set, ``alpha`` gets a key it does not take: its run is refused by the page's checks.
REFUSE_ALPHA: dict[str, bool] = {"on": False}


def _alpha_pairs(facts: RecipeFacts) -> tuple[str, ...]:
    return ("nope=1",) if REFUSE_ALPHA["on"] else ("x=1",)


RECIPE = Recipe(
    name="test-recipe",
    version=1,
    title="A test recipe",
    steps=(
        Step(
            "stand",
            lambda f: "The stand",
            (Connect(),),
            lambda f: None if f.connected else "the stand is not connected",
        ),
        Step(
            "plate-on",
            lambda f: "The plate",
            (Ask("plate-on", lambda f: ASK),),
            lambda f: None,
        ),
        Step(
            "turn",
            lambda f: f"{f.scan_objective} in place",
            (Turn("scan"),),
            lambda f: (
                None if f.objective == f.scan_objective else f"it reads {f.objective}"
            ),
        ),
        Step(
            "work",
            lambda f: "The work",
            (Run("alpha", _alpha_pairs), Run("beta")),
            lambda f: f.unusable("beta"),
        ),
        Step(
            "calibrate",
            lambda f: "The camera",
            (
                Run(
                    "camera-calibration",
                    lambda f: ("from_kept=true",),
                    into="objective-doc",
                ),
            ),
            lambda f: f.scan_calibration_problem,
        ),
    ),
)


def _entry_points() -> list[EntryPoint]:
    return [
        *(
            EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
            for cls in (Alpha, Beta)
        ),
        EntryPoint(
            name="camera-calibration", value=f"{__name__}:Calibration", group=GROUP
        ),
    ]


def _profile() -> Profile:
    """The demo's, with the recipe's two objectives and a holder: what the recipe reads."""
    return Profile.demo().model_copy(
        update={
            "recipe": RecipeSection(register_objective=TEN, scan_objective=FORTY),
            "holder": HolderSection(
                plate_centre_xy_um=(0.0, 0.0), measured="by construction, a test"
            ),
        }
    )


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    _Stub.behaviour = {}
    _Stub.ran = []
    _Stub.started = {name: threading.Event() for name in TOOLS}
    _Stub.release = {name: threading.Event() for name in TOOLS}
    REFUSE_ALPHA["on"] = False
    try:
        yield
    finally:
        for event in _Stub.release.values():
            event.set()


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


@pytest.fixture
def make_page(run_doc: Path) -> Iterator[Callable[..., PlatePage]]:
    """A page over a fake stand, connected unless told not to; every page and stand is closed afterwards."""
    pages: list[PlatePage] = []
    stands: list[Microscope] = []

    def make(*, connect: bool = True, dry_run: bool = False) -> PlatePage:
        profile = _profile()

        def open_stand() -> Microscope:
            stand = Microscope.from_core(
                cast("Any", FakeCore.demo_like()), profile, dry_run=dry_run
            )
            stands.append(stand)
            return stand

        page = PlatePage.closed(
            profile,
            run_doc,
            dry_run=dry_run,
            opener=open_stand,
            entry_points=_entry_points(),
        )
        pages.append(page)
        if connect:
            page.connect()
            assert page.join(WAIT_S), "connect did not end"
            assert page.connected, page.status().outcome
        return page

    try:
        yield make
    finally:
        for event in _Stub.release.values():
            event.set()
        for page in pages:
            page.close()
        for stand in stands:
            stand.close()


def _click(page: PlatePage) -> str:
    """*Run the recipe* and its end; the strip's outcome."""
    page.run_recipe(RECIPE)
    assert page.join(WAIT_S), "the recipe did not end"
    status = page.status()
    assert status.running is None
    assert status.outcome is not None
    return status.outcome


def _events(run_doc: Path) -> list[RecipeEvent]:
    timeline = RunDocument.load(run_doc).recipe
    assert timeline is not None
    return list(timeline.events)


def _of(
    events: list[RecipeEvent], step: str
) -> list[tuple[str, str | None, str | None]]:
    return [(e.kind, e.action, e.how) for e in events if e.step == step]


def _to_the_ask(page: PlatePage) -> None:
    """The plate chosen and two wells clicked, then the first click: the recipe waits at its ask."""
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASK}"


def test_an_ask_ends_the_activity_and_its_answer_carries_the_clicks_stamp(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = make_page(connect=False)
    page.choose_plate("96-well")
    page.select_text("B2,B3")

    # The first click connects the stand (the recipe's first step) and stops at the ask.
    assert _click(page) == f"Run the recipe: {ASK}"
    assert page.connected
    status = page.status()
    assert status.recipe == RecipeLine(
        recipe="A test recipe",
        step=2,
        steps=5,
        title="The plate",
        text=f"Step 2 of 5, The plate: {ASK}",
        asking=True,
    )
    events = _events(run_doc)
    assert _of(events, "stand") == [
        ("started", None, None),
        ("started", "connect", None),
        ("ended", "connect", "done"),
        ("ended", None, "done"),
    ]
    assert events[2].text.startswith("connect: demo connected, ")
    assert _of(events, "plate-on") == [
        ("started", None, None),
        ("asked", "ask plate-on", None),
    ]
    assert events[-1].text == ASK
    # The stand is the operator's at an ask: a snap runs, and nothing else goes.
    assert page.status().running is None

    # The worker is held until after the click returned: the answer is stamped at the click,
    # never when the worker writes it.
    go = threading.Event()
    original = PlatePage._recipe_steps

    def held(self: PlatePage, *args: Any) -> str:
        go.wait(WAIT_S)
        return original(self, *args)

    monkeypatch.setattr(PlatePage, "_recipe_steps", held)
    before = datetime.now(timezone.utc)
    page.run_recipe(RECIPE)
    after_click = datetime.now(timezone.utc)
    go.set()
    assert page.join(WAIT_S)
    answered = next(e for e in _events(run_doc) if e.kind == "answered")
    assert before <= answered.utc <= after_click
    following = _events(run_doc)[_events(run_doc).index(answered) + 1]
    assert following.utc > after_click


def test_the_recipe_runs_to_its_end_and_says_its_minutes_and_operator_actions(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    _to_the_ask(page)

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert outcome.endswith(" min, 1 operator actions: the list for NIS-Elements")
    assert _Stub.ran == ["alpha", "beta", "camera-calibration"]
    # The turn was made with the stand's own confirmation path, to the scan objective.
    assert page.status().objective == FORTY
    # The 40X's calibration is in its position's own document, never in run.json (FM-216).
    calibrations = run_doc.parent / "calibrations" / "position-1.json"
    held = RunDocument.load(calibrations).stages["camera-calibration"]
    assert held.result is not None
    assert held.result["objective"] == FORTY
    assert held.params["from_kept"] is True
    assert "camera-calibration" not in RunDocument.load(run_doc).stages
    events = _events(run_doc)
    assert [e for e in events if e.action is None and e.kind == "ended"] == [
        e for e in events if e.action is None and e.kind == "ended" and e.how == "done"
    ]
    status = page.status()
    assert status.recipe is not None
    assert status.recipe.step == 5
    assert status.recipe.text.startswith("Step 5 of 5, The camera: done in ")
    # A click on a recipe that is done says so and writes nothing.
    before = run_doc.read_bytes()
    assert _click(page) == (
        "Run the recipe: done: the list for NIS-Elements; a new plate needs a new run "
        "document"
    )
    assert run_doc.read_bytes() == before


def test_stop_between_two_actions_stops_the_recipe_before_the_next(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    _to_the_ask(page)
    # ``alpha`` does not look at the stop and ends done: only the recipe's own look stops it.
    _Stub.behaviour["alpha"] = "wait_ignoring_stop"
    page.run_recipe(RECIPE)
    assert _Stub.started["alpha"].wait(WAIT_S)
    assert page.status().running == "alpha"
    page.stop()
    _Stub.release["alpha"].set()
    assert page.join(WAIT_S)

    assert (
        page.status().outcome == "Run the recipe stopped before beta: STOP was pressed"
    )
    assert _Stub.ran == ["alpha"]
    assert _of(_events(run_doc), "work")[-3:] == [
        ("started", "alpha", None),
        ("ended", "alpha", "done"),
        ("ended", None, "stopped"),
    ]

    # The next click (the halt cleared) runs the step again, but not what it made already
    # (FM-236): alpha's result stands and beta runs.
    page.resume()
    _Stub.behaviour.clear()
    outcome = _click(page)
    assert outcome.startswith("Run the recipe: done in "), outcome
    assert _Stub.ran == ["alpha", "beta", "camera-calibration"]
    work = [e for e in _events(run_doc) if e.step == "work" and e.action == "alpha"]
    assert work[-1].text == "alpha: already done"


def test_a_refused_run_stops_the_recipe_and_the_next_click_resumes_that_step_without_asking_again(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    _to_the_ask(page)
    REFUSE_ALPHA["on"] = True

    outcome = _click(page)

    assert outcome.startswith(
        "Run the recipe stopped at The work: alpha: ParamsError: "
    )
    assert "nope" in outcome
    assert _Stub.ran == []
    assert _of(_events(run_doc), "work")[-2:] == [
        ("ended", "alpha", "refused"),
        ("ended", None, "refused"),
    ]

    # A failure of the plugin's own: its words, and the recipe stops there.
    REFUSE_ALPHA["on"] = False
    _Stub.behaviour["beta"] = "fail"
    outcome = _click(page)
    assert outcome == (
        "Run the recipe stopped at The work: beta failed: beta: it broke: an expert "
        "looks at it"
    )

    # The next click resumes at that step, never at the ask again.
    _Stub.behaviour.clear()
    outcome = _click(page)
    assert outcome.startswith("Run the recipe: done in "), outcome
    events = _events(run_doc)
    assert sum(1 for e in events if e.kind == "asked") == 1
    assert sum(1 for e in events if e.kind == "answered") == 1
    assert _Stub.ran == ["alpha", "beta", "beta", "camera-calibration"]


def test_live_refuses_the_click(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    page.live(True)
    try:
        with pytest.raises(RuntimeError, match=r"^live is running$"):
            page.run_recipe(RECIPE)
    finally:
        page.live(False)
        assert page.join(WAIT_S)
    assert not run_doc.exists()
    assert page.status().recipe is None


def test_a_timeline_of_another_recipe_is_the_outcome(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    append_recipe_event(
        run_doc,
        recipe="time-lapse",
        version=2,
        event=RecipeEvent(utc=datetime.now(timezone.utc), kind="started", step="stand"),
    )
    before = run_doc.read_bytes()
    page = make_page()

    assert _click(page) == (
        "Run the recipe: this run document holds the timeline of time-lapse v2"
    )
    assert run_doc.read_bytes() == before


def test_the_turn_is_skipped_when_the_turret_reads_the_label(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = make_page()
    turns: list[tuple[str, bool]] = []
    original = PlatePage._turn_body

    def counted(self: PlatePage, label: str, *, confirm: bool) -> Any:
        turns.append((label, confirm))
        return original(self, label, confirm=confirm)

    monkeypatch.setattr(PlatePage, "_turn_body", counted)
    _to_the_ask(page)
    REFUSE_ALPHA["on"] = True  # stop right after the turn, at the work
    _click(page)
    # The turret read the 10X: the turn ran, confirmed by the operator's answer (D5, FM-14).
    assert turns == [(FORTY, True)]
    turn = [
        e for e in _events(run_doc) if e.action == "turn scan" and e.kind == "ended"
    ]
    assert turn[-1].how == "done"
    assert turn[-1].text == f"objective set: objective {FORTY!r}"

    # A second recipe on a new document, the turret at the 40X already: nothing is sent.
    second = run_doc.parent / "second" / "run.json"
    second.parent.mkdir()
    other = PlatePage(page._stand(), second, entry_points=_entry_points())
    try:
        other.choose_plate("96-well")
        other.select_text("B2")
        other.run_recipe(RECIPE)
        assert other.join(WAIT_S)
        REFUSE_ALPHA["on"] = True
        other.run_recipe(RECIPE)
        assert other.join(WAIT_S)
    finally:
        other.close()
    assert turns == [(FORTY, True)]
    skipped = [
        e for e in _events(second) if e.action == "turn scan" and e.kind == "ended"
    ]
    assert (skipped[-1].how, skipped[-1].text) == (
        "done",
        f"objective set: {FORTY} already in place",
    )


def test_a_dry_run_ends_after_its_last_step_and_says_why(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(dry_run=True)
    dry = Recipe(
        name=RECIPE.name,
        version=RECIPE.version,
        title=RECIPE.title,
        steps=RECIPE.steps,
        dry_run_ends_after="plate-on",
    )
    page.choose_plate("96-well")
    page.select_text("B2")
    page.run_recipe(dry)
    assert page.join(WAIT_S)
    page.run_recipe(dry)
    assert page.join(WAIT_S)

    assert page.status().outcome == f"Run the recipe: {RECIPE_DRY_RUN_END}"
    assert {e.step for e in _events(run_doc)} == {"stand", "plate-on"}


def test_the_bench_calibrate_into_and_objective_keep_their_behaviour(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # The two bodies the recipe shares with the bench (``_turn_body``, ``_calibrate_into_body``)
    # are moves: the drive bar's turn and the block's calibration say what they said.
    page = make_page()
    page.objective(FORTY, confirm=False)
    assert page.join(WAIT_S)
    refused = page.status().outcome
    assert refused is not None
    assert refused.startswith("objective set: SafetyRefusedError: ")
    page.objective(FORTY, confirm=True)
    assert page.join(WAIT_S)
    assert page.status().outcome == f"objective set: objective {FORTY!r}"

    target = page.calibrations_folder / "position-1.json"
    page._calibrate_into(target, FORTY, ["from_kept=true"])
    assert page.join(WAIT_S)
    done = page.status().outcome
    assert done is not None
    assert done.startswith("Camera calibration done in "), done
    page._calibrate_into(target, TEN, ["from_kept=true"])
    assert page.join(WAIT_S)
    assert page.status().outcome == (
        f"Camera calibration: it measured {FORTY}, not {TEN} as the button said (the "
        f"turret was turned during the run): position-1.json holds a calibration of "
        f"{FORTY} and {TEN} has none; put {TEN} in place and press the button again"
    )
