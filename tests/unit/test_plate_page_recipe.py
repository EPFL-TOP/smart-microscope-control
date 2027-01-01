"""The controller's recipe: *Run the recipe* is one activity from where its timeline stands to its next ask or its end (m5 §28.3, #772).

A recipe of five small steps of the same shape as ``PLATE_TO_NIS`` runs over a fake stand: the
stand, an ask, a turn to the 40X, two stub tools and a calibration into the 40X's own document.
Smaller recipes of the same shape walk the scan (stopped, failed, continued, not run again), the
drive and the layers of pairs. The stubs end as the test says (``done``, ``fail``, ``wait``,
``wait_ignoring_stop``, ``move_stopped``, ``hold``); threads meet on ``threading.Event`` with a
bound, never on a sleep (FM-44). The whole of ``PLATE_TO_NIS`` runs on the demo stand in
``tests/test_recipe_demo.py``.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone, tzinfo
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from pydantic import BaseModel

import smc.ui.session as session_module
from smc.drive import DriveResult
from smc.hardware import Microscope
from smc.hardware.backends import mm
from smc.hardware.capabilities import Autofocus, ObjectiveTurret, XYStage, ZStage
from smc.hardware.errors import (
    CoreError,
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.hardware.profile import (
    CameraSection,
    HolderSection,
    Profile,
    RecipeSection,
    SuggestSection,
)
from smc.plugins import PluginRunError, load, parse_params, run_plugin
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.kept import KeptRecord, keep, kept_path
from smc.plugins.registry import GROUP
from smc.plugins.slots import (
    CameraCalibration,
    FocusAnchor,
    FocusMapUse,
    PlateResult,
    holder_estimate,
    well_geometry,
)
from smc.recipes import (
    AUTOFOCUS_HOLDS,
    HOLDER_CENTRE,
    LACK_AUTOFOCUS_HOLDS,
    LACK_HOLDER_CENTRE,
    Ask,
    AskFor,
    AskText,
    Connect,
    Engage,
    GoTo,
    Need,
    Recipe,
    RecipeFacts,
    Run,
    Step,
    Turn,
    lacks_line,
    parts_ask,
    parts_ask_for,
)
from smc.recipes.plate_to_nis import (
    ASK_FOCUS_LEFT_OUT,
    ASK_PLATE_ON,
    FOCUS_AT_THE_FLOOR,
    FOCUS_NOT_LOCKED,
    PLATE_TO_NIS,
    SKIP_SHIFT,
)
from smc.run import (
    RECIPE_TEXT_CHARS,
    ReadRecord,
    RecipeEvent,
    RunDocument,
    StageRecord,
    StageStatus,
    append_recipe_event,
    write_stage,
)
from smc.testing import FakeCore
from smc.ui.controller import PlatePage, RecipeLine
from smc.ui.guide import (
    FOCUS_MAP_NONE,
    MAP_NO_LOCKED_FRAME,
    MAP_NOT_COPIED,
    RECIPE_DRY_RUN_END,
    RUN_THE_RECIPE,
    SCAN_HALTED,
    KeptMap,
    calibration_file,
    tool_title,
    turret_position,
)

WAIT_S = 10.0
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: What the first ask of ``PLATE_TO_NIS`` names after "the recipe then": a toy's words, so that
#: the ask is the recipe's own text (D36) and not a copy that fell behind it.
TURNS = "turns to the scan objective"
ASK = ASK_PLATE_ON.format(turns=TURNS).sentence()
#: When set, every read of the run document through the page answers as a held file (FM-24).
HELD: dict[str, bool] = {"on": False}


class AnyParams(PluginParams):
    x: int = 0


class NoResult(PluginResult):
    pass


class ScanCheckpoint(BaseModel):
    fields: int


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
    resumed: ClassVar[list[bool]] = []
    started: ClassVar[dict[str, threading.Event]] = {}
    release: ClassVar[dict[str, threading.Event]] = {}

    def run(self, microscope: Any, params: AnyParams, ctx: RunContext) -> NoResult:
        _Stub.ran.append(self.name)
        how = _Stub.behaviour.get(self.name, "done")
        if how == "fail":
            raise PluginRunError(self.name, "it broke: an expert looks at it")
        if how == "wait_then_fail":
            # Fails after STOP was pressed, in its own words, not inside a move.
            _Stub.started[self.name].set()
            _Stub.release[self.name].wait(WAIT_S)
            raise PluginRunError(self.name, "it broke: an expert looks at it")
        if how == "hold":
            # The run document is held by another program from now on (a sync client).
            HELD["on"] = True
        if how in ("wait", "wait_ignoring_stop", "move_stopped"):
            _Stub.started[self.name].set()
            _Stub.release[self.name].wait(WAIT_S)
            if how == "move_stopped":
                # Inside a move when the stop lands: the move raises, the record is failed.
                raise MotionStoppedError("xy_stage XY")
            if how == "wait":
                ctx.raise_if_stopped()
        return NoResult()


class Alpha(_Stub):
    name = provides = "alpha"


class Beta(_Stub):
    name = provides = "beta"
    reads = ("alpha",)


class Scan(_Stub):
    """The scan as the recipe sees it: a checkpoint saved before it stops or fails, continued on resume.

    It reads the calibration as the real scan does through its plan, so that a run of
    ``camera-calibration`` makes a stopped scan's checkpoint stale (FM-236).
    """

    name = provides = "scan"
    reads_optional = ("camera-calibration",)

    def run(self, microscope: Any, params: AnyParams, ctx: RunContext) -> NoResult:
        _Stub.resumed.append(ctx.checkpoint(ScanCheckpoint) is not None)
        if _Stub.behaviour.get(self.name) in ("wait", "fail", "wait_then_fail"):
            ctx.save_checkpoint(ScanCheckpoint(fields=1))
        return super().run(microscope, params, ctx)


class Cells(_Stub):
    name = provides = "cells"
    reads = ("scan",)


#: Each run of the toy ``planes`` takes the next item: a well it then ends waiting in, with
#: a checkpoint, or ``None`` to end done (m5 §30.13.8, #1046).
PLANES_WAITS: list[str | None] = []
#: Each run's ``x`` and whether it resumed a checkpoint.
PLANES_RAN: list[tuple[int, bool]] = []
#: The well the toy ``planes`` waits in, read by its ``AskFor``'s subject.
PLANES_AT: dict[str, str | None] = {"well": None}


class Planes(_Stub):
    """``well-planes`` as the recipe sees it: each run ends waiting in a well, or done, and ``x`` is passed to one resume only."""

    name = provides = "planes"
    resume_may_change = ("x",)

    def run(self, microscope: Any, params: AnyParams, ctx: RunContext) -> NoResult:
        PLANES_RAN.append((params.x, ctx.checkpoint(ScanCheckpoint) is not None))
        well = PLANES_WAITS.pop(0) if PLANES_WAITS else None
        PLANES_AT["well"] = well
        if well is not None:
            ctx.save_checkpoint(ScanCheckpoint(fields=1))
            raise PluginRunError(self.name, f"waiting for the operator in {well}")
        return NoResult()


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


TOOLS = ("alpha", "beta", "scan", "cells")
#: When set, ``alpha`` gets a key it does not take: its run is refused by the page's checks.
REFUSE_ALPHA: dict[str, bool] = {"on": False}
#: Whether the check of ``_made``'s step passes (m5 §28.10 D21).
CHECK: dict[str, bool] = {"passes": False}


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


def _scanned(facts: RecipeFacts) -> str | None:
    return facts.unusable("scan") or facts.unusable("cells")


#: The scan with the cells counted as it goes, alone after the stand.
SCAN_RECIPE = Recipe(
    name="test-scan",
    version=1,
    title="A test scan",
    steps=(
        RECIPE.steps[0],
        Step("scan", lambda f: "The scan", (Run("scan", count_cells=True),), _scanned),
    ),
)

#: A calibration into the run document, then the scan: what the recipe runs before a scan.
CALIBRATE_THEN_SCAN = Recipe(
    name="test-calibrate-scan",
    version=1,
    title="A test calibration and scan",
    steps=(
        RECIPE.steps[0],
        Step(
            "calibrate",
            lambda f: "The camera",
            (Run("camera-calibration"),),
            lambda f: f.unusable("camera-calibration"),
        ),
        SCAN_RECIPE.steps[1],
    ),
)

#: The drive to the first well clicked.
GOTO_RECIPE = Recipe(
    name="test-goto",
    version=1,
    title="A test drive",
    steps=(
        RECIPE.steps[0],
        Step("go", lambda f: "The drive", (GoTo(),), lambda f: None),
    ),
)


def _entry_points() -> list[EntryPoint]:
    return [
        *(
            EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
            for cls in (Alpha, Beta, Scan, Cells, Planes)
        ),
        EntryPoint(
            name="camera-calibration", value=f"{__name__}:Calibration", group=GROUP
        ),
        EntryPoint(
            name="goto-well", value="smc.plugins.goto_well:GotoWellPlugin", group=GROUP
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
    _Stub.resumed = []
    _Stub.started = {name: threading.Event() for name in TOOLS}
    _Stub.release = {name: threading.Event() for name in TOOLS}
    REFUSE_ALPHA["on"] = False
    CHECK["passes"] = False
    HELD["on"] = False
    PLANES_WAITS.clear()
    PLANES_RAN.clear()
    PLANES_AT["well"] = None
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

    def make(
        *,
        connect: bool = True,
        dry_run: bool = False,
        profile: Profile | None = None,
        core: FakeCore | None = None,
    ) -> PlatePage:
        """``core``: the core the stand opens on; ``FakeCore.demo_like()`` when ``None``."""
        profile = _profile() if profile is None else profile

        def open_stand() -> Microscope:
            stand = Microscope.from_core(
                cast("Any", FakeCore.demo_like() if core is None else core),
                profile,
                dry_run=dry_run,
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


class _Ticking(datetime):
    """``datetime`` whose ``now`` never gives the same instant twice, 20 ms apart at least, and keeps what it gave."""

    last: datetime | None = None
    given: ClassVar[list[datetime]] = []

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> _Ticking:
        real = datetime.now(tz)
        if cls.last is not None and real < cls.last + timedelta(milliseconds=20):
            real = cls.last + timedelta(milliseconds=20)
        cls.last = real
        stamp = cls.fromtimestamp(real.timestamp(), tz)
        cls.given.append(stamp)
        return stamp


def _click(page: PlatePage, recipe: Recipe | None = None) -> str:
    """*Run the recipe* and its end; the strip's outcome."""
    page.run_recipe(RECIPE if recipe is None else recipe)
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

    # The worker is held until after the click returned, on a clock that never gives the same
    # instant twice (a 15.6 ms tick would make the click's and the worker's stamps one, FM-197,
    # FM-219): the answer carries the one stamp taken during the click, never the worker's.
    go = threading.Event()
    original = session_module.StandSession._recipe_steps

    def held(self: PlatePage, *args: Any, **kwargs: Any) -> str:
        go.wait(WAIT_S)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(session_module.StandSession, "_recipe_steps", held)
    monkeypatch.setattr(session_module, "datetime", _Ticking)
    _Ticking.given = []
    page.run_recipe(RECIPE)
    during_the_click = list(_Ticking.given)
    go.set()
    assert page.join(WAIT_S)
    assert len(during_the_click) == 1
    events = _events(run_doc)
    answered = next(e for e in events if e.kind == "answered")
    assert answered.utc == during_the_click[0]
    following = events[events.index(answered) + 1]
    assert following.utc > answered.utc
    assert following.utc in _Ticking.given[1:]


