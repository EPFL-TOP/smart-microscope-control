"""*Choose again* runs ``route`` alone with the band the operator typed, at the recipe's question of the fields (m5 §34 D4, #947).

Through the page and the session, over a fake stand: the run document holds a usable ``cells``
record and a timeline that waits at ``CHOICE_ASK``; ``route`` is a stand-in that takes the four
pairs ``fields_pairs`` makes and records them. What these tests guard is the plumbing: the band
the operator typed is the one in the record that the list is written from, the state is read on
the server (a click that finds the recipe elsewhere starts nothing), and nothing but ``route`` is
run or written.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.profile import Profile, RecipeSection
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.plugins.slots import CellsResult
from smc.recipes import PLATE_TO_NIS
from smc.recipes.plate_to_nis import (
    DETECTOR,
    NO_OBJECTS_FOUND,
    SELECTOR,
    WALL_MARGIN_UM,
)
from smc.recipes.shape import CHOICE_ASK
from smc.run import (
    RecipeEvent,
    RunDocument,
    StageRecord,
    StageStatus,
    append_recipe_event,
    write_stage,
)
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.session import StandSession
from smc.ui.well_choice import (
    BAND_NOT_VALID,
    CHOOSE_AGAIN_TITLE,
    MAX_BAND_UM,
    NOT_AT_THE_CHOICE,
)

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
KEYS = [step.key for step in PLATE_TO_NIS.steps]
T0 = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
CLASSES = ("x", "y")


class RouteParams(PluginParams):
    selector: str = ""
    objective: str = ""
    wall_margin_um: float = 0.0
    labels: tuple[str, ...] = ("single",)


class RouteResult(PluginResult):
    pass


class Route:
    """A stand-in for ``route``: it takes the recipe's four pairs and does nothing with them."""

    name = provides = "route"
    summary = "A test stand-in for the route stage."
    Params = RouteParams
    Result = RouteResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    ran: ClassVar[list[RouteParams]] = []

    def run(self, microscope: Any, params: RouteParams, ctx: RunContext) -> RouteResult:
        Route.ran.append(params)
        return RouteResult()


class NoParams(PluginParams):
    pass


class Slow:
    """An activity of the bench that holds the stand until it is released."""

    name = provides = "slow"
    summary = "A test plugin that waits."
    Params = NoParams
    Result = RouteResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> RouteResult:
        Slow.started.set()
        while not Slow.release.is_set():
            ctx.wait_s(0.05)
        return RouteResult()


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    Route.ran = []
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    try:
        yield
    finally:
        Slow.release.set()


def _profile() -> Profile:
    return Profile.demo().model_copy(
        update={
            "recipe": RecipeSection(
                map_objective=TEN, register_objective=TEN, scan_objective=FORTY
            )
        }
    )


def _entry_points() -> list[EntryPoint]:
    return [
        EntryPoint(name="route", value=f"{__name__}:Route", group=GROUP),
        EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP),
    ]


@pytest.fixture
def stand() -> Iterator[Microscope]:
    microscope = Microscope.from_core(
        cast("Any", FakeCore.demo_like()), _profile(), dry_run=False
    )
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def session(stand: Microscope, tmp_path: Path) -> Iterator[StandSession]:
    held = StandSession(stand, tmp_path / "run.json", entry_points=_entry_points())
    try:
        yield held
    finally:
        Slow.release.set()
        held.join(WAIT_S)
        held.close()


def _stamp(
    run_doc: Path,
    kind: str,
    step: str,
    action: str | None = None,
    *,
    version: int | None = None,
    **fields: Any,
) -> None:
    append_recipe_event(
        run_doc,
        recipe=PLATE_TO_NIS.name,
        version=PLATE_TO_NIS.version if version is None else version,
        event=RecipeEvent(
            utc=datetime.now(timezone.utc),
            kind=kind,  # type: ignore[arg-type]
            step=step,
            action=action,
            **fields,
        ),
    )


def _cells_record(profile: str) -> StageRecord:
    found = CellsResult(
        file="cells/0123456789ab.json",
        model=DETECTOR,
        model_sha256="0" * 64,
        classes=CLASSES,
        device="cpu",
        score_threshold=0.1,
        merge_radius_um=5.0,
        frames=4,
        counts={"B2": dict.fromkeys(CLASSES, 1)},
        merged=0,
        seconds_per_frame=None,
    )
    return StageRecord(
        plugin="cells",
        provides="cells",
        attempt="cells-0",
        status=StageStatus.done,
        started_utc=T0,
        finished_utc=T0 + timedelta(minutes=1),
        profile=profile,
        dry_run=False,
        smc_version="0",
        params={"detector": DETECTOR},
        result=found.model_dump(mode="json"),
    )


