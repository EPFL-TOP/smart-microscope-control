"""The Scan screen's check that counts the cells as the scan goes, and the map's cells, without a stand (m5 §27.2, #716).

The widgets are driven the way a session drives them: a click is ``button.clicks += 1``, a tick
is ``view.tick()``. ``PlatePage.run`` is replaced by a recorder where a test checks what a click
passes, so no scan runs; the map's layer is fed by a status and a worker the test makes. The
counting scan itself, on the demo stand, is ``tests/test_plate_page_live_cells_demo.py``.
"""

from __future__ import annotations

import dataclasses
import os
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from pymmcore_plus import CMMCorePlus

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # noqa: F401  (CI must fail, not skip, when the extra is missing)
else:
    pytest.importorskip("panel")

import smc.ui.controller as controller_module
import smc.ui.plate_page as plate_page
from smc.hardware import Microscope
from smc.hardware.errors import MotionStoppedError
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.cells.live import LiveSnapshot
from smc.plugins.registry import GROUP
from smc.plugins.scan_plan.algorithm import plan_fields
from smc.plugins.slots import Cell, PlateResult, ScanPlanResult, ScanResult
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.testing import FakeCore
from smc.ui.controller import LiveCount, MapCells, PageStatus, PlatePage, ScanEnd
from smc.ui.guide import COUNT_CELLS_DRY, COUNT_CELLS_LABEL, count_cells_note
from smc.ui.plate_drawing import MAP_CELLS_UP_TO, MapCell
from smc.ui.plate_page import PlatePageView

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    pytest.mark.usefixtures("handler_failures"),
]

#: Seconds a test waits for the other thread before it gives up: a bound, never a timing (FM-44).
BOUND_S = 10.0
T0 = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)


class NoParams(PluginParams):
    pass


class StubScan:
    """A ``scan`` that reads its plan, reports one field, waits, and ends on a move STOP stopped.

    ``PlatePage.run`` is replaced where a click is tested, and this is not run then. Run, it
    sets ``paused`` after its first report and waits on ``release`` (bounded); told to stop, it
    raises ``MotionStoppedError`` as a STOP that lands in a move does (FM-64: its record is
    ``failed``).
    """

    name = provides = "scan"
    summary = "A test scan."
    Params = NoParams
    Result = ScanResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ("scan-plan",)
    reads_optional: tuple[str, ...] = ()
    paused: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()
    #: ``fail``: not stopped, it ends on a plain error (a camera that timed out).
    ending: ClassVar[str] = "stop"

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> ScanResult:
        plan = ctx.upstream("scan-plan", ScanPlanResult)
        ctx.progress(1, len(plan.fields), plan.fields[0].name)
        StubScan.paused.set()
        StubScan.release.wait(BOUND_S)
        if ctx.should_stop():
            raise MotionStoppedError("xy_stage XY")
        if StubScan.ending == "fail":
            raise RuntimeError("the camera timed out")
        raise AssertionError("the test stops this scan")


@pytest.fixture(autouse=True)
def _fresh_scan() -> Iterator[None]:
    StubScan.paused = threading.Event()
    StubScan.release = threading.Event()
    StubScan.ending = "stop"
    try:
        yield
    finally:
        StubScan.release.set()  # a worker a failed test left behind ends


def _entry_points() -> list[EntryPoint]:
    return [
        EntryPoint(
            name="cells", value="smc.plugins.cells.plugin:CellsPlugin", group=GROUP
        ),
        EntryPoint(
            name="scan-plan",
            value="smc.plugins.scan_plan.plugin:ScanPlanPlugin",
            group=GROUP,
        ),
        EntryPoint(name="scan", value=f"{__name__}:StubScan", group=GROUP),
    ]


