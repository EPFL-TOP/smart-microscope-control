"""The page starts the next plate: a new run document, what belongs to the last one forgotten (m5 §30 D10, #858).

``PlatePage.new_plate`` names the next folder (``next_run_doc``), switches the session to it
(``StandSession.new_run``) and reads the page's own state again from the empty document: the
wells, the captures, the registration and the map's cells go; the plate, whether it was chosen
and the orientation shown stay. The page is a real ``PlatePage`` over the fake stand, with one
stub tool for the records a card names and one that waits. The day is fixed by replacing
``smc.ui.controller._today`` and never read twice, so that no test is flaky at midnight (D12).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import XYStage
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.plugins.slots import PlateResult
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.ui import controller
from smc.ui.controller import MapCell, MapCells, PlatePage

DAY = date(2026, 12, 9)
T0 = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
WAIT_S = 10.0
#: The page's own clock, taken before the autouse fixture replaces it with a fixed day.
REAL_TODAY = controller._today


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class Stub:
    """A tool whose record a card names: the file a test puts in its result is the card's."""

    name = provides = "stub"
    summary = "A test plugin."
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        return NoResult()


class Slow:
    """Runs until released or stopped: an activity that holds the page."""

    name = provides = "slow"
    summary = "A test plugin that waits."
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        while not Slow.release.is_set():
            ctx.wait_s(0.05)
        return NoResult()