def _at_the_choice(
    run_doc: Path, *, with_cells: bool = True, version: int | None = None
) -> None:
    """A document the recipe left at the question of the fields: every step before it done, the ask asked.

    ``version`` stamps the timeline as another version of the recipe than the page's.
    """
    if with_cells:
        write_stage(run_doc, _cells_record(_profile().microscope.name))
    for key in KEYS[: KEYS.index("choice")]:
        _stamp(run_doc, "started", key, version=version)
        _stamp(run_doc, "ended", key, how="done", version=version)
    _stamp(run_doc, "started", "choice", version=version)
    _stamp(
        run_doc,
        "asked",
        "choice",
        f"ask {CHOICE_ASK}",
        text="Check the fields.",
        version=version,
    )


def _wait(session: StandSession) -> None:
    assert session.join(WAIT_S), "the choice did not end"


def _outcome(session: StandSession) -> str | None:
    return session.status().outcome


def test_the_band_typed_is_the_one_in_the_record_the_list_is_written_from(
    session: StandSession, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc)
    # Two values away from the recipe's own, so that a layer that dropped the typed band for a
    # default is read in the record.
    assert WALL_MARGIN_UM != 650.0

    session.choose_again(650.0)
    _wait(session)

    record = RunDocument.load(run_doc).stages["route"]
    assert record.status is StageStatus.done, record.error
    assert record.params["wall_margin_um"] == 650.0
    assert record.params["selector"] == SELECTOR
    assert record.params["objective"] == FORTY
    # The labels are the cells record's own classes, read from the document at the click.
    assert record.params["labels"] == list(CLASSES)
    assert [p.wall_margin_um for p in Route.ran] == [650.0]


def test_the_page_forwards_the_band_to_the_session(
    stand: Microscope, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc)
    page = PlatePage.closed(
        _profile(), run_doc, opener=lambda: stand, entry_points=_entry_points()
    )
    try:
        page.connect()
        assert page.join(WAIT_S), "the stand did not open"

        page.choose_again(650.0)
        assert page.join(WAIT_S), "the choice did not end"

        record = RunDocument.load(run_doc).stages["route"]
        assert record.params["wall_margin_um"] == 650.0
    finally:
        page.close()
        page.release()


def test_choosing_again_runs_nothing_but_route_and_touches_no_other_record(
    session: StandSession, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc)
    before = RunDocument.load(run_doc)

    session.choose_again(1500.0)
    _wait(session)

    after = RunDocument.load(run_doc)
    # The scan, the plan and the cells are read and never written (FM-236): the one record
    # that is new is the route's, and the question is still asked.
    assert set(after.stages) == {"cells", "route"}
    assert after.stages["cells"] == before.stages["cells"]
    assert after.recipe == before.recipe
    assert after.recipe is not None
    assert after.recipe.events[-1].kind == "asked"


def test_a_second_choice_replaces_the_first_record_with_the_new_band(
    session: StandSession, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc)

    session.choose_again(650.0)
    _wait(session)
    session.choose_again(0.0)
    _wait(session)

    record = RunDocument.load(run_doc).stages["route"]
    assert record.params["wall_margin_um"] == 0.0
    assert [p.wall_margin_um for p in Route.ran] == [650.0, 0.0]


def test_choosing_again_is_refused_while_an_activity_runs(
    session: StandSession, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc)
    session.run("slow", [])
    assert Slow.started.wait(WAIT_S)

    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        session.choose_again(650.0)
    # Busy comes first: a refusal said now would replace the strip's line of the activity
    # that goes, and the click says what runs.
    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        session.choose_again(-1.0)
    assert _outcome(session) != BAND_NOT_VALID.format(band=-1.0, maximum=MAX_BAND_UM)

    Slow.release.set()
    _wait(session)
    assert "route" not in RunDocument.load(run_doc).stages
    assert Route.ran == []