@pytest.fixture
def make_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., PlatePageView]]:
    """A view over a connected fake stand; every page and stand it opened is closed afterwards."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SMC_PROFILES", raising=False)
    pages: list[PlatePage] = []
    stands: list[Microscope] = []

    def make(*, dry_run: bool = False) -> PlatePageView:
        profile = Profile.demo()

        def open_stand() -> Microscope:
            stand = Microscope.from_core(
                cast("CMMCorePlus", FakeCore.demo_like()), profile, dry_run=dry_run
            )
            stands.append(stand)
            return stand

        page = PlatePage.closed(
            profile,
            tmp_path / "run.json",
            dry_run=dry_run,
            opener=open_stand,
            entry_points=_entry_points(),
        )
        pages.append(page)
        page.connect()
        assert page.join(BOUND_S), "connect did not end"
        view = PlatePageView(page)
        view.show_step("scan")
        view.refresh()
        view.tick()
        return view

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in stands:
            stand.close()


class _Recorder:
    """``PlatePage.run`` as a click calls it: every call's plugin and keywords, and nothing started."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str], dict[str, Any]]] = []

    def __call__(self, plugin: str, params: Any, **kwargs: Any) -> None:
        self.calls.append((plugin, list(params), kwargs))


def _record(view: PlatePageView, monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    recorder = _Recorder()
    monkeypatch.setattr(view.page, "run", recorder)
    return recorder


def _click(button: Any) -> None:
    button.clicks += 1


def _every_scan_run(view: PlatePageView) -> None:
    """*Start the scan*, the expert view's *Run scan*, *Continue the scan*, then *Start again* twice."""
    _click(view.scan_button)
    view.tool_runs["scan"].disabled = False  # a click is what is tested, not `blocked`
    _click(view.tool_runs["scan"])
    view.on_scan_continue()
    # *Start again*'s second click runs while the view's scan end is the one the first armed.
    end = ScanEnd(
        kind="stopped", done=3, total=12, text="", resumable=True, map_focus=False
    )
    assert view._view is not None
    view._view = dataclasses.replace(view._view, scan_end=end)
    view._again_armed, view._again_armed_at = end, None
    view.on_scan_again()


def test_the_check_is_on_by_default_and_every_scan_run_passes_the_cells_pairs(
    make_view: Callable[..., PlatePageView], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = make_view()
    assert view.count_cells_check.label == COUNT_CELLS_LABEL
    assert view.count_cells_check.value is True
    assert view.count_cells_check.disabled is False
    view.tool_fields["cells"]["score_threshold"].value = "0.4"
    pairs = [*view.page.page_params("cells"), *view._typed("cells")]
    assert "score_threshold=0.4" in pairs
    # The line under the check names the pairs the click will pass, redrawn with the field.
    assert view.count_cells_note.object == count_cells_note(pairs)
    assert view.count_cells_note.visible is True
    recorder = _record(view, monkeypatch)
    _every_scan_run(view)
    assert [plugin for plugin, _, _ in recorder.calls] == ["scan"] * 4
    assert [kwargs.get("count_cells") for _, _, kwargs in recorder.calls] == [pairs] * 4
    # Continue resumes and Start again starts afresh, both counting.
    assert recorder.calls[2][2]["resume"] is True
    assert recorder.calls[3][2]["afresh"] is True
    # Another tool's run passes no cells pairs at all.
    view.page.select_text("A1")
    view.on_run("scan-plan")
    assert "count_cells" not in recorder.calls[-1][2]


def test_the_check_off_passes_no_cells_pairs(
    make_view: Callable[..., PlatePageView], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = make_view()
    view.count_cells_check.value = False
    recorder = _record(view, monkeypatch)
    _every_scan_run(view)
    assert len(recorder.calls) == 4
    assert [kwargs["count_cells"] for _, _, kwargs in recorder.calls] == [None] * 4


def test_a_dry_run_page_disables_the_check_and_says_why(
    make_view: Callable[..., PlatePageView], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = make_view(dry_run=True)
    assert view.count_cells_check.value is False
    assert view.count_cells_check.disabled is True
    assert view.count_cells_note.object == COUNT_CELLS_DRY
    # A redraw (another field typed, a refresh) keeps it so.
    view.tool_fields["cells"]["score_threshold"].value = "0.4"
    view.refresh()
    assert view.count_cells_note.object == COUNT_CELLS_DRY
    assert view.count_cells_check.disabled is True
    recorder = _record(view, monkeypatch)
    _click(view.scan_button)
    assert recorder.calls[0][2]["count_cells"] is None


def test_count_cells_for_another_plugin_is_a_value_error(
    make_view: Callable[..., PlatePageView],
) -> None:
    view = make_view()
    page = view.page
    page.select_text("A1")
    before = page.status().outcome
    ended = page.activities_ended
    with pytest.raises(ValueError, match="counted as a scan goes"):
        page.run("scan-plan", page.page_params("scan-plan"), count_cells=[])
    # Before anything is read or started: the outcome is the connect's still, no activity ran.
    status = page.status()
    assert status.running is None
    assert status.outcome == before
    assert page.activities_ended == ended


def _seed(run_doc: Path, plugin: str, result: PluginResult, minute: int) -> None:
    then = T0 + timedelta(minutes=minute)
    write_stage(
        run_doc,
        StageRecord(
            plugin=plugin,
            provides="plate" if plugin == "plate-registration" else plugin,
            attempt=f"a{minute}",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={"plate": "96-well"} if plugin == "plate-registration" else {},
            result=result.model_dump(mode="json"),
            reads={},
        ),
    )


def _seed_a_plan(run_doc: Path) -> None:
    """A registered 96-well plate and a plan of 2 x 2 fields in B2, as an earlier run left them."""
    plate = PlateResult(
        plate="96-well",
        a1_center_xy_um=(0.0, 0.0),
        rotation_deg=0.0,
        method="seed",
        residual_um=None,
        scale_error=None,
        n_refs=1,
    )
    fov_um = (512.0, 512.0)
    plate_plan, fields = plan_fields(
        plate,
        ["B2"],
        fov_um=fov_um,
        footprint_of=lambda x, y: [
            (x - 256.0, y - 256.0),
            (x + 256.0, y - 256.0),
            (x + 256.0, y + 256.0),
            (x - 256.0, y + 256.0),
        ],
        rows=2,
        columns=2,
        overlap=0.1,
        clip_to_well=True,
    )
    plan = ScanPlanResult(
        plate_plan=plate_plan,
        wells=("B2",),
        objective="Nikon 10X S Fluor",
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        matrix_source="parameter",
        image_shape_px=(512, 512),
        fov_um=fov_um,
        overlap=0.1,
        rows=2,
        columns=2,
        fields=fields,
        estimate_s=None,
        estimate_without_autofocus_s=None,
    )
    _seed(run_doc, "plate-registration", plate, 0)
    _seed(run_doc, "scan-plan", plan, 1)


def test_a_stop_that_lands_in_a_move_of_a_counting_scan_is_said_as_a_stop(
    make_view: Callable[..., PlatePageView],
) -> None:
    # FM-64: STOP in a move ends the scan's record `failed`, and the Scan screen says a stop
    # because STOP was pressed in **the scan**. The counting activity is named `cells` by the
    # time it ends (D3 step 3), so the stop must be noted for the scan before that.
    view = make_view()
    page = view.page
    _seed_a_plan(page.run_doc)
    view.refresh()
    page.run("scan", [], count_cells=["detector=blobs"])
    assert StubScan.paused.wait(BOUND_S)
    page.stop()
    StubScan.release.set()
    assert page.join(BOUND_S)
    page.resume()
    record = RunDocument.load(page.run_doc).stages["scan"]
    assert record.status is StageStatus.failed
    end = page.view().scan_end
    assert end is not None
    assert end.kind == "stopped"
    assert (end.done, end.total) == (1, 4)
    outcome = page.status().outcome
    assert outcome == "Scan stopped by STOP", outcome
    assert "cells" not in RunDocument.load(page.run_doc).stages


def test_a_counting_scan_that_fails_runs_no_cells_after_it(
    make_view: Callable[..., PlatePageView],
) -> None:
    # D3 step 4: `cells` only after a scan that ended done, STOP or not.
    view = make_view()
    page = view.page
    _seed_a_plan(page.run_doc)
    StubScan.ending = "fail"
    StubScan.release.set()
    page.run("scan", [], count_cells=["detector=blobs"])
    assert page.join(BOUND_S)
    outcome = page.status().outcome
    assert outcome == "Scan failed: the camera timed out", outcome
    stages = RunDocument.load(page.run_doc).stages
    assert stages["scan"].status is StageStatus.failed
    assert "cells" not in stages
    end = page.view().scan_end
    assert end is not None
    assert end.kind == "failed"  # no STOP was pressed: a failure is said as one
    live = page.status().live
    assert live is not None
    assert live.snapshot.state == "finished"


def test_a_worker_that_cannot_start_leaves_the_scan_to_run_without_counting(
    make_view: Callable[..., PlatePageView], monkeypatch: pytest.MonkeyPatch
) -> None:
    def cannot_start(self: Any) -> Any:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(controller_module.LiveCells, "start", cannot_start)
    view = make_view()
    page = view.page
    _seed_a_plan(page.run_doc)
    StubScan.ending = "fail"
    StubScan.release.set()
    page.run("scan", [], count_cells=["detector=blobs"])
    assert page.join(BOUND_S)
    # The scan ran (its own end, its record), and the screen says why nothing was counted.
    assert page.status().outcome == "Scan failed: the camera timed out"
    assert RunDocument.load(page.run_doc).stages["scan"].status is StageStatus.failed
    status = page.status()
    assert status.live is None
    assert status.live_off == (
        "Cells are not counted as the scan goes: the worker did not start "
        "(RuntimeError: can't start new thread)."
    )


# --- the map's cells (m5 §27.2 D7) ---------------------------------------------------


def _snapshot(**changes: Any) -> LiveSnapshot:
    base = LiveSnapshot(
        state="running",
        message="",
        handed=2,
        detected=2,
        cells=3,
        waiting=0,
        missed=(),
        seconds_per_frame=0.1,
        model="blobs",
        runs_on="local:cpu",
        device="cpu",
    )
    return dataclasses.replace(base, **changes)


def _cell(x_um: float) -> Cell:
    return Cell(
        well="B2",
        x_um=x_um,
        y_um=-x_um,
        label="single",
        score=0.9,
        frame=0,
        box_px=(0.0, 0.0, 1.0, 1.0),
    )


class _Fed:
    """The page's three reads of the cells, as the test sets them: the status, the worker's cells and the file's."""

    def __init__(self, view: PlatePageView, monkeypatch: pytest.MonkeyPatch) -> None:
        self.live: LiveCount | None = None
        self.worker: list[Cell] = []  # every cell the worker found, one frame each
        self.file: MapCells | None = None
        self.asked: list[tuple[int, int]] = []
        page = view.page
        real_status = page.status

        def status() -> PageStatus:
            return dataclasses.replace(real_status(), live=self.live)

        def since(generation: int, index: int) -> tuple[tuple[Cell, ...], int]:
            self.asked.append((generation, index))
            if self.live is None or generation != self.live.generation:
                return (), index
            return tuple(self.worker[index:]), len(self.worker)

        monkeypatch.setattr(page, "status", status)
        monkeypatch.setattr(page, "live_cells_since", since)
        monkeypatch.setattr(page, "map_cells", lambda: self.file)

    def start(self, generation: int, started: datetime) -> None:
        self.live = LiveCount(generation, started, True, _snapshot())
        self.worker = []


def _xs(view: PlatePageView) -> list[float]:
    return list(view.plate_map.cells_source.data["x"])


def test_the_map_streams_the_workers_cells_then_takes_the_files(
    make_view: Callable[..., PlatePageView], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = make_view()
    fed = _Fed(view, monkeypatch)
    fed.start(1, T0)
    fed.worker = [_cell(1.0), _cell(2.0)]
    view.tick()
    assert _xs(view) == [1.0, 2.0]
    # The next tick asks from where the last one stopped and streams the new cells only.
    fed.worker.append(_cell(3.0))
    view.tick()
    assert _xs(view) == [1.0, 2.0, 3.0]
    assert fed.asked[-1] == (1, 2)
    # `cells` ended after the worker started: the redraw replaces the layer with the file's,
    # and the tick does not stream the worker's over them.
    fed.file = MapCells(
        cells=(MapCell(10.0, 0.0),), every=1, total=1, ended_utc=T0 + timedelta(1)
    )
    view.refresh()
    assert _xs(view) == [10.0]
    fed.worker.append(_cell(4.0))
    view.tick()
    assert _xs(view) == [10.0]
    # A new counting scan (the next generation, started after that file): the layer is cleared
    # and the new worker's cells are streamed from its start.
    fed.start(2, T0 + timedelta(2))
    fed.worker = [_cell(5.0)]
    view.tick()
    assert _xs(view) == [5.0]
    # A plain scan or Refresh drops the worker: the tick clears what it drew.
    fed.live = None
    fed.file = None
    view.tick()
    assert _xs(view) == []


def test_the_map_says_the_files_cells_are_thinned_in_its_title(
    make_view: Callable[..., PlatePageView], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = make_view()
    fed = _Fed(view, monkeypatch)
    plain = view.map_title_text.object
    fed.file = MapCells(cells=(MapCell(1.0, 1.0),), every=3, total=45000, ended_utc=T0)
    view.refresh()
    assert view.map_title_text.object == f"{plain}, 1 in 3 of the 45000 cells drawn"
    assert view.figure.title.text == view.map_title_text.object
    fed.file = dataclasses.replace(fed.file, every=1, ended_utc=T0 + timedelta(1))
    view.refresh()
    assert view.map_title_text.object == plain


def test_the_map_draws_at_most_map_cells_up_to_of_the_workers_cells(
    make_view: Callable[..., PlatePageView], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = make_view()
    fed = _Fed(view, monkeypatch)
    monkeypatch.setattr(plate_page, "MAP_CELLS_UP_TO", 3)
    fed.start(1, T0)
    fed.worker = [_cell(float(i)) for i in range(2)]
    view.tick()
    fed.worker += [_cell(float(i)) for i in range(2, 6)]
    view.tick()
    view.tick()
    # The first ones found, capped; no thinning during the scan (D7).
    assert _xs(view) == [0.0, 1.0, 2.0]
    assert MAP_CELLS_UP_TO == 20000  # the shipped bound, untouched by the patch above


def test_the_scan_screen_says_the_counts_or_why_it_counts_nothing(
    make_view: Callable[..., PlatePageView], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = make_view()
    fed = _Fed(view, monkeypatch)
    fed.start(1, T0)
    view.tick()
    assert view.live_cells_text.visible is True
    assert view.live_cells_text.object.startswith(
        "Cells as the scan goes: 2 of 2 frames detected, 3 cells so far (blobs on "
        "local:cpu, 0.10 s a frame)."
    )
    # The page's own status, with the reason a scan counted nothing.
    monkeypatch.setattr(
        view.page,
        "status",
        lambda: dataclasses.replace(
            PlatePage.status(view.page), live=None, live_off="why not"
        ),
    )
    view.tick()
    assert view.live_cells_text.object == "why not"
    monkeypatch.setattr(
        view.page,
        "status",
        lambda: dataclasses.replace(PlatePage.status(view.page), live=None),
    )
    view.tick()
    assert view.live_cells_text.visible is False