def test_the_answer_stamps_the_plate_and_wells_the_page_held_at_the_click(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # m5 §30.10 D33: what the operator chose is in the run document once the question is
    # answered, for a restart cannot read it from anywhere else. The plate is not the page's
    # placeholder (96-well), so a stamp that wrote the placeholder would be seen (FM-312).
    page = make_page()
    page.choose_plate("384-well")
    page.select_text("B2,B3")
    _Stub.behaviour["scan"] = "fail"
    WAITING["well"] = "D5"
    assert _click(page, ASKING_RECIPE) == f"Run the recipe: {ask_well('D5')}"
    assert [e for e in _events(run_doc) if e.kind == "answered"] == []

    # The first answer: the wells the page held when the button was pressed.
    page.select_text("C4")
    _click(page, ASKING_RECIPE)
    # The scan fails for the same well again: the step stops, the next click resumes it,
    # and a well it then waits for in is asked after its own drive (D17).
    _click(page, ASKING_RECIPE)
    WAITING["well"] = "B3"
    assert _click(page, ASKING_RECIPE) == f"Run the recipe: {ask_well('B3')}"
    # The second answer: other wells, each answer its own.
    page.select_text("D4,D5,E6")
    _click(page, ASKING_RECIPE)

    answers = [e for e in _events(run_doc) if e.kind == "answered"]
    assert [(e.action, e.plate, e.wells) for e in answers] == [
        ("ask focus-well D5", "384-well", ("C4",)),
        ("ask focus-well B3", "384-well", ("D4", "D5", "E6")),
    ]
    # Every other event holds no choice.
    assert all(
        e.plate is None and e.wells == ()
        for e in _events(run_doc)
        if e.kind != "answered"
    )


def test_an_answer_stamps_no_choice_before_a_plate_is_chosen(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    # The placeholder plate is not the operator's choice, so the wells clicked on it are not
    # kept either: a reader would take a plate that nobody chose for the page's own.
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASK}"
    _click(page)

    [answer] = [e for e in _events(run_doc) if e.kind == "answered"]
    assert (answer.plate, answer.wells) == (None, ())


def test_an_answer_stamps_no_choice_for_a_session_run_with_no_page(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # A notebook runs the recipe on the session with no page (NO_PAGE): no plate, no wells.
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    page.session.run_recipe(RECIPE)
    assert page.join(WAIT_S)
    page.session.run_recipe(RECIPE)
    assert page.join(WAIT_S)

    [answer] = [e for e in _events(run_doc) if e.kind == "answered"]
    assert (answer.plate, answer.wells) == (None, ())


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
        "Run the recipe: done: the list for NIS-Elements; start a new plate on the "
        "operator's tool"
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


def test_a_click_on_a_halted_stand_is_refused_before_the_answer_is_written(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # A STOP is the operator's last word until Resume (D17, D20): an answer written now would
    # stand, and *Try again* would never ask the question again (FM-169).
    page = make_page()
    _to_the_ask(page)
    page.stop()
    assert page.status().halted
    before = run_doc.read_bytes()

    outcome = _click(page)

    assert outcome == f"Run the recipe: {SCAN_HALTED}"
    assert run_doc.read_bytes() == before
    assert not [e for e in _events(run_doc) if e.kind == "answered"]
    assert _Stub.ran == []
    # The halt cleared, the same click answers and goes on.
    page.resume()
    assert _click(page).startswith("Run the recipe: done in ")
    assert sum(1 for e in _events(run_doc) if e.kind == "answered") == 1


# --- an ask that refuses its answer (m5 §28.13 D85, #1045) -------------------------------

NOT_LOCKED_YET = "the autofocus does not read locked: lock it, then go on"
LOCK_ASK = "Lock the autofocus, then go on."


def _unless_locked(facts: RecipeFacts) -> str | None:
    return None if facts.autofocus_locked else NOT_LOCKED_YET


#: A question whose next step relies on the operator's lock, then a tool.
LOCK_ASK_RECIPE = Recipe(
    name="test-lock-ask",
    version=1,
    title="A test question that needs a lock",
    steps=(
        RECIPE.steps[0],
        Step(
            "focus",
            lambda f: "The focus",
            (Ask("focus", lambda f: LOCK_ASK, refuse_when=_unless_locked),),
            lambda f: None,
        ),
        Step(
            "work", lambda f: "The work", (Run("alpha"),), lambda f: f.unusable("alpha")
        ),
    ),
)


def test_an_answer_the_question_refuses_is_not_stamped_and_nothing_after_it_runs(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    assert _click(page, LOCK_ASK_RECIPE) == f"Run the recipe: {LOCK_ASK}"
    autofocus = page.session._stand().require(Autofocus)
    assert autofocus.is_locked() is False
    before = run_doc.read_bytes()

    outcome = _click(page, LOCK_ASK_RECIPE)

    assert outcome == f"Run the recipe: {NOT_LOCKED_YET}"
    assert run_doc.read_bytes() == before
    events = _events(run_doc)
    assert (events[-1].kind, events[-1].action) == ("asked", "ask focus")
    assert not [e for e in events if e.kind == "answered"]
    assert _Stub.ran == []

    # Locked (the fake locks at once), the next press answers and goes on.
    assert autofocus.engage() is True
    assert _click(page, LOCK_ASK_RECIPE).startswith("Run the recipe: done in ")
    assert [e.action for e in _events(run_doc) if e.kind == "answered"] == ["ask focus"]
    assert _Stub.ran == ["alpha"]


def test_a_halted_stand_is_refused_before_the_lock_is_read(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # The halt is the operator's last word (D17, D20): its words, not the lock's.
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    _click(page, LOCK_ASK_RECIPE)
    page.stop()
    assert page.status().halted

    assert _click(page, LOCK_ASK_RECIPE) == f"Run the recipe: {SCAN_HALTED}"
    assert not [e for e in _events(run_doc) if e.kind == "answered"]


def test_a_refused_answer_keeps_the_step_and_the_title_of_the_line(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # #1204 D2, F3: the worker refuses before it sets the step it is at, and the line read
    # "Step 1 of 3" for a refusal at the second one.
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    _click(page, LOCK_ASK_RECIPE)
    asked = page.status().recipe
    assert asked is not None
    assert (asked.step, asked.title) == (2, "The focus")

    _click(page, LOCK_ASK_RECIPE)

    line = page.status().recipe
    assert line is not None
    assert (line.step, line.steps, line.title) == (2, 3, "The focus")
    # The refusal alone: no "Step 2 of 3," before it (the line's own step says that).
    assert line.text == NOT_LOCKED_YET
    assert line.asking is False


def test_a_refusal_in_a_process_started_again_says_the_documents_step(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # No last line to take the step from: the run document's own, and no title, which only
    # the worker knows.
    first = make_page()
    first.choose_plate("96-well")
    first.select_text("B2")
    _click(first, LOCK_ASK_RECIPE)
    first.close()
    page = make_page()

    _click(page, LOCK_ASK_RECIPE)

    line = page.status().recipe
    assert line is not None
    assert (line.step, line.title, line.text) == (2, "", NOT_LOCKED_YET)


def test_an_unreadable_document_keeps_the_step_of_the_last_line(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Refused before the worker reads the timeline at all: the last line of the same recipe
    # is all there is.
    original = session_module.StandSession.document

    def document(self: PlatePage) -> tuple[RunDocument, str | None]:
        if HELD["on"]:
            return RunDocument.new(), f"{run_doc}: could not be read (held)"
        return original(self)

    monkeypatch.setattr(session_module.StandSession, "document", document)
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    _click(page, LOCK_ASK_RECIPE)
    HELD["on"] = True

    _click(page, LOCK_ASK_RECIPE)

    line = page.status().recipe
    assert line is not None
    assert (line.step, line.title) == (2, "The focus")


#: Two questions in a row, so that the run document can stand a step past the last line.
TWO_ASKS_RECIPE = Recipe(
    name="test-two-asks",
    version=1,
    title="A test of two questions",
    steps=(
        RECIPE.steps[0],
        Step(
            "first",
            lambda f: "The first",
            (Ask("first", lambda f: "One?"),),
            lambda f: None,
        ),
        Step(
            "second",
            lambda f: "The second",
            (Ask("second", lambda f: "Two?"),),
            lambda f: None,
        ),
    ),
)


def test_the_documents_step_wins_over_the_last_lines_and_takes_no_title_of_another(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # #1204 D2: the document went on past the step of this process's last line (a second
    # process served the folder): the rail follows the document, and the title of the second
    # step is not said for the third.
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    _click(page, TWO_ASKS_RECIPE)
    asked = page.status().recipe
    assert asked is not None
    assert (asked.step, asked.title) == (2, "The first")
    for event in (
        RecipeEvent(
            utc=datetime.now(timezone.utc),
            kind="answered",
            step="first",
            action="ask first",
        ),
        RecipeEvent(
            utc=datetime.now(timezone.utc),
            kind="ended",
            step="first",
            action="ask first",
            how="done",
        ),
        RecipeEvent(
            utc=datetime.now(timezone.utc), kind="ended", step="first", how="done"
        ),
        RecipeEvent(utc=datetime.now(timezone.utc), kind="started", step="second"),
        RecipeEvent(
            utc=datetime.now(timezone.utc),
            kind="asked",
            step="second",
            action="ask second",
            text="Two?",
        ),
    ):
        append_recipe_event(run_doc, recipe="test-two-asks", version=1, event=event)
    page.stop()

    _click(page, TWO_ASKS_RECIPE)

    line = page.status().recipe
    assert line is not None
    assert (line.step, line.title, line.text) == (3, "", SCAN_HALTED)


def test_the_last_line_of_another_recipe_gives_no_step_and_no_title(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    _click(page)
    asked = page.status().recipe
    assert asked is not None
    assert (asked.recipe, asked.step) == ("A test recipe", 2)

    _click(page, LOCK_ASK_RECIPE)

    line = page.status().recipe
    assert line is not None
    assert (line.step, line.title) == (1, "")
    assert line.text == "this run document holds the timeline of test-recipe v1"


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
    original = session_module.StandSession._turn_body

    def counted(self: PlatePage, label: str, *, confirm: bool) -> Any:
        turns.append((label, confirm))
        return original(self, label, confirm=confirm)

    monkeypatch.setattr(session_module.StandSession, "_turn_body", counted)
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
    other = PlatePage(page.session._stand(), second, entry_points=_entry_points())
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

    # D14's line names the profile's scan objective (m5 §28.8).
    assert page.status().outcome == (
        f"Run the recipe: {RECIPE_DRY_RUN_END.format(scan=FORTY)}"
    )
    assert FORTY in RECIPE_DRY_RUN_END.format(scan=FORTY)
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
    page.session.calibrate_into(
        target, FORTY, ["from_kept=true"], preset=page.preset, page=page._hooks
    )
    assert page.join(WAIT_S)
    done = page.status().outcome
    assert done is not None
    assert done.startswith("Camera calibration done in "), done
    page.session.calibrate_into(
        target, TEN, ["from_kept=true"], preset=page.preset, page=page._hooks
    )
    assert page.join(WAIT_S)
    assert page.status().outcome == (
        f"Camera calibration: it measured {FORTY}, not {TEN} as the button said (the "
        f"turret was turned during the run): position-1.json holds a calibration of "
        f"{FORTY} and {TEN} has none; put {TEN} in place and press the button again"
    )


# --- STOP inside an action, the scan, and what a restart does not run again -------------


def _stop_inside(page: PlatePage, recipe: Recipe, tool: str) -> str:
    """Start the recipe, STOP once ``tool`` runs, let ``tool`` end; the strip's outcome."""
    page.run_recipe(recipe)
    assert _Stub.started[tool].wait(WAIT_S)
    page.stop()
    _Stub.release[tool].set()
    assert page.join(WAIT_S)
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


def _actions(run_doc: Path, step: str, action: str) -> list[str | None]:
    return [
        e.how
        for e in _events(run_doc)
        if e.step == step and e.action == action and e.kind == "ended"
    ]


def test_a_stop_that_lands_in_a_move_ends_the_action_stopped(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # The move raises and the record is failed (FM-64): the recipe says stopped, not failed.
    page = make_page()
    _to_the_ask(page)
    _Stub.behaviour["alpha"] = "move_stopped"

    outcome = _stop_inside(page, RECIPE, "alpha")

    assert outcome == "Run the recipe stopped at The work: alpha stopped by STOP"
    assert RunDocument.load(run_doc).stages["alpha"].status is StageStatus.failed
    assert _actions(run_doc, "work", "alpha") == ["stopped"]
    assert _of(_events(run_doc), "work")[-1] == ("ended", None, "stopped")


def test_a_scan_stopped_inside_is_continued_by_the_next_click(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    _Stub.behaviour["scan"] = "wait"

    outcome = _stop_inside(page, SCAN_RECIPE, "scan")

    assert outcome == "Run the recipe stopped at The scan: Scan stopped"
    record = RunDocument.load(run_doc).stages["scan"]
    assert (record.status, record.checkpoint) == (StageStatus.stopped, {"fields": 1})
    assert _actions(run_doc, "scan", "scan") == ["stopped"]

    # The next click (the halt cleared) continues the scan from its checkpoint, never
    # afresh over it (FM-172), and then counts its cells.
    page.resume()
    _Stub.behaviour.clear()
    outcome = _click(page, SCAN_RECIPE)
    assert outcome.startswith("Run the recipe: done in "), outcome
    assert _Stub.resumed == [False, True]
    assert _Stub.ran == ["scan", "scan", "cells"]


def test_a_failed_scan_with_a_checkpoint_is_continued(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    _Stub.behaviour["scan"] = "fail"

    outcome = _click(page, SCAN_RECIPE)

    assert outcome == (
        "Run the recipe stopped at The scan: Scan failed: scan: it broke: an expert "
        "looks at it"
    )
    assert _actions(run_doc, "scan", "scan") == ["failed"]
    _Stub.behaviour.clear()
    assert _click(page, SCAN_RECIPE).startswith("Run the recipe: done in ")
    assert _Stub.resumed == [False, True]


def test_a_scan_the_step_made_is_not_run_again_when_its_cells_failed(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    _Stub.behaviour["cells"] = "fail"
    outcome = _click(page, SCAN_RECIPE)
    assert outcome.startswith("Run the recipe stopped at The scan: Scan done in ")
    assert outcome.endswith(
        "Count the cells failed: cells: it broke: an expert looks at it"
    )
    attempt = RunDocument.load(run_doc).stages["scan"].attempt

    _Stub.behaviour.clear()
    outcome = _click(page, SCAN_RECIPE)

    # The scan this step made stands (FM-236): only the cells run again.
    assert outcome.startswith("Run the recipe: done in "), outcome
    assert _Stub.ran == ["scan", "cells", "cells"]
    assert RunDocument.load(run_doc).stages["scan"].attempt == attempt
    scan = [e for e in _events(run_doc) if e.action == "scan" and e.kind == "ended"]
    assert scan[-1].text.startswith("Scan: already done; Count the cells done in ")


def test_a_scan_from_before_the_step_is_run_again(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # A usable scan the bench made before the recipe is not the step's own: the recipe
    # scans the wells it was given, and does not take an older scan for its result.
    then = datetime.now(timezone.utc) - timedelta(hours=1)
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt="bench",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result={},
            reads={"camera-calibration": None},
        ),
    )
    page = make_page()

    assert _click(page, SCAN_RECIPE).startswith("Run the recipe: done in ")

    assert _Stub.ran == ["scan", "cells"]
    assert RunDocument.load(run_doc).stages["scan"].attempt != "bench"


def test_the_counted_scan_end_reads_the_records(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    now = datetime.now(timezone.utc)

    def record(plugin: str, status: StageStatus, **fields: Any) -> None:
        write_stage(
            run_doc,
            StageRecord(
                plugin=plugin,
                provides=plugin,
                attempt=f"{plugin}-{status.value}",
                status=status,
                started_utc=now,
                finished_utc=now,
                profile="demo",
                dry_run=False,
                smc_version="0",
                params={},
                result={} if status is StageStatus.done else None,
                **fields,
            ),
        )

    quiet = threading.Event()
    record("scan", StageStatus.stopped)
    assert page.session._counted_scan_end("", quiet) == "stopped"
    record("scan", StageStatus.failed)
    assert page.session._counted_scan_end("", quiet) == "failed"
    record("scan", StageStatus.done)
    # The scan done and its cells not: the step's action did not end done.
    assert page.session._counted_scan_end("", quiet) == "failed"
    record(
        "cells",
        StageStatus.done,
        reads={"scan": ReadRecord(plugin="scan", attempt="scan-done")},
    )
    assert page.session._counted_scan_end("", quiet) == "done"
    pressed = threading.Event()
    pressed.set()
    assert page.session._counted_scan_end("", pressed) == "stopped"


def test_a_stopped_scans_checkpoint_is_not_put_out_of_date_by_the_recipe(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # A bench scan stopped with a checkpoint, on this document: the recipe would calibrate
    # first, which the scan reads, and the checkpoint would be lost (FM-236).
    then = datetime.now(timezone.utc) - timedelta(minutes=5)
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt="bench",
            status=StageStatus.stopped,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            checkpoint={"fields": 1},
            reads={"camera-calibration": None},
        ),
    )
    before = run_doc.read_bytes()
    page = make_page()

    outcome = _click(page, CALIBRATE_THEN_SCAN)

    assert outcome.startswith(
        "Run the recipe: Camera calibration would put the checkpoint of the "
    ), outcome
    assert outcome.endswith(
        "out of date: Continue the scan or Start again, on the Scan screen, first"
    )
    assert run_doc.read_bytes() == before
    assert _Stub.ran == []


#: A step that makes what its scan reads, then the scan: the shape of version 2's focus map
#: (``scan-plan``, then the 10x ``scan``, m5 §28.8).
FEED_THEN_SCAN = Recipe(
    name="test-feed-scan",
    version=1,
    title="A test step that feeds its scan",
    steps=(
        RECIPE.steps[0],
        Step(
            "map",
            lambda f: "The map",
            (Run("camera-calibration"), Run("scan")),
            lambda f: f.unusable("scan"),
        ),
    ),
)


def test_a_step_stopped_in_its_scan_continues_it_past_what_it_already_made(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # #777's review: the focus map's step restarts at its first action (D6), a tool it
    # already made and will not run again. The click must not be refused for that tool
    # putting the stopped scan's checkpoint out of date (FM-236): it continues the scan.
    page = make_page()
    _Stub.behaviour["scan"] = "wait"

    outcome = _stop_inside(page, FEED_THEN_SCAN, "scan")

    assert outcome == "Run the recipe stopped at The map: Scan stopped"
    page.resume()
    _Stub.behaviour.clear()
    outcome = _click(page, FEED_THEN_SCAN)

    assert outcome.startswith("Run the recipe: done in "), outcome
    # The calibration this step made is not run again, and the scan is continued (FM-172).
    assert _Stub.ran == ["camera-calibration", "scan", "scan"]
    assert _Stub.resumed == [False, True]
    assert _actions(run_doc, "map", "camera-calibration") == ["done", "done"]


# --- a Run that runs again when its step's check refuses it (m5 §28.10 D21) ---------------

REFUSED = "the check refuses what the step made"


def _checked(facts: RecipeFacts) -> str | None:
    """The step's own check: it reads a toggle, as ``map``'s reads the kept copy."""
    return None if CHECK["passes"] else REFUSED


def _made(plugin: str, *, flag: bool = True) -> Recipe:
    """The stand, then one step of one ``Run`` of ``plugin``, closed by ``_checked``."""
    return Recipe(
        name="test-made",
        version=1,
        title="A test step whose check reads a toggle",
        steps=(
            RECIPE.steps[0],
            Step(
                "made",
                lambda f: "The made",
                (Run(plugin, rerun_unless_closed=flag),),
                _checked,
            ),
        ),
    )


def _ended_texts(run_doc: Path, step: str, action: str) -> list[str | None]:
    return [
        e.text
        for e in _events(run_doc)
        if e.step == step and e.action == action and e.kind == "ended"
    ]


def test_a_flagged_run_the_step_made_runs_again_when_the_steps_check_still_refuses_it(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    recipe = _made("alpha")
    assert _click(page, recipe) == f"Run the recipe stopped at The made: {REFUSED}"
    first = RunDocument.load(run_doc).stages["alpha"].attempt

    # The check still refuses: the tool runs again, a new attempt, not "already done".
    assert _click(page, recipe) == f"Run the recipe stopped at The made: {REFUSED}"

    assert _Stub.ran == ["alpha", "alpha"]
    assert RunDocument.load(run_doc).stages["alpha"].attempt != first
    assert not any(
        (text or "").endswith("already done")
        for text in _ended_texts(run_doc, "made", "alpha")
    )


def test_a_flagged_run_the_step_made_is_taken_when_the_check_passes_at_the_restart(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # The renamed-copy path (D21): what the step made is taken once its check passes.
    page = make_page()
    recipe = _made("alpha")
    assert _click(page, recipe) == f"Run the recipe stopped at The made: {REFUSED}"
    CHECK["passes"] = True

    assert _click(page, recipe).startswith("Run the recipe: done in ")

    assert _Stub.ran == ["alpha"]
    assert _ended_texts(run_doc, "made", "alpha")[-1] == "alpha: already done"
    assert _of(_events(run_doc), "made")[-1] == ("ended", None, "done")


def test_an_unflagged_run_the_step_made_is_not_run_again_after_a_failed_check(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # FM-236 unchanged for every Run without the flag: a restart never replaces what the
    # step made, whatever its check says.
    page = make_page()
    recipe = _made("alpha", flag=False)
    assert _click(page, recipe) == f"Run the recipe stopped at The made: {REFUSED}"

    assert _click(page, recipe) == f"Run the recipe stopped at The made: {REFUSED}"

    assert _Stub.ran == ["alpha"]
    assert _ended_texts(run_doc, "made", "alpha")[-1] == "alpha: already done"


def test_a_flagged_scan_runs_again_afresh(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # A done record holds no checkpoint: the scan that runs again is a new run, never a
    # resume (D21, FM-172).
    page = make_page()
    recipe = _made("scan")
    assert _click(page, recipe) == f"Run the recipe stopped at The made: {REFUSED}"
    first = RunDocument.load(run_doc).stages["scan"].attempt

    assert _click(page, recipe) == f"Run the recipe stopped at The made: {REFUSED}"

    assert _Stub.ran == ["scan", "scan"]
    assert _Stub.resumed == [False, False]
    assert RunDocument.load(run_doc).stages["scan"].attempt != first
    assert _ended_texts(run_doc, "made", "scan")[-1] != "Scan: already done"


def test_a_flagged_run_the_step_did_not_make_runs_even_when_the_check_passes(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # The check is read only over a record the step made (D21): a passing check never takes a
    # record from before the step (FM-236), so the first click runs the tool.
    CHECK["passes"] = True
    page = make_page()

    assert _click(page, _made("alpha")).startswith("Run the recipe: done in ")

    assert _Stub.ran == ["alpha"]
    assert not any(
        (text or "").endswith("already done")
        for text in _ended_texts(run_doc, "made", "alpha")
    )


def test_a_flagged_scan_stopped_inside_is_continued_not_run_afresh(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # The flag reruns a done record only: a flagged scan stopped with a checkpoint is
    # continued by the click after Resume, as an unflagged one is (FM-172, FM-297).
    page = make_page()
    _Stub.behaviour["scan"] = "wait"
    recipe = _made("scan")

    assert _stop_inside(page, recipe, "scan") == (
        "Run the recipe stopped at The made: Scan stopped"
    )
    page.resume()
    _Stub.behaviour.clear()
    CHECK["passes"] = True

    assert _click(page, recipe).startswith("Run the recipe: done in ")

    assert _Stub.ran == ["scan", "scan"]
    assert _Stub.resumed == [False, True]


def test_the_checkpoint_guard_counts_a_flagged_run_that_will_run_again(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-297: the guard asks what the run asks. A calibration the step made, which its check
    # refuses, will run again on the click, and a stopped scan reads it: the click is
    # refused before anything is written. Once the check passes it is not run, and the
    # click goes on.
    page = make_page()
    recipe = _made("camera-calibration")
    assert _click(page, recipe) == f"Run the recipe stopped at The made: {REFUSED}"
    calibration = RunDocument.load(run_doc).stages["camera-calibration"]
    then = datetime.now(timezone.utc)
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt="bench",
            status=StageStatus.stopped,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            checkpoint={"fields": 1},
            reads={
                "camera-calibration": ReadRecord(
                    plugin="camera-calibration", attempt=calibration.attempt
                )
            },
        ),
    )
    before = run_doc.read_bytes()

    # D5: the needs come first. A stand that lacks one is refused with its lacks, not with the
    # checkpoint's words, and the document is the same either way.
    with monkeypatch.context() as one_shot:
        _holds_one_shot(one_shot)
        needy = dataclasses.replace(recipe, needs=(AUTOFOCUS_HOLDS,))
        assert _click(page, needy) == (
            f"Run the recipe: {lacks_line(recipe.title, (LACK_AUTOFOCUS_HOLDS,))}"
        )
    assert run_doc.read_bytes() == before

    outcome = _click(page, recipe)

    assert outcome.startswith(
        "Run the recipe: Camera calibration would put the checkpoint of the "
    ), outcome
    assert outcome.endswith(
        "out of date: Continue the scan or Start again, on the Scan screen, first"
    )
    assert run_doc.read_bytes() == before
    assert _Stub.ran == ["camera-calibration"]

    CHECK["passes"] = True
    assert _click(page, recipe).startswith("Run the recipe: done in ")
    assert _Stub.ran == ["camera-calibration"]


def _skipped(facts: RecipeFacts) -> str | None:
    return "the document holds it already"


def test_the_checkpoint_guard_does_not_count_a_run_the_facts_skip(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # The guard asks what the run asks (FM-297), and the run asks ``skip_when`` first: a
    # calibration the step skips is not run, so it puts no checkpoint out of date. The
    # time-lapse's step skips it when the registration made it, and a click that continues the
    # stopped time-lapse was refused for a calibration it would never run (#861).
    page = make_page()
    recipe = Recipe(
        name="test-skipped",
        version=1,
        title="A test step that skips its calibration",
        steps=(
            RECIPE.steps[0],
            Step(
                "scan",
                lambda f: "The scan",
                (
                    Run("camera-calibration", skip_when=_skipped),
                    Run("scan"),
                ),
                lambda f: f.unusable("scan"),
            ),
        ),
    )
    _Stub.behaviour["scan"] = "fail"
    assert _click(page, recipe).startswith("Run the recipe stopped at The scan: ")
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.failed
    _Stub.behaviour.clear()

    outcome = _click(page, recipe)

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert _Stub.ran == ["scan", "scan"]
    assert _Stub.resumed == [False, True]
    assert "camera-calibration" not in RunDocument.load(run_doc).stages


# --- the layers of pairs, the drive and the facts -----------------------------------------


def test_the_recipes_pairs_win_over_the_presets_and_the_presets_over_the_profiles(
    make_page: Callable[..., PlatePage], run_doc: Path, tmp_path: Path
) -> None:
    suggest = SuggestSection(params=("x=5",), why="a test")
    profile = _profile().model_copy(
        update={"suggest": {"alpha": suggest, "beta": suggest}}
    )
    page = make_page(profile=profile)
    preset = tmp_path / "mine.toml"
    preset.write_text(
        'stand = "demo"\n\n[params]\nalpha = ["x=9"]\nbeta = ["x=7"]\n',
        encoding="utf-8",
    )
    page.load_preset(str(preset))
    _to_the_ask(page)

    assert _click(page).startswith("Run the recipe: done in ")

    stages = RunDocument.load(run_doc).stages
    # alpha: the recipe's x=1 over the preset's 9 and the profile's 5; beta: the preset's 7.
    assert stages["alpha"].params == {"x": 1}
    assert stages["beta"].params == {"x": 7}
    assert stages["beta"].preset == "mine"


def test_the_drive_goes_to_the_first_well_clicked(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("D5,B3")

    facts = page.session._recipe_facts(page._hooks)
    assert isinstance(facts, RecipeFacts)
    assert facts.wells == ("D5", "B3")
    assert facts.reachable_corners == page.suggested_centres()
    assert facts.reachable_corners

    outcome = _click(page, GOTO_RECIPE)

    assert outcome.startswith("Run the recipe: done in "), outcome
    plan = holder_estimate("96-well", (0.0, 0.0), page.orientation, mirrored=False)
    x_um, y_um = well_geometry(plan, "D5").center_um
    at = page.session._stand().require(XYStage).position_um()
    assert (at.x_um, at.y_um) == pytest.approx((x_um, y_um), abs=1.0)


# --- what the recipe's own code meets -------------------------------------------------------


def test_a_fault_of_the_recipe_is_its_outcome_and_the_step_runs_again(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    original = session_module.StandSession._recipe_event
    faults = {"asked": 1}

    def failing(
        self: PlatePage, recipe: Recipe, kind: Any, *args: Any, **kw: Any
    ) -> Any:
        if faults.get(kind, 0) > 0:
            faults[kind] -= 1
            raise OSError("the share did not answer")
        return original(self, recipe, kind, *args, **kw)

    monkeypatch.setattr(session_module.StandSession, "_recipe_event", failing)

    # The text and never the exception (FM-98); the step it left open is ended failed.
    assert _click(page) == "Run the recipe: OSError: the share did not answer"
    assert _of(_events(run_doc), "plate-on") == [
        ("started", None, None),
        ("ended", None, "failed"),
    ]
    status = page.status()
    assert status.recipe is not None
    assert status.recipe.text == (
        "Step 2 of 5, The plate: OSError: the share did not answer"
    )
    # The next click runs the step again, and asks.
    assert _click(page) == f"Run the recipe: {ASK}"


def test_an_unreadable_document_at_a_check_ends_the_click_and_writes_nothing(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = session_module.StandSession.document

    def document(self: PlatePage) -> tuple[RunDocument, str | None]:
        if HELD["on"]:
            # What `_document()` answers for a file a sync client holds (FM-24).
            return RunDocument.new(), f"{run_doc}: could not be read (held)"
        return original(self)

    monkeypatch.setattr(session_module.StandSession, "document", document)
    page = make_page()
    _to_the_ask(page)
    _Stub.behaviour["beta"] = "hold"

    outcome = _click(page)

    # Never "the run document has no beta" (it is on the disk), and no end written.
    assert (
        outcome == f"Run the recipe: run document: {run_doc}: could not be read (held)"
    )
    assert _of(_events(run_doc), "work")[-1] == ("ended", "beta", "done")
    HELD["on"] = False
    _Stub.behaviour.clear()
    assert _click(page).startswith("Run the recipe: done in ")
    assert _Stub.ran == ["alpha", "beta", "camera-calibration"]


def test_a_turn_that_did_not_reach_says_so_again_when_the_next_click_finds_it_in_place(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = session_module.StandSession._turn_body

    def short(self: PlatePage, label: str, *, confirm: bool) -> DriveResult:
        turned = original(self, label, confirm=confirm)
        return DriveResult(
            f"{turned.text}; not lowered to the registration's focus: refused",
            reached=False,
        )

    monkeypatch.setattr(session_module.StandSession, "_turn_body", short)
    page = make_page()
    _to_the_ask(page)
    said = f"objective {FORTY!r}; not lowered to the registration's focus: refused"

    assert _click(page) == (
        f"Run the recipe stopped at {FORTY} in place: objective set: {said}"
    )
    REFUSE_ALPHA["on"] = True  # stop at the work, right after the turn
    _click(page)

    turn = [
        e for e in _events(run_doc) if e.action == "turn scan" and e.kind == "ended"
    ]
    assert [(e.how, e.text) for e in turn] == [
        ("failed", f"objective set: {said}"),
        (
            "done",
            f"objective set: {FORTY} already in place, after a turn that did not reach "
            f"what it was asked: {said}",
        ),
    ]


#: A recipe whose second step only reads one fact: what the facts of m5 §28.8.3 say.
def _probe(closed: Callable[[RecipeFacts], str | None]) -> Recipe:
    return Recipe(
        name="probe",
        version=1,
        title="A probe of the facts",
        steps=(
            Step("stand", lambda f: "The stand", (Connect(),), lambda f: None),
            Step("probe", lambda f: "The probe", (), closed),
        ),
    )


def _kept(
    objective: str | None,
    problem: str | None = None,
    scanned_utc: datetime | None = None,
) -> KeptMap:
    return KeptMap(
        file="run.focus-map.json",
        wells=("B2", "B3"),
        objective=objective,
        scanned_utc=scanned_utc,
        problem=problem,
    )


def test_the_focus_map_fact_says_why_the_kept_map_is_not_the_registrations(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The words the map step closes with (m5 §28.8.3), read from the session's kept map.
    page = make_page()
    probe = _probe(lambda f: f.focus_map_problem)
    kept: dict[str, KeptMap | None] = {"map": None}
    monkeypatch.setattr(
        session_module.StandSession, "kept_focus_map", lambda self: kept["map"]
    )

    assert (
        _click(page, probe) == f"Run the recipe stopped at The probe: {FOCUS_MAP_NONE}"
    )

    kept["map"] = _kept(None, problem="it holds no scan")
    assert _click(page, probe) == (
        "Run the recipe stopped at The probe: the kept focus map run.focus-map.json "
        "cannot be read (it holds no scan)"
    )

    kept["map"] = _kept(FORTY)
    assert _click(page, probe) == (
        "Run the recipe stopped at The probe: the kept focus map run.focus-map.json was "
        f"scanned at {FORTY}, not at {TEN}"
    )

    # The document's last scan is at the 10X and the kept copy is not it (#777's review): the
    # words say why this scan kept none (m5 §28.10 D22), with an older copy and with none.
    last = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)

    def scanned(frames: list[dict[str, Any]]) -> None:
        write_stage(
            run_doc,
            StageRecord(
                plugin="scan",
                provides="scan",
                attempt="ten",
                status=StageStatus.done,
                started_utc=last,
                finished_utc=last,
                profile="demo",
                dry_run=False,
                smc_version="0",
                params={},
                result={"objective": TEN, "frames": frames},
            ),
        )

    # No frame with the autofocus locked (FM-154): no map, whatever the file holds.
    scanned([{"focus": "off"}])
    no_lock = (
        f"Run the recipe stopped at The probe: the scan at {TEN} took no frame with the "
        "autofocus locked, so it is no focus map"
    )
    assert no_lock == (
        f"Run the recipe stopped at The probe: {MAP_NO_LOCKED_FRAME.format(register=TEN)}"
    )
    kept["map"] = _kept(TEN, scanned_utc=last - timedelta(hours=1))
    assert _click(page, probe) == no_lock
    kept["map"] = None
    assert _click(page, probe) == no_lock
    # A frame locked by a cell focus sweep is no point of the map either.
    scanned([{"focus": "locked", "cell_focus": {"plane": 1}}])
    assert _click(page, probe) == no_lock

    # Locked frames, and the copy not written (FM-296): with none, and with an older copy.
    scanned([{"focus": "locked"}])
    not_copied = (
        f"Run the recipe stopped at The probe: the scan at {TEN} could not be kept as "
        "run.focus-map.json: close any program that holds that file open"
    )
    assert not_copied == (
        "Run the recipe stopped at The probe: "
        + MAP_NOT_COPIED.format(register=TEN, file="run.focus-map.json")
    )
    assert _click(page, probe) == not_copied
    kept["map"] = _kept(TEN, scanned_utc=last - timedelta(hours=1))
    assert _click(page, probe) == not_copied

    # The copy is that scan: the map stands.
    kept["map"] = _kept(TEN, scanned_utc=last)
    assert _click(page, probe).startswith("Run the recipe: done in ")


def test_a_kept_map_is_not_compared_with_a_last_scan_at_another_objective(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # After the 40x scan the document's last scan is the 40x's: the map is the 10x's copy,
    # older by design, and stands.
    page = make_page()
    probe = _probe(lambda f: f.focus_map_problem)
    then = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt="forty",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result={"objective": FORTY},
        ),
    )
    monkeypatch.setattr(
        session_module.StandSession,
        "kept_focus_map",
        lambda self: _kept(TEN, scanned_utc=then - timedelta(hours=1)),
    )

    assert _click(page, probe).startswith("Run the recipe: done in ")


def test_a_well_the_map_scan_left_out_is_named_on_the_recipes_last_line(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # A 40x scan that anchored B3 ``none`` (D23) leaves it out and still ends done: the NIS
    # list holds B2 only, and the operator reads it at the end, in the scan's own words
    # (#777's review), never only in the scan step's event.
    page = make_page()
    then = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
    used = FocusMapUse(
        run_doc="run.focus-map.json",
        scan_attempt="ten",
        measured="2026-12-04 09:00:00 UTC",
        start_anchor_um=0.5,
        anchors=(
            FocusAnchor(
                well="B2", source="start", anchor_um=0.5, tries=(), duration_s=1.0
            ),
            FocusAnchor(
                well="B3", source="none", anchor_um=None, tries=(), duration_s=1.0
            ),
        ),
        start_well="B2",
    )
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt="forty",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result={"objective": FORTY, "focus_map": used.model_dump(mode="json")},
        ),
    )
    left = (
        "left out of the list: B3: no sweep near its centre found a peak (0 tried), "
        "and the operator focused in B2: the well was not scanned"
    )

    outcome = _click(page, _probe(lambda f: None))

    assert outcome.startswith("Run the recipe: done in "), outcome
    assert outcome.endswith(f" operator actions: the list for NIS-Elements; {left}"), (
        outcome
    )
    # A click after the end says it again: the list is the same list.
    assert _click(page, _probe(lambda f: None)) == (
        f"Run the recipe: done: the list for NIS-Elements; {left}; start a new plate "
        "on the operator's tool"
    )


def test_the_lock_fact_is_unknown_on_a_read_that_fails_and_logged_once(
    make_page: Callable[..., PlatePage],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    page = make_page()
    # ``None`` is a read that failed, never "not locked" (m5 §28.13.5, FM-19).
    probe = _probe(
        lambda f: {True: None, False: "not locked", None: "unknown"}[f.autofocus_locked]
    )
    stand = page.session._microscope
    assert stand is not None
    autofocus = stand.require(Autofocus)

    def fails() -> bool:
        raise CoreError("is_locked failed on the fake")

    monkeypatch.setattr(autofocus, "is_locked", fails)
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        assert _click(page, probe) == "Run the recipe stopped at The probe: unknown"
        assert _click(page, probe) == "Run the recipe stopped at The probe: unknown"

    line = (
        "autofocus: its lock could not be read: CoreError: is_locked failed on the fake"
    )
    lines = [r.getMessage() for r in caplog.records if "its lock" in r.getMessage()]
    # One line for the streak, not one a step (FM-62).
    assert lines == [line]
    # A read that succeeds ends the streak: the next failing one is said again.
    monkeypatch.undo()
    assert _click(page, probe) == "Run the recipe stopped at The probe: not locked"
    monkeypatch.setattr(autofocus, "is_locked", fails)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        _click(page, probe)
    assert [r.getMessage() for r in caplog.records if "its lock" in r.getMessage()] == [
        line
    ]
    monkeypatch.undo()
    # A stand with no autofocus reads as not locked, never as locked.
    real_get = stand.get
    monkeypatch.setattr(
        stand,
        "get",
        lambda wanted: None if wanted is Autofocus else real_get(wanted),
    )
    autofocus.engage()
    assert _click(page, probe) == "Run the recipe stopped at The probe: not locked"
    monkeypatch.undo()

    assert _click(page, probe).startswith("Run the recipe: done in ")


#: The lock step alone after the stand, closed always: what ``Engage`` ends with is read.
ENGAGE_RECIPE = Recipe(
    name="test-engage",
    version=1,
    title="A test engage",
    steps=(
        RECIPE.steps[0],
        Step("lock", lambda f: "The lock", (Engage(),), lambda f: None),
    ),
)


def _engage_end(run_doc: Path) -> tuple[str | None, str]:
    [ended] = [
        e for e in _events(run_doc) if e.action == "engage" and e.kind == "ended"
    ]
    return ended.how, ended.text


def test_an_engage_that_does_not_lock_fails_with_the_one_thing_to_do(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    seen: list[str | None] = []

    def no_lock(
        stand: Microscope, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> DriveResult:
        # The activity is named for the engage while it goes (the strip, STOP).
        seen.append(page.status().running)
        return DriveResult("autofocus did not lock; it is off", reached=False)

    monkeypatch.setattr(session_module.drive, "engage_autofocus", no_lock)

    outcome = _click(page, ENGAGE_RECIPE)

    text = (
        "autofocus engage: lock the autofocus on the "
        f"cells in B2 at {TEN} by hand, then press Try again; "
        "the stand said: autofocus did not lock; it is off"
    )
    assert outcome == f"Run the recipe stopped at The lock: {text}"
    assert _engage_end(run_doc) == ("failed", text)
    assert seen == ["engage"]


def _words_of(length: int) -> str:
    """A refusal of exactly ``length`` characters, made of words like the layer's, so that nothing in it is the tail.

    It ends on a letter: the page puts a message on one line, which strips a trailing space.
    """
    sentence = (
        "the autofocus engages only at an offset seen locked with this objective, "
    )
    return (sentence * (length // len(sentence) + 1))[: length - 1] + "x"


@pytest.mark.parametrize("length", [598, 3000], ids=["the-stands-598", "far-longer"])
@pytest.mark.parametrize("ending", ["refused", "not-locked"])
def test_an_engage_refusal_as_long_as_the_stands_keeps_the_one_thing_to_do_under_the_timelines_cut(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
    length: int,
) -> None:
    # The Ti2-E's refusal of an engage at an unseen offset is about 598 characters (#813):
    # with the one thing to do after it, the whole was 711 and the timeline's 600-character
    # cut kept the refusal and lost "by hand, then press Try again" (FM-205).
    said = _words_of(length)
    assert len(said) == length

    def engage(
        stand: Microscope, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> DriveResult:
        if ending == "refused":
            raise SafetyRefusedError(said)
        return DriveResult(said, reached=False)

    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    monkeypatch.setattr(session_module.drive, "engage_autofocus", engage)

    outcome = _click(page, ENGAGE_RECIPE)

    by_hand = "by hand, then press Try again"
    how, kept = _engage_end(run_doc)
    assert how == "failed"
    assert len(kept) <= RECIPE_TEXT_CHARS
    assert by_hand in kept
    # The step's own end carries the same words, cut by the same writer.
    [step_end] = [
        e
        for e in _events(run_doc)
        if e.step == "lock" and e.action is None and e.kind == "ended"
    ]
    assert by_hand in step_end.text
    # The strip is not cut: the stand's words are all there, after the thing to do.
    assert outcome.endswith(f"the stand said: {said}")
    assert outcome.index(by_hand) < outcome.index(said)


def test_an_engage_hardware_error_with_a_100_character_cause_keeps_its_advice_in_the_run_document(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The layer's own text ends with its advice, which the page cannot put first (#822, m5
    # §28.11 D25): mm.py's engage check when a search could not be switched off, with the
    # Ti2-E's reason for an offset not seen locked and a Micro-Manager timeout as the cause.
    cause = _words_of(100)
    reason = (
        "on this stand engaging drives Z to the plane the offset names "
        "([autofocus] engage_drives_z_to_offset, m2 §12), and offset -12.3 has not been "
        "seen locked with objective 'Nikon 10X S Fluor' since the stand was opened "
        "(seen: none); each smc command and each Connect of the page opens the stand "
        "anew, so a lock read by another one does not count"
    )
    said = (
        f"autofocus PFS: not engaged: {reason}; it was on and searching, and it could "
        f"not be switched off ({cause}); it may still move Z: stop() and check the "
        f"stand, then resume()"
    )

    def engage(
        stand: Microscope, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> DriveResult:
        raise HardwareError(said)

    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    monkeypatch.setattr(session_module.drive, "engage_autofocus", engage)

    outcome = _click(page, ENGAGE_RECIPE)

    advice = "check the stand, then press Resume"
    whole = outcome.removeprefix("Run the recipe stopped at The lock: ")
    # The premise: the page's text is over the timeline's bound (636 measured), and the strip,
    # which is not cut, holds it all.
    assert len(whole) > RECIPE_TEXT_CHARS
    assert whole.startswith(
        "autofocus engage: HardwareError: autofocus PFS: not engaged"
    )
    assert whole.endswith(f"it may still move Z: press STOP and {advice}")
    how, kept = _engage_end(run_doc)
    assert how == "failed"
    assert len(kept) <= RECIPE_TEXT_CHARS
    assert kept.startswith(
        "autofocus engage: HardwareError: autofocus PFS: not engaged"
    )
    assert kept.endswith(f"it may still move Z: press STOP and {advice}")
    assert " … " in kept
    # The cause the advice follows stays beside it: the tail holds the whole of a 100-character
    # cause and the advice after it (D25's 200 characters).
    assert f"({cause}); it may still move Z" in kept
    # The step's own end carries the same words, cut by the same writer.
    [step_end] = [
        e
        for e in _events(run_doc)
        if e.step == "lock" and e.action is None and e.kind == "ended"
    ]
    assert step_end.text == kept


@pytest.mark.parametrize("stopped", [True, False], ids=["stop-pressed", "no-stop"])
@pytest.mark.parametrize("error", [MotionStoppedError, MicroscopeHaltedError])
def test_a_halt_during_the_engage_is_the_stands_and_not_a_refusal(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    stopped: bool,
    error: type[Exception],
) -> None:
    # PFS drives Z while it engages (FM-118): a STOP inside it ends the action stopped, a
    # halt without one is a failure with its own words (FM-64), as at a Turn.
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")

    def halted(
        stand: Microscope, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> DriveResult:
        if stopped:
            current = page.session._current_run
            assert current is not None
            current[1].set()
        if error is MicroscopeHaltedError:
            raise MicroscopeHaltedError()
        raise MotionStoppedError("autofocus Autofocus")

    monkeypatch.setattr(session_module.drive, "engage_autofocus", halted)

    _click(page, ENGAGE_RECIPE)

    how, text = _engage_end(run_doc)
    if stopped:
        assert (how, text) == ("stopped", "autofocus engage stopped by STOP")
    else:
        assert how == "failed"
        assert text.startswith(f"autofocus engage: {error.__name__}: ")
        assert "by hand" not in text


def test_a_hardware_error_of_the_engage_fails_with_its_line(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")

    def broken(
        stand: Microscope, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> DriveResult:
        raise CoreError("PFS does not answer")

    monkeypatch.setattr(session_module.drive, "engage_autofocus", broken)

    _click(page, ENGAGE_RECIPE)

    assert _engage_end(run_doc) == (
        "failed",
        "autofocus engage: CoreError: PFS does not answer",
    )


def test_an_engage_that_locks_is_done(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    monkeypatch.setattr(
        session_module.drive,
        "engage_autofocus",
        lambda stand, timeout_s=None, first_lock=True: DriveResult("autofocus locked"),
    )

    assert _click(page, ENGAGE_RECIPE).startswith("Run the recipe: done in ")
    assert _engage_end(run_doc) == ("done", "autofocus engage: autofocus locked")


def test_an_engage_with_the_turret_at_another_objective_is_refused_before_it_moves(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Version 4 engages at every restart of the map (m5 §28.10 D20): an operator who turned to
    # the 40X after a failure must not have the autofocus drive Z there (FM-12, FM-118; the
    # adversarial review of #814).
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    engaged: list[str] = []

    def engage(
        stand: Microscope, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> DriveResult:
        engaged.append("engage")
        return DriveResult("autofocus locked")

    monkeypatch.setattr(session_module.drive, "engage_autofocus", engage)
    page.session._stand().require(ObjectiveTurret).select(FORTY, confirm=True)

    outcome = _click(page, ENGAGE_RECIPE)

    text = (
        f"autofocus engage: the turret reads {FORTY}, not {TEN}: turn it back to {TEN}, "
        "then press Try again"
    )
    assert outcome == f"Run the recipe stopped at The lock: {text}"
    assert _engage_end(run_doc) == ("refused", text)
    assert engaged == []

    # Turned back, the next click engages.
    page.session._stand().require(ObjectiveTurret).select(TEN, confirm=True)
    assert _click(page, ENGAGE_RECIPE).startswith("Run the recipe: done in ")
    assert engaged == ["engage"]


def test_the_recipe_engage_asks_for_no_first_lock(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m5 §28.13 D87: the map's engage repeats the operator's lock, and only the layer knows
    # what that refuses (m2 §12.15 D27).
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    asked: list[dict[str, Any]] = []

    def engage(
        stand: Microscope, timeout_s: float | None = None, **kw: Any
    ) -> DriveResult:
        asked.append(kw)
        return DriveResult("autofocus locked")

    monkeypatch.setattr(session_module.drive, "engage_autofocus", engage)

    assert _click(page, ENGAGE_RECIPE).startswith("Run the recipe: done in ")
    assert asked == [{"first_lock": False}]


#: Z by eye at the Ti2-E on 2026-12-09, and the floor's plane the lock took there.
EYE_Z_UM = 4251.62
FLOOR_PLANE_UM = 3065.0


def _ti2e_keys() -> Profile:
    """The demo's recipe profile with the Ti2-E's engage keys (m2 §12.15.1)."""
    profile = _profile()
    safety = profile.safety.model_copy(
        update={
            "z_soft_limits_um": (0.0, 6000.0),
            "max_engage_excursion_um": 50.0,
            "first_lock_max_rise_um": 5.0,
            "autofocus_offset_soft_limits": (0.0, 20000.0),
            "z_away_from_sample": "decreasing",
        }
    )
    autofocus = profile.autofocus.model_copy(update={"engage_drives_z_to_offset": True})
    return profile.model_copy(update={"safety": safety, "autofocus": autofocus})


def test_the_recipe_engage_at_the_floor_on_a_ti2e_stand_leaves_z_where_it_is(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # 2026-12-09: the operator went on with no lock, the offset at its floor, and the map's
    # engage locked from the floor 1.19 mm under the cells (Z 3065.0 measured on main here).
    core = FakeCore.demo_like()
    core.setPosition("Z", EYE_Z_UM)
    core.autofocus_target_um = lambda: (
        FLOOR_PLANE_UM + 0.1575 * (core.getAutoFocusOffset())
    )
    page = make_page(profile=_ti2e_keys(), core=core)
    page.choose_plate("96-well")
    page.select_text("B2")
    core.log.clear()

    _click(page, ENGAGE_RECIPE)

    how, text = _engage_end(run_doc)
    assert how == "failed"
    assert text.startswith(
        f"autofocus engage: lock the autofocus on the cells in B2 at {TEN} "
    )
    assert "at the offset's floor (0" in text
    assert core.getPosition("Z") == EYE_Z_UM
    assert "enableContinuousFocus(True)" not in core.log


def _focus_question(
    refuse_when: Callable[[RecipeFacts], str | None] | None = None,
) -> Recipe:
    """``plate-to-nis``' focus question, then a tool; ``refuse_when`` in place of its own when given."""
    [asked] = [
        action
        for step in PLATE_TO_NIS.steps
        if step.key == "focus-map"
        for action in step.actions
        if isinstance(action, Ask)
    ]
    assert asked.refuse_when is not None
    if refuse_when is not None:
        asked = dataclasses.replace(asked, refuse_when=refuse_when)
    return Recipe(
        name="test-focus-question",
        version=1,
        title="A test focus question",
        steps=(
            RECIPE.steps[0],
            Step(
                "focus-map",
                lambda f: "The focus",
                (asked,),
                lambda f: None,
            ),
            Step(
                "work",
                lambda f: "The work",
                (Run("alpha"),),
                lambda f: f.unusable("alpha"),
            ),
        ),
    )


def _ti2e_at_the_question(
    make_page: Callable[..., PlatePage], recipe: Recipe
) -> tuple[PlatePage, FakeCore]:
    """A Ti2-E-like stand at ``recipe``'s focus question: Z by eye, the offset at its floor, 0."""
    core = FakeCore.demo_like()
    core.setPosition("Z", EYE_Z_UM)
    core.autofocus_target_um = lambda: (
        FLOOR_PLANE_UM + 0.1575 * core.getAutoFocusOffset()
    )
    page = make_page(profile=_ti2e_keys(), core=core)
    page.choose_plate("96-well")
    page.select_text("B2")
    assert _click(page, recipe).startswith("Run the recipe: Focus on the cells in B2")
    return page, core


def test_go_on_at_a_lock_from_the_floor_is_refused_and_the_knob_lets_it_through(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # m5 §28.13.5, FM-353: the lock is taken from the floor and the knob left alone. The answer
    # was taken, the plate registered, and the map refused to repeat the lock in other words.
    recipe = _focus_question()
    page, core = _ti2e_at_the_question(make_page, recipe)
    autofocus = page.session._stand().require(Autofocus)
    # An offset at its floor with nothing locked is no lock at the floor: the question of
    # another well would refuse *go on* for a lock that is not there.
    assert page.session._autofocus_lock() == (False, False)
    assert autofocus.engage() is True
    assert page.session._autofocus_lock() == (True, True)
    assert core.getPosition("Z") == pytest.approx(FLOOR_PLANE_UM)
    before = run_doc.read_bytes()
    core.log.clear()

    outcome = _click(page, recipe)

    assert outcome == "Run the recipe: " + FOCUS_AT_THE_FLOOR.format(well="B2", map=TEN)
    assert run_doc.read_bytes() == before
    assert _Stub.ran == []
    # Refused with the lock still held: the knob is all that is left to do.
    assert core.log == []
    assert autofocus.is_locked() is True

    # The knob, under the lock: the offset leaves the floor, and the same press goes on.
    core.setAutoFocusOffset(7480.0)
    assert _click(page, recipe).startswith("Run the recipe: done in ")
    assert [e.action for e in _events(run_doc) if e.kind == "answered"] == [
        "ask focus-map"
    ]
    assert _Stub.ran == ["alpha"]


def test_a_lock_that_cannot_be_read_is_said_as_such_at_the_question(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    recipe = _focus_question()
    page, core = _ti2e_at_the_question(make_page, recipe)
    autofocus = page.session._stand().require(Autofocus)
    core.setAutoFocusOffset(7480.0)
    core.enableContinuousFocus(True)
    assert autofocus.is_locked() is True
    before = run_doc.read_bytes()
    unread = "Run the recipe: " + FOCUS_NOT_LOCKED.format(
        why="the autofocus's lock could not be read (the log says why)",
        well="B2",
        map=TEN,
    )

    # The lock's own read, then the offset's under a lock that reads: the map's Engage needs
    # both, so neither is "not locked" nor a lock above the floor.
    for read in ("is_locked", "offset_native"):

        def fails(read: str = read) -> bool:
            raise CoreError(f"{read} failed on the fake")

        caplog.clear()
        with (
            monkeypatch.context() as patch,
            caplog.at_level(logging.WARNING, logger="smc.ui.session"),
        ):
            patch.setattr(autofocus, read, fails)
            assert _click(page, recipe) == unread
            assert _click(page, recipe) == unread
        # One line for the streak, not one a read of the facts (FM-62).
        assert [
            r.getMessage() for r in caplog.records if "its lock" in r.getMessage()
        ] == [
            f"autofocus: its lock could not be read: CoreError: {read} failed on the fake"
        ]
        # Read again, the streak ends: the next failing read is said again.
        assert page.session._autofocus_lock() == (True, False)

    assert run_doc.read_bytes() == before
    assert _Stub.ran == []
    assert _click(page, recipe).startswith("Run the recipe: done in ")


def test_a_document_that_cannot_be_read_at_a_refusing_question_is_said_and_nothing_is_stamped(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The press reads the facts twice: for the recipe's needs, then for the question. Only the
    # second read fails here, so it is the question's own branch that answers (FM-24, FM-98).
    asked: list[RecipeFacts] = []

    def refuse_when(facts: RecipeFacts) -> str | None:
        asked.append(facts)
        return None

    recipe = _focus_question(refuse_when)
    page, _ = _ti2e_at_the_question(make_page, recipe)
    before = run_doc.read_bytes()
    original = session_module.StandSession._recipe_facts
    reads: list[None] = []

    def held(self: Any, *args: Any) -> RecipeFacts | str:
        reads.append(None)
        if len(reads) == 2:
            return "run.json: could not be read\n(another program holds it)"
        return original(self, *args)

    with monkeypatch.context() as patch:
        patch.setattr(session_module.StandSession, "_recipe_facts", held)
        outcome = _click(page, recipe)

    assert outcome == (
        "Run the recipe: run document: run.json: could not be read (another program "
        "holds it)"
    )
    assert len(reads) == 2
    assert asked == []
    assert run_doc.read_bytes() == before
    assert _Stub.ran == []
    assert _click(page, recipe).startswith("Run the recipe: done in ")


def test_the_recipe_engage_in_a_dry_run_says_what_a_real_run_needs(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # #1132: a dry run makes no lock by hand, so the layer does not refuse the offset (m2
    # §12.15 D35) and the step ends done; its text says what the stand will need (m5 §28.13
    # D87). The offset at its floor, which a real run refuses.
    core = FakeCore.demo_like()
    core.setPosition("Z", EYE_Z_UM)
    core.autofocus_target_um = lambda: (
        FLOOR_PLANE_UM + 0.1575 * (core.getAutoFocusOffset())
    )
    page = make_page(profile=_ti2e_keys(), core=core, dry_run=True)
    page.choose_plate("96-well")
    page.select_text("B2")
    core.log.clear()

    assert _click(page, ENGAGE_RECIPE).startswith("Run the recipe: done in ")

    assert _engage_end(run_doc) == (
        "done",
        "autofocus engage: [dry-run] would engage the autofocus; autofocus off; "
        "a real run goes on only from a lock made by hand in B2",
    )
    assert core.getPosition("Z") == EYE_Z_UM
    assert "enableContinuousFocus(True)" not in core.log


# --- a Run that ends waiting for the operator in one well (m5 §28.9, #804) -----------------

#: The well the stub scan waits for when its record is failed: what the Run's question reads.
WAITING: dict[str, str | None] = {"well": None}


def ask_well(well: str) -> str:
    """The question the toy scan asks: the recipe's own words, at the toy profile's scan objective (D36)."""
    return ASK_FOCUS_LEFT_OUT.format(well=well, scan=FORTY).sentence()


def _waiting_well(facts: RecipeFacts) -> str | None:
    record = facts.document.stages.get("scan")
    if record is None or record.status is not StageStatus.failed:
        return None
    return WAITING["well"]


ASKING_RECIPE = Recipe(
    name="test-ask-for",
    version=1,
    title="A test scan that asks",
    steps=(
        RECIPE.steps[0],
        Step(
            "scan",
            lambda f: "The scan",
            (
                Run(
                    "scan",
                    asks=AskFor(
                        "focus-well",
                        _waiting_well,
                        lambda f, well: ASK_FOCUS_LEFT_OUT.format(
                            well=well, scan=f.scan_objective
                        ).sentence(),
                    ),
                ),
            ),
            lambda f: f.unusable("scan"),
        ),
    ),
)


@pytest.fixture
def waiting_page(make_page: Callable[..., PlatePage]) -> Iterator[PlatePage]:
    """A connected page with a plate and two wells clicked; the stub scan fails waiting for D5."""
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    _Stub.behaviour["scan"] = "fail"
    WAITING["well"] = "D5"
    try:
        yield page
    finally:
        WAITING["well"] = None


def _at_centre(page: PlatePage, well: str) -> None:
    plan = holder_estimate("96-well", (0.0, 0.0), page.orientation, mirrored=False)
    x_um, y_um = well_geometry(plan, well).center_um
    at = page.session._stand().require(XYStage).position_um()
    assert (at.x_um, at.y_um) == pytest.approx((x_um, y_um), abs=1.0)


def test_a_run_that_ends_waiting_for_a_well_drives_there_and_asks(
    waiting_page: PlatePage, run_doc: Path
) -> None:
    page = waiting_page

    outcome = _click(page, ASKING_RECIPE)

    question = ask_well("D5")
    assert outcome == f"Run the recipe: {question}"
    # The run's own end is written, failed, with its words; the drive's two events are named
    # goto-well; the step's own end is not written: it waits open, as at an Ask (D7).
    assert _of(_events(run_doc), "scan") == [
        ("started", None, None),
        ("started", "scan", None),
        ("ended", "scan", "failed"),
        ("started", "goto-well", None),
        ("ended", "goto-well", "done"),
        ("asked", "ask focus-well D5", None),
    ]
    events = _events(run_doc)
    assert events[-1].text == question
    assert "it broke" in next(
        e.text for e in events if e.action == "scan" and e.kind == "ended"
    )
    _at_centre(page, "D5")
    status = page.status()
    assert status.recipe is not None
    assert status.recipe.asking is True
    assert status.recipe.text == f"Step 2 of 2, The scan: {question}"
    assert status.running is None


def test_the_answer_resumes_the_run_and_is_stamped_at_the_click(
    waiting_page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = waiting_page
    _click(page, ASKING_RECIPE)
    _Stub.behaviour.clear()
    # The worker is held until after the click returned, on a clock that never gives the same
    # instant twice: the answer carries the one stamp taken during the click (FM-197).
    go = threading.Event()
    original = session_module.StandSession._recipe_steps

    def held(self: PlatePage, *args: Any, **kwargs: Any) -> str:
        go.wait(WAIT_S)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(session_module.StandSession, "_recipe_steps", held)
    monkeypatch.setattr(session_module, "datetime", _Ticking)
    _Ticking.given = []
    page.run_recipe(ASKING_RECIPE)
    during_the_click = list(_Ticking.given)
    go.set()
    assert page.join(WAIT_S)

    outcome = page.status().outcome
    assert outcome is not None
    assert outcome.startswith("Run the recipe: done in "), outcome
    assert outcome.endswith(" min, 1 operator actions: the list for NIS-Elements")
    events = _events(run_doc)
    answered = next(e for e in events if e.kind == "answered")
    assert answered.action == "ask focus-well D5"
    assert answered.utc == during_the_click[0]
    # The run goes on: the scan resumed from its checkpoint (D6), never afresh (FM-172).
    assert _Stub.resumed == [False, True]
    assert _of(events, "scan")[-4:] == [
        ("answered", "ask focus-well D5", None),
        ("started", "scan", None),
        ("ended", "scan", "done"),
        ("ended", None, "done"),
    ]


def test_a_second_failure_for_a_well_answered_stops_the_step_with_the_tools_words(
    waiting_page: PlatePage, run_doc: Path
) -> None:
    page = waiting_page
    _click(page, ASKING_RECIPE)

    # The operator answered, and the scan refuses the answer for the same well.
    outcome = _click(page, ASKING_RECIPE)

    assert outcome == (
        "Run the recipe stopped at The scan: Scan failed: scan: it broke: an expert "
        "looks at it"
    )
    assert _of(_events(run_doc), "scan")[-4:] == [
        ("answered", "ask focus-well D5", None),
        ("started", "scan", None),
        ("ended", "scan", "failed"),
        ("ended", None, "failed"),
    ]
    # One drive and one question in all: the answer stands (D6).
    events = _events(run_doc)
    assert sum(1 for e in events if e.kind == "asked") == 1
    assert (
        sum(1 for e in events if e.action == "goto-well" and e.kind == "started") == 1
    )
    # The next click resumes the scan again, and asks nothing.
    outcome = _click(page, ASKING_RECIPE)
    assert outcome.startswith("Run the recipe stopped at The scan: Scan failed: ")
    assert _Stub.resumed == [False, True, True]
    assert sum(1 for e in _events(run_doc) if e.kind == "asked") == 1
    # Another well the scan then waits for is asked, after its own drive.
    WAITING["well"] = "B3"
    assert _click(page, ASKING_RECIPE) == (f"Run the recipe: {ask_well('B3')}")
    _at_centre(page, "B3")


def test_stop_before_the_drive_to_the_asked_well_stops_the_recipe(
    waiting_page: PlatePage, run_doc: Path
) -> None:
    page = waiting_page
    _Stub.behaviour["scan"] = "wait_then_fail"
    page.run_recipe(ASKING_RECIPE)
    assert _Stub.started["scan"].wait(WAIT_S)
    page.stop()
    _Stub.release["scan"].set()
    assert page.join(WAIT_S)

    assert page.status().outcome == (
        "Run the recipe stopped before goto-well: STOP was pressed"
    )
    assert _of(_events(run_doc), "scan")[-2:] == [
        ("ended", "scan", "failed"),
        ("ended", None, "stopped"),
    ]
    assert not [e for e in _events(run_doc) if e.action == "goto-well"]
    assert not [e for e in _events(run_doc) if e.kind == "asked"]


def test_a_drive_that_does_not_reach_the_well_stops_the_step(
    waiting_page: PlatePage, run_doc: Path
) -> None:
    # A well the plate does not hold: the drive does not reach it, and the step ends as any
    # action that did not end done does, with the drive's own words (D8); nothing is asked.
    WAITING["well"] = "Z99"

    outcome = _click(waiting_page, ASKING_RECIPE)

    events = _events(run_doc)
    drive = next(e for e in events if e.action == "goto-well" and e.kind == "ended")
    assert drive.how != "done"
    assert outcome == f"Run the recipe stopped at The scan: {drive.text}"
    assert _of(events, "scan")[-3:] == [
        ("started", "goto-well", None),
        ("ended", "goto-well", drive.how),
        ("ended", None, drive.how),
    ]
    assert not [e for e in events if e.kind == "asked"]
    # The next click resumes the scan, and asks again after a drive (D17).
    WAITING["well"] = "D5"
    assert _click(waiting_page, ASKING_RECIPE) == (f"Run the recipe: {ask_well('D5')}")
    assert _Stub.resumed == [False, True]


# --- the question with the lock kept, and Focus {first} again (m5 §30.13.8, #1046) --------


def _planes_well(facts: RecipeFacts) -> str | None:
    record = facts.document.stages.get("planes")
    if record is None or record.status is not StageStatus.failed:
        return None
    return PLANES_AT["well"]


#: The map step's wells' planes as the recipe runs them: the first well clicked is the
#: restart subject, and the press adds ``x=7`` to one run.
PLANES_RECIPE = Recipe(
    name="test-planes",
    version=1,
    title="A test of the wells' planes",
    steps=(
        RECIPE.steps[0],
        Step(
            "map",
            lambda f: "The map",
            (
                Run(
                    "planes",
                    asks=AskFor(
                        "plane",
                        _planes_well,
                        lambda f, well: f"Plane in {well}.",
                        restart=lambda f: f.wells[0] if f.wells else None,
                        restart_pairs=("x=7",),
                    ),
                ),
            ),
            lambda f: f.unusable("planes"),
        ),
    ),
)


@pytest.fixture
def planes_page(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> PlatePage:
    """A connected page with a plate and B2, B3 clicked; the session finds the toy recipes by name."""
    toys = {r.name: r for r in (PLANES_RECIPE, RECIPE)}
    monkeypatch.setattr(session_module, "recipe_named", toys.get)
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    return page


def _register(run_doc: Path, page: PlatePage) -> None:
    """A registered plate where the holder puts it, as the map step finds it (``goto-well``'s plate)."""
    plan = holder_estimate("96-well", (0.0, 0.0), page.orientation, mirrored=False)
    then = datetime.now(timezone.utc) - timedelta(minutes=5)
    plate = PlateResult(
        plate="96-well",
        a1_center_xy_um=well_geometry(plan, "A1").center_um,
        rotation_deg=0.0,
        method="seed",
        residual_um=None,
        scale_error=None,
        n_refs=1,
        objective=TEN,
    )
    write_stage(
        run_doc,
        StageRecord(
            plugin="plate-registration",
            provides="plate",
            attempt="bench",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=plate.model_dump(mode="json"),
        ),
    )


def _focus_again(page: PlatePage) -> str:
    """*Focus {first} again* and its end; the strip's outcome."""
    page.focus_first_again()
    assert page.join(WAIT_S), "the press did not end"
    status = page.status()
    assert status.running is None
    assert status.outcome is not None
    return status.outcome


def _asked(run_doc: Path) -> list[str | None]:
    return [e.action for e in _events(run_doc) if e.kind == "asked"]


@pytest.mark.parametrize("registered", [True, False])
def test_the_drive_before_a_question_passes_unless_inside(
    planes_page: PlatePage, run_doc: Path, registered: bool
) -> None:
    # D93: the plugin left its lock in the well for the question (the Ti2-E's F8).
    if registered:
        _register(run_doc, planes_page)
    PLANES_WAITS[:] = ["B3"]

    assert _click(planes_page, PLANES_RECIPE) == "Run the recipe: Plane in B3."

    drive = RunDocument.load(run_doc).stages["goto-well"]
    assert drive.status is StageStatus.done, drive.error
    # Only through a registered plate: goto-well refuses it on the holder's estimate.
    assert drive.params["unless_inside"] is registered
    _at_centre(planes_page, "B3")


def test_the_recipes_own_goto_sends_no_unless_inside(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # Every other goto-well is unchanged (m3 §5.6 D2): the step's GoTo moves as a click does.
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2")
    _register(run_doc, page)

    assert _click(page, GOTO_RECIPE).startswith("Run the recipe: done in ")

    assert (
        RunDocument.load(run_doc).stages["goto-well"].params["unless_inside"] is False
    )


def test_focus_again_passes_refocus_first_to_that_run_only(
    planes_page: PlatePage, run_doc: Path
) -> None:
    _register(run_doc, planes_page)
    PLANES_WAITS[:] = ["B3", "B2", "B3", None]
    assert _click(planes_page, PLANES_RECIPE) == "Run the recipe: Plane in B3."

    assert _focus_again(planes_page) == "Run the recipe: Plane in B2."
    assert _click(planes_page, PLANES_RECIPE) == "Run the recipe: Plane in B3."
    outcome = _click(planes_page, PLANES_RECIPE)

    assert outcome.startswith("Run the recipe: done in "), outcome
    # The press's run gets x=7 and resumes the checkpoint; the next resumes run without it.
    assert PLANES_RAN == [(0, False), (7, True), (0, True), (0, True)]
    record = RunDocument.load(run_doc).stages["planes"]
    assert record.params["x"] == 0


def test_focus_again_stamps_no_answer_and_asks_the_first_well_at_once(
    planes_page: PlatePage, run_doc: Path
) -> None:
    _register(run_doc, planes_page)
    PLANES_WAITS[:] = ["B3", "B2", "B3", "B2"]
    _click(planes_page, PLANES_RECIPE)

    assert _focus_again(planes_page) == "Run the recipe: Plane in B2."

    events = _events(run_doc)
    # The question set aside is not answered: no stamp, no operator action counted.
    assert not [e for e in events if e.kind == "answered"]
    assert _asked(run_doc) == ["ask plane B3", "ask plane B2"]
    # B2 answered, B3 asked again (the answers stand since B2's question, D94).
    assert _click(planes_page, PLANES_RECIPE) == "Run the recipe: Plane in B3."
    # A second press asks B2 at once, though B2 was answered after the first: never
    # through ask_after, whose answers would make it stand (D90).
    assert _focus_again(planes_page) == "Run the recipe: Plane in B2."
    assert _asked(run_doc) == [
        "ask plane B3",
        "ask plane B2",
        "ask plane B3",
        "ask plane B2",
    ]
    assert [e.action for e in _events(run_doc) if e.kind == "answered"] == [
        "ask plane B2"
    ]


def test_focus_again_is_refused_when_no_other_wells_plane_is_asked(
    planes_page: PlatePage, run_doc: Path
) -> None:
    refused = session_module.FOCUS_AGAIN_REFUSED
    assert refused == (
        "Focus again: the recipe is not asking for another well's plane now"
    )
    # No question at all: a fresh plate.
    assert _focus_again(planes_page) == refused
    assert not run_doc.exists()
    # The same reaching the worker, a press the session's check did not see (FM-169): the
    # worker refuses it before it writes or runs anything, never as a *Run the recipe*.
    planes_page.session.run_recipe(PLANES_RECIPE, again=True)
    assert planes_page.join(WAIT_S)
    assert planes_page.status().outcome == f"Run the recipe: {refused}"
    assert not run_doc.exists()
    assert PLANES_RAN == []
    _register(run_doc, planes_page)
    PLANES_WAITS[:] = ["B3", "B2"]
    _click(planes_page, PLANES_RECIPE)
    _focus_again(planes_page)
    before = run_doc.read_bytes()
    ran = list(PLANES_RAN)

    # The first well's own question: nothing earlier to go back to (D89).
    assert _focus_again(planes_page) == refused
    assert run_doc.read_bytes() == before
    assert ran == PLANES_RAN
    # The worker checks again on its own facts (a stale press, FM-169).
    planes_page.session.run_recipe(PLANES_RECIPE, again=True)
    assert planes_page.join(WAIT_S)
    assert planes_page.status().outcome == f"Run the recipe: {refused}"
    assert run_doc.read_bytes() == before
    assert ran == PLANES_RAN


def test_focus_again_is_refused_at_another_ask(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session_module, "recipe_named", {RECIPE.name: RECIPE}.get)
    page = make_page()
    _to_the_ask(page)
    before = run_doc.read_bytes()

    assert _focus_again(page) == session_module.FOCUS_AGAIN_REFUSED
    page.session.run_recipe(RECIPE, again=True)
    assert page.join(WAIT_S)
    assert page.status().outcome == (
        f"Run the recipe: {session_module.FOCUS_AGAIN_REFUSED}"
    )
    assert run_doc.read_bytes() == before
    assert not [e for e in _events(run_doc) if e.kind == "answered"]


def test_focus_again_while_halted_is_refused_with_nothing_written(
    planes_page: PlatePage, run_doc: Path
) -> None:
    _register(run_doc, planes_page)
    PLANES_WAITS[:] = ["B3", "B2"]
    _click(planes_page, PLANES_RECIPE)
    planes_page.stop()
    assert planes_page.status().halted
    before = run_doc.read_bytes()

    assert _focus_again(planes_page) == SCAN_HALTED
    # The worker refuses too, before anything is written (D17, D20).
    planes_page.session.run_recipe(PLANES_RECIPE, again=True)
    assert planes_page.join(WAIT_S)
    assert planes_page.status().outcome == f"Run the recipe: {SCAN_HALTED}"
    assert run_doc.read_bytes() == before
    assert PLANES_RAN == [(0, False)]


# --- a question in parts (m5 §30.15 D100, D104, #1042) ---------------------------------------


def _plate_request(facts: RecipeFacts) -> AskText:
    return AskText(
        headline=f"Put the plate on: {facts.plate}",
        steps=("choose it", "click the wells"),
        why="Going on confirms the turn.",
    )


def _well_request(facts: RecipeFacts, well: str) -> AskText:
    return AskText(
        headline=f"Focus on the cells in {well} at {facts.scan_objective}",
        steps=("lock the autofocus",),
        why=f"smc found no cells in {well}.",
    )


#: A question of each kind, both written in parts: the Ask at the plate and the AskFor the scan ends with.
PARTS_RECIPE = Recipe(
    name="test-parts",
    version=1,
    title="A test of the questions in parts",
    steps=(
        RECIPE.steps[0],
        Step(
            "plate-on",
            lambda f: "The plate",
            (parts_ask("plate-on", _plate_request),),
            lambda f: None,
        ),
        Step(
            "scan",
            lambda f: "The scan",
            (
                Run(
                    "scan",
                    asks=parts_ask_for("focus-well", _waiting_well, _well_request),
                ),
            ),
            lambda f: f.unusable("scan"),
        ),
    ),
)


def test_both_stamping_places_write_the_ask(
    waiting_page: PlatePage, run_doc: Path
) -> None:
    page = waiting_page

    # The Ask's place: the parts, and the text as their sentence.
    first = _click(page, PARTS_RECIPE)
    asked = _events(run_doc)[-1]
    assert asked.kind == "asked"
    assert asked.ask == AskText(
        headline="Put the plate on: 96-well",
        steps=("choose it", "click the wells"),
        why="Going on confirms the turn.",
    )
    assert asked.text == asked.ask.sentence()
    assert first == f"Run the recipe: {asked.text}"

    # The AskFor's place (a run that ended waiting in a well): the well's parts.
    second = _click(page, PARTS_RECIPE)
    asked = _events(run_doc)[-1]
    assert (asked.kind, asked.action) == ("asked", "ask focus-well D5")
    assert asked.ask == AskText(
        headline=f"Focus on the cells in D5 at {FORTY}",
        steps=("lock the autofocus",),
        why="smc found no cells in D5.",
    )
    assert asked.text == asked.ask.sentence()
    assert second == f"Run the recipe: {asked.text}"
    # The status line the tool reads is the same sentence (the strip and the bench keep it).
    status = page.status()
    assert status.recipe is not None
    assert status.recipe.text == f"Step 3 of 3, The scan: {asked.text}"


def test_an_ask_with_no_request_writes_none(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page()
    _to_the_ask(page)

    asked = _events(run_doc)[-1]

    assert (asked.kind, asked.text) == ("asked", ASK)
    assert asked.ask is None
    # Left out of the file, so that a document of this recipe is what it was (FM-107).
    assert '"ask"' not in run_doc.read_text(encoding="ascii")


def test_offline_tools_hold_cells_route_and_nis_export(
    run_doc: Path, tmp_path: Path
) -> None:
    # m5 §30.15 D104: the plugins say it themselves (`offline = True`), and a name a plugin
    # does not declare is never said to be still (FM-155). The installed registry's own.
    page = PlatePage.closed(_profile(), run_doc, dry_run=True)
    try:
        offline = page.session.offline_tools()

        assert isinstance(offline, frozenset)
        assert {"cells", "route", "nis-export"} <= offline
        # The tools that drive the stand are not in it.
        assert not offline & {"scan", "well-planes", "goto-well", "camera-calibration"}
        assert page.session.offline_tools() is offline
    finally:
        page.close()


class Still(_Stub):
    """A plugin that never drives the stand, as ``cells`` and ``route`` say of themselves."""

    name = provides = "still"
    offline = True


class NotQuiteStill(_Stub):
    name = provides = "not-quite-still"
    offline = "yes"  # only True counts, as the CLI reads it (``is True``)


def test_offline_tools_come_from_the_plugins_attribute_and_nothing_else(
    run_doc: Path,
) -> None:
    entry_points = [
        EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
        for cls in (Alpha, Still, NotQuiteStill)
    ]
    page = PlatePage.closed(_profile(), run_doc, entry_points=entry_points)
    try:
        # `alpha` says nothing, `not-quite-still` says something that is not True: neither
        # is ever told to the operator as a step in which the stand does not move.
        assert page.session.offline_tools() == frozenset({"still"})
    finally:
        page.close()


# --- the registration objective, the map objective and a skipped Run (m5 §28.12, #846) ------

#: The demo turret's third label: no magnification in its name; given a pixel size by the tests.
LOWER = "Objective-2"
LOWEST_WHY = "the lowest magnification with a usable kept camera calibration"
#: The skip's text a test Run reads from the facts.
SKIP_TEXT = "the plate is elsewhere"

SKIP_RECIPE = Recipe(
    name="test-skip",
    version=1,
    title="A test skip",
    steps=(
        RECIPE.steps[0],
        Step(
            "skip",
            lambda f: "The skip",
            (Run("alpha", skip_when=lambda f: SKIP_TEXT),),
            lambda f: None,
        ),
    ),
)

#: Two turns to the registration objective in two steps: the second finds it in place.
REGISTER_RECIPE = Recipe(
    name="test-register",
    version=1,
    title="A test register turn",
    steps=(
        RECIPE.steps[0],
        Step("reg", lambda f: "The turn", (Turn("register"),), lambda f: None),
        Step("again", lambda f: "Again", (Turn("register"),), lambda f: None),
    ),
)


def _three_roles(register: str | None = None) -> Profile:
    """The test profile with a map objective (the 10X), the lower objective sized 2.5 µm, and ``register`` as the override."""
    base = _profile()
    return base.model_copy(
        update={
            "recipe": RecipeSection(
                register_objective=register, map_objective=TEN, scan_objective=FORTY
            ),
            "camera": CameraSection(
                pixel_size_um={**base.camera.pixel_size_um, LOWER: 2.5}
            ),
        }
    )


def _keep_at(
    label: str,
    *,
    profile: str,
    shape: tuple[int, int] = (512, 512),
    days: float = 1.0,
    pixel_size_um: float = 2.5,
    of: str | None = None,
) -> None:
    """A kept camera calibration at ``label``, measured ``days`` ago, in ``$SMC_STAND_DATA``; its result is of ``of`` when given."""
    keep(
        KeptRecord(
            kind="camera-calibration",
            profile=profile,
            objective=label,
            measured_utc=datetime.now(timezone.utc) - timedelta(days=days),
            run_doc=None,
            result=CameraCalibration(
                objective=of or label,
                image_shape_px=shape,
                matrix_um_per_px=((pixel_size_um, 0.0), (0.0, pixel_size_um)),
                pixel_size_um=pixel_size_um,
                rotation_deg=0.0,
                mirrored=False,
                residual_um=0.1,
                response=0.9,
                return_error_um=None,
                step_um=300.0,
            ).model_dump(mode="json"),
        )
    )


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The stand's store of kept measurements, in the test's own folder (m3 §30.2)."""
    root = tmp_path / "stand-data"
    monkeypatch.setenv("SMC_STAND_DATA", str(root))
    return root


def _probed(page: PlatePage) -> RecipeFacts:
    """The facts the recipe reads, as its check reads them after the stand's step.

    The check stops the recipe, so that the next probe reads the facts again.
    """
    seen: list[RecipeFacts] = []

    def read(facts: RecipeFacts) -> str | None:
        seen.append(facts)
        return "probed"

    assert _click(page, _probe(read)) == "Run the recipe stopped at The probe: probed"
    return seen[-1]


def test_a_skipped_run_ends_done_and_runs_nothing(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m5 §28.12 D32: a Run the facts skip ends done with its title and the text, before
    # anything else: no tool begun, nothing prepared or run, no record written (FM-236).
    page = make_page()
    begun: list[str] = []
    original = session_module.StandSession._begin_tool

    def counted(self: Any, name: str, event: threading.Event) -> Any:
        begun.append(name)
        return original(self, name, event)

    monkeypatch.setattr(session_module.StandSession, "_begin_tool", counted)

    assert _click(page, SKIP_RECIPE).startswith("Run the recipe: done in ")

    [ended] = [e for e in _events(run_doc) if e.action == "alpha" and e.kind == "ended"]
    assert (ended.how, ended.text) == (
        "done",
        f"{tool_title('alpha')}: not needed: {SKIP_TEXT}",
    )
    assert _Stub.ran == []
    assert "alpha" not in begun
    assert "alpha" not in RunDocument.load(run_doc).stages


def test_the_register_turn_says_why_that_objective(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    store: Path,
) -> None:
    # m5 §28.12 D30: the turn to the registration objective ends its line with the choice's
    # why, turned and already in place; here the rule's, from a usable kept calibration.
    page = make_page(profile=_three_roles())
    _keep_at(LOWER, profile=page.session._profile.microscope.name)

    assert _click(page, REGISTER_RECIPE).startswith("Run the recipe: done in ")

    why = f"{LOWEST_WHY} (2.5 µm per pixel)"
    ended = [
        (e.step, e.text)
        for e in _events(run_doc)
        if e.action == "turn register" and e.kind == "ended"
    ]
    assert ended == [
        ("reg", f"objective set: objective {LOWER!r}; {why}"),
        ("again", f"objective set: {LOWER} already in place; {why}"),
    ]


def test_the_register_turn_names_the_profiles_override(
    make_page: Callable[..., PlatePage], run_doc: Path, store: Path
) -> None:
    # The override is taken whatever is kept (D27), and the line says so.
    page = make_page(profile=_three_roles(register=LOWER))

    assert _click(page, REGISTER_RECIPE).startswith("Run the recipe: done in ")

    ended = [
        e.text
        for e in _events(run_doc)
        if e.action == "turn register" and e.kind == "ended"
    ]
    assert ended == [
        f"objective set: objective {LOWER!r}; the profile's [recipe] register_objective",
        f"objective set: {LOWER} already in place; the profile's [recipe] "
        "register_objective",
    ]


def test_the_facts_register_at_the_map_in_a_dry_run(
    make_page: Callable[..., PlatePage], store: Path
) -> None:
    # m5 §28.12 D34: a dry run turns no turret, so the plate is registered at the map
    # objective, whatever is kept or named.
    for register in (None, LOWER):
        page = make_page(dry_run=True, profile=_three_roles(register=register))
        _keep_at(LOWER, profile=page.session._profile.microscope.name)

        facts = _probed(page)

        assert (facts.map_objective, facts.register_objective) == (TEN, TEN)
        assert facts.register_why == session_module.REGISTER_DRY_RUN_WHY
        assert facts.register_why == (
            "a dry run registers at the map's objective: it turns no turret"
        )
        page.close()


def test_the_facts_choose_the_lower_objective_with_a_usable_kept_calibration(
    make_page: Callable[..., PlatePage], store: Path
) -> None:
    page = make_page(profile=_three_roles())
    name = page.session._profile.microscope.name

    # Nothing kept: the map objective, and the lower one named with why.
    facts = _probed(page)
    assert (facts.map_objective, facts.register_objective) == (TEN, TEN)
    assert facts.register_why == (
        f"the map's objective: {LOWER}: no camera calibration is kept there"
    )

    _keep_at(LOWER, profile=name)
    facts = _probed(page)
    assert facts.register_objective == LOWER
    assert facts.register_why == f"{LOWEST_WHY} (2.5 µm per pixel)"

    # A plate whose well the lower objective's field holds is passed over: 512 px at 25 µm
    # is a field of 12800 µm, over a 96-well's well of 6400 µm (check_frame's own test).
    _keep_at(LOWER, profile=name, pixel_size_um=25.0)
    page.choose_plate("96-well")
    facts = _probed(page)
    assert facts.register_objective == TEN
    assert facts.register_why == (
        f"the map's objective: {LOWER}: its field of 12800 µm holds a whole well of "
        "6400 µm"
    )


def test_the_facts_pass_over_a_kept_calibration_too_old(
    make_page: Callable[..., PlatePage], store: Path, tmp_path: Path
) -> None:
    page = make_page(profile=_three_roles())
    profile = page.session._profile
    max_age = profile.kept.camera_calibration_max_age_days
    _keep_at(LOWER, profile=profile.microscope.name, days=max_age + 1)

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert facts.register_why.startswith(f"the map's objective: {LOWER}: measured ")
    assert facts.register_why.endswith(f" days ago, over {max_age:g}")

    # The same record is refused by camera-calibration from_kept=true on its age: the two
    # readers agree (m5 §28.12 D28). Refused before anything moves.
    stand = page.session._stand()
    stand.require(ObjectiveTurret).select(LOWER, confirm=True)
    entry = load("camera-calibration")
    with pytest.raises(PluginRunError, match=r"days ago, over the \d+ days"):
        run_plugin(
            entry.plugin,
            stand,
            parse_params(entry.plugin.Params, ["from_kept=true"]),
            tmp_path / "check.json",
            plugin_version=entry.version,
        )


def test_the_facts_pass_over_a_kept_calibration_of_another_frame(
    make_page: Callable[..., PlatePage], store: Path
) -> None:
    page = make_page(profile=_three_roles())
    _keep_at(LOWER, profile=page.session._profile.microscope.name, shape=(256, 256))
    frame = page.session.plan_reading()[2]
    assert frame == (512, 512)

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert facts.register_why == (
        f"the map's objective: {LOWER}: it is of a 256 x 256 frame, the camera gives "
        "512 x 512"
    )


def test_the_facts_pass_over_a_kept_record_that_cannot_be_read(
    make_page: Callable[..., PlatePage], store: Path
) -> None:
    page = make_page(profile=_three_roles())
    name = page.session._profile.microscope.name
    path = kept_path(store, "camera-calibration", name, LOWER)
    path.parent.mkdir(parents=True)
    path.write_text("{", encoding="utf-8")

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert facts.register_why.startswith(f"the map's objective: {LOWER}: not JSON (")


def test_engage_refuses_at_another_objective_than_the_maps(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m5 §28.12 D33: the operator locked at the map objective; the registration objective
    # is never where the recipe engages (FM-12, FM-118).
    page = make_page(profile=_three_roles(register=LOWER))
    page.choose_plate("96-well")
    page.select_text("B2")
    engaged: list[str] = []

    def engage(
        stand: Microscope, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> DriveResult:
        engaged.append("engage")
        return DriveResult("autofocus locked")

    monkeypatch.setattr(session_module.drive, "engage_autofocus", engage)
    page.session._stand().require(ObjectiveTurret).select(LOWER, confirm=True)

    outcome = _click(page, ENGAGE_RECIPE)

    text = (
        f"autofocus engage: the turret reads {LOWER}, not {TEN}: turn it back to {TEN}, "
        "then press Try again"
    )
    assert outcome == f"Run the recipe stopped at The lock: {text}"
    assert engaged == []


def test_the_map_problem_reads_the_map_objective(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m5 §28.12 D26: the kept map is the map objective's, whatever the registration's is.
    page = make_page(profile=_three_roles(register=LOWER))
    kept: dict[str, KeptMap | None] = {"map": _kept(LOWER)}
    monkeypatch.setattr(
        session_module.StandSession, "kept_focus_map", lambda self: kept["map"]
    )

    facts = _probed(page)
    assert (facts.map_objective, facts.register_objective) == (TEN, LOWER)
    assert facts.focus_map_problem == (
        f"the kept focus map run.focus-map.json was scanned at {LOWER}, not at {TEN}"
    )
    kept["map"] = _kept(TEN)
    assert _probed(page).focus_map_problem is None

    # The map objective's own calibration document: none, then the 10X's.
    assert facts.map_calibration_problem is not None
    labels = page.session.turret_reading()[1]
    target = page.session.calibrate_position_target(TEN, labels)
    assert not isinstance(target, str)
    page.session.calibrate_into(
        target, TEN, ["from_kept=true"], preset=page.preset, page=page._hooks
    )
    assert page.join(WAIT_S)
    assert _probed(page).map_calibration_problem is None


def _shift_only() -> Recipe:
    """The stand, then ``PLATE_TO_NIS``'s ``shift`` Run alone, closed by the step's own check."""
    shift = next(step for step in PLATE_TO_NIS.steps if step.key == "shift")
    return Recipe(
        name="test-shift",
        version=1,
        title="The shift alone",
        steps=(
            RECIPE.steps[0],
            Step("shift", shift.title, (shift.actions[0],), shift.closed),
        ),
    )


def test_the_facts_carry_the_profiles_measure_objective_shift_and_the_two_documents(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
) -> None:
    # m3 §34 D9: the session reads the profile's [recipe] measure_objective_shift into the
    # facts, and names each objective's calibration document by its turret position.
    page = make_page(profile=_three_roles())
    facts = _probed(page)
    assert facts.measure_objective_shift is True
    labels = page.session.turret_reading()[1]
    ten = turret_position(labels, TEN)
    forty = turret_position(labels, FORTY)
    assert ten is not None
    assert forty is not None
    assert facts.map_calibration_document == (
        page.calibrations_folder / calibration_file(ten)
    )
    assert facts.scan_calibration_document == (
        page.calibrations_folder / calibration_file(forty)
    )


def test_the_facts_carry_the_stands_layout_from_its_holder_sides(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
) -> None:
    # m3 §35 D9: the recipe's estimate is laid with the stand's rows, read from [holder]
    # back and right; a stand that does not say is not mirrored (adversarial review of #1037).
    base = _three_roles()
    for sides, expected in (
        ({"back": "-Y", "right": "+X"}, True),  # the Zeiss's
        ({"back": "+Y", "right": "+X"}, False),  # demo-sample's
        ({}, False),  # a stand that does not say
    ):
        holder = base.holder.model_copy(
            update={**sides, "directions_measured": "a test" if sides else ""}
        )
        page = make_page(profile=base.model_copy(update={"holder": holder}))
        assert page.session._recipe_facts(page._hooks).mirrored is expected, sides


def test_the_profiles_measure_objective_shift_false_ends_the_step_not_needed(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
) -> None:
    # m3 §34 D9's explicit skip, from the profile to the facts to the step: done, nothing
    # run, no record written.
    base = _three_roles()
    skipping = base.model_copy(
        update={
            "recipe": base.recipe.model_copy(update={"measure_objective_shift": False})
        }
    )
    page = make_page(profile=skipping)
    assert page.session._recipe_facts(page._hooks).measure_objective_shift is False
    assert _click(page, _shift_only()).startswith("Run the recipe: done in ")
    [ended] = [
        e
        for e in _events(run_doc)
        if e.action == "objective-shift" and e.kind == "ended"
    ]
    assert (ended.how, ended.text) == (
        "done",
        f"{tool_title('objective-shift')}: not needed: "
        + SKIP_SHIFT.format(map=TEN, scan=FORTY),
    )
    assert "objective-shift" not in RunDocument.load(run_doc).stages


# --- the first ask names every turn the recipe makes (FM-14, the adversarial review of #846) --

#: Version 5's first ask, with its real text, then the turn to the registration objective.
ASKED_RECIPE = Recipe(
    name="test-asked",
    version=1,
    title="A test first ask",
    steps=(
        RECIPE.steps[0],
        Step(
            "plate-on",
            lambda f: "The plate",
            (PLATE_TO_NIS.steps[1].actions[0],),
            lambda f: None,
        ),
        Step("reg", lambda f: "The turn", (Turn("register"),), lambda f: None),
    ),
)


def _turned_to(run_doc: Path) -> list[str | None]:
    return [
        e.text
        for e in _events(run_doc)
        if e.action == "turn register" and e.kind == "ended"
    ]


def test_a_choice_the_first_ask_did_not_name_registers_at_the_map(
    make_page: Callable[..., PlatePage], run_doc: Path, store: Path
) -> None:
    # The ask is posted with a 96-well chosen: the lower objective's field (512 px at 25 µm,
    # 12800 µm) holds a well of 6400 µm, so the ask names no turn to it. The operator then
    # chooses a 6-well, whose wells the field does not hold: the rule now chooses the lower
    # objective, which the answer never confirmed. The turret stays off it.
    page = make_page(profile=_three_roles())
    _keep_at(LOWER, profile=page.session._profile.microscope.name, pixel_size_um=25.0)
    page.choose_plate("96-well")
    asked = _click(page, ASKED_RECIPE)
    assert LOWER not in asked
    assert TEN in asked

    page.choose_plate("6-well")
    assert _click(page, ASKED_RECIPE).startswith("Run the recipe: done in ")

    why = session_module.REGISTER_NOT_ASKED_WHY.format(
        label=LOWER, why=f"{LOWEST_WHY} (25 µm per pixel)"
    )
    [ended] = _turned_to(run_doc)
    assert ended is not None
    assert ended.startswith("objective set: ")
    assert ended.endswith(f"; {why}")
    assert page.session.turret_reading()[0] == TEN


def test_a_choice_the_first_ask_named_is_turned_to(
    make_page: Callable[..., PlatePage], run_doc: Path, store: Path
) -> None:
    # No plate when the ask is posted: the lower objective is named, and the 6-well chosen
    # after it keeps it the choice; the turn goes there.
    page = make_page(profile=_three_roles())
    _keep_at(LOWER, profile=page.session._profile.microscope.name, pixel_size_um=25.0)
    asked = _click(page, ASKED_RECIPE)
    assert f"to {LOWER} to register the plate" in asked

    page.choose_plate("6-well")
    assert _click(page, ASKED_RECIPE).startswith("Run the recipe: done in ")

    assert _turned_to(run_doc) == [
        f"objective set: objective {LOWER!r}; {LOWEST_WHY} (25 µm per pixel)"
    ]


def test_a_label_is_named_only_whole() -> None:
    assert session_module._names("turns to Objective-2 to register", "Objective-2")
    assert session_module._names("later to Objective-2.", "Objective-2")
    assert not session_module._names("turns to Objective-20 and", "Objective-2")
    assert not session_module._names("turns to XObjective-2 and", "Objective-2")


# --- every refusal of a kept calibration, as from_kept refuses it (m5 §28.12 D28) -----------


def _with_frame(monkeypatch: pytest.MonkeyPatch, frame: tuple[int, int] | None) -> None:
    """The camera's frame the facts read, ``frame`` instead of the fake's 512 x 512."""
    original = session_module.StandSession.plan_reading

    def reading(self: Any) -> tuple[str | None, tuple[str, ...], Any]:
        objective, labels, _frame = original(self)
        return objective, labels, frame

    monkeypatch.setattr(session_module.StandSession, "plan_reading", reading)


def test_a_kept_calibration_of_a_frame_not_square_is_taken_and_one_turned_is_not(
    make_page: Callable[..., PlatePage],
    store: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # (height, width) is compared as it is, never turned (FM-73).
    page = make_page(profile=_three_roles())
    name = page.session._profile.microscope.name
    _with_frame(monkeypatch, (384, 512))

    _keep_at(LOWER, profile=name, shape=(384, 512))
    assert _probed(page).register_objective == LOWER

    _keep_at(LOWER, profile=name, shape=(512, 384))
    facts = _probed(page)
    assert facts.register_objective == TEN
    assert facts.register_why == (
        f"the map's objective: {LOWER}: it is of a 512 x 384 frame, the camera gives "
        "384 x 512"
    )


def test_the_facts_pass_over_a_kept_calibration_when_the_frame_cannot_be_read(
    make_page: Callable[..., PlatePage],
    store: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = make_page(profile=_three_roles())
    _keep_at(LOWER, profile=page.session._profile.microscope.name)
    _with_frame(monkeypatch, None)

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert facts.register_why == (
        f"the map's objective: {LOWER}: the camera's frame could not be read"
    )


def _from_kept_at(page: PlatePage, tmp_path: Path) -> None:
    """``camera-calibration from_kept=true`` at the lower objective: it must refuse."""
    stand = page.session._stand()
    stand.require(ObjectiveTurret).select(LOWER, confirm=True)
    entry = load("camera-calibration")
    run_plugin(
        entry.plugin,
        stand,
        parse_params(entry.plugin.Params, ["from_kept=true"]),
        tmp_path / "check.json",
        plugin_version=entry.version,
    )


def test_the_facts_pass_over_a_kept_calibration_dated_after_the_clock(
    make_page: Callable[..., PlatePage], store: Path, tmp_path: Path
) -> None:
    page = make_page(profile=_three_roles())
    _keep_at(LOWER, profile=page.session._profile.microscope.name, days=-1.0)

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert facts.register_why.startswith(f"the map's objective: {LOWER}: dated ")
    assert facts.register_why.endswith(", after this PC's clock")
    # The two readers agree.
    with pytest.raises(PluginRunError, match="after this PC's clock"):
        _from_kept_at(page, tmp_path)


def test_the_facts_pass_over_a_kept_calibration_of_another_objective(
    make_page: Callable[..., PlatePage], store: Path, tmp_path: Path
) -> None:
    # A record in the lower objective's place whose result is the 10X's: copied by hand, or
    # two labels whose file names meet on a disk that ignores case (FM-24).
    page = make_page(profile=_three_roles())
    name = page.session._profile.microscope.name
    _keep_at(LOWER, profile=name, of=TEN)

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert facts.register_why == f"the map's objective: {LOWER}: its result is of {TEN}"
    with pytest.raises(PluginRunError, match=f"its result is of {TEN}"):
        _from_kept_at(page, tmp_path)


def test_the_facts_pass_over_a_kept_result_that_does_not_validate(
    make_page: Callable[..., PlatePage], store: Path
) -> None:
    page = make_page(profile=_three_roles())
    name = page.session._profile.microscope.name
    keep(
        KeptRecord(
            kind="camera-calibration",
            profile=name,
            objective=LOWER,
            measured_utc=datetime.now(timezone.utc) - timedelta(days=1),
            run_doc=None,
            result={"objective": LOWER},
        )
    )

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert facts.register_why.startswith(f"the map's objective: {LOWER}: its result: ")


def test_the_facts_pass_over_every_lower_objective_when_the_store_cannot_be_read(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A relative $SMC_STAND_DATA is refused by the store (m3 §30.2): said, never guessed.
    monkeypatch.setenv("SMC_STAND_DATA", "relative/stand-data")
    page = make_page(profile=_three_roles())

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert facts.register_why.startswith(
        f"the map's objective: {LOWER}: the stand's store cannot be read ("
    )


def test_the_scan_objective_is_never_the_registrations(
    make_page: Callable[..., PlatePage], store: Path
) -> None:
    # D27: the candidates are the turret's labels but the scan objective's. Here the 40X is
    # given a pixel size larger than the 10X's and a usable kept calibration: still not chosen.
    base = _three_roles()
    profile = base.model_copy(
        update={
            "camera": CameraSection(
                pixel_size_um={TEN: 1.0, FORTY: 3.0},
            )
        }
    )
    page = make_page(profile=profile)
    _keep_at(FORTY, profile=page.session._profile.microscope.name, pixel_size_um=3.0)

    facts = _probed(page)

    assert facts.register_objective == TEN
    assert (
        facts.register_why == "the map's objective: no lower objective has a pixel size"
    )


# --- what a recipe needs of a stand, judged before anything is stamped (m5 §35, #868) -----------


def _needing(*needs: Need) -> Recipe:
    """The test recipe, declaring ``needs``: its stand, its ask, its turn, its work and its calibration."""
    return dataclasses.replace(RECIPE, name="test-needy", needs=needs)


def _holds_one_shot(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake stand's autofocus holds focus one shot at a time, as the Zeiss's DF2 does (a constant of the autofocus, m4 §11.9)."""
    monkeypatch.setattr(mm.MMAutofocus, "can_engage", lambda self: False)


def _no_timeline(run_doc: Path) -> bool:
    """Whether the run document holds no recipe timeline: nothing was stamped, so the recipe is still to choose."""
    return not run_doc.exists() or RunDocument.load(run_doc).recipe is None


def _where_the_stand_is(page: PlatePage) -> tuple[Any, float, str | None]:
    """XY, Z and the turret as the stand reads them: nothing a refused press does may change them."""
    stand = page.session._stand()
    return (
        stand.require(XYStage).position_um(),
        stand.require(ZStage).position_um(),
        stand.require(ObjectiveTurret).current(),
    )


def test_a_profile_that_lacks_a_need_is_refused_before_the_stand_is_opened(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # D5, step 1: the profile's needs are judged on a closed stand, so the profile that lacks
    # one is refused with its words before the stand is opened: nothing stamped, no connect.
    profile = _profile().model_copy(update={"holder": HolderSection()})
    needy = _needing(HOLDER_CENTRE)
    page = make_page(connect=False, profile=profile)
    page.choose_plate("96-well")
    page.select_text("B2,B3")

    outcome = _click(page, needy)

    assert (
        outcome == f"Run the recipe: {lacks_line(needy.title, (LACK_HOLDER_CENTRE,))}"
    )
    assert not page.connected
    assert _no_timeline(run_doc)
    # The line on the strip is the same words, said once (``_recipe_end``).
    status = page.status()
    assert status.recipe is not None
    assert status.recipe.text == lacks_line(needy.title, (LACK_HOLDER_CENTRE,))
    # A recipe that declares nothing is judged as before: the same profile runs it.
    assert _click(page) == f"Run the recipe: {ASK}"
    assert page.connected


def test_a_held_stand_that_lacks_a_need_writes_nothing_and_moves_nothing(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _holds_one_shot(monkeypatch)
    needy = _needing(AUTOFOCUS_HOLDS)
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    before = _where_the_stand_is(page)

    outcome = _click(page, needy)

    assert (
        outcome == f"Run the recipe: {lacks_line(needy.title, (LACK_AUTOFOCUS_HOLDS,))}"
    )
    assert _no_timeline(run_doc)
    assert _where_the_stand_is(page) == before
    assert _Stub.ran == []
    # The stand is left held, for the tool to name what it lacks and for the next recipe.
    assert page.connected


def test_a_closed_stand_is_connected_then_refused_and_left_held_with_no_stamp(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D5, step 2: the stand's own need is judged on the stand as it is, so the press connects
    # it, unstamped, and refuses. The stand stays open: the tool then says what it lacks.
    _holds_one_shot(monkeypatch)
    needy = _needing(AUTOFOCUS_HOLDS)
    page = make_page(connect=False)
    assert not page.connected

    outcome = _click(page, needy)

    assert (
        outcome == f"Run the recipe: {lacks_line(needy.title, (LACK_AUTOFOCUS_HOLDS,))}"
    )
    assert page.connected
    assert _no_timeline(run_doc)
    assert page.session.recipe_lacks(needy) == (LACK_AUTOFOCUS_HOLDS,)
    # Another press is refused the same way, and still writes nothing.
    assert _click(page, needy) == outcome
    assert _no_timeline(run_doc)


def test_the_connect_before_the_needs_is_stamped_after_them_with_its_own_times(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D5, step 3: a press whose needs are met stamps the stand's three events as it did when
    # the connect ran inside the loop: the two starts at the click, the end when the stand
    # opened, then the step's own check, in this order.
    needy = _needing(AUTOFOCUS_HOLDS)
    page = make_page(connect=False)
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    monkeypatch.setattr(session_module, "datetime", _Ticking)
    _Ticking.given = []
    _Ticking.last = None

    assert _click(page, needy) == f"Run the recipe: {ASK}"

    events = _events(run_doc)
    assert _of(events, "stand") == [
        ("started", None, None),
        ("started", "connect", None),
        ("ended", "connect", "done"),
        ("ended", None, "done"),
    ]
    started, connecting, connected, closed = events[:4]
    clicked = _Ticking.given[0]
    assert started.utc == connecting.utc == clicked
    assert connected.utc > clicked
    assert connected.text.startswith("connect: demo connected, ")
    # The times never go back along the timeline.
    assert closed.utc >= connected.utc
    assert [e.utc for e in events] == sorted(e.utc for e in events)


def test_a_closed_stand_whose_recipe_is_past_its_connect_is_not_opened_by_the_worker(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # D5: the worker opens a closed stand only for a press whose next action is the recipe's
    # ``Connect``. A document past it (the process restarted at the plate's question) is the
    # tool's *Connect the stand* business, which never runs the recipe from there (FM-169).
    needy = _needing(AUTOFOCUS_HOLDS)
    page = make_page(connect=False)
    _stamp_rows(
        run_doc,
        needy,
        (
            ("started", "stand", None, None),
            ("started", "stand", "connect", None),
            ("ended", "stand", "connect", "done"),
            ("ended", "stand", None, "done"),
            ("started", "plate-on", None, None),
            ("asked", "plate-on", "ask plate-on", None),
        ),
    )

    _click(page, needy)

    assert not page.connected


def test_the_activity_stays_the_recipes_while_the_stand_opens_unstamped(
    run_doc: Path,
) -> None:
    # FM-326: the press's connect is unstamped, so the tool has no stamp to read the recipe
    # going from; the activity must stay ``Run the recipe`` (read as going) and not become
    # ``connect`` (read as the plate screen with a button that waits) for the tens of seconds
    # a real stand takes to open.
    opening = threading.Event()
    release = threading.Event()
    opened: list[Microscope] = []

    def slow_opener() -> Microscope:
        opening.set()
        assert release.wait(WAIT_S)
        stand = Microscope.from_core(
            cast("Any", FakeCore.demo_like()), _profile(), dry_run=False
        )
        opened.append(stand)
        return stand

    page = PlatePage.closed(
        _profile(),
        run_doc,
        dry_run=False,
        opener=slow_opener,
        entry_points=_entry_points(),
    )
    try:
        page.run_recipe(_needing(AUTOFOCUS_HOLDS))
        assert opening.wait(WAIT_S), "the stand was never opened"

        assert page.status().running == RUN_THE_RECIPE
        assert _no_timeline(run_doc)

        release.set()
        assert page.join(WAIT_S)
        assert page.connected
    finally:
        release.set()
        page.close()
        for stand in opened:
            stand.close()


def test_a_connect_that_was_under_way_when_the_process_ended_does_not_start_its_step_twice(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # D5, step 3: the step is open, so the connect's stamps add no second ``started`` of it.
    needy = _needing(AUTOFOCUS_HOLDS)
    page = make_page(connect=False)
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    _stamp_rows(
        run_doc,
        needy,
        (("started", "stand", None, None), ("started", "stand", "connect", None)),
    )

    assert _click(page, needy) == f"Run the recipe: {ASK}"

    own = [e for e in _events(run_doc) if e.step == "stand" and e.action is None]
    assert [(e.kind, e.how) for e in own] == [("started", None), ("ended", "done")]
    assert page.connected


def test_a_connect_that_fails_writes_nothing_and_says_why(
    run_doc: Path,
) -> None:
    # D5, step 2: a stand that does not open ends the press with its words and no stamp,
    # where it used to end the ``stand`` step ``failed``.
    def refuses() -> Microscope:
        raise RuntimeError("the Micro-Manager server does not answer")

    page = PlatePage.closed(
        _profile(),
        run_doc,
        dry_run=False,
        opener=refuses,
        entry_points=_entry_points(),
    )
    try:
        outcome = _click(page, _needing(AUTOFOCUS_HOLDS))

        assert outcome == (
            "Run the recipe: connect: RuntimeError: the Micro-Manager server does not answer"
        )
        assert not page.connected
        assert _no_timeline(run_doc)
    finally:
        page.close()


def test_a_question_that_waits_stays_unanswered_when_the_stand_lacks_a_need(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-353: the needs are judged before the answer is stamped, so a refusal leaves the
    # question that waits asked and the next press, once the stand is complete, answers it.
    needy = _needing(AUTOFOCUS_HOLDS)
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page, needy) == f"Run the recipe: {ASK}"
    asked = _events(run_doc)
    assert asked[-1].kind == "asked"
    _holds_one_shot(monkeypatch)

    refused = _click(page, needy)

    assert (
        refused == f"Run the recipe: {lacks_line(needy.title, (LACK_AUTOFOCUS_HOLDS,))}"
    )
    assert _events(run_doc) == asked
    assert [e for e in _events(run_doc) if e.kind == "answered"] == []
    monkeypatch.undo()
    _click(page, needy)
    assert [e.kind for e in _events(run_doc) if e.kind == "answered"] == ["answered"]


def test_a_halted_stand_that_lacks_a_need_is_refused_with_the_lacks_and_nothing_is_written(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D5: the needs come before the halt's refusal, as before the answer: the lacks are the
    # truer words (a Resume does not give the stand an autofocus), and the document is as it was.
    needy = _needing(AUTOFOCUS_HOLDS)
    page = make_page()
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page, needy) == f"Run the recipe: {ASK}"
    _holds_one_shot(monkeypatch)
    page.stop()
    assert page.status().halted
    before = run_doc.read_bytes()

    outcome = _click(page, needy)

    assert (
        outcome == f"Run the recipe: {lacks_line(needy.title, (LACK_AUTOFOCUS_HOLDS,))}"
    )
    assert run_doc.read_bytes() == before


def _skipping_recipe(checks: list[str]) -> Recipe:
    """The stand, then a step that skips whole with a ``Run`` that would run and a check that would fail, then an empty step."""

    def check(facts: RecipeFacts) -> str | None:
        checks.append("read")
        return "this check would fail"

    return Recipe(
        name="test-skip",
        version=1,
        title="A skipping test",
        steps=(
            RECIPE.steps[0],
            Step(
                "skipped",
                lambda f: "The skipped step",
                (Run("alpha", _alpha_pairs),),
                check,
                skip_when=lambda f: "nothing is measured here",
            ),
            Step("after", lambda f: "The step after", (), lambda f: None),
        ),
    )


def test_a_step_skipped_whole_runs_no_action_and_reads_no_check(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    checks: list[str] = []
    page = make_page()

    outcome = _click(page, _skipping_recipe(checks))

    # D8: ended ``done`` with the words, no action run, no check read, no record written.
    assert outcome.startswith("Run the recipe: done in ")
    events = _events(run_doc)
    assert _of(events, "skipped") == [("started", None, None), ("ended", None, "done")]
    [ended] = [e for e in events if e.step == "skipped" and e.kind == "ended"]
    assert ended.text == "not needed: nothing is measured here"
    assert _Stub.ran == []
    assert checks == []
    assert "alpha" not in RunDocument.load(run_doc).stages
    # The step after it ran: a skip is a step that ended done, which every reader reads.
    assert _of(events, "after") == [("started", None, None), ("ended", None, "done")]


def _stamp_rows(
    run_doc: Path,
    recipe: Recipe,
    rows: tuple[tuple[str, str, str | None, str | None], ...],
) -> None:
    """Write ``(kind, step, action, how)`` events as a process that died there would have left them."""
    for kind, step, action, how in rows:
        append_recipe_event(
            run_doc,
            recipe=recipe.name,
            version=recipe.version,
            event=RecipeEvent(
                utc=datetime.now(timezone.utc),
                kind=kind,  # type: ignore[arg-type]
                step=step,
                action=action,
                how=how,  # type: ignore[arg-type]
            ),
        )


def test_a_step_that_is_already_open_and_has_begun_an_action_is_not_skipped(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # D8: a step that is open goes on where it was; an action of it has begun, so what
    # the facts say now does not undo it.
    checks: list[str] = []
    recipe = _skipping_recipe(checks)
    page = make_page()
    _stamp_rows(
        run_doc,
        recipe,
        (
            ("started", "stand", None, None),
            ("ended", "stand", None, "done"),
            ("started", "skipped", None, None),
            ("started", "skipped", "alpha", None),
        ),
    )

    outcome = _click(page, recipe)

    assert (
        outcome == "Run the recipe stopped at The skipped step: this check would fail"
    )
    assert _Stub.ran == ["alpha"]
    assert checks == ["read"]
    assert all(
        e.text != "not needed: nothing is measured here" for e in _events(run_doc)
    )


def test_the_half_of_a_skip_is_ended_by_the_next_press_and_its_first_action_never_runs(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # FM-14, FM-24: the ``started`` of a skipped step was written and its ``ended`` was not
    # (the run document was held). The step is open with no action begun; the next press
    # judges ``skip_when`` again and ends it, where it ran the step's first action, which
    # may be a turn that no ask named.
    checks: list[str] = []
    recipe = _skipping_recipe(checks)
    page = make_page()
    _stamp_rows(
        run_doc,
        recipe,
        (
            ("started", "stand", None, None),
            ("ended", "stand", None, "done"),
            ("started", "skipped", None, None),
        ),
    )

    outcome = _click(page, recipe)

    assert outcome.startswith("Run the recipe: done in ")
    assert _Stub.ran == []
    assert checks == []
    events = _events(run_doc)
    # One ``started`` only, ended ``done`` with the words of the skip.
    assert _of(events, "skipped") == [("started", None, None), ("ended", None, "done")]
    [ended] = [e for e in events if e.step == "skipped" and e.kind == "ended"]
    assert ended.text == "not needed: nothing is measured here"


def test_recipe_lacks_reads_the_profile_on_a_closed_stand_and_the_autofocus_on_a_held_one(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # D6: the tool asks at every tick, for the recipe it follows, and nothing is kept across
    # a Connect: the same call answers differently once the stand is held.
    needy = _needing(HOLDER_CENTRE, AUTOFOCUS_HOLDS)
    bare = _profile().model_copy(update={"holder": HolderSection()})
    page = make_page(connect=False, profile=bare)
    assert page.session.recipe_lacks(needy) == (LACK_HOLDER_CENTRE,)
    assert page.session.recipe_lacks(RECIPE) == ()

    _holds_one_shot(monkeypatch)
    page.connect()
    assert page.join(WAIT_S), "connect did not end"

    assert page.session.recipe_lacks(needy) == (
        LACK_HOLDER_CENTRE,
        LACK_AUTOFOCUS_HOLDS,
    )
    assert page.session.recipe_lacks(RECIPE) == ()