@pytest.mark.parametrize(
    "where",
    ["nothing-yet", "an-earlier-question", "the-list-written"],
)
def test_choosing_again_is_refused_off_the_question_of_the_fields(
    session: StandSession, tmp_path: Path, where: str
) -> None:
    # The state is read on the server at the click (FM-169): a tab that still draws the
    # choice, after another saved the list or before the recipe got there, starts nothing.
    run_doc = tmp_path / "run.json"
    write_stage(run_doc, _cells_record(_profile().microscope.name))
    if where == "an-earlier-question":
        for key in KEYS[: KEYS.index("focus-map")]:
            _stamp(run_doc, "started", key)
            _stamp(run_doc, "ended", key, how="done")
        # The step's drive first, as the recipe writes it: the question is the action after.
        _stamp(run_doc, "started", "focus-map")
        _stamp(run_doc, "started", "focus-map", "goto-well")
        _stamp(run_doc, "ended", "focus-map", "goto-well", how="done")
        _stamp(run_doc, "asked", "focus-map", "ask focus-map", text="Focus.")
    if where == "the-list-written":
        _at_the_choice(run_doc, with_cells=False)
        _stamp(run_doc, "answered", "choice")
        _stamp(run_doc, "ended", "choice", how="done")
    before = RunDocument.load(run_doc)

    session.choose_again(650.0)
    _wait(session)

    assert _outcome(session) == NOT_AT_THE_CHOICE
    assert RunDocument.load(run_doc) == before
    assert Route.ran == []


def test_choosing_again_is_refused_for_the_timeline_of_another_recipe_version(
    session: StandSession, tmp_path: Path
) -> None:
    # A whole timeline of the version before, every step before the question done and the
    # question asked: only the version tells it from the page's own (``pending_ask`` alone would
    # find the question), and its steps are not the ones this recipe's ``fields_pairs`` reads.
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc, version=PLATE_TO_NIS.version - 1)
    before = RunDocument.load(run_doc)

    session.choose_again(650.0)
    _wait(session)

    assert _outcome(session) == NOT_AT_THE_CHOICE
    assert RunDocument.load(run_doc) == before
    assert Route.ran == []


def test_choosing_again_says_so_when_the_run_document_cannot_be_read(
    session: StandSession, tmp_path: Path
) -> None:
    # A document held or half written is not "the recipe is elsewhere": the operator is told the
    # file is the problem, and nothing starts.
    run_doc = tmp_path / "run.json"
    run_doc.write_text("{ not json", encoding="utf-8")

    session.choose_again(650.0)
    _wait(session)

    outcome = _outcome(session)
    assert outcome is not None
    assert outcome.startswith(f"{CHOOSE_AGAIN_TITLE}: run document: ")
    assert outcome != NOT_AT_THE_CHOICE
    assert Route.ran == []


def test_choosing_again_says_so_when_the_recipe_facts_cannot_be_read(
    session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc)
    monkeypatch.setattr(
        session, "_recipe_facts", lambda page=None: "the scan plan is gone"
    )

    session.choose_again(650.0)
    _wait(session)

    assert _outcome(session) == (
        f"{CHOOSE_AGAIN_TITLE}: run document: the scan plan is gone"
    )
    assert "route" not in RunDocument.load(run_doc).stages
    assert Route.ran == []


@pytest.mark.parametrize("band", [-1.0, -0.001, math.nan, math.inf, MAX_BAND_UM + 0.5])
def test_choosing_again_refuses_a_band_that_is_no_number_of_um_in_range(
    session: StandSession, tmp_path: Path, band: float
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc)
    before = RunDocument.load(run_doc)

    session.choose_again(band)
    _wait(session)

    assert _outcome(session) == BAND_NOT_VALID.format(band=band, maximum=MAX_BAND_UM)
    assert RunDocument.load(run_doc) == before
    assert Route.ran == []


@pytest.mark.parametrize("band", [0.0, MAX_BAND_UM])
def test_choosing_again_takes_the_two_ends_of_the_range(
    session: StandSession, tmp_path: Path, band: float
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc)

    session.choose_again(band)
    _wait(session)

    assert RunDocument.load(run_doc).stages["route"].params["wall_margin_um"] == band


def test_choosing_again_with_no_cells_record_says_so_and_starts_nothing(
    session: StandSession, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    _at_the_choice(run_doc, with_cells=False)

    session.choose_again(650.0)
    _wait(session)

    outcome = _outcome(session)
    assert outcome is not None
    assert outcome.endswith(NO_OBJECTS_FOUND)
    assert "route" not in RunDocument.load(run_doc).stages
    assert Route.ran == []