@pytest.fixture(autouse=True)
def _a_fixed_day(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(controller, "_today", lambda: DAY)
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    try:
        yield
    finally:
        Slow.release.set()


@pytest.fixture
def runs(tmp_path: Path) -> Path:
    folder = tmp_path / "runs"
    folder.mkdir()
    return folder


def _entry_points() -> list[EntryPoint]:
    return [
        EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
        for cls in (Stub, Slow)
    ]


@pytest.fixture
def page(fake_microscope: Microscope, runs: Path) -> Iterator[PlatePage]:
    controller_page = PlatePage(
        fake_microscope, runs / "run.json", entry_points=_entry_points()
    )
    try:
        yield controller_page
    finally:
        Slow.release.set()
        controller_page.close()


def _record(
    run_doc: Path, plugin: str, *, params: dict[str, Any] | None = None, **result: Any
) -> None:
    """A done record of ``plugin`` as an earlier run left it, with ``result`` as it stands."""
    write_stage(
        run_doc,
        StageRecord(
            plugin=plugin,
            provides=plugin,
            attempt="a0",
            status=StageStatus.done,
            started_utc=T0,
            finished_utc=T0 + timedelta(minutes=1),
            profile="demo",
            dry_run=False,
            smc_version="0",
            params=params or {},
            result=result or None,
        ),
    )


def _registered(run_doc: Path, orientation: str, plate: str = "24-well") -> None:
    """A ``plate-registration`` record with two centres and a wall, as the runner writes it."""
    result = PlateResult(
        plate=plate,
        a1_center_xy_um=(1000.0, -500.0),
        rotation_deg=180.0 if orientation == "turned-180" else 0.0,
        method="references",
        residual_um=2.0,
        scale_error=0.001,
        n_refs=2,
        orientation=orientation,  # type: ignore[arg-type]
    )
    write_stage(
        run_doc,
        StageRecord(
            plugin="plate-registration",
            provides="plate",
            attempt="a0",
            status=StageStatus.done,
            started_utc=T0,
            finished_utc=T0 + timedelta(minutes=1),
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={
                "plate": plate,
                "refs": [{"well": "A1", "x_um": 1000.0, "y_um": -500.0}],
                "walls": [{"well": "A1", "side": "-X", "x_um": 5.0, "y_um": 6.0}],
            },
            result=result.model_dump(mode="json"),
        ),
    )


def test_new_plate_starts_a_fresh_document_and_keeps_the_stand_the_plate_and_the_orientation(
    page: PlatePage, fake_microscope: Microscope, runs: Path
) -> None:
    page.choose_plate("24-well")
    page.choose_orientation("turned-180")
    page.select_text("A1:B2")
    fake_microscope.require(XYStage).move_to_um(1.0, 2.0)
    page.capture_centre("A1")
    page.current = "A1"
    assert page.selection
    assert page.refs
    assert page.capture_objectives

    path = page.new_plate()

    assert path == runs / "plate-2026-12-09-1" / "run.json"
    assert page.run_doc == path.absolute()
    assert page.connected
    assert (page.plate, page.plate_chosen) == ("24-well", True)
    assert page.orientation == "turned-180"
    assert page.selection == ()
    assert page.refs == ()
    assert page.walls == ()
    assert page.current is None
    assert page.capture_objectives == {}


def test_new_plate_keeps_the_orientation_of_a_registered_plate_as_the_declared_one(
    fake_microscope: Microscope, runs: Path
) -> None:
    # The orientation shown is the registered plate's, and the new document registers nothing:
    # it must not flip back to what was declared before the fit (m5 §16 D4).
    _registered(runs / "run.json", "turned-180")
    page = PlatePage(fake_microscope, runs / "run.json", entry_points=_entry_points())
    try:
        assert (page.plate, page.orientation) == ("24-well", "turned-180")
        assert page.refs

        page.new_plate()

        assert (page.plate, page.plate_chosen) == ("24-well", True)
        assert page.orientation == "turned-180"
        assert page.refs == ()
        assert page.walls == ()
    finally:
        page.close()


def test_new_plate_forgets_the_captures_the_registration_and_the_map_cells_of_the_last_plate(
    fake_microscope: Microscope, runs: Path
) -> None:
    _registered(runs / "run.json", "not-turned")
    page = PlatePage(fake_microscope, runs / "run.json", entry_points=_entry_points())
    try:
        assert page.refs
        assert page.walls
        assert page._registered is not None
        page._map_cells = MapCells(
            cells=(MapCell(1.0, 1.0),), every=1, total=1, ended_utc=T0
        )
        page._offsets_written = (T0, runs / "profile.toml")
        before = {item.slot: item.state for item in page.view().checklist}
        assert before["plate"] == "ok"

        page.new_plate()

        assert page.refs == ()
        assert page.walls == ()
        assert page._registered is None
        assert page._map_cells is None
        assert page._offsets_written is None
        after = {item.slot: item.state for item in page.view().checklist}
        assert after["plate"] == "not run"
    finally:
        page.close()


def test_new_plate_is_refused_while_an_activity_goes_and_stats_nothing(
    page: PlatePage, runs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-238: next_run_doc stats folders, and the press of an operator whose scan goes must
    # touch nothing. The selection is the old plate's still.
    page.choose_plate("24-well")
    page.select_text("A1:A2")
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    looked: list[Path] = []
    made: list[Path] = []
    original_exists, original_mkdir = Path.exists, Path.mkdir

    def exists(self: Path, *args: Any, **kwargs: Any) -> bool:
        looked.append(self)
        return original_exists(self, *args, **kwargs)

    def mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        made.append(self)
        original_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", exists)
    monkeypatch.setattr(Path, "mkdir", mkdir)

    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        page.new_plate()

    assert not [p for p in looked if p.name.startswith("plate-2026")]
    assert not [p for p in made if p.name.startswith("plate-2026")]
    assert page.selection == ("A1", "A2")
    assert page.run_doc == (runs / "run.json").absolute()


def test_two_new_plates_in_a_row_take_the_next_numbers_and_leave_the_first_document_alone(
    page: PlatePage, runs: Path
) -> None:
    _record(runs / "run.json", "stub", file="report/one.html")
    first = (runs / "run.json").read_bytes()

    one = page.new_plate()
    # The second press is made from inside the first plate's folder: it stays in `runs`.
    two = page.new_plate()

    assert one == runs / "plate-2026-12-09-1" / "run.json"
    assert two == runs / "plate-2026-12-09-2" / "run.json"
    assert page.run_doc == two.absolute()
    assert (runs / "run.json").read_bytes() == first
    assert not (runs / "plate-2026-12-09-1" / "plate-2026-12-09-2").exists()
    # Neither new document was written: the recipe's own first stamp makes it.
    assert not one.exists()
    assert not two.exists()


@pytest.mark.skipif(
    not hasattr(time, "tzset"), reason="a process cannot change its zone on Windows"
)
def test_the_day_of_a_new_plate_is_the_pcs_local_date_and_not_utcs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A plate started at 00:30 in Lausanne is filed under that day, not under yesterday's UTC.
    # Two zones 25 hours apart: at any instant one of them is on another date than UTC.
    try:
        for zone in ("UTC-14", "UTC+11"):
            monkeypatch.setenv("TZ", zone)
            time.tzset()
            before = date.today()
            found = REAL_TODAY()
            after = date.today()
            assert before <= found <= after, zone
    finally:
        monkeypatch.undo()
        time.tzset()


def test_run_files_serve_the_new_folder_and_no_longer_the_last_plates(
    page: PlatePage, runs: Path
) -> None:
    # The route reads the run document at each request: the file the old document's card names
    # is served before the new plate and is not after it, and the new document's own file is
    # served as soon as it is written, with no restart and no new page.
    (runs / "report").mkdir()
    old = runs / "report" / "old.html"
    old.write_text("the last plate's", encoding="utf-8")
    _record(runs / "run.json", "stub", file="report/old.html")
    assert page.run_file("report/old.html") == old.resolve()

    new = page.new_plate()

    assert page.run_file("report/old.html") is None
    (new.parent / "report").mkdir()
    fresh = new.parent / "report" / "new.html"
    fresh.write_text("this plate's", encoding="utf-8")
    assert page.run_file("report/new.html") is None
    _record(new, "stub", file="report/new.html")
    assert page.run_file("report/new.html") == fresh.resolve()
    assert "stub" in RunDocument.load(new).stages
