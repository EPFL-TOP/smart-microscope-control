"""The Wells and Scan screens of the guided page, without a browser (m5 §17.4.3, §17.4.4, §17.10, #445).

The widgets are driven the way a session drives them: a click is ``button.clicks += 1``, a typed
range is ``select_input.value``, a tick is ``view.tick()``. A click on a *disabled* button still
calls its handler on the server (measured on Panel 1.10.0 and 1.9.4), so the controller's
refusals are the guard (FM-169) and a test clicks a disabled button to prove it. What this cannot
show is a browser: that the green fields read at the plate's scale, the layout at 1280 x 800 and
that the title and the first action are inside the page are for ``/ui-check`` (FM-161). Panel's
warnings are errors (FM-147), and a handler that failed fails the test that did not expect it.

The scan is a stub that reports each field of the plan and waits on an ``Event``; the clock the
controller stamps its reports with is the test's own (FM-44: the name patched in the module,
inside ``monkeypatch.context()``), so that *Left* is asserted as text and not as a timing.
"""

from __future__ import annotations

import dataclasses
import os
import shlex
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, Literal, cast

import pytest
from pymmcore_plus import CMMCorePlus

from log_lines import records_of

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from bokeh.models import Line, Rect

import smc.ui.controller as controller_module
import smc.ui.plate_page as plate_page
import smc.ui.session as session_module
from smc.hardware import Microscope
from smc.hardware.capabilities import Autofocus
from smc.hardware.errors import MotionStoppedError
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, Progress, RunContext
from smc.plugins.registry import GROUP
from smc.plugins.runner import reachable_checkpoint
from smc.plugins.scan_plan.algorithm import plan_fields
from smc.plugins.slots import (
    FailedField,
    PlateResult,
    ScanFrame,
    ScanPlanResult,
    ScanResult,
    TimingsResult,
)
from smc.run import ReadRecord, RunDocument, StageRecord, StageStatus, write_stage
from smc.testing import FakeCore
from smc.ui.controller import NOT_CONNECTED, ChainStatus, PlanLayer, PlatePage
from smc.ui.guide import (
    DRY_RUN_NO_FRAME,
    LAY_OUT_FIRST,
    MEASURE_NOT_IN_A_DRY_RUN,
    MEASURE_THE_TIME,
    PLATE_NOT_CHOSEN,
    REGISTER_FIRST,
    RELOCK_NOTE,
    RUN_ALL_LABEL,
    SCAN_NEEDS_A_LOCK,
    SCAN_WITHOUT_A_LOCK,
    SCREEN_LEADS,
    SCREEN_TITLES,
    SELECT_WELLS,
    KeptMap,
    busy_note,
    checkpoint_note,
    plain_default,
)
from smc.ui.plate_drawing import FieldShape
from smc.ui.plate_page import (
    PlatePageView,
    TextPane,
    posix_quoting_note,
    progress_field,
    progress_imaged,
)

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    pytest.mark.usefixtures("handler_failures"),
    # The demo's XY travels at 100 000 mm/s, not its 10: no test sleeps on it (#1206).
    pytest.mark.usefixtures("fast_demo_xy"),
]

#: *Start again*'s shipped minimum age, read at import, before the autouse fixture below sets it to 0.0
#: for the tests that click twice in a row on purpose (m5 §17.12.11 D35): the guard's test and the pin
#: of the shipped value both use it.
SHIPPED_SCAN_AGAIN_MIN_AGE_S = plate_page.SCAN_AGAIN_MIN_AGE_S

T0 = datetime(2026, 11, 12, 9, 0, tzinfo=timezone.utc)
TEN_X = "Nikon 10X S Fluor"
#: Seconds a test waits for the other thread before it gives up: a bound, never a timing (FM-44).
BOUND_S = 10.0

#: The tools the page loads from their own ``value``, so that every section and field exists.
REAL = {
    "camera-calibration": "smc.plugins.camera_calibration.plugin:CameraCalibrationPlugin",
    "cells": "smc.plugins.cells.plugin:CellsPlugin",
    "density": "smc.plugins.density.plugin:DensityPlugin",
    "goto-well": "smc.plugins.goto_well:GotoWellPlugin",
    "nis-export": "smc.plugins.nis_export.plugin:NisExportPlugin",
    "plate-walls": "smc.plugins.plate_walls.plugin:PlateWallsPlugin",
    "report": "smc.plugins.report.plugin:ReportPlugin",
    "route": "smc.plugins.route.plugin:RoutePlugin",
    "scan": "smc.plugins.scan.plugin:ScanPlugin",
    "scan-plan": "smc.plugins.scan_plan.plugin:ScanPlanPlugin",
    "timing": "smc.plugins.timing.plugin:TimingPlugin",
}


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class StubScanParams(PluginParams):
    autofocus: Literal["if-engaged", "required", "off"] = "if-engaged"


class _Taken(PluginParams):
    """The stub scan's checkpoint: how many fields of the plan it took."""

    taken: int


class StubScan:
    """A ``scan`` that reports each field of the plan it reads, and can wait after one of them.

    ``pause_at`` is the number of fields it reports before it waits on ``release``; ``0`` is no
    wait. ``before_report`` is called with the field's position before each report, so that a
    test moves its own clock where the worker would have read it. ``checkpoint_at`` is the
    field after which it saves a checkpoint (``0``: none), and a resumed run starts after the
    fields its checkpoint took; ``resumed`` is what each run read of the checkpoint.
    ``counts_the_rest`` counts a resumed run as the real scan does: ``done`` and ``total``
    over the fields its checkpoint does not hold (``wells_to_scan``, review of #496).
    """

    name = provides = "scan"
    summary = "A test scan that reports every field of the plan."
    Params = StubScanParams
    Result = ScanResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ("scan-plan",)
    reads_optional: tuple[str, ...] = ()
    ran: ClassVar[int] = 0
    pause_at: ClassVar[int] = 0
    paused: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()
    before_report: ClassVar[Callable[[int], None] | None] = None
    checkpoint_at: ClassVar[int] = 0
    resumed: ClassVar[list[int | None]] = []
    counts_the_rest: ClassVar[bool] = False
    #: How the run ends at its pause when it is told to stop: ``stop`` (a ``stopped`` record), ``move``
    #: (the stop lands in a move, the record is ``failed``: FM-64) or, whether or not STOP was
    #: pressed, ``fail`` (a plain error).
    ending: ClassVar[str] = "stop"

    def run(
        self, microscope: Any, params: StubScanParams, ctx: RunContext
    ) -> ScanResult:
        StubScan.ran += 1
        plan = ctx.upstream("scan-plan", ScanPlanResult)
        kept = ctx.checkpoint(_Taken)
        StubScan.resumed.append(None if kept is None else kept.taken)
        start = 0 if kept is None else kept.taken
        # The real scan counts the fields of the plan's wells only (`wells_to_scan` drops the
        # others), which is what `counts_the_rest` stands for.
        fields = (
            [f for f in plan.fields if f.well in plan.wells]
            if StubScan.counts_the_rest
            else list(plan.fields)
        )
        total = len(fields)
        for position, field in enumerate(fields, start=1):
            if position <= start:
                continue
            hook = StubScan.before_report
            if hook is not None:
                hook(position)
            if StubScan.counts_the_rest:
                ctx.progress(position - start, total - start, field.name)
            else:
                ctx.progress(position, total, field.name)
            if position == StubScan.checkpoint_at:
                ctx.save_checkpoint(_Taken(taken=position))
            if position == StubScan.pause_at:
                StubScan.paused.set()
                StubScan.release.wait(BOUND_S)
            if StubScan.ending == "fail" and position == StubScan.pause_at:
                raise RuntimeError("the camera timed out")
            if StubScan.ending == "move" and ctx.should_stop():
                raise MotionStoppedError("xy_stage XY")
            # A STOP ends the run `stopped`, as the real scan's does.
            ctx.raise_if_stopped()
        return _scan_result(plan)


class Slow:
    """A tool that runs until released: an activity that is going."""

    name = provides = "slow"
    summary = "A test tool that waits."
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        Slow.release.wait(BOUND_S)
        return NoResult()


class Clock:
    """The clock the controller reads in these tests: it moves when the test says so."""

    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def namespace(self) -> SimpleNamespace:
        # Only `monotonic` is the test's: the controller's waits sleep for real.

        return SimpleNamespace(monotonic=lambda: self.now, sleep=time.sleep)


def _entry_points(
    *stubs: type, real: tuple[str, ...] = ("scan-plan",)
) -> list[EntryPoint]:
    found = [EntryPoint(name=n, value=REAL[n], group=GROUP) for n in real]
    for cls in stubs:
        found.append(
            EntryPoint(
                name=cast("Any", cls).name,
                value=f"{__name__}:{cls.__name__}",
                group=GROUP,
            )
        )
    return found


@pytest.fixture(autouse=True)
def _no_minimum_age_for_start_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests that click *Start again* twice in a row mean a deliberate second click: no age is asked.

    The guard itself (m5 §17.12.11 D35) has its own test, which sets the constant back.
    """
    monkeypatch.setattr(plate_page, "SCAN_AGAIN_MIN_AGE_S", 0.0)


@pytest.fixture(autouse=True)
def _fresh_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    StubScan.ran = 0
    StubScan.pause_at = 0
    StubScan.checkpoint_at = 0
    StubScan.resumed = []
    StubScan.counts_the_rest = False
    StubScan.paused = threading.Event()
    StubScan.release = threading.Event()
    StubScan.before_report = None
    StubScan.ending = "stop"
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    StubTiming.assumed = ()
    # Presets are read from the working directory's `profiles/presets`.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SMC_PROFILES", raising=False)
    try:
        yield
    finally:
        StubScan.release.set()  # a worker a failed test left behind ends
        Slow.release.set()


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
        profile: Profile | None = None,
        connect: bool = True,
        dry_run: bool = False,
        stubs: tuple[type, ...] = (StubScan, Slow),
        real: tuple[str, ...] = ("scan-plan",),
    ) -> PlatePage:
        chosen = profile or Profile.demo()

        def open_stand() -> Microscope:
            stand = Microscope.from_core(
                cast("CMMCorePlus", FakeCore.demo_like()), chosen, dry_run=dry_run
            )
            stands.append(stand)
            return stand

        page = PlatePage.closed(
            chosen,
            run_doc,
            dry_run=dry_run,
            opener=open_stand,
            entry_points=_entry_points(*stubs, real=real),
        )
        pages.append(page)
        if connect:
            page.connect()
            assert page.join(BOUND_S), "connect did not end"
            assert page.connected, page.status().outcome
        return page

    try:
        yield make
    finally:
        StubScan.release.set()
        Slow.release.set()
        for page in pages:
            page.close()
        for stand in stands:
            stand.close()


@pytest.fixture
def page(make_page: Callable[..., PlatePage]) -> PlatePage:
    return make_page()


# --- the run document, as an earlier run left it ------------------------------------------


def _plate_result() -> PlateResult:
    return PlateResult(
        plate="96-well",
        a1_center_xy_um=(0.0, 0.0),
        rotation_deg=0.0,
        method="seed",
        residual_um=None,
        scale_error=None,
        n_refs=1,
    )


def _scan_plan_result(
    wells: tuple[str, ...] = ("B11", "B2", "A1"),
    *,
    estimate_s: float | None = 42.16,
    estimate_without_autofocus_s: float | None = None,
) -> ScanPlanResult:
    """A plan of 2 x 2 fields in each well, in visiting order: B11, then B2, then A1 (FM-204)."""
    fov_um = (512.0, 512.0)
    half_w, half_h = fov_um[0] / 2, fov_um[1] / 2
    plate_plan, fields = plan_fields(
        _plate_result(),
        list(wells),
        fov_um=fov_um,
        footprint_of=lambda x, y: [
            (x - half_w, y - half_h),
            (x + half_w, y - half_h),
            (x + half_w, y + half_h),
            (x - half_w, y + half_h),
        ],
        rows=2,
        columns=2,
        overlap=0.1,
        clip_to_well=True,
    )
    return ScanPlanResult(
        plate_plan=plate_plan,
        wells=wells,
        objective=TEN_X,
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        matrix_source="parameter",
        image_shape_px=(512, 512),
        fov_um=fov_um,
        overlap=0.1,
        rows=2,
        columns=2,
        fields=fields,
        estimate_s=estimate_s,
        estimate_without_autofocus_s=estimate_without_autofocus_s,
    )


def _scan_result(
    plan: ScanPlanResult,
    *,
    failed: tuple[str, ...] = (),
    assumed: tuple[str, ...] = (),
) -> ScanResult:
    """The scan of ``plan``: a frame for each field but the ``failed`` ones, resting on ``assumed``."""
    return ScanResult(
        assumed=assumed,
        folder="scan",
        objective=plan.objective,
        pixel_size_um=1.0,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        image_shape_px=(512, 512),
        exposure_ms=10.0,
        frames=tuple(
            ScanFrame(
                well=field.well,
                index=field.index,
                name=field.name,
                file=f"scan/{field.name}.tif",
                x_um=field.x_um,
                y_um=field.y_um,
                z_um=None,
                focus="none",
                pfs_offset=None,
                t_s=0.0,
            )
            for field in plan.fields
            if field.name not in failed
        ),
        failed=tuple(
            FailedField(
                well=field.well,
                index=field.index,
                name=field.name,
                x_um=field.x_um,
                y_um=field.y_um,
                error="the stage did not arrive",
            )
            for field in plan.fields
            if field.name in failed
        ),
    )


def _seed(
    run_doc: Path,
    plugin: str,
    result: PluginResult,
    *,
    minute: int,
    dry_run: bool = False,
    reads: dict[str, ReadRecord | None] | None = None,
    params: dict[str, Any] | None = None,
) -> None:
    then = T0 + timedelta(minutes=minute)
    write_stage(
        run_doc,
        StageRecord(
            plugin=plugin,
            provides=plugin if plugin != "plate-registration" else "plate",
            attempt=f"a{minute}",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=dry_run,
            smc_version="0",
            params=params or {},
            result=result.model_dump(mode="json"),
            reads=reads or {},
        ),
    )


def _seed_plate(run_doc: Path, *, dry_run: bool = False) -> None:
    _seed(
        run_doc,
        "plate-registration",
        _plate_result(),
        minute=0,
        dry_run=dry_run,
        params={"plate": "96-well"},
    )


def _seed_plan(
    run_doc: Path, plan: ScanPlanResult | None = None, *, dry_run: bool = False
) -> ScanPlanResult:
    plan = plan or _scan_plan_result()
    _seed(run_doc, "scan-plan", plan, minute=1, dry_run=dry_run)
    return plan


def _seed_scan(
    run_doc: Path,
    plan: ScanPlanResult,
    *,
    failed: tuple[str, ...] = (),
    assumed: tuple[str, ...] = (),
    minute: int = 2,
) -> None:
    _seed(
        run_doc,
        "scan",
        _scan_result(plan, failed=failed, assumed=assumed),
        minute=minute,
        reads={"scan-plan": ReadRecord(plugin="scan-plan", attempt="a1")},
    )


def _objects(items: list[Any]) -> list[Any]:
    """Every object under ``items``, the Accordion's panels too."""
    found: list[Any] = []
    for item in items:
        found.extend(item.select())
        for accordion in item.select(pn.Accordion):
            for panel in accordion.objects:
                found.extend(panel.select())
    return found


def _click(button: Any) -> None:
    button.clicks += 1


def _words(command: str) -> list[str]:
    """A command as a POSIX shell splits it, never compared as the string the code builds (FM-45)."""
    return shlex.split(command)


def _worker(page: PlatePage) -> threading.Thread:
    worker = page.session._worker
    assert worker is not None
    return worker


# --- the Wells screen -----------------------------------------------------------------------


def test_the_wells_screen_lists_the_wells_box_the_two_fields_and_the_action_before_what_is_known(
    page: PlatePage,
) -> None:
    view = PlatePageView(page)
    coverage = view.tool_fields["scan-plan"]["coverage"]
    # Only `scan-plan` is real here; the stub `scan` has the same key field.
    autofocus = view.tool_fields["scan"]["autofocus"]
    shown = view.screens["wells"]
    assert [shown[0].object, shown[1].object] == [
        SCREEN_TITLES["wells"],
        SCREEN_LEADS["wells"],
    ]
    # The order of §17.4.3: the action is above what is known, so that it is on the page
    # without a scroll; the box and the two fields come before it.
    assert shown[2:] == [
        view.select_input,
        view.wells_from_text,
        # What each field is, in plain words, above it (m5 §17.12 D20).
        view.coverage_words,
        coverage,
        view.coverage_from_text,
        view.autofocus_words,
        autofocus,
        view.autofocus_from_text,
        view.layout_button,
        view.layout_wait,
        # Which camera calibration the plan will use or assume, before the click (m5 §18.6 D26).
        view.layout_calibration_text,
        view.wells_known_block,
        # *Measure the time* and the chain's line under what is known (m5 §17.12 D18).
        view.measure_time_button,
        view.measure_time_wait,
        view.wells_chain_text,
        # How to lock the autofocus again, under the chain's line (m5 §20 D2).
        view.wells_relock_text,
        view.wells_note,
        view.layout_card,
        view.continue_button,
    ]
    assert view.layout_button.label == "Lay out the fields"
    assert view.layout_button.button_type == "primary"
    # The Scan screen: the action, its wait and note, the bar and its lines, the result.
    scan = view.screens["scan"]
    assert scan[0] is view.scan_title_text
    assert scan[1] is view.scan_lead_text
    assert scan[2:] == [
        view.scan_button,
        view.scan_wait_text,
        # A lock the scan's autofocus field wants and the stand has not (m5 §20 D3).
        view.scan_lock_text,
        # The check that counts the cells as the scan goes and its line, under the action,
        # its wait and its lock note (m5 §27.2 D1).
        view.count_cells_check,
        view.count_cells_note,
        # What a scan replaces; after a STOP or a failure, what ended it and the two actions
        # that take *Start the scan*'s place (m5 §17.12 D17).
        view.scan_replaces_text,
        view.scan_end_text,
        view.scan_continue_button,
        view.scan_again_button,
        view.scan_actions_text,
        # For a stopped map scan: which of the two actions keeps its focus (m5 §25 D4).
        view.scan_map_note,
        view.scan_dry_note,
        view.scan_progress,
        view.scan_progress_text,
        # The cells found as the scan goes, under the progress lines (D5).
        view.live_cells_text,
        view.scanned_block,
        view.scan_card,
        view.continue_button,
    ]
    assert view.scan_button.label == "Start the scan"
    assert view.scan_button.button_type == "primary"


def test_neither_screen_lists_the_next_step_or_a_tool_section(page: PlatePage) -> None:
    view = PlatePageView(page)
    for step in ("wells", "scan"):
        view.show_step(step)
        shown = _objects(list(view.step_panel.objects))
        assert view.next_text not in shown, step
        assert view.next_button not in shown, step
        assert not [b for b in view.tool_runs.values() if b in shown], step
        # No section's own *Run <tool>* and no *Advanced* fold: the tools' sections are the
        # expert view's.
        assert not [
            o
            for o in shown
            if isinstance(o, pn.widgets.Button) and o.label.startswith("Run ")
        ]
        assert not [
            o for o in shown if isinstance(o, pn.Card) and o.title == "Advanced"
        ]
        assert not [o for o in shown if isinstance(o, pn.Accordion)]
    # The next step is in the expert view alone, B4 having replaced it on Results.
    view.show_step("results")
    assert view.next_text not in _objects(list(view.step_panel.objects))
    view.show_expert(True)
    assert view.next_text in _objects(list(view.step_panel.objects))


def test_a_field_on_two_screens_is_the_tools_own_widget_with_its_from_line(
    page: PlatePage,
) -> None:
    view = PlatePageView(page)
    for tool, key, line in (
        ("scan-plan", "coverage", view.coverage_from_text),
        ("scan", "autofocus", view.autofocus_from_text),
    ):
        widget = view.tool_fields[tool][key]
        # One instance, on the screen and in the expert view's section (D5), once on each.
        for screen in ("wells", "expert"):
            assert sum(o is widget for o in _objects(view.screens[screen])) == 1
        assert line in view.screens["wells"]
    coverage = view.tool_fields["scan-plan"]["coverage"]
    # An empty field is the tool's default, said without a string's quotes.
    assert view.coverage_from_text.object == "the tool's default: 1.0"
    assert view.autofocus_from_text.object == "the tool's default: if-engaged"
    # Typed: the line follows the field at once, without a redraw of the screen.
    coverage.value = "0.7"
    assert view.coverage_from_text.object == "typed on this page"
    coverage.value = ""
    assert view.coverage_from_text.object == "the tool's default: 1.0"
    # The *Wells* box says where its wells come from.
    assert view.wells_from_text.object == "no well chosen yet"
    view.select_input.value = "B2,B11"
    assert view.wells_from_text.object == "chosen on this page"
    # The widgets are the same ones after a swap, with the value the operator typed.
    coverage.value = "0.4"
    view.show_expert(True)
    view.show_step("wells")
    assert view.tool_fields["scan-plan"]["coverage"] is coverage
    assert coverage.value == "0.4"


def test_a_field_says_it_comes_from_the_profile_or_the_preset(
    make_page: Callable[..., PlatePage], tmp_path: Path
) -> None:
    profile = Profile.model_validate(
        {
            "microscope": {"name": "demo"},
            "suggest": {
                "scan-plan": {
                    "params": ["coverage=0.4"],
                    "why": "fast on the demo stage",
                }
            },
        }
    )
    folder = tmp_path / "profiles" / "presets"
    folder.mkdir(parents=True)
    (folder / "weekly.toml").write_text(
        'stand = "demo"\nplate = "96-well"\nwells = "B2,B11"\n\n'
        '[params]\nscan-plan = ["coverage=0.7"]\n',
        encoding="utf-8",
    )
    view = PlatePageView(make_page(profile=profile))
    coverage = view.tool_fields["scan-plan"]["coverage"]
    # The field starts with the profile's suggestion, and says so.
    assert coverage.value == "0.4"
    assert view.coverage_from_text.object == "from the profile's suggestions"
    # The preset's value wins over the suggestion, and so does its selection of wells.
    view.preset_select.value = "weekly"
    _click(view.preset_load_button)
    assert coverage.value == "0.7"
    assert view.coverage_from_text.object == "from the preset weekly"
    assert view.wells_from_text.object == "from the preset weekly"
    # An edit leaves both: the line says the operator's.
    coverage.value = "0.9"
    assert view.coverage_from_text.object == "typed on this page"
    view.select_input.value = "B2"
    assert view.wells_from_text.object == "chosen on this page"


def test_the_autofocus_placeholder_has_no_quotes_and_neither_has_any_string_default(
    make_page: Callable[..., PlatePage],
) -> None:
    # Every tool, so that no field shows a quote the operator would type (finding 13).
    view = PlatePageView(make_page(real=tuple(REAL), stubs=()))
    assert view.tool_fields["scan"]["autofocus"].placeholder == "if-engaged"
    quoted = 0
    for (tool, key), default in view._field_defaults.items():
        # `route`'s two algorithm names are Selects: their default is an option's label, not a
        # placeholder (m5 §21, D1), and the label is a plain-text pane of its own.
        if isinstance(view.tool_fields[tool][key], pn.widgets.Select):
            continue
        placeholder = view.tool_fields[tool][key].placeholder
        assert placeholder == plain_default(default), (tool, key)
        if default[:1] in ("'", '"'):
            quoted += 1
            assert placeholder[:1] != default[0], (tool, key)
            assert placeholder[-1:] != default[0], (tool, key)
    assert quoted >= 3, "the tools have string defaults, and this checked them"
    # A number or a literal that is not a string keeps its text.
    assert view.tool_fields["scan-plan"]["coverage"].placeholder == "1.0"


def test_lay_out_the_fields_says_what_it_waits_for_and_runs_the_tools_handler(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(connect=False)
    view = PlatePageView(page)
    view.show_step("wells")

    def waits() -> tuple[bool, str]:
        return view.layout_button.disabled, view.layout_wait.object

    # The stand is closed: the controller's reason for every tool.
    assert waits() == (True, NOT_CONNECTED)
    page.connect()
    assert page.join(BOUND_S)
    view.tick()
    # Connected, and nothing named the plate: the placeholder's wait, the screen's words.
    assert waits() == (True, PLATE_NOT_CHOSEN)
    page.choose_plate("96-well")
    view.refresh()
    assert waits() == (True, REGISTER_FIRST)
    _seed_plate(run_doc)
    view.refresh()
    assert waits() == (True, SELECT_WELLS)
    # Typed as the operator types: the selection is the page's, and the wait goes.
    view.select_input.value = "B2,B11"
    coverage = view.tool_fields["scan-plan"]["coverage"]
    coverage.value = "0.4"
    assert waits() == (False, "")
    assert view.layout_wait.visible is False
    # The command under the button is the call it makes, read back as a shell reads it.
    words = _words(view.layout_command.object)
    assert words[:3] == ["smc", "run", "scan-plan"]
    pairs = [w for i, w in enumerate(words) if i and words[i - 1] == "--param"]
    assert pairs == ["wells=B2,B11", "coverage=0.4"]
    assert view.layout_card.visible is True
    assert view.layout_card.collapsed is True
    # The click is the tool's own *Run*: its pairs, and the plan it wrote.
    _click(view.layout_button)
    assert page.join(BOUND_S)
    view.tick()
    assert page.status().outcome is not None
    assert page.status().outcome.startswith("Field layout done in ")
    doc = RunDocument.load(run_doc)
    record = doc.provider("scan-plan")
    assert record is not None
    assert record.params["coverage"] == 0.4
    plan = ScanPlanResult.model_validate(record.result)
    assert set(plan.wells) == {"B2", "B11"}
    # Nothing runs now, and a second click is allowed: the button is enabled again.
    assert view.layout_button.disabled is False


def test_a_disabled_lay_out_or_start_is_refused_by_the_controller(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # FM-169: a click on a disabled button reaches the handler, and the controller refuses.
    closed = make_page(connect=False)
    closed_view = PlatePageView(closed)
    assert closed_view.layout_button.disabled is True
    assert closed_view.scan_button.disabled is True
    # A selection first: the page fills the wells before the controller sees the stand.
    closed_view.select_input.value = "B2"
    _click(closed_view.layout_button)
    assert closed.status().outcome == f"scan-plan: {NOT_CONNECTED}"
    _click(closed_view.scan_button)
    assert closed.status().outcome == f"scan: {NOT_CONNECTED}"
    assert closed.status().running is None
    assert not run_doc.exists()

    # Connected, no selection, nothing registered: a Lay out that the page cannot fill.
    connected = make_page()
    view = PlatePageView(connected)
    assert view.layout_button.disabled is True
    _click(view.layout_button)
    assert view.message.object == "select at least one well first"
    assert connected.status().running is None
    # With wells selected but no registered plate, the tool refuses and nothing is written.
    view.select_input.value = "B2"
    assert view.layout_button.disabled is True
    _click(view.layout_button)
    outcome = connected.status().outcome
    assert outcome is not None
    assert outcome.startswith("scan-plan: ")
    assert "plate" in outcome
    # Start the scan with no plan: the same.
    assert view.scan_button.disabled is True
    _click(view.scan_button)
    outcome = connected.status().outcome
    assert outcome is not None
    assert outcome.startswith("scan: ")
    assert "scan-plan" in outcome
    assert connected.status().running is None
    assert StubScan.ran == 0
    assert not run_doc.exists()

    # A run going: both are refused by the controller as for every Run. Every other wait is
    # clear first (the plate chosen and registered, wells selected, a plan laid out), so that
    # the buttons are disabled by the run and by nothing else.
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    connected.choose_plate("96-well")
    view.refresh()
    assert (view.layout_button.disabled, view.layout_wait.object) == (False, "")
    assert (view.scan_button.disabled, view.scan_wait_text.object) == (False, "")
    before = run_doc.read_bytes()
    connected.run("slow", [])
    assert Slow.started.wait(BOUND_S)
    view.tick()
    assert view.layout_button.disabled is True
    assert view.scan_button.disabled is True
    assert view.layout_wait.object == busy_note("slow", live=False)
    assert view.scan_wait_text.object == busy_note("slow", live=False)
    _click(view.scan_button)
    assert view.message.object == "slow is running"
    _click(view.layout_button)
    assert view.message.object == "slow is running"
    assert StubScan.ran == 0
    Slow.release.set()
    assert connected.join(BOUND_S)
    assert plan.wells == ("B11", "B2", "A1")
    assert (
        run_doc.read_bytes() != before
    )  # the slow tool's own record, and nothing else
    doc = RunDocument.load(run_doc)
    assert doc.provider("scan") is None


def test_laying_out_two_wells_draws_the_fields_the_time_and_the_assumed_lines(
    page: PlatePage, run_doc: Path
) -> None:
    view = PlatePageView(page)
    view.show_step("wells")
    _seed_plate(run_doc)
    view.select_input.value = "B2,B11"
    view.tool_fields["scan-plan"]["coverage"].value = "0.4"
    view.refresh()
    assert view.wells_known_block.object == "\n".join(
        (
            f"Objective: {TEN_X}, in place",
            "Fields: not laid out yet",
        )
    )
    _click(view.layout_button)
    assert page.join(BOUND_S)
    view.tick()
    doc = RunDocument.load(run_doc)
    record = doc.provider("scan-plan")
    assert record is not None
    plan = ScanPlanResult.model_validate(record.result)
    # The map draws the plan's fields, and none is imaged yet.
    assert len(view.fields_source.data["x"]) == len(plan.fields) > 0
    assert view.imaged_source.data["x"] == []
    lines = view.wells_known_block.object.split("\n")
    assert lines[:3] == [
        f"Objective: {TEN_X}, in place",
        f"Fields: {len(plan.fields)} in 2 wells",
        # No timing was measured on this page: an unknown, never `0 s` (FM-170).
        "Time: not known (no timing measured yet)",
    ]
    # The plan card's own assumptions, one line each, after the time.
    card = page.view().cards["scan-plan"]
    assert card.assumed
    assert lines[3:] == [f"assumed: {text}" for text in card.assumed]
    assert view.wells_note.visible is False
    # The step bar says the same count.
    assert view.step_summaries["wells"].object == f"2 wells, {len(plan.fields)} fields"


def test_a_plan_with_an_estimate_says_the_time_and_the_singular(
    page: PlatePage, run_doc: Path
) -> None:
    view = PlatePageView(page)
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view.refresh()
    assert view.wells_known_block.object.split("\n")[:3] == [
        f"Objective: {TEN_X}, in place",
        "Fields: 12 in 3 wells",
        "Time: about 42 s",
    ]


LOCKED_EACH_WELL = "with the autofocus locked again in each well"


def _time_line(view: PlatePageView) -> str:
    return view.wells_known_block.object.split("\n")[2]


def test_typing_the_autofocus_mode_changes_the_time_line_without_a_refresh(
    page: PlatePage, run_doc: Path
) -> None:
    # #549: the plan holds the time with the autofocus used and with it not used, and the
    # line follows the `autofocus` field, which the plan cannot know: no `scan-plan` run,
    # no refresh, only the field changing.
    view = PlatePageView(page)
    _seed_plate(run_doc)
    _seed_plan(
        run_doc,
        _scan_plan_result(estimate_s=90.4, estimate_without_autofocus_s=88.4),
    )
    view.show_step("wells")
    view.refresh()
    field = view.tool_fields["scan"]["autofocus"]
    assert field.value == ""
    both = (
        f"Time: about 1 min 30 s, {LOCKED_EACH_WELL}; "
        "about 1 min 28 s if it is off at the start"
    )
    assert _time_line(view) == both
    field.value = "off"
    assert _time_line(view) == "Time: about 1 min 28 s, with the autofocus not used"
    field.value = "required"
    assert _time_line(view) == f"Time: about 1 min 30 s, {LOCKED_EACH_WELL}"
    field.value = ""
    assert _time_line(view) == both
    # The rest of the block did not move with it: only the Time line is the field's.
    assert view.wells_known_block.object.split("\n")[:2] == [
        f"Objective: {TEN_X}, in place",
        "Fields: 12 in 3 wells",
    ]


def test_a_preset_load_leaves_the_time_line_to_the_refresh_that_ends_it(
    page: PlatePage, run_doc: Path
) -> None:
    # `_on_field_changed` returns while a load fills the fields, and the load's own
    # `refresh()` draws the block once at its end: no redraw per field (m5 §17.10.3).
    view = PlatePageView(page)
    _seed_plate(run_doc)
    _seed_plan(
        run_doc,
        _scan_plan_result(estimate_s=90.4, estimate_without_autofocus_s=88.4),
    )
    view.refresh()
    before = _time_line(view)
    view._filling = True
    try:
        view.tool_fields["scan"]["autofocus"].value = "off"
        assert _time_line(view) == before
    finally:
        view._filling = False
    view.refresh()
    assert _time_line(view) == "Time: about 1 min 28 s, with the autofocus not used"


def test_a_page_without_the_scan_tool_reads_the_time_line_as_if_engaged(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(stubs=(Slow,))
    view = PlatePageView(page)
    assert "scan" not in view.tool_fields
    _seed_plate(run_doc)
    _seed_plan(
        run_doc,
        _scan_plan_result(estimate_s=90.4, estimate_without_autofocus_s=88.4),
    )
    view.refresh()
    assert _time_line(view) == (
        f"Time: about 1 min 30 s, {LOCKED_EACH_WELL}; "
        "about 1 min 28 s if it is off at the start"
    )


def test_a_selection_changed_after_the_plan_is_said_on_both_screens(
    page: PlatePage, run_doc: Path
) -> None:
    view = PlatePageView(page)
    _seed_plate(run_doc)
    _seed_plan(run_doc)  # for B11, B2 and A1
    view.select_input.value = "A1,B2,B11"
    view.refresh()
    assert view.wells_note.visible is False
    assert view.scan_title_text.object == "Scan A1, B2 and B11"
    # The operator selects another well: the plan has not changed, and says whose it is.
    view.select_input.value = "B2"
    assert view.wells_note.visible is True
    assert view.wells_note.object == (
        "The fields laid out are for A1, B2 and B11; the wells selected now are B2. "
        "Lay out the fields again to scan these."
    )
    # The Scan screen names the plan's wells, not the selection's: it is what `scan` does.
    assert view.scan_title_text.object == "Scan A1, B2 and B11"
    view.select_input.value = ""
    assert view.wells_note.object == (
        "The fields laid out are for A1, B2 and B11; no well is selected now."
    )
    view.select_input.value = "B11,A1,B2"
    assert view.wells_note.visible is False


def test_a_stale_plan_is_said_on_the_wells_screen_with_the_checklists_reason(
    page: PlatePage, run_doc: Path
) -> None:
    # FM-226: the tool's section carried the card and its stale mark; the screen says why.
    view = PlatePageView(page)
    _seed_plate(run_doc)
    _seed(
        run_doc,
        "scan-plan",
        _scan_plan_result(),
        minute=1,
        reads={"plate": ReadRecord(plugin="plate-registration", attempt="a0")},
    )
    # The plate was registered again after the plan read it.
    _seed(
        run_doc,
        "plate-registration",
        _plate_result(),
        minute=3,
        params={"plate": "96-well"},
    )
    view.refresh()
    assert view.wells_known_block.object.split("\n")[1] == (
        "Fields: out of date (scan-plan read its inputs from an earlier run; run it again)"
    )
    # Nothing is drawn as the plan's, nor claimed: no estimate, no assumption.
    assert "Time:" not in view.wells_known_block.object
    assert view.fields_source.data["x"] == []
    # And the Scan screen waits for the fields to be laid out again.
    assert view.scan_button.disabled is True
    assert view.scan_wait_text.object == LAY_OUT_FIRST


# --- the Scan screen ------------------------------------------------------------------------


def test_the_scan_screens_title_names_the_plans_wells_and_its_lead_the_fields(
    page: PlatePage, run_doc: Path
) -> None:
    view = PlatePageView(page)
    # No plan and no selection: the static title and lead.
    assert view.scan_title_text.object == SCREEN_TITLES["scan"]
    assert view.scan_lead_text.object == SCREEN_LEADS["scan"]
    # A selection and no plan: the selection's wells, in plate order.
    view.select_input.value = "B11,B2"
    assert view.scan_title_text.object == "Scan B2 and B11"
    assert view.scan_lead_text.object == SCREEN_LEADS["scan"]
    # A plan: its wells in plate order (the demo visits B11 first), and its fields.
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view.refresh()
    assert view.scan_title_text.object == "Scan A1, B2 and B11"
    assert view.scan_lead_text.object == (
        f"12 fields at {TEN_X}. STOP, at the top right, stops the scan."
    )
    # Twelve wells are counted.
    twelve = tuple(f"{row}{col}" for row in "AB" for col in range(1, 7))
    _seed(run_doc, "scan-plan", _scan_plan_result(twelve), minute=4)
    view.refresh()
    assert view.scan_title_text.object == "Scan 12 wells"


def test_the_scan_lead_says_a_move_in_flight_finishes_first_on_a_stand_that_refuses_a_stop(
    make_page: Callable[..., PlatePage],
) -> None:
    profile = Profile.model_validate(
        {
            "microscope": {"name": "demo"},
            "safety": {"stop_refused_by": ["xy_stage"]},
        }
    )
    view = PlatePageView(make_page(profile=profile))
    assert view.scan_lead_text.object == (
        f"{SCREEN_LEADS['scan']} A move already sent finishes first on this stand."
    )


def test_the_scan_lead_says_where_a_cut_move_ends_on_a_stand_that_cuts_its_moves(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    both = Profile.model_validate(
        {
            "microscope": {"name": "demo"},
            "safety": {
                "stop_refused_by": ["xy_stage", "focus"],
                "max_segment_um": 5000.0,
                "max_z_segment_um": 100.0,
            },
        }
    )
    first = f"{SCREEN_LEADS['scan']} A move already sent finishes first on this stand"
    cut = "; a long one ends at the end of its current segment"
    view = PlatePageView(make_page(profile=both))
    assert (
        view.scan_lead_text.object
        == f"{first}{cut} (at most 5000 µm in XY, 100 µm in Z)."
    )
    # The stand closed: the lead is the profile's words, drawn from the status all the same.
    closed = PlatePageView(make_page(profile=both, connect=False))
    assert closed.scan_lead_text.object == (
        f"{first}{cut} (at most 5000 µm in XY, 100 µm in Z)."
    )
    # One key alone: only that axis is named; a Z move of a stand that refuses it and
    # does not cut it is still the first half's.
    xy_only = Profile.model_validate(
        {
            "microscope": {"name": "demo"},
            "safety": {
                "stop_refused_by": ["xy_stage", "focus"],
                "max_segment_um": 5000.0,
            },
        }
    )
    assert PlatePageView(make_page(profile=xy_only)).scan_lead_text.object == (
        f"{first}{cut} (at most 5000 µm in XY)."
    )
    # With a plan, last, since the run document is shared by every page above: the state
    # the operator reads when pressing *Start the scan*, the fields and the objective
    # first and then the same sentence, drawn again by the redraw a run's end makes.
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view.refresh()
    assert view.scan_lead_text.object == (
        f"12 fields at {TEN_X}. {first}{cut} (at most 5000 µm in XY, 100 µm in Z)."
    )


def test_start_the_scan_waits_for_the_plan_and_says_so(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(connect=False)
    view = PlatePageView(page)
    view.show_step("scan")
    assert (view.scan_button.disabled, view.scan_wait_text.object) == (
        True,
        NOT_CONNECTED,
    )
    page.connect()
    assert page.join(BOUND_S)
    view.tick()
    # Connected and no plan: the first thing to do, in the screen's own words.
    assert (view.scan_button.disabled, view.scan_wait_text.object) == (
        True,
        LAY_OUT_FIRST,
    )
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view.refresh()
    assert (view.scan_button.disabled, view.scan_wait_text.visible) == (False, False)
    # A run going: what runs and how to end it, in place of a wait.
    page.run("slow", [])
    assert Slow.started.wait(BOUND_S)
    view.tick()
    assert view.scan_button.disabled is True
    assert view.scan_wait_text.object == busy_note("slow", live=False)
    Slow.release.set()
    assert page.join(BOUND_S)
    view.tick()
    assert view.scan_button.disabled is False


def test_a_dry_run_page_says_what_a_scan_leaves_out_and_still_starts_it(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # A dry run walks the fields: it is the mode the page was asked for, and /ui-check serves
    # it so. The note is a note, not a wait (m5 §17.4.4).
    dry = make_page(dry_run=True)
    view = PlatePageView(dry)
    _seed_plate(run_doc, dry_run=True)
    _seed_plan(run_doc, dry_run=True)
    view.refresh()
    assert view.scan_dry_note.object == DRY_RUN_NO_FRAME
    assert view.scan_dry_note.visible is True
    assert view.scan_button.disabled is False
    assert view.scan_wait_text.visible is False
    _click(view.scan_button)
    assert dry.join(BOUND_S)
    assert StubScan.ran == 1
    view.tick()
    assert dry.status().outcome is not None
    assert dry.status().outcome.startswith("Scan done in ")


def test_a_page_that_is_not_a_dry_run_has_no_dry_run_note(page: PlatePage) -> None:
    view = PlatePageView(page)
    assert view.scan_dry_note.visible is False
    assert view.scan_dry_note.object == ""


def _run_a_scan_to(
    page: PlatePage,
    view: PlatePageView,
    clock: Clock,
    *,
    pause_at: int,
) -> None:
    """Start the stub scan on the page, with the clock the test owns, and wait until it reported ``pause_at`` fields."""
    StubScan.pause_at = pause_at
    start = clock.now
    # The first field is reported 4 s after the click, then every 2 s: the start-up of a
    # scan is not its pace (m5 §17.10.1).
    StubScan.before_report = lambda position: setattr(
        clock, "now", start + 2.0 * (position + 1)
    )
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)


def test_the_progress_block_goes_once_the_scan_is_done(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    # Before any scan: no bar, no lines.
    assert view.scan_progress.visible is False
    assert view.scan_progress_text.visible is False
    clock = Clock(100.0)
    with monkeypatch.context() as patch:
        patch.setattr(session_module, "time", clock.namespace())
        _run_a_scan_to(page, view, clock, pause_at=5)
        view.tick()
        # Five of twelve; reports at 4, 6, 8, 10 and 12 s after the click: 2 s a field from the
        # first, so the seven that are left take 14 s, where a rate from the click (12 s for
        # five) would say 16.8 s.
        assert view.scan_progress.visible is True
        assert (view.scan_progress.value, view.scan_progress.max) == (5, 12)
        assert view.scan_progress.active is True
        assert view.scan_progress_text.object == "\n".join(
            (
                "Field 5 of 12",
                "Elapsed 12 s",
                "Left about 14 s (estimated from the fields so far)",
            )
        )
        assert view.scan_button.disabled is True
        assert view.scan_wait_text.object == busy_note("scan", live=False)
        # It ends: 40 s after the click.
        clock.now = 140.0
        StubScan.before_report = lambda position: setattr(clock, "now", 140.0)
        StubScan.release.set()
        _worker(page).join(BOUND_S)
        assert not _worker(page).is_alive()
        view.tick()
        # Once the record is done its result line says it: the bar at its end and ``Field 12
        # of 12`` under ``Scanned: 12 frames`` said it twice (the owner's walk, m5 §17.12 D17).
        assert view.scan_progress.visible is False
        assert view.scan_progress_text.visible is False
        assert view.scanned_block.object.startswith("Scanned: 12 frames, 0 failed")
        clock.now = 500.0
        view.tick()
        assert view.scan_progress.visible is False
    assert page.join(BOUND_S)
    assert view.scan_button.disabled is False


def test_the_scan_screen_says_left_is_not_known_while_the_plan_has_no_timing(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #514 point 1: the Wells screen said `Time: not known` for the plan while the Scan screen
    # drew `Left about 1 s` for the 8 s the stage took between two wells. The same reports as
    # the test above (2 s a field), a plan with no timing: no number, and no `about`.
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(estimate_s=None))
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    clock = Clock(100.0)
    with monkeypatch.context() as patch:
        patch.setattr(session_module, "time", clock.namespace())
        _run_a_scan_to(page, view, clock, pause_at=5)
        view.tick()
        assert view._view is not None
        assert view._view.plan is not None
        assert view._view.plan.estimate_s is None
        assert view.scan_progress_text.object == "\n".join(
            (
                "Field 5 of 12",
                "Elapsed 12 s",
                "Left: not known (no timing measured yet)",
            )
        )
        clock.now = 140.0
        StubScan.before_report = lambda position: setattr(clock, "now", 140.0)
        StubScan.release.set()
        _worker(page).join(BOUND_S)
        assert not _worker(page).is_alive()
    assert page.join(BOUND_S)


def test_the_progress_block_goes_with_the_next_activity_and_is_not_lives(
    page: PlatePage, run_doc: Path
) -> None:
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    # A scan stopped at its third field: its record is not done, so its block stays.
    StubScan.pause_at = 3
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    page.stop()
    StubScan.release.set()
    assert page.join(BOUND_S)
    page.resume()
    view.tick()
    assert view.scan_progress.visible is True
    assert view.scan_progress_text.object.startswith("Field 3 of 12")
    # Another activity starts: its progress is its own, and the block goes (a snap resets it).
    view.on_snap()
    assert page.join(BOUND_S)
    view.tick()
    assert view.scan_progress.visible is False
    assert view.scan_progress_text.visible is False
    # Live reports its own progress (plugin `live`): never the scan's bar.
    view.on_live()
    try:
        status = page.status()
        for _ in range(100):
            if status.progress is not None:
                break
            threading.Event().wait(0.05)
            status = page.status()
        assert status.progress is not None
        assert status.progress.plugin == "live"
        view.tick()
        assert view.scan_progress.visible is False
    finally:
        view.on_live()
        assert page.join(BOUND_S)


def test_the_map_marks_the_first_done_fields_while_the_scan_runs_and_the_record_after(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    centres = [(f.x_um, f.y_um) for f in plan.fields]
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    assert view.imaged_source.data["x"] == []
    clock = Clock(100.0)
    with monkeypatch.context() as patch:
        patch.setattr(session_module, "time", clock.namespace())
        _run_a_scan_to(page, view, clock, pause_at=5)
        view.tick()
        # The plan's first five fields, in the plan's order, each fov_um wide and high: the
        # orange fields stay under them.
        data = view.imaged_source.data
        assert list(zip(data["x"], data["y"], strict=True)) == centres[:5]
        assert data["w"] == [512.0] * 5
        assert data["h"] == [512.0] * 5
        assert len(view.fields_source.data["x"]) == 12
        # A tick that sees the same number draws nothing again (FM-145): a marker put in the
        # source is still there after it, where a redraw would have replaced it.
        marker = {"x": [1.0], "y": [2.0], "w": [3.0], "h": [4.0]}
        view.imaged_source.data = marker
        view.tick()
        assert dict(view.imaged_source.data) == marker
        StubScan.before_report = None
        StubScan.release.set()
        _worker(page).join(BOUND_S)
        assert not _worker(page).is_alive()
        # The end of the run redraws the record: every field has a frame, and each is the
        # field of view wide and high (a rectangle of no size is a layer nobody sees).
        view.tick()
        data = view.imaged_source.data
        assert list(zip(data["x"], data["y"], strict=True)) == centres
        assert data["w"] == [512.0] * 12
        assert data["h"] == [512.0] * 12
    assert page.join(BOUND_S)


def test_a_scan_that_stops_clears_the_map_and_a_new_scan_starts_from_none(
    page: PlatePage, run_doc: Path
) -> None:
    # The map claims only what a usable `scan` holds: a stopped scan's frames are on disk and
    # its checkpoint continues it, but its record is not a result (m5 §17.10.2).
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    _seed_scan(run_doc, plan)
    view = PlatePageView(page)
    view.refresh()
    assert len(view.imaged_source.data["x"]) == 12
    StubScan.pause_at = 3
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    # The previous scan's twelve are gone at once, and three of the new one are drawn.
    assert len(view.imaged_source.data["x"]) == 3
    page.stop()
    StubScan.release.set()
    assert page.join(BOUND_S)
    view.tick()
    doc = RunDocument.load(run_doc)
    stopped = doc.provider("scan")
    assert stopped is not None
    assert stopped.status is StageStatus.stopped
    # The end of the run redraws the record, and a stopped scan holds no result: the layer
    # is empty, and the result line says nothing, rather than three fields or an older twelve.
    assert view.imaged_source.data["x"] == []
    assert view.scanned_block.visible is False
    # A second scan reaches the same three fields: its first tick draws them, though the
    # count is the one the view drew for the first (a count is not what says "already drawn").
    page.resume()
    StubScan.paused = threading.Event()
    StubScan.release = threading.Event()
    # Started through the controller, so that no tick of this view runs between the click
    # and the third report: the first tick it makes is the one that sees `done == 3`.
    page.run("scan", [])
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    assert len(view.imaged_source.data["x"]) == 3
    StubScan.release.set()
    assert page.join(BOUND_S)


def test_a_refresh_during_a_scan_does_not_draw_an_older_scans_fields(
    page: PlatePage, run_doc: Path
) -> None:
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    # An older scan: all twelve fields have a frame.
    _seed_scan(run_doc, plan)
    view = PlatePageView(page)
    view.refresh()
    assert len(view.imaged_source.data["x"]) == 12
    StubScan.pause_at = 4
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    assert len(view.imaged_source.data["x"]) == 4
    # Another tab's redraw, a click on the map or the end of another run: this view's
    # refresh reads the document, whose latest scan is not this one's progress.
    view.refresh()
    assert len(view.imaged_source.data["x"]) == 4
    view.tick()
    assert len(view.imaged_source.data["x"]) == 4
    StubScan.release.set()
    assert page.join(BOUND_S)
    view.tick()
    assert len(view.imaged_source.data["x"]) == 12


def test_a_second_tab_draws_the_same_progress_from_the_shared_status(
    page: PlatePage, run_doc: Path
) -> None:
    # FM-151: the progress, the clock and the imaged fields are the controller's; each tab's
    # view draws them from its own tick, and a tab opened mid-scan draws them at once.
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    first = PlatePageView(page)
    first.show_step("scan")
    StubScan.pause_at = 6
    _click(first.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    second = PlatePageView(page)
    second.show_step("scan")
    first.tick()
    second.tick()
    for view in (first, second):
        assert view.scan_progress.visible is True
        assert (view.scan_progress.value, view.scan_progress.max) == (6, 12)
        assert view.scan_progress_text.object.split("\n")[0] == "Field 6 of 12"
        assert view.scan_progress.active is True
        assert len(view.imaged_source.data["x"]) == 6
        assert view.scan_button.disabled is True
    assert second.imaged_source.data["x"] == [f.x_um for f in plan.fields[:6]]
    StubScan.release.set()
    assert page.join(BOUND_S)
    first.tick()
    second.tick()
    for view in (first, second):
        # Done: the result line says it, and the block goes in both (m5 §17.12 D17).
        assert view.scan_progress.visible is False
        assert view.scan_progress_text.visible is False
        assert len(view.imaged_source.data["x"]) == 12
        assert (
            view.scanned_block.object.split("\n")[0] == "Scanned: 12 frames, 0 failed"
        )


def test_the_result_line_follows_the_run_document_not_the_progress(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    failed = plan.fields[5].name
    assumption = "the autofocus was left as it was: it is off on this stand"
    _seed_scan(run_doc, plan, failed=(failed,), assumed=(assumption,))
    # A page started after the scan, as after a restart: no progress and no clock, and the
    # result is there all the same, with the card's `assumed` lines and its folder (the scan's
    # own section, which carried them, is the expert view's: FM-226).
    page = make_page()
    view = PlatePageView(page)
    view.show_step("scan")
    assert page.status().progress is None
    assert view.scan_progress.visible is False
    lines = view.scanned_block.object.split("\n")
    assert lines == [
        "Scanned: 11 frames, 1 failed",
        f"assumed: {assumption}",
        f"folder: {run_doc.parent / 'scan'}",
    ]
    assert view.scanned_block.visible is True
    # The frame that failed is not marked imaged; the others are, in the plan's order, each
    # the field of view wide and high.
    data = view.imaged_source.data
    assert len(data["x"]) == 11
    assert data["w"] == [512.0] * 11
    assert data["h"] == [512.0] * 11
    assert (plan.fields[5].x_um, plan.fields[5].y_um) not in list(
        zip(data["x"], data["y"], strict=True)
    )


def test_a_dry_runs_result_line_says_no_frame_was_taken(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    dry = make_page(dry_run=True)
    view = PlatePageView(dry)
    _seed_plate(run_doc, dry_run=True)
    plan = _seed_plan(run_doc, dry_run=True)
    walked = "dry run: 12 fields walked, no frame taken"
    _seed(
        run_doc,
        "scan",
        _scan_result(plan, assumed=(walked,)).model_copy(update={"frames": ()}),
        minute=2,
        dry_run=True,
        reads={"scan-plan": ReadRecord(plugin="scan-plan", attempt="a1")},
    )
    view.refresh()
    # The result line, then what the run assumed (it says what it left out), then the folder.
    assert view.scanned_block.object.split("\n")[:2] == [
        "Scanned in a dry run: no frame was taken",
        f"assumed: {walked}",
    ]
    assert view.imaged_source.data["x"] == []


def test_the_scan_screen_says_nothing_of_a_result_that_is_not_the_views(
    page: PlatePage, run_doc: Path
) -> None:
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    _seed_scan(run_doc, plan)
    view = PlatePageView(page)
    view.refresh()
    assert view.scanned_block.visible is True
    # The fields were laid out again (a4): the scan read the first attempt, so it is of an
    # earlier plan, and says nothing.
    _seed(run_doc, "scan-plan", plan, minute=4)
    view.refresh()
    assert view.scanned_block.visible is False
    assert view.scanned_block.object == ""


def test_the_tick_draws_the_new_screens_without_reading_the_view(
    page: PlatePage, run_doc: Path
) -> None:
    # FM-145: a tick reads the stand once, never the run document.
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    reads: list[int] = []
    original = page.view

    def counting() -> Any:
        reads.append(1)
        return original()

    page.view = counting  # type: ignore[method-assign]
    try:
        for _ in range(3):
            view.tick()
    finally:
        del page.view
    assert reads == []


def test_every_command_card_of_the_new_buttons_carries_the_windows_note(
    page: PlatePage, run_doc: Path
) -> None:
    # FM-175: a page served on Windows says its commands are quoted for a POSIX shell, under
    # each *Command* of a button that replaced a tool's section (FM-226).
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.select_input.value = "B2"
    view._windows = True
    view.refresh()
    note = posix_quoting_note(True)
    assert note
    for card, command, quoted in (
        (view.layout_card, view.layout_command, view.layout_command_note),
        (view.scan_card, view.scan_command, view.scan_command_note),
    ):
        assert card.title == "Command"
        assert card.collapsed is True
        assert card.visible is True
        assert command.object.startswith("smc run ")
        assert quoted.object == note
        assert quoted.visible is True
        assert quoted in card.objects
    assert _words(view.scan_command.object)[:3] == ["smc", "run", "scan"]
    # Not a Windows page: no note, and no height for it.
    view._windows = False
    view.refresh()
    assert view.layout_command_note.visible is False
    assert view.scan_command_note.visible is False


def test_a_typed_field_is_in_both_commands_and_a_selection_the_page_refuses_draws_none(
    page: PlatePage, run_doc: Path
) -> None:
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.refresh()
    # No wells selected: no command for *Lay out the fields*, and the card is hidden.
    assert view.layout_command.object == ""
    assert view.layout_card.visible is False
    # *Start the scan* has its command whatever the selection is.
    assert view.scan_card.visible is True
    view.tool_fields["scan"]["autofocus"].value = "off"
    words = _words(view.scan_command.object)
    assert words[-2:] == ["--param", "autofocus=off"]
    view.select_input.value = "B2,B11"
    view.tool_fields["scan-plan"]["coverage"].value = "0.4"
    words = _words(view.layout_command.object)
    assert words[-4:] == ["--param", "wells=B2,B11", "--param", "coverage=0.4"]
    assert view.layout_card.visible is True


def test_every_handler_the_new_buttons_register_is_guarded(page: PlatePage) -> None:
    # FM-171: a handler runs under the document lock and never raises into Panel. The guard
    # test of test_plate_page.py walks the layout and `screens`; the new buttons are walked
    # here by name too, so that a button added without `_handler` is found by this module.
    view = PlatePageView(page)
    for button in (view.layout_button, view.scan_button):
        registered = [
            watcher.fn
            for by_name in button.param.watchers.values()
            for watchers in by_name.values()
            for watcher in watchers
        ]
        # Panel registers watchers of its own on the same widget: ours are the functions of
        # the page's module, which `functools.wraps` leaves a `__wrapped__` on.
        ours = [
            fn
            for fn in registered
            if getattr(fn, "__module__", "") == plate_page.__name__
        ]
        assert ours, button.label
        assert [fn for fn in ours if not hasattr(fn, "__wrapped__")] == [], button.label


HOSTILE = '<img src=x onerror="alert(1)"> **bold** [x](javascript:y) &amp;'


def test_every_text_pane_of_the_wells_and_scan_screens_is_plain_text_whatever_the_stand_says(
    page: PlatePage,
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    browser_text: Callable[[Any], str],
) -> None:
    # FM-139. Free text reaches these screens from the stand (the turret's label), from a plan
    # (its objective and its assumptions) and from a scan (its assumptions): it is shown as it
    # is, never as markup, or a label of `<img onerror=...>` runs on the stand PC.
    _seed_plate(run_doc)
    plan = _scan_plan_result().model_copy(
        update={"objective": HOSTILE, "assumed": (HOSTILE,)}
    )
    _seed(run_doc, "scan-plan", plan, minute=1)
    _seed(
        run_doc,
        "scan",
        _scan_result(plan, assumed=(HOSTILE,)),
        minute=2,
        reads={"scan-plan": ReadRecord(plugin="scan-plan", attempt="a1")},
    )
    real_status = page.status
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real_status(), objective=HOSTILE)
    )
    view = PlatePageView(page)
    view.select_input.value = "B2,B11"
    view.refresh()
    view.tick()
    # Said as it was given, in each of the places that hold a stand's or a result's words.
    assert (
        view.wells_known_block.object.split("\n")[0]
        == f"Objective: {HOSTILE}, in place"
    )
    assert f"assumed: {HOSTILE}" in view.wells_known_block.object.split("\n")
    assert view.scan_lead_text.object.startswith(f"12 fields at {HOSTILE}. ")
    assert f"assumed: {HOSTILE}" in view.scanned_block.object.split("\n")
    # And every text pane of both screens is the page's escaping text pane, counted together
    # so that a pane that becomes Markdown, or a bare `Str`, is a different count and not a pass.
    shown: list[Any] = []
    for step in ("wells", "scan"):
        view.show_step(step)
        objects = _objects(list(view.step_panel.objects))
        # A card draws its title as an HTML pane of its own, from a constant of the page's.
        titles = {f"<h3>{o.title}</h3>" for o in objects if isinstance(o, pn.Card)}
        shown += [
            o
            for o in objects
            if isinstance(o, pn.pane.PaneBase)
            and not (type(o) is pn.pane.HTML and o.object in titles)
        ]
    assert len(shown) > 14
    assert [type(o).__name__ for o in shown if type(o) is not TextPane] == []
    # What the browser is sent for each is one `pre` holding the pane's own text (FM-271).
    for pane in shown:
        assert browser_text(pane) == (pane.object or " ")


def test_the_imaged_layer_is_a_green_rect_over_the_fields_under_the_route_and_not_hoverable(
    page: PlatePage,
) -> None:
    view = PlatePageView(page)

    def layer() -> Any:
        renderers = view.figure.renderers
        imaged = [r for r in renderers if r.data_source is view.imaged_source]
        fields = [r for r in renderers if r.data_source is view.fields_source]
        route = [
            r
            for r in renderers
            if r.data_source is view.route_source and isinstance(r.glyph, Line)
        ]
        assert len(imaged) == len(fields) == len(route) == 1
        assert isinstance(imaged[0].glyph, Rect)
        assert imaged[0] not in view.hover.renderers
        # The green is over the plan's orange, and the route over both.
        assert (
            renderers.index(fields[0])
            < renderers.index(imaged[0])
            < renderers.index(route[0])
        )
        return imaged[0].glyph, fields[0].glyph

    for _plate in ("96-well", "384-well"):
        # A plate with square wells swaps the wells' renderer: the layer stays where it was.
        view.plate_select.value = _plate
        green, orange = layer()
        assert green.fill_color == green.line_color == "#2ca02c"
        assert green.fill_color != orange.fill_color
        # Visible over the orange: not clear, and more opaque than the plan's fields.
        assert 0.0 < orange.fill_alpha < green.fill_alpha < 1.0
        assert view.hover.renderers == [view.wells_renderer, view.route_points]


def test_a_dry_run_scan_marks_no_field_while_it_runs(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # A dry run walks the fields and takes no frame, and says so (the note, the result line):
    # a green field is a field with a frame, so the layer does not grow with the progress while
    # the bar does. The stub takes frames, a real dry-run scan does not; only the layer while
    # it runs is asserted here (m5 §17.10.2).
    dry = make_page(dry_run=True)
    view = PlatePageView(dry)
    _seed_plate(run_doc, dry_run=True)
    _seed_plan(run_doc, dry_run=True)
    view.refresh()
    StubScan.pause_at = 5
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    assert (view.scan_progress.value, view.scan_progress.max) == (5, 12)
    assert view.imaged_source.data["x"] == []
    StubScan.release.set()
    assert dry.join(BOUND_S)


_PLAN = PlanLayer(
    count=4,
    wells=1,
    fov_um=(100.0, 80.0),
    fields=((0.0, 0.0), (100.0, 0.0), (200.0, 0.0), (300.0, 0.0)),
    field_shape=FieldShape(width_um=110.0, height_um=90.0, angle_deg=2.0),
)


def _scan_status(
    page: PlatePage,
    *,
    running: str | None = "scan",
    done: int | None = None,
    plugin: str = "scan",
    dry_run: bool = False,
) -> Any:
    progress = None if done is None else Progress(plugin, done, 4, "B2_0000")
    return dataclasses.replace(
        page.status(), running=running, progress=progress, dry_run=dry_run
    )


def test_progress_imaged_is_none_while_no_scan_runs(page: PlatePage) -> None:
    # The drawing's own layer (the record's frames) stands while no scan runs (§30.8 D17).
    assert progress_imaged(_PLAN, _scan_status(page, running=None, done=2)) is None
    assert progress_imaged(_PLAN, _scan_status(page, running="live", done=2)) is None
    assert progress_imaged(None, _scan_status(page, running=None)) is None


def test_progress_imaged_is_the_plans_first_done_fields_and_none_in_a_dry_run(
    page: PlatePage,
) -> None:
    fields = progress_imaged(_PLAN, _scan_status(page, done=3))
    assert fields is not None
    assert [(f.x_um, f.y_um) for f in fields] == [
        (0.0, 0.0),
        (100.0, 0.0),
        (200.0, 0.0),
    ]
    # The plan's camera, and no frame: a field drawn from the progress has none yet.
    assert {f.shape for f in fields} == {_PLAN.field_shape}
    assert {f.frame for f in fields} == {None}
    # Bounded by the plan, and a negative done is none.
    assert len(progress_imaged(_PLAN, _scan_status(page, done=9)) or ()) == 4
    assert progress_imaged(_PLAN, _scan_status(page, done=-1)) == ()
    # A dry run takes no frame, before the first report nothing, another plugin's nothing.
    assert progress_imaged(_PLAN, _scan_status(page, done=3, dry_run=True)) == ()
    assert progress_imaged(_PLAN, _scan_status(page, done=None)) == ()
    assert progress_imaged(_PLAN, _scan_status(page, done=3, plugin="timing")) == ()
    # A plan without a camera's rectangle draws the plan's box, unturned.
    bare = dataclasses.replace(_PLAN, field_shape=None)
    shapes = {f.shape for f in progress_imaged(bare, _scan_status(page, done=1)) or ()}
    assert shapes == {FieldShape(width_um=100.0, height_um=80.0, angle_deg=0.0)}


def test_progress_imaged_marks_nothing_for_a_plan_whose_fields_are_not_drawn(
    page: PlatePage,
) -> None:
    # Past MAP_FIELDS_UP_TO the plan holds no fields (FM-140): nothing is marked.
    undrawn = dataclasses.replace(_PLAN, count=6000, fields=())
    assert progress_imaged(undrawn, _scan_status(page, done=3000)) == ()
    assert progress_imaged(None, _scan_status(page, done=3)) == ()


def test_progress_field_is_the_centre_of_the_last_field_the_scan_reported(
    page: PlatePage,
) -> None:
    # The well being imaged, which the stage's read is one or two ticks late to say (§30.9 D25).
    assert progress_field(_PLAN, _scan_status(page, done=1)) == (0.0, 0.0)
    assert progress_field(_PLAN, _scan_status(page, done=3)) == (200.0, 0.0)
    # Bounded by the plan: a done past the last field is the last field.
    assert progress_field(_PLAN, _scan_status(page, done=9)) == (300.0, 0.0)


def test_progress_field_is_none_where_the_scan_has_reported_no_field_of_the_plan(
    page: PlatePage,
) -> None:
    # None means "keep to the stage's read": before the first field, no scan, a dry run (it
    # takes no frame and reports nothing true), another plugin's report, a plan with no
    # field drawn (FM-140) or no plan at all.
    assert progress_field(_PLAN, _scan_status(page, done=0)) is None
    assert progress_field(_PLAN, _scan_status(page, done=-1)) is None
    assert progress_field(_PLAN, _scan_status(page, done=None)) is None
    assert progress_field(_PLAN, _scan_status(page, running=None, done=2)) is None
    assert progress_field(_PLAN, _scan_status(page, running="live", done=2)) is None
    assert progress_field(_PLAN, _scan_status(page, done=3, dry_run=True)) is None
    assert progress_field(_PLAN, _scan_status(page, done=3, plugin="timing")) is None
    undrawn = dataclasses.replace(_PLAN, count=6000, fields=())
    assert progress_field(undrawn, _scan_status(page, done=3000)) is None
    assert progress_field(None, _scan_status(page, done=3)) is None


def test_the_bar_never_holds_a_value_above_its_maximum_nor_a_maximum_below_one(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Panel refuses a `value` above the `max` it holds at that moment, and not a `max` below
    # the `value` it holds: a shorter scan after a longer one, a total of 0, a report with no
    # total and a done above the total are all drawn as a bar that holds.
    view = PlatePageView(page)
    real_status = page.status
    for done, total, expected in (
        (50, 72, (50, 72)),
        (
            6,
            3,
            (3, 3),
        ),  # `max` shrinks below the value the bar held, then `value` follows
        (0, 0, (0, 1)),
        (4, None, (4, 4)),
        (-1, 12, (0, 12)),
    ):
        progress = Progress("scan", done, total, "B2_0000")
        monkeypatch.setattr(
            page,
            "status",
            lambda progress=progress: dataclasses.replace(
                real_status(), progress=progress
            ),
        )
        view.tick()
        assert (view.scan_progress.value, view.scan_progress.max) == expected, (
            done,
            total,
        )
        assert view.scan_progress.visible is True


def test_a_second_scan_that_starts_before_the_view_redrew_is_drawn_from_its_own_count(
    page: PlatePage, run_doc: Path
) -> None:
    # The view saw five fields of the first run; that run ended and a second began between two
    # ticks, so no end-of-run redraw separated them: the second's two fields replace the five
    # (m5 §17.10.2: a `done` lower than what the view drew is a new run).
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    view = PlatePageView(page)
    StubScan.pause_at = 5
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    assert len(view.imaged_source.data["x"]) == 5
    StubScan.release.set()
    assert page.join(BOUND_S)
    StubScan.paused = threading.Event()
    StubScan.release = threading.Event()
    StubScan.pause_at = 2
    # Through the controller and with no tick of this view in between.
    page.run("scan", [])
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    data = view.imaged_source.data
    assert list(zip(data["x"], data["y"], strict=True)) == [
        (f.x_um, f.y_um) for f in plan.fields[:2]
    ]
    StubScan.release.set()
    assert page.join(BOUND_S)


# --- the whole path, on the demo's sample (the issue's second criterion) ---------------------

DEMO_SAMPLE = Path(__file__).resolve().parents[2] / "profiles" / "demo-sample.toml"


@pytest.mark.demo
def test_two_wells_laid_out_and_scanned_from_these_screens_alone(
    mm_available: bool, tmp_path: Path
) -> None:
    # `demo-sample` served without --dry-run: its stage is simulated, and the scan takes real
    # frames of the synthetic plate. Every step is a click on a button of the screens, in the
    # order a newcomer takes them; none runs a tool's own section.
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    run_doc = tmp_path / "run.json"
    page = PlatePage.closed(Profile.load(DEMO_SAMPLE), run_doc)
    try:
        view = PlatePageView(page)
        # 1. Connect: the strip's own button.
        _click(view.connect_button)
        assert page.join(60.0), "connect did not end"
        assert page.connected, page.status().outcome
        view.tick()
        # 2. Plate: *Register the plate*, from the sample's references.
        view.show_step("plate")
        assert view.register_button.disabled is False, view.register_wait.object
        _click(view.register_button)
        assert page.join(60.0), "plate-registration did not end"
        view.tick()
        assert view.step_buttons["plate"].label == "2. Plate ✓"
        # 3. Wells: two wells typed, the profile's coverage in the field, *Lay out the fields*.
        view.show_step("wells")
        view.select_input.value = "B2,B11"
        assert view.tool_fields["scan-plan"]["coverage"].value == "0.4"
        assert view.coverage_from_text.object == "from the profile's suggestions"
        assert view.layout_button.disabled is False, view.layout_wait.object
        _click(view.layout_button)
        assert page.join(60.0), "scan-plan did not end"
        view.tick()
        lines = view.wells_known_block.object.split("\n")
        assert lines[1] == "Fields: 72 in 2 wells"
        assert len(view.fields_source.data["x"]) == 72
        assert view.imaged_source.data["x"] == []
        # 4. Scan: the title and lead name the plan, *Start the scan* runs it.
        view.show_step("scan")
        assert view.scan_title_text.object == "Scan B2 and B11"
        assert view.scan_lead_text.object.startswith("72 fields at ")
        assert view.scan_dry_note.visible is False
        assert view.scan_button.disabled is False, view.scan_wait_text.object
        _click(view.scan_button)
        assert page.join(120.0), "scan did not end"
        view.tick()
        outcome = page.status().outcome
        assert outcome is not None
        assert outcome.startswith("Scan done in "), outcome
        assert (
            view.scanned_block.object.split("\n")[0] == "Scanned: 72 frames, 0 failed"
        )
        assert len(view.imaged_source.data["x"]) == 72
        # Done: the result line says it, and the progress block is gone (m5 §17.12 D17).
        assert view.scan_progress.visible is False
        # Nothing of a tool's own section was needed, and the run document says so: the
        # plan and the scan are there, laid out and made by these screens' buttons.
        doc = RunDocument.load(run_doc)
        assert {
            slot for slot in ("plate", "scan-plan", "scan") if doc.provider(slot)
        } == {
            "plate",
            "scan-plan",
            "scan",
        }
    finally:
        page.close()
        page.release()


# --- round 2: the fields in plain words, a raise that costs nothing (m5 §17.12, #475) ---


def test_each_of_the_two_fields_has_its_words_above_it_and_a_tuple_default_has_no_repr(
    make_page: Callable[..., PlatePage],
) -> None:
    from smc.ui.guide import AUTOFOCUS_WORDS, COVERAGE_WORDS

    view = PlatePageView(make_page(real=tuple(REAL), stubs=()))
    assert view.coverage_words.object == COVERAGE_WORDS
    assert view.autofocus_words.object == AUTOFOCUS_WORDS
    # `coverage` and `autofocus` are the tools' own names, said once in words, plain text.
    assert "0.4 is 40 %" in view.coverage_words.object
    assert "if-engaged" in view.autofocus_words.object
    shown = view.screens["wells"]
    assert (
        shown.index(view.coverage_words)
        == shown.index(view.tool_fields["scan-plan"]["coverage"]) - 1
    )
    assert (
        shown.index(view.autofocus_words)
        == shown.index(view.tool_fields["scan"]["autofocus"]) - 1
    )
    # No field of any tool shows a tuple's repr as its default (`('single',)`, #446's Report).
    for tool, key in view._field_defaults:
        if isinstance(view.tool_fields[tool][key], pn.widgets.Select):
            continue  # a Select has options, not a placeholder (m5 §21, D1)
        placeholder = view.tool_fields[tool][key].placeholder
        assert not (placeholder.startswith("(") and placeholder.endswith(",)")), (
            tool,
            key,
            placeholder,
        )


def test_a_raise_in_a_screens_draw_does_not_cost_the_strip(
    page: PlatePage,
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # `tick()` drew the Wells and Scan screens before the strip's text, the buttons and STOP: a
    # raise there left a page with a strip that said nothing (#470's develop item). Each draw is
    # guarded: logged with its traceback, and the tick goes on.
    view = PlatePageView(page)
    view.tick()
    good = view.status_text.object
    assert good != ""

    def broken(status: Any) -> None:
        raise ValueError("a bug in this screen's draw")

    monkeypatch.setattr(view, "_draw_wells_screen", broken)
    monkeypatch.setattr(view, "_draw_scan_screen", broken)
    view.status_text.object = ""
    view.stop_button.disabled = True
    with caplog.at_level("ERROR", logger="smc.ui"):
        view.tick()

    assert view.status_text.object == good
    assert view.stop_button.disabled is False
    assert [r.exc_info is not None for r in records_of(caplog, "smc")].count(True) == 2
    # The same through a redraw, which draws both screens too.
    view.refresh()


# --- part B: the Scan screen after a STOP or a failure, Measure the time (m5 §17.12, #470) ----


def _stopped_view(
    page: PlatePage,
    run_doc: Path,
    *,
    resume: bool = True,
    checkpoint_at: int = 4,
    plan: ScanPlanResult | None = None,
) -> PlatePageView:
    """A view on the Scan screen over a scan of twelve fields STOPped at its fifth, with a checkpoint after the fourth.

    ``resume`` clears the halt the STOP left, as the operator's *Resume* does; ``checkpoint_at``
    ``0`` keeps none (a STOP in the scan's first well).
    """
    _seed_plate(run_doc)
    _seed_plan(run_doc, plan)
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    StubScan.checkpoint_at = checkpoint_at
    StubScan.pause_at = 5
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    page.stop()
    StubScan.release.set()
    assert page.join(BOUND_S)
    if resume:
        page.resume()
    view.tick()
    # The next run of the stub waits on fresh events.
    StubScan.paused = threading.Event()
    StubScan.release = threading.Event()
    StubScan.pause_at = 0
    return view


def test_a_stopped_scan_shows_continue_and_start_again_and_hides_start(
    page: PlatePage, run_doc: Path
) -> None:
    view = _stopped_view(page, run_doc)
    assert view.scan_end_text.visible is True
    assert view.scan_end_text.object == "Stopped by STOP at field 5 of 12."
    assert view.scan_button.visible is False
    assert view.scan_wait_text.visible is False
    for button, label in (
        (view.scan_continue_button, "Continue the scan"),
        (view.scan_again_button, "Start again"),
    ):
        assert button.visible is True
        assert button.disabled is False
        assert button.label == label
    assert view.scan_continue_button.button_type == "primary"
    assert view.scan_again_button.button_type != "primary"
    assert view.scan_actions_text.visible is False
    # The stopped scan's block stays (its record is not done) and no result line is drawn.
    assert view.scan_progress.visible is True
    assert view.scanned_block.visible is False
    # The command under it is the one that continues the checkpoint.
    assert "--resume" in _words(view.scan_command.object)


def test_continue_runs_the_scan_with_resume_from_the_view(
    page: PlatePage, run_doc: Path
) -> None:
    view = _stopped_view(page, run_doc)
    StubScan.pause_at = 8
    _click(view.scan_continue_button)
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    # While the continued scan goes, the end it continues is not drawn, nor its actions.
    assert view.scan_end_text.visible is False
    assert view.scan_continue_button.visible is False
    assert view.scan_again_button.visible is False
    assert view.scan_progress.visible is True
    StubScan.release.set()
    assert page.join(BOUND_S)
    assert StubScan.resumed == [None, 4]
    view.tick()
    # Done: the end, the two actions and the progress block go; the result line comes.
    assert view.scan_end_text.visible is False
    assert view.scan_continue_button.visible is False
    assert view.scan_again_button.visible is False
    assert view.scan_button.visible is True
    assert view.scan_progress.visible is False
    assert view.scanned_block.object.startswith("Scanned: 12 frames")


def test_a_continued_scan_counts_and_draws_the_plans_fields_not_the_rests(
    page: PlatePage, run_doc: Path
) -> None:
    # The real scan counts a resumed run over the wells its checkpoint does not hold: without
    # the plan's count added back, the continued scan read `Field 6 of 8` and drew the plan's
    # first six fields, a second STOP said `field 6 of 8`, and Start again's confirm said it
    # dropped 6 fields where it drops 10 (review of #496, FM-172).
    plan = _scan_plan_result()
    centres = [(f.x_um, f.y_um) for f in plan.fields]
    view = _stopped_view(page, run_doc)
    assert view.scan_end_text.object == "Stopped by STOP at field 5 of 12."
    StubScan.counts_the_rest = True
    StubScan.checkpoint_at = 8
    StubScan.pause_at = 10
    _click(view.scan_continue_button)
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    assert StubScan.resumed == [None, 4]
    assert view.scan_progress_text.object.split("\n")[0] == "Field 10 of 12"
    assert (view.scan_progress.value, view.scan_progress.max) == (10, 12)
    # The checkpoint's four fields and the six taken since: the plan's first ten.
    data = view.imaged_source.data
    assert list(zip(data["x"], data["y"], strict=True)) == centres[:10]
    page.stop()
    StubScan.release.set()
    assert page.join(BOUND_S)
    page.resume()
    view.tick()
    assert view.scan_end_text.object == "Stopped by STOP at field 10 of 12."
    _click(view.scan_again_button)
    view.tick()
    assert view.scan_actions_text.object == (
        "Start again drops the 10 fields already taken: press again to drop them."
    )
    # A third leg continues from the checkpoint the second one saved: counted from field 9.
    StubScan.paused = threading.Event()
    StubScan.release = threading.Event()
    StubScan.pause_at = 9
    page.run("scan", [], resume=True)
    assert StubScan.paused.wait(BOUND_S)
    assert page.status().progress == Progress("scan", 9, 12, plan.fields[8].name)
    StubScan.release.set()
    assert page.join(BOUND_S)
    assert StubScan.resumed == [None, 4, 8]
    # A fresh scan of a smaller plan afterwards counts its own fields: the plan count of the
    # continued scan is that run's, never added to the next one's reports.
    _seed(run_doc, "scan-plan", _scan_plan_result(("B11", "B2")), minute=9)
    StubScan.paused = threading.Event()
    StubScan.release = threading.Event()
    StubScan.pause_at = 3
    page.run("scan", [], afresh=True)
    assert StubScan.paused.wait(BOUND_S)
    progress = page.status().progress
    StubScan.release.set()
    assert page.join(BOUND_S)
    assert progress is not None
    assert (progress.done, progress.total) == (3, 8)


def test_a_resumed_scan_counts_only_the_fields_of_the_plans_wells(
    page: PlatePage, run_doc: Path
) -> None:
    """``wells_to_scan`` drops a field of a well the plan does not list; the plan's count must too (m5 §17.12.11)."""
    plan = _scan_plan_result()
    # An edited run document: one more field, of a well that `plan.wells` does not list.
    orphan = plan.fields[-1].model_copy(
        update={"well": "H12", "index": 0, "name": "H12_0000"}
    )
    assert orphan.well not in plan.wells
    edited = plan.model_copy(update={"fields": (*plan.fields, orphan)})
    view = _stopped_view(page, run_doc, plan=edited)
    assert view._view is not None
    assert view._view.scan_end is not None

    # A resume that counts as the real scan does: over the fields of the wells still to scan
    # (8 of the plan's 12, the first well being held by the checkpoint).
    StubScan.counts_the_rest = True
    StubScan.pause_at = 6
    page.run("scan", [], resume=True)
    assert StubScan.paused.wait(BOUND_S)
    progress = page.status().progress
    StubScan.release.set()
    assert page.join(BOUND_S)

    assert StubScan.resumed == [None, 4]
    # The fourth field is the checkpoint's last: the sixth is the second of the second well, over
    # 12 fields, never offset to 13 by the field of a well that is not scanned.
    assert progress == Progress("scan", 6, 12, plan.fields[5].name)


def test_both_actions_wait_for_resume_while_the_stand_is_halted(
    page: PlatePage, run_doc: Path
) -> None:
    view = _stopped_view(page, run_doc, resume=False)
    assert page.status().halted
    assert view.scan_continue_button.disabled is True
    assert view.scan_again_button.disabled is True
    assert view.scan_actions_text.object == (
        "Press Resume (top right) first: the stand is halted."
    )
    # A click that arrives anyway is the controller's refusal, and nothing runs (FM-169).
    before = run_doc.read_bytes()
    _click(view.scan_continue_button)
    _click(view.scan_again_button)
    _click(view.scan_again_button)
    assert run_doc.read_bytes() == before
    assert StubScan.resumed == [None]
    page.resume()
    view.tick()
    assert view.scan_continue_button.disabled is False
    assert view.scan_actions_text.visible is False


def test_a_single_click_on_start_again_drops_nothing(
    page: PlatePage, run_doc: Path
) -> None:
    view = _stopped_view(page, run_doc)
    before = run_doc.read_bytes()
    worker = page.session._worker
    _click(view.scan_again_button)
    view.tick()
    # Nothing ran, nothing was written, and the screen says what the second click drops.
    assert page.session._worker is worker
    assert page.status().running is None
    assert run_doc.read_bytes() == before
    assert StubScan.resumed == [None]
    assert view.scan_actions_text.object == (
        "Start again drops the 5 fields already taken: press again to drop them."
    )
    # A second tab never inherits the arm (D6): its first click arms it there too.
    other = PlatePageView(page)
    other.show_step("scan")
    other.tick()
    assert other.scan_actions_text.visible is False
    _click(other.scan_again_button)
    assert page.status().running is None
    assert run_doc.read_bytes() == before


def test_the_second_click_on_start_again_runs_the_scan_afresh(
    page: PlatePage, run_doc: Path
) -> None:
    view = _stopped_view(page, run_doc)
    _click(view.scan_again_button)
    _click(view.scan_again_button)
    assert page.join(BOUND_S)
    # Afresh: the stub was not handed the checkpoint, and the scan is done.
    assert StubScan.resumed == [None, None]
    view.tick()
    assert view.scan_end_text.visible is False
    assert view.scan_actions_text.visible is False
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done


@pytest.mark.parametrize(
    ("second_click_at", "runs"),
    [(0.5, False), (0.75, False), (1.0, True), (1.25, True)],
)
def test_start_again_ignores_a_second_click_younger_than_the_minimum_age(
    page: PlatePage,
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    second_click_at: float,
    runs: bool,
) -> None:
    """A double-click delivers both clicks, and the second confirmed the drop of the checkpoint (m5 §17.12.11 D35, FM-172)."""
    monkeypatch.setattr(
        plate_page, "SCAN_AGAIN_MIN_AGE_S", SHIPPED_SCAN_AGAIN_MIN_AGE_S
    )
    view = _stopped_view(page, run_doc)
    # The clock the view reads, which the test moves: the first click arms whatever it says,
    # 0.0 included (a falsy time is a time).
    now = [0.0]
    view._clock = lambda: now[0]
    before = run_doc.read_bytes()
    confirm = "Start again drops the 5 fields already taken: press again to drop them."

    _click(view.scan_again_button)
    assert view.scan_actions_text.object == confirm

    now[0] = second_click_at
    _click(view.scan_again_button)
    if not runs:
        # Nothing ran and nothing was written; the confirm line and the arm stay.
        assert page.status().running is None
        assert run_doc.read_bytes() == before
        assert StubScan.resumed == [None]
        assert view.scan_actions_text.object == confirm
        assert view._again_armed is not None
        # The ignored click did not re-arm: a click a second after the *first* confirms.
        now[0] = 1.0
        _click(view.scan_again_button)
    assert page.join(BOUND_S)
    assert StubScan.resumed == [None, None]
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.done


def test_start_again_ships_with_a_one_second_age_counted_on_the_monotonic_clock(
    page: PlatePage,
) -> None:
    """The guard's test moves its own clock and sets the age: what is shipped is pinned here (D35)."""
    assert SHIPPED_SCAN_AGAIN_MIN_AGE_S == 1.0
    assert PlatePageView(page)._clock is time.monotonic


def test_the_scan_command_has_no_resume_once_a_continued_scan_runs_and_the_screen_is_redrawn(
    page: PlatePage, run_doc: Path
) -> None:
    """Pins a measure of m5 §17.12.11: the *Command* is the one of the last redraw, and the tick does not redraw it."""
    view = _stopped_view(page, run_doc)
    assert "--resume" in _words(view.scan_command.object)
    StubScan.pause_at = 8
    _click(view.scan_continue_button)
    assert StubScan.paused.wait(BOUND_S)
    # Between the click and the next redraw the command still says what the click did.
    assert "--resume" in _words(view.scan_command.object)
    view.tick()
    assert "--resume" in _words(view.scan_command.object)
    # A redraw while the continued scan runs: no scan end stands (its record is `running`).
    view.refresh()
    assert "--resume" not in _words(view.scan_command.object)
    StubScan.release.set()
    assert page.join(BOUND_S)


def test_a_click_whose_tick_read_the_old_worker_before_the_scan_cleared_it_keeps_its_resume(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The interleaving of a loaded runner, made by hand: the tick read the status, the scan went on to write ``running``, and the tick drew the screen after (#889).

    ``on_scan_continue`` ends in a tick, which reads the status at once and the screen's
    record some draws later; the continued scan's thread clears the old counting worker and
    writes its record in between. The status the tick holds is then the one of a worker that
    is over, beside a scan that goes.
    """
    view = _stopped_view(page, run_doc)
    ended = page.status().live
    assert ended is not None
    read = page.status

    def read_then_let_the_scan_write_its_record() -> Any:
        status = read()
        # The scan is at its eighth field: its record says ``running`` and the worker is cleared.
        assert StubScan.paused.wait(BOUND_S)
        return dataclasses.replace(status, live=ended)

    StubScan.pause_at = 8
    monkeypatch.setattr(page, "status", read_then_let_the_scan_write_its_record)
    _click(view.scan_continue_button)
    assert "--resume" in _words(view.scan_command.object)
    StubScan.release.set()
    assert page.join(BOUND_S)


def test_the_first_tick_of_an_activity_does_not_redraw_for_the_end_of_the_scan_before_it(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The counting worker of a stopped scan stays the page's latest until another scan replaces it; the redraw that drew the stop has drawn its end, and the next activity's first tick does not draw it again (#889).

    The twin of the test above, without the interleaving: a continued scan clears the old
    worker on its own thread, and a click whose tick read the status before that, and drew
    the screen after the record said ``running``, lost its ``--resume`` one run in a few on
    a loaded runner (two docs PRs, 2026-12-08). A tool that merely waits shows the same tick.
    """
    view = _stopped_view(page, run_doc)
    ended = page.status().live
    # The precondition: the first scan's worker still stands, over, as the status of any
    # later activity holds it.
    assert ended is not None
    assert ended.scanning is False
    redraws: list[str] = []
    redraw = view.refresh

    def spy() -> None:
        redraws.append("refresh")
        redraw()

    monkeypatch.setattr(view, "refresh", spy)
    page.run("slow", [])
    assert Slow.started.wait(BOUND_S)
    assert page.status().live == ended
    view.tick()
    assert redraws == []
    Slow.release.set()
    assert page.join(BOUND_S)
    # What ends the tool is a redraw all the same (the run's end, drawn once).
    view.tick()
    assert redraws == ["refresh"]


def test_a_redraw_while_the_counting_scan_runs_does_not_hide_the_end_of_its_stage(
    page: PlatePage, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The note is made from a status with **no** activity going: a redraw during the scan (another tab's choice, a click) has drawn no end, and the stage's end that follows is still drawn (#889, FM-244)."""
    view = _stopped_view(page, run_doc)
    StubScan.pause_at = 8
    _click(view.scan_continue_button)
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    going = page.status()
    assert going.running == "scan"
    assert going.live is not None
    assert going.live.scanning is True
    view.refresh()
    redraws: list[str] = []
    redraw = view.refresh

    def spy() -> None:
        redraws.append("refresh")
        redraw()

    monkeypatch.setattr(view, "refresh", spy)
    # The scan's stage ends and ``cells`` runs: the status says so, the tick draws it once.
    after_the_stage = dataclasses.replace(
        going,
        running="cells",
        live=dataclasses.replace(going.live, scanning=False),
    )
    monkeypatch.setattr(page, "status", lambda: after_the_stage)
    view.tick()
    assert redraws == ["refresh"]
    StubScan.release.set()
    assert page.join(BOUND_S)


def test_the_start_again_arm_is_dropped_when_the_screen_changes(
    page: PlatePage, run_doc: Path
) -> None:
    view = _stopped_view(page, run_doc)
    before = run_doc.read_bytes()
    # A change of screen: the next click arms again, and runs nothing.
    _click(view.scan_again_button)
    view.show_step("wells")
    view.show_step("scan")
    view.tick()
    assert view.scan_actions_text.visible is False
    _click(view.scan_again_button)
    assert page.status().running is None
    assert run_doc.read_bytes() == before
    # Any other button between the two clicks drops it too (a snap here).
    _click(view.snap_button)
    assert page.join(BOUND_S)
    view.tick()
    assert view.scan_actions_text.visible is False
    _click(view.scan_again_button)
    assert page.status().running is None
    assert run_doc.read_bytes() == before
    assert StubScan.resumed == [None]
    # A tick, which rewrites the strip's outcome lines, keeps it: the second click runs.
    view.tick()
    _click(view.scan_again_button)
    assert page.join(BOUND_S)
    assert StubScan.resumed == [None, None]


def test_a_rescan_says_what_it_replaces_and_hides_the_old_line_while_it_runs(
    page: PlatePage, run_doc: Path
) -> None:
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc)
    _seed_scan(run_doc, plan)
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    view.tick()
    assert view.scan_replaces_text.object == (
        "Starting the scan again replaces this one (12 frames)."
    )
    assert view.scanned_block.object.startswith("Scanned: 12 frames")
    StubScan.pause_at = 3
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    view.tick()
    # While the new scan runs the old result line and the note are not drawn.
    assert view.scanned_block.visible is False
    assert view.scan_replaces_text.visible is False
    assert view.scan_progress.visible is True
    StubScan.release.set()
    assert page.join(BOUND_S)
    view.tick()
    assert view.scanned_block.object.startswith("Scanned: 12 frames")


class StubTimingParams(PluginParams):
    repeats: int = 3


class StubTiming:
    """A ``timing`` that measures nothing and gives the timings ``scan-plan`` estimates from."""

    name = "timing"
    provides = "timings"
    summary = "A test timing."
    Params = StubTimingParams
    Result = TimingsResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    repeats: ClassVar[list[int]] = []
    #: What the stub says it assumed, as the real one says it left the autofocus off.
    assumed: ClassVar[tuple[str, ...]] = ()

    def run(
        self, microscope: Any, params: StubTimingParams, ctx: RunContext
    ) -> TimingsResult:
        StubTiming.repeats.append(params.repeats)
        return TimingsResult(
            assumed=StubTiming.assumed,
            move_overhead_ms=100.0,
            move_ms_per_mm=10.0,
            refocus_ms=None,
            snap_ms=50.0,
            samples=params.repeats,
        )


def test_measure_the_time_runs_timing_then_the_layout_as_one_chain(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    StubTiming.repeats = []
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None))
    page.select_text("B11, B2")
    view = PlatePageView(page)
    view.show_step("wells")
    view.refresh()
    view.tick()
    assert view.measure_time_button.visible is True
    assert view.measure_time_button.label == "Measure the time"
    assert view.measure_time_button.disabled is False
    assert "Time: not known" in view.wells_known_block.object
    # The field the operator typed (or the profile's suggestion it starts with) is sent.
    view.tool_fields["timing"]["repeats"].value = "2"
    _click(view.measure_time_button)
    assert page.join(BOUND_S)
    view.tick()
    assert StubTiming.repeats == [2]
    chain = page.status().chain
    assert chain is not None
    assert chain.plugins == ("timing", "scan-plan")
    assert [end.how for end in chain.ended] == ["done", "done"]
    # The plan was laid out again with the timings: it has a time, and the button goes.
    assert view._view is not None
    assert view._view.plan is not None
    assert view._view.plan.estimate_s is not None
    assert view.measure_time_button.visible is False
    assert "Time: about" in view.wells_known_block.object


def test_the_chain_line_is_drawn_on_the_screen_of_the_button_that_started_it(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None))
    page.select_text("B11, B2")
    view = PlatePageView(page)
    view.refresh()
    _click(view.measure_time_button)
    assert page.join(BOUND_S)
    view.tick()
    # Measure the time's chain: on the Wells screen, never under Run all that are left.
    # (The layout of this plate says what it assumed after the full stop: D32's own test.)
    assert view.wells_chain_text.object.startswith("Done: Timing, Field layout.")
    assert view.chain_text.visible is False
    # A chain whose label is the Results button's is drawn on Results only.
    page.session._chain = ChainStatus(("cells", "density"), (), "cells")
    view._draw_chain_line(page.status())
    assert view.chain_text.object == "Running Count the cells (1 of 2)."
    assert view.wells_chain_text.visible is False
    # The button names the screen, not the chain's first tool: *Measure the time* with `timing`
    # already `ok` runs the layout alone, and its `Running ... (1 of 1)` line was drawn nowhere.
    page.session._chain = ChainStatus(
        ("scan-plan",), (), "scan-plan", label=MEASURE_THE_TIME
    )
    view._draw_chain_line(page.status())
    assert view.wells_chain_text.object == "Running Field layout (1 of 1)."
    assert view.chain_text.visible is False
    # A Results chain that starts with a tool outside RESULT_TOOLS is the Results button's.
    page.session._chain = ChainStatus(("timing", "cells"), (), "timing")
    view._draw_chain_line(page.status())
    assert view.chain_text.object == "Running Timing (1 of 2)."
    assert view.wells_chain_text.visible is False
    # A label no screen knows is drawn on neither: whoever adds a chain button names its screen.
    page.session._chain = ChainStatus(
        ("cells",), (), "cells", label="A button nobody drew"
    )
    view._draw_chain_line(page.status())
    assert view.chain_text.visible is False
    assert view.wells_chain_text.visible is False


def test_measure_the_time_says_what_timing_assumed_on_the_wells_screen(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """The real ``timing`` says first that PFS was left off; only the expert view's card showed it (FM-165)."""
    StubTiming.repeats = []
    StubTiming.assumed = ("left the autofocus off",)
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None))
    page.select_text("B11, B2")
    view = PlatePageView(page)
    view.refresh()
    _click(view.measure_time_button)
    assert page.join(BOUND_S)
    view.tick()

    assert view.wells_chain_text.object == (
        "Done: Timing, Field layout. Assumed: left the autofocus off."
    )
    # The strip ends as a single run's does, the count being what the records hold.
    stages = RunDocument.load(run_doc).stages
    held = [
        line
        for tool in ("timing", "scan-plan")
        for line in controller_module._card(stages[tool]).assumed
    ]
    assert held[0] == "left the autofocus off"
    outcome = page.status().outcome
    assert outcome is not None
    assert "; assumed: left the autofocus off" in outcome
    if len(held) > 1:
        assert outcome.endswith(f" (+{len(held) - 1} more, on the card)")
    else:
        assert outcome.endswith("; assumed: left the autofocus off")


def test_the_chain_says_the_first_assumption_of_the_first_tool_that_has_one(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """``timing`` assumed nothing here: the line and the strip say the layout's own first line (the plate records no objective)."""
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None))
    page.select_text("B11, B2")
    view = PlatePageView(page)
    view.refresh()
    _click(view.measure_time_button)
    assert page.join(BOUND_S)
    view.tick()

    stages = RunDocument.load(run_doc).stages
    assert controller_module._card(stages["timing"]).assumed == ()
    layout = controller_module._card(stages["scan-plan"]).assumed
    assert len(layout) > 1
    assert view.wells_chain_text.object == (
        f"Done: Timing, Field layout. Assumed: {layout[0]}."
    )
    outcome = page.status().outcome
    assert outcome is not None
    assert outcome.endswith(
        f" s (Timing, Field layout); assumed: {layout[0]} "
        f"(+{len(layout) - 1} more, on the card)"
    )


def test_measure_the_time_says_its_own_name_on_the_strip(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    StubTiming.repeats = []
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None))
    page.select_text("B11, B2")
    view = PlatePageView(page)
    view.refresh()
    _click(view.measure_time_button)
    assert page.join(BOUND_S)
    view.tick()
    outcome = page.status().outcome
    assert outcome is not None
    assert outcome.startswith("Measure the time: done in ")
    assert " s (Timing, Field layout)" in outcome
    chain = page.status().chain
    assert chain is not None
    assert chain.label == MEASURE_THE_TIME


def test_on_a_dry_run_page_measure_waits_and_a_dry_scan_replaces_nothing_said(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # `timing` refuses a dry run, whose calls take no time to measure; a dry-run scan took no
    # frame, so starting again loses nothing ("replaces this one (0 frames)" read as a loss).
    page = make_page(dry_run=True, stubs=(StubScan, Slow, StubTiming))
    _seed_plate(run_doc)
    plan = _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None))
    _seed(
        run_doc,
        "scan",
        _scan_result(plan),
        minute=2,
        dry_run=True,
        reads={"scan-plan": ReadRecord(plugin="scan-plan", attempt="a1")},
    )
    view = PlatePageView(page)
    view.refresh()
    view.tick()
    assert view.measure_time_button.visible is True
    assert view.measure_time_button.disabled is True
    assert view.measure_time_wait.object == (
        "A dry run cannot time the stand: serve the page without --dry-run to measure it."
    )
    assert view.scanned_block.object.startswith("Scanned in a dry run")
    assert view.scan_replaces_text.visible is False


def test_a_chain_with_timing_on_a_dry_run_page_is_refused_before_anything_is_written(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """``timing`` refuses a dry run too, but its refusal is a ``failed`` record over any usable timings (m5 §17.12.11 D33)."""
    page = make_page(dry_run=True, real=("scan-plan", "timing"), stubs=(StubScan, Slow))
    _seed_plate(run_doc, dry_run=True)
    _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None), dry_run=True)
    page.select_text("B11, B2")
    before = run_doc.read_bytes()
    reason = "A dry run cannot time the stand: serve the page without --dry-run to measure it."

    # The view's wait says it from `blocked`: one source for the button and the controller.
    assert page.view().blocked["timing"] == reason == MEASURE_NOT_IN_A_DRY_RUN

    page.run_chain(
        ("timing", "scan-plan"),
        {"timing": [], "scan-plan": page.page_params("scan-plan")},
        label=MEASURE_THE_TIME,
    )
    assert page.join(BOUND_S)
    outcome = page.status().outcome
    assert outcome is not None
    assert outcome.startswith(
        "Measure the time: Timing: A dry run cannot time the stand"
    )
    assert outcome.endswith("; not run: Field layout")
    chain = page.status().chain
    assert chain is not None
    assert [(end.plugin, end.how) for end in chain.ended] == [("timing", "refused")]
    # Nothing written: no `timing` record, and the run document is the bytes it was.
    assert "timing" not in RunDocument.load(run_doc).stages
    assert run_doc.read_bytes() == before

    # A single run is refused with the same words and writes nothing either.
    page.run("timing", [])
    assert page.status().outcome == f"Timing: {reason}"
    assert "timing" not in RunDocument.load(run_doc).stages
    assert run_doc.read_bytes() == before


def test_a_page_that_is_not_a_dry_run_does_not_refuse_timing(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(real=("scan-plan", "timing"), stubs=(StubScan, Slow))
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None))
    assert "timing" not in page.view().blocked


def test_a_stop_with_no_checkpoint_says_it_and_keeps_start_the_scan(
    page: PlatePage, run_doc: Path
) -> None:
    # A STOP in the scan's first well leaves no checkpoint (the scan saves one after each
    # well): nothing to continue, so Start the scan stays, and starts it again.
    view = _stopped_view(page, run_doc, checkpoint_at=0)
    assert view._view is not None
    end = view._view.scan_end
    assert end is not None
    assert end.resumable is False
    assert view.scan_end_text.object == "Stopped by STOP at field 5 of 12."
    assert view.scan_button.visible is True
    assert view.scan_button.disabled is False
    assert view.scan_continue_button.visible is False
    assert view.scan_again_button.visible is False
    assert "--resume" not in _words(view.scan_command.object)
    _click(view.scan_button)
    assert page.join(BOUND_S)
    assert StubScan.resumed == [None, None]


def test_an_arm_made_for_another_scan_end_only_arms_again(
    page: PlatePage, run_doc: Path
) -> None:
    view = _stopped_view(page, run_doc)
    _click(view.scan_again_button)
    # Another tab continues the scan and it is STOPped again, at another field: a new end.
    StubScan.pause_at = 7
    page.run("scan", [], resume=True)
    assert StubScan.paused.wait(BOUND_S)
    page.stop()
    StubScan.release.set()
    assert page.join(BOUND_S)
    page.resume()
    view.tick()
    assert view._view is not None
    assert view._view.scan_end is not None
    assert view._view.scan_end.done == 7
    before = run_doc.read_bytes()
    _click(view.scan_again_button)
    # The click on the new end arms it, and runs nothing.
    assert page.status().running is None
    assert run_doc.read_bytes() == before
    assert StubScan.resumed == [None, 4]
    assert view.scan_actions_text.object == (
        "Start again drops the 7 fields already taken: press again to drop them."
    )


def test_an_outcome_line_rewritten_between_the_two_clicks_keeps_the_arm(
    page: PlatePage, run_doc: Path
) -> None:
    # Its watcher goes through the page's handler too; only a button's click drops the arm.
    view = _stopped_view(page, run_doc)
    _click(view.scan_again_button)
    view.problems_text.object = "a problem the tick drew"
    view.message.object = "a message"
    _click(view.scan_again_button)
    assert page.join(BOUND_S)
    assert StubScan.resumed == [None, None]


def test_measure_the_time_never_drops_a_stopped_scans_checkpoint(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # Laying the fields out again makes the stopped scan's record stale, and its checkpoint
    # lost to --resume (FM-172, adversarial review of #470): the button waits, and the
    # controller's chain refuses a click that arrives anyway (FM-169).
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    StubTiming.repeats = []
    view = _stopped_view(
        page, run_doc, plan=_scan_plan_result(("B11", "B2", "A1"), estimate_s=None)
    )
    page.select_text("B11, B2, A1")
    view.refresh()
    view.tick()
    assert view.measure_time_button.visible is True
    assert view.measure_time_button.disabled is True
    assert view.measure_time_wait.object == (
        "Continue the scan or Start again first: laying the fields out again would "
        "drop the stopped scan's checkpoint."
    )
    before = run_doc.read_bytes()
    _click(view.measure_time_button)
    assert page.join(BOUND_S)
    # The first tool of the chain that feeds the scan through its closure (the scan reads the
    # plan, the plan reads the timings): `timing`, not only the layout the scan reads directly.
    assert page.status().outcome == (
        "Measure the time: Timing would put the checkpoint of the stopped "
        "Scan out of date: Continue the scan or Start again, on the Scan screen, first"
    )
    assert StubTiming.repeats == []
    assert run_doc.read_bytes() == before
    assert view._view is not None
    view.refresh()
    assert view._view.scan_end is not None
    assert view._view.scan_end.resumable


# --- a single run over a stopped scan, and the closure (m5 §17.12.11 D30, #499) --------------


def test_a_chain_of_timing_alone_is_refused_over_a_stopped_scan_through_the_plan_it_feeds(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """The scan reads the plan, and the plan reads the timings optionally: one level was not enough."""
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    StubTiming.repeats = []
    _stopped_view(page, run_doc)
    before = run_doc.read_bytes()
    ran = page.activities_ended

    page.run_chain(("timing",), {})

    assert page.status().outcome == (
        "Run all that are left: Timing would put the checkpoint of the stopped "
        "Scan out of date: Continue the scan or Start again, on the Scan screen, first"
    )
    assert page.status().running is None
    assert page.activities_ended == ran
    assert StubTiming.repeats == []
    assert run_doc.read_bytes() == before


def test_a_chain_that_runs_the_stopped_stage_itself_is_not_refused_for_feeding_it(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """A stage the chain runs is made again by the chain: the refusal is for the stages it leaves behind."""
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    StubTiming.repeats = []
    _stopped_view(page, run_doc)

    page.run_chain(("timing", "scan"), {})
    assert page.join(BOUND_S)

    outcome = page.status().outcome
    assert outcome is not None
    assert "would put the checkpoint" not in outcome
    assert StubTiming.repeats == [3]  # it started: `timing` ran
    chain = page.status().chain
    assert chain is not None
    # The scan's own checks at its turn are `_prepare`'s: the checkpoint is still reachable.
    assert [(end.plugin, end.how) for end in chain.ended] == [
        ("timing", "done"),
        ("scan", "refused"),
    ]


def test_a_chain_of_timing_alone_runs_when_the_stopped_scan_kept_no_checkpoint(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    StubTiming.repeats = []
    _stopped_view(page, run_doc, checkpoint_at=0)

    page.run_chain(("timing",), {})
    assert page.join(BOUND_S)

    outcome = page.status().outcome
    assert outcome is not None
    assert outcome.startswith("Run all that are left: done in ")
    assert StubTiming.repeats == [3]


def test_the_view_names_each_tool_whose_run_puts_a_stopped_scans_checkpoint_out_of_date(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(
        stubs=(StubScan, Slow, StubTiming), real=("scan-plan", "camera-calibration")
    )
    _stopped_view(page, run_doc)

    notes = page.view().checkpoint_notes

    note = checkpoint_note("scan", "stopped")
    # The three loaded feeders, each with the stopped scan's note; the scan itself and a tool no
    # stage reads (`slow`) have none.
    assert notes == {"scan-plan": note, "timing": note, "camera-calibration": note}
    assert "scan" not in notes
    assert "slow" not in notes


class CycleA:
    """One of two tools that read each other's slot optionally: the registry refuses only a direct self-read."""

    name = provides = "cycle-a"
    summary = "A test tool in a loop of declared reads."
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ("cycle-b",)

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        return NoResult()


class CycleB(CycleA):
    name = provides = "cycle-b"
    reads_optional: tuple[str, ...] = ("cycle-a",)


def test_a_stage_in_a_loop_of_declared_reads_is_not_its_own_feeder(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """The closure of ``cycle-a`` holds its own slot, through ``cycle-b``: a click on it is its own run."""
    page = make_page(stubs=(StubScan, Slow, CycleA, CycleB))
    write_stage(
        run_doc,
        StageRecord(
            plugin="cycle-a",
            provides="cycle-a",
            attempt="r1",
            status=StageStatus.stopped,
            started_utc=T0,
            finished_utc=T0,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=None,
            reads={},
            checkpoint={"done": 1},
        ),
    )
    doc = RunDocument.load(run_doc)
    profile = Profile.demo().microscope.name
    assert reachable_checkpoint("cycle-a", doc, profile=profile, dry_run=False)
    # The loop ends: a visited set, and both slots are in the closure.
    assert page.session._slot_closure("cycle-a") == {"cycle-a", "cycle-b"}

    # `cycle-b` feeds the stopped stage; the stage is not its own feeder.
    assert page.view().checkpoint_notes == {
        "cycle-b": checkpoint_note("cycle-a", "stopped")
    }
    assert page.session._chain_drops_a_checkpoint(("cycle-a",), doc) is None
    assert page.session._chain_drops_a_checkpoint(("cycle-b",), doc) == (
        "cycle-b would put the checkpoint of the stopped cycle-a out of date: "
        "continue it first (smc run cycle-a --resume)"
    )


@pytest.mark.parametrize("scenario", ["no checkpoint", "done", "stale"])
def test_the_view_has_no_checkpoint_note_without_a_reachable_checkpoint(
    make_page: Callable[..., PlatePage], run_doc: Path, scenario: str
) -> None:
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    if scenario == "no checkpoint":
        _stopped_view(page, run_doc, checkpoint_at=0)
    elif scenario == "done":
        _seed_plate(run_doc)
        _seed_scan(run_doc, _seed_plan(run_doc))
    else:
        _stopped_view(page, run_doc)
        assert page.view().checkpoint_notes
        # The plan laid out again since the stop: the record is stale and `--resume` refuses it.
        _seed(run_doc, "scan-plan", _scan_plan_result(), minute=9)

    assert page.view().checkpoint_notes == {}


def test_a_stop_that_landed_in_a_move_is_said_stopped_by_the_notes_as_the_scan_screen_says(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """Found on the one-off session of #499: the note said ``the failed scan`` beside ``Stopped by STOP`` (FM-64)."""
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    StubTiming.repeats = []
    StubScan.ending = "move"
    view = _stopped_view(page, run_doc)
    # The record is `failed` (the move raised), and the Scan screen says the stop.
    assert RunDocument.load(run_doc).stages["scan"].status is StageStatus.failed
    assert view.scan_end_text.object == "Stopped by STOP at field 5 of 12."

    assert page.view().checkpoint_notes["timing"] == checkpoint_note("scan", "stopped")
    page.run_chain(("timing",), {})
    assert page.status().outcome == (
        "Run all that are left: Timing would put the checkpoint of the stopped "
        "Scan out of date: Continue the scan or Start again, on the Scan screen, first"
    )
    assert StubTiming.repeats == []


def test_a_scan_that_failed_with_no_stop_is_said_failed_by_the_notes(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    StubScan.ending = "fail"
    StubScan.checkpoint_at = 4
    StubScan.pause_at = 5
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    StubScan.release.set()
    assert page.join(BOUND_S)

    assert page.view().checkpoint_notes["timing"] == checkpoint_note("scan", "failed")
    page.run_chain(("timing",), {})
    assert page.status().outcome is not None
    assert "of the failed Scan out of date" in page.status().outcome  # type: ignore[operator]


class EarlyStage(CycleA):
    """A stage that sorts before ``scan`` in the registry and reads the plan, as the scan does."""

    name = provides = "aaa-stage"
    reads: tuple[str, ...] = ("scan-plan",)
    reads_optional: tuple[str, ...] = ()


class StubPlate(CycleA):
    """A provider of the ``plate`` slot with nothing to read: a tool with a *replaces* note."""

    name = "stub-plate"
    provides = "plate"
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()


def test_the_first_stage_in_the_registrys_order_names_the_note_and_the_refusal(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """Two stages hold a reachable checkpoint and both read the plan: the registry's order (by name) picks the first."""
    page = make_page(stubs=(StubScan, Slow, StubTiming, EarlyStage))
    _stopped_view(page, run_doc)
    write_stage(
        run_doc,
        StageRecord(
            plugin="aaa-stage",
            provides="aaa-stage",
            attempt="e1",
            status=StageStatus.stopped,
            started_utc=T0,
            finished_utc=T0,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=None,
            reads={},
            checkpoint={"done": 1},
        ),
    )
    doc = RunDocument.load(run_doc)
    profile = Profile.demo().microscope.name
    assert reachable_checkpoint("scan", doc, profile=profile, dry_run=False)
    assert reachable_checkpoint("aaa-stage", doc, profile=profile, dry_run=False)
    assert list(page.session.registry().plugins).index("aaa-stage") < list(
        page.session.registry().plugins
    ).index("scan")

    assert page.view().checkpoint_notes["timing"] == checkpoint_note(
        "aaa-stage", "stopped"
    )
    assert page.session._chain_drops_a_checkpoint(("timing",), doc) == (
        "Timing would put the checkpoint of the stopped aaa-stage out of date: "
        "continue it first (smc run aaa-stage --resume)"
    )


def test_the_checkpoint_note_comes_after_the_reason_and_the_replace_note_and_never_beside_a_refusal(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(stubs=(StubScan, Slow, StubTiming, StubPlate))
    view = _stopped_view(page, run_doc)
    view.refresh()
    assert view._view is not None
    replace = view._view.replaces["stub-plate"]
    note = checkpoint_note("scan", "stopped")
    # The replace note, then the checkpoint note: the order the plan fixes.
    assert view.tool_notes["stub-plate"].object == f"{replace}\n{note}"

    # A tool that cannot run says its reason and no note: the click puts nothing out of date.
    reason = "this tool waits for something"
    view._blocked = {**view._blocked, "timing": reason}
    view._draw_buttons()
    assert view.tool_notes["timing"].object == reason


def test_a_dry_run_pages_timing_says_its_refusal_and_not_a_note_beside_it(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """Found by the review of #499: the expert *Run* of ``timing`` said the refusal and then that it puts the scan out of date."""
    page = make_page(dry_run=True, real=("scan-plan", "timing"), stubs=(StubScan, Slow))
    view = _stopped_view(page, run_doc)
    view.refresh()

    assert page.view().blocked["timing"] == MEASURE_NOT_IN_A_DRY_RUN
    assert view.tool_notes["timing"].object == MEASURE_NOT_IN_A_DRY_RUN
    # The layout is not refused on a dry-run page, so its note stands.
    assert view.tool_notes["scan-plan"].object == checkpoint_note("scan", "stopped")


def test_a_single_run_of_a_tool_that_feeds_a_stopped_scan_still_runs(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """FM-236: a single tool's own Run is the operator's deliberate choice; the note is the warning, not a guard."""
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    StubTiming.repeats = []
    _seed_plate(run_doc)
    # The plan is laid out by the page, so that its record reads the slots it declares
    # (`_seed_plan`'s record reads nothing, and a lone `timing` would not make it stale).
    page.choose_plate("96-well")
    page.select_text("B11, B2, A1")
    page.run("scan-plan", page.page_params("scan-plan"))
    assert page.join(BOUND_S)
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    StubScan.checkpoint_at = 4
    StubScan.pause_at = 5
    _click(view.scan_button)
    assert StubScan.paused.wait(BOUND_S)
    page.stop()
    StubScan.release.set()
    assert page.join(BOUND_S)
    page.resume()
    doc = RunDocument.load(run_doc)
    profile = Profile.demo().microscope.name
    assert reachable_checkpoint("scan", doc, profile=profile, dry_run=False) is not None

    page.run("timing", [])
    assert page.join(BOUND_S)

    outcome = page.status().outcome
    assert outcome is not None
    assert outcome.startswith("Timing done in ")
    assert StubTiming.repeats == [3]
    # Not refused, and the checkpoint is gone: the note said so before the click.
    doc = RunDocument.load(run_doc)
    assert reachable_checkpoint("scan", doc, profile=profile, dry_run=False) is None


def test_lay_out_the_fields_says_what_it_puts_out_of_date_over_a_stopped_scan(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    view = _stopped_view(page, run_doc)
    view.show_step("wells")
    note = checkpoint_note("scan", "stopped")

    # A wait comes first: nothing named the plate, then no wells chosen.
    view.refresh()
    assert view.layout_wait.object == PLATE_NOT_CHOSEN
    page.choose_plate("96-well")
    view.refresh()
    assert view.layout_wait.object == SELECT_WELLS
    assert view.layout_button.disabled is True

    # Nothing waits: the note stands under the button, which stays enabled (the click is allowed).
    view.select_input.value = "B11, B2, A1"
    assert view.layout_wait.object == note
    assert view.layout_wait.visible is True
    assert view.layout_button.disabled is False

    # While another activity runs, the busy note wins.
    page.run("slow", [])
    assert Slow.started.wait(BOUND_S)
    view.tick()
    assert view.layout_wait.object == busy_note("slow", live=False)
    Slow.release.set()
    assert page.join(BOUND_S)
    view.tick()
    assert view.layout_wait.object == note

    # The scan continued to its end: no checkpoint stands, and the text is empty.
    page.run("scan", [], resume=True)
    assert page.join(BOUND_S)
    view.refresh()
    assert view.layout_wait.object == ""
    assert view.layout_button.disabled is False


def test_the_expert_run_of_a_tool_that_feeds_a_stopped_scan_carries_the_note_under_it(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    view = _stopped_view(page, run_doc)
    view.refresh()
    note = checkpoint_note("scan", "stopped")

    assert view.tool_notes["timing"].object == note
    assert view.tool_notes["scan-plan"].object == note
    # The scan's own Run says the checkpoint is kept, and is not a feeder of itself.
    assert note not in view.tool_notes["scan"].object
    assert view.tool_notes["slow"].object == ""

    # After the reason: while another activity runs, the busy note, then the note.
    page.run("slow", [])
    assert Slow.started.wait(BOUND_S)
    view.tick()
    assert (
        view.tool_notes["timing"].object == f"{busy_note('slow', live=False)}\n{note}"
    )
    Slow.release.set()
    assert page.join(BOUND_S)


# --- the lock notes: after Measure the time and before the scan (m5 §20, #546) -------------


def _with_status(
    monkeypatch: pytest.MonkeyPatch, page: PlatePage, **changes: Any
) -> None:
    """The page's status with ``changes``, read fresh at each call (the module's way)."""
    real = PlatePage.status
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(real(page), **changes)
    )


def _after_measure_the_time(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> tuple[PlatePage, PlatePageView]:
    """A view on a page whose *Measure the time* chain has ended, on the demo stand (its autofocus reads off)."""
    StubTiming.repeats = []
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(("B11", "B2"), estimate_s=None))
    page.select_text("B11, B2")
    view = PlatePageView(page)
    view.refresh()
    _click(view.measure_time_button)
    assert page.join(BOUND_S)
    view.tick()
    return page, view


def test_the_wells_screen_names_autofocus_on_after_measure_the_time(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D2: the note follows the read of the autofocus, under the chain's line, and never the tool's words (FM-155)."""
    page, view = _after_measure_the_time(make_page, run_doc)

    # The stub timing assumed nothing about the autofocus; the demo stand reads it off.
    status = page.status()
    assert status.autofocus_locked is False
    assert status.chain is not None
    assert status.chain.current is None
    assert StubTiming.assumed == ()
    assert view.wells_chain_text.object.startswith("Done: Timing, Field layout.")
    assert view.wells_relock_text.object == RELOCK_NOTE
    assert view.wells_relock_text.visible is True
    shown = view.screens["wells"]
    assert shown.index(view.wells_relock_text) == shown.index(view.wells_chain_text) + 1
    # A note and never a wait: no button changes with it (D3, FM-169). The two buttons are
    # disabled here for their own reasons (the plan stands), and stay as they are.
    buttons = (view.layout_button.disabled, view.measure_time_button.disabled)

    # Each other read says nothing, and takes no height.
    for changes in (
        {"autofocus_locked": True},
        {"autofocus_locked": None},
        {"dry_run": True},
    ):
        _with_status(monkeypatch, page, **changes)
        view.tick()
        assert view.wells_relock_text.object == "", changes
        assert view.wells_relock_text.visible is False, changes
        if "dry_run" not in changes:
            assert (
                view.layout_button.disabled,
                view.measure_time_button.disabled,
            ) == buttons
    # The read that said it is drawn again as it reads.
    _with_status(monkeypatch, page, autofocus_locked=False)
    view.tick()
    assert view.wells_relock_text.object == RELOCK_NOTE

    # A chain whose button is not this one's, or one that goes on, has no note on this screen.
    page.session._chain = ChainStatus(("timing",), (), None, label=RUN_ALL_LABEL)
    view.tick()
    assert view.wells_relock_text.visible is False
    page.session._chain = ChainStatus(("timing",), (), "timing", label=MEASURE_THE_TIME)
    view.tick()
    assert view.wells_relock_text.visible is False

    # No status, nothing known: nothing said (the ended chain is back, the read is not).
    page.session._chain = ChainStatus(("timing",), (), None, label=MEASURE_THE_TIME)
    view.tick()
    assert view.wells_relock_text.object == RELOCK_NOTE
    view._draw_chain_line(None)
    assert view.wells_relock_text.object == ""
    assert view.wells_relock_text.visible is False


def test_autofocus_on_ends_the_chain_line_and_the_note_goes_with_it(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """A drive action starts an activity, which drops the kept chain: no state keeps the note (#546's plan)."""
    page, view = _after_measure_the_time(make_page, run_doc)
    assert view.wells_relock_text.visible is True

    page.autofocus(True)
    assert page.join(BOUND_S)
    view.tick()

    assert page.status().autofocus_locked is True
    assert page.status().chain is None
    assert view.wells_relock_text.visible is False
    assert view.wells_chain_text.visible is False


def test_the_scan_screen_names_autofocus_on_while_the_scan_needs_a_lock(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D3: for ``required`` and for ``if-engaged`` (the empty field's default), not for ``off`` or a lock that reads locked."""
    page = make_page()
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.refresh()
    view.tick()
    field = view.tool_fields["scan"]["autofocus"]
    assert page.status().autofocus_locked is False  # the demo stand reads off
    shown = view.screens["scan"]
    assert shown.index(view.scan_lock_text) == shown.index(view.scan_wait_text) + 1

    def drawn(typed: str) -> str:
        field.value = typed
        view.tick()
        # A note and never a wait: *Start the scan* stays enabled whatever it says (FM-169).
        assert view.scan_button.disabled is False, typed
        assert view.scan_lock_text.visible is bool(view.scan_lock_text.object), typed
        return str(view.scan_lock_text.object)

    # The field empty is the tool's default, `if-engaged`, in the words of the placeholder.
    assert field.placeholder == "if-engaged"
    assert drawn("") == SCAN_WITHOUT_A_LOCK
    assert drawn("required") == SCAN_NEEDS_A_LOCK
    assert drawn("  required  ") == SCAN_NEEDS_A_LOCK  # as the click would send it
    assert drawn("if-engaged") == SCAN_WITHOUT_A_LOCK
    assert drawn("off") == ""
    assert drawn("bogus") == ""  # a value the tool would refuse says nothing

    # The read decides: locked, unknown and a dry-run page say nothing, and the button stays enabled.
    for changes in (
        {"autofocus_locked": True},
        {"autofocus_locked": None},
        {"dry_run": True},
    ):
        _with_status(monkeypatch, page, **changes)
        assert drawn("required") == "", changes
    _with_status(monkeypatch, page, autofocus_locked=False)
    assert drawn("required") == SCAN_NEEDS_A_LOCK


def test_the_notes_say_nothing_while_the_autofocus_is_on_and_still_searching(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FM-252: on and not locked reaches both panes through the real read, and neither advises a lock.

    The scan refuses an autofocus that is on and not locked, and *Autofocus on* is refused
    at an offset not seen locked, so a note that says "press Autofocus on" or "the scan
    will not use it" would be wrong under a strip that says ``autofocus on, not locked``
    (the owner's decision on #546, option a). The patched status of the other tests never
    reaches ``_read_stand``; this one drives the stand's own two reads.
    """
    page, view = _after_measure_the_time(make_page, run_doc)
    field = view.tool_fields["scan"]["autofocus"]
    field.value = "required"
    view.tick()
    assert page.status().autofocus == "autofocus off"
    assert view.wells_relock_text.object == RELOCK_NOTE  # off: both notes are said
    assert view.scan_lock_text.object == SCAN_NEEDS_A_LOCK

    microscope = page.session._microscope
    assert microscope is not None
    autofocus = microscope.require(Autofocus)
    monkeypatch.setattr(autofocus, "is_engaged", lambda: True)
    monkeypatch.setattr(autofocus, "is_locked", lambda: False)
    status = page.status()
    assert status.autofocus == "autofocus on, not locked"
    assert status.autofocus_locked is None
    for typed in ("required", "if-engaged", ""):
        field.value = typed
        view.tick()
        assert view.wells_relock_text.object == "", typed
        assert view.wells_relock_text.visible is False, typed
        assert view.scan_lock_text.object == "", typed
        assert view.scan_lock_text.visible is False, typed
        assert view.scan_button.disabled is False, typed

    # Locked says nothing either; off said both again (the first lines of this test).
    monkeypatch.setattr(autofocus, "is_locked", lambda: True)
    view.tick()
    assert page.status().autofocus == "autofocus locked"
    assert view.scan_lock_text.object == ""


def test_the_lock_notes_say_nothing_while_the_stand_is_halted(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D40: after a STOP the autofocus reads off, and *Autofocus on* is refused until *Resume*: neither pane advises it.

    The one input changed is ``halted`` (the read of the autofocus stays off), and the
    notes are drawn again from the same read once it clears.
    """
    page, view = _after_measure_the_time(make_page, run_doc)
    view.tool_fields["scan"]["autofocus"].value = "required"
    view.tick()
    assert page.status().autofocus_locked is False
    assert view.wells_relock_text.object == RELOCK_NOTE
    assert view.scan_lock_text.object == SCAN_NEEDS_A_LOCK

    _with_status(monkeypatch, page, halted=True)
    view.tick()
    assert view.wells_relock_text.object == ""
    assert view.wells_relock_text.visible is False
    assert view.scan_lock_text.object == ""
    assert view.scan_lock_text.visible is False

    _with_status(monkeypatch, page, halted=False)
    view.tick()
    assert view.wells_relock_text.object == RELOCK_NOTE
    assert view.wells_relock_text.visible is True
    assert view.scan_lock_text.object == SCAN_NEEDS_A_LOCK
    assert view.scan_lock_text.visible is True


def test_a_snap_ends_the_chain_line_and_the_note_goes_with_it_while_the_autofocus_still_reads_off(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """D39: the Wells note leaves with the chain's line, as it always has; the Scan screen's note says it where it matters.

    Every activity (a jog, a light, a Snap) starts with no chain, so the note goes with the
    line while the autofocus still reads off. A memory of *Measure the time ran since this
    Connect* was weighed and not built (m5 §17.12.12 D39): this pins what is decided.
    """
    page, view = _after_measure_the_time(make_page, run_doc)
    assert view.wells_relock_text.object == RELOCK_NOTE

    page.snap()
    assert page.join(BOUND_S)
    view.tick()

    status = page.status()
    assert status.chain is None
    assert status.autofocus_locked is False
    assert view.wells_relock_text.object == ""
    assert view.wells_relock_text.visible is False


def test_the_scan_screen_names_autofocus_on_over_a_checkpoint_too_and_continue_stays_enabled(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    """D3: the note is drawn whether *Start the scan* or the checkpoint's two buttons are offered, and holds none."""
    page = make_page(stubs=(StubScan, Slow, StubTiming))
    view = _stopped_view(page, run_doc)
    field = view.tool_fields["scan"]["autofocus"]

    field.value = "required"
    view.tick()
    assert view.scan_button.visible is False  # the checkpoint's buttons are offered
    assert view.scan_continue_button.visible is True
    assert view.scan_lock_text.object == SCAN_NEEDS_A_LOCK
    assert view.scan_lock_text.visible is True
    assert view.scan_continue_button.disabled is False
    assert view.scan_again_button.disabled is False

    field.value = "off"
    view.tick()
    assert view.scan_lock_text.object == ""
    assert view.scan_continue_button.disabled is False


def test_the_scan_screen_says_nothing_of_a_lock_while_an_activity_goes(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """During an activity the status is the latest read's: no note, so none flickers in a scan."""
    page = make_page()
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.tool_fields["scan"]["autofocus"].value = "required"
    view.refresh()
    view.tick()
    assert view.scan_lock_text.object == SCAN_NEEDS_A_LOCK

    page.run("slow", [])
    assert Slow.started.wait(BOUND_S)
    _with_status(monkeypatch, page, autofocus_locked=False)
    view.tick()
    assert view.scan_lock_text.object == ""
    assert view.scan_lock_text.visible is False
    Slow.release.set()
    assert page.join(BOUND_S)
    view.tick()
    assert view.scan_lock_text.object == SCAN_NEEDS_A_LOCK


def test_the_scan_screen_says_nothing_of_a_lock_with_the_stand_closed(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whatever a status says, a click with the stand closed is refused for the stand first."""
    closed = make_page(connect=False)
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(closed)
    view.tool_fields["scan"]["autofocus"].value = "required"
    _with_status(monkeypatch, closed, autofocus_locked=False)
    view.refresh()
    view.tick()
    assert closed.connected is False
    assert view.scan_lock_text.object == ""
    assert view.scan_lock_text.visible is False


def test_the_scan_screen_says_nothing_of_a_lock_before_the_first_status_and_when_scan_did_not_load(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = make_page()
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.tool_fields["scan"]["autofocus"].value = "required"
    view.tick()
    assert view.scan_lock_text.object == SCAN_NEEDS_A_LOCK
    # With no status nothing is known, so nothing is said (the view holds none until a tick).
    view._status = None
    view._draw_wells_scan_buttons()
    assert view.scan_lock_text.object == ""
    assert view.scan_lock_text.visible is False

    # `scan` did not load: its field is not on the screen, and the screen says why.
    unloaded = make_page(stubs=(Slow,))
    unloaded_view = PlatePageView(unloaded)
    _with_status(monkeypatch, unloaded, autofocus_locked=False)
    unloaded_view.refresh()
    unloaded_view.tick()
    assert "scan" not in unloaded_view.tool_runs
    assert unloaded_view.scan_lock_text.object == ""
    assert unloaded_view.scan_lock_text.visible is False


# --- m5 §25: how the scan focuses on the cells, the focus map and a map scan's checkpoint (#634) -----

ANCHOR_AT_B11 = (
    "Before you start: with Live, focus by eye on the cells near the centre of B11. "
    "That focus is the scan's starting point; each well is then anchored near its centre."
)
FOCUS_MAP_NONE_TEXT = (
    "No focus map kept yet: scan the wells with the autofocus locked first; "
    "the page keeps that scan as the map."
)
MAP_RESUME_NOTE = (
    "Continue the scan keeps the focus this scan started with: focusing again now "
    "changes nothing. Start again takes the focus as it is now."
)


def _seed_kept_map(page: PlatePage) -> Path:
    """The file the page keeps as the focus map: a run document holding the 10x's plan and its scan."""
    path = page.focus_map_path
    plan = _scan_plan_result()
    _seed(path, "scan-plan", plan, minute=1)
    _seed_scan(path, plan, minute=2)
    return path


def _focus_view(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> tuple[PlatePage, PlatePageView]:
    """The Scan screen over the real ``scan`` (its own ``cell_focus`` field) and a plan of B11, B2 and A1."""
    page = make_page(real=("scan-plan", "scan"), stubs=(Slow,))
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    view.tick()
    return page, view


def test_the_scan_screen_shows_cell_focus_and_with_map_the_focus_map_and_anchor_lines(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page, view = _focus_view(make_page, run_doc)
    field = view.tool_fields["scan"]["cell_focus"]
    shown = view.screens["scan"]
    # Above the action: the words, the tool's own field (the one instance), its "from" line and
    # the focus map pane, in that order (m5 §25 D2).
    assert shown[2:7] == [
        view.cell_focus_words,
        field,
        view.cell_focus_from_text,
        view.focus_map_text,
        view.scan_button,
    ]
    assert view.cell_focus_words.object == "How the scan focuses on the cells"
    assert view.cell_focus_from_text.object == "the tool's default: off"
    # The field is the one the expert view's section holds too (§17.2 D5).
    assert field in _objects(list(view.accordion.objects))
    # `off` (the default) says nothing more, and the pane takes no height.
    assert view.focus_map_text.object == ""
    assert view.focus_map_text.visible is False

    # Typed `map`, with nothing kept: how to get a map, and where the focus goes first. The
    # first well is the plan's visiting order (B11), which is not the plate order the title says.
    field.value = "map"
    assert view.scan_title_text.object == "Scan A1, B2 and B11"
    assert view.cell_focus_from_text.object == "typed on this page"
    assert view.focus_map_text.visible is True
    assert view.focus_map_text.object.split("\n") == [
        FOCUS_MAP_NONE_TEXT,
        ANCHOR_AT_B11,
    ]

    # The page keeps a map: the next redraw names the scan it is, in UTC (T0 + 2 minutes).
    _seed_kept_map(page)
    view.refresh()
    assert view.focus_map_text.object.split("\n") == [
        "Focus map: the scan of A1, B2 and B11 at Nikon 10X S Fluor, 2026-11-12 09:02 UTC, "
        "kept by the page in run.focus-map.json.",
        ANCHOR_AT_B11,
    ]

    # A typed `focus_map` is said as typed, and wins over the kept file.
    view.tool_fields["scan"]["focus_map"].value = "D:/runs/ten.json"
    assert view.focus_map_text.object.split("\n")[0] == (
        "Focus map: D:/runs/ten.json, typed on this page."
    )
    view.tool_fields["scan"]["focus_map"].value = ""

    # A kept file that cannot be read is said, with its reason, and never raises into the screen.
    page.focus_map_path.write_text("not json", encoding="utf-8")
    view.refresh()
    assert view.focus_map_text.object.split("\n")[0] == (
        "The kept focus map run.focus-map.json cannot be read (is not valid JSON: "
        "Expecting value (line 1, column 1); it was left as it is, restore it from a copy)."
    )

    # Any other mode is no map: the lines go and the pane takes no height.
    field.value = "per-field"
    assert view.focus_map_text.object == ""
    assert view.focus_map_text.visible is False
    assert view.cell_focus_from_text.object == "typed on this page"


def test_the_focus_map_file_is_read_by_a_redraw_and_never_by_a_tick_or_a_typed_field(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    # FM-145: the file is read once by ``refresh()`` and kept on the view; a tick and a typed
    # character read nothing, so a file that changed meanwhile is seen by the next redraw only.
    page, view = _focus_view(make_page, run_doc)
    reads: list[int] = []
    original = page.kept_focus_map

    def counting() -> Any:
        reads.append(1)
        return original()

    page.kept_focus_map = counting  # type: ignore[method-assign]
    try:
        view.tool_fields["scan"]["cell_focus"].value = "map"
        for _ in range(3):
            view.tick()
        assert reads == []
        _seed_kept_map(page)
        view.tick()
        assert view.focus_map_text.object.split("\n")[0] == FOCUS_MAP_NONE_TEXT
        view.refresh()
        assert reads == [1]
        assert "kept by the page in run.focus-map.json" in view.focus_map_text.object
    finally:
        del page.kept_focus_map


def test_the_wells_screens_time_line_says_the_focus_on_the_cells_is_not_counted(
    make_page: Callable[..., PlatePage], run_doc: Path
) -> None:
    page = make_page(real=("scan-plan", "scan"), stubs=(Slow,))
    _seed_plate(run_doc)
    _seed_plan(run_doc, _scan_plan_result(estimate_s=42.16))
    view = PlatePageView(page)
    view.refresh()
    view.tick()
    assert view.wells_known_block.object.split("\n")[2] == "Time: about 42 s"
    field = view.tool_fields["scan"]["cell_focus"]
    # Typed, without a refresh: the Time line follows the field as it follows the autofocus.
    field.value = "map"
    assert view.wells_known_block.object.split("\n")[2] == (
        "Time: about 42 s; the focus on the cells (cell_focus=map) is not counted"
    )
    field.value = "off"
    assert view.wells_known_block.object.split("\n")[2] == "Time: about 42 s"
    # A plan with no timing is still not counted, and still not a number (FM-170).
    _seed_plan(run_doc, _scan_plan_result(estimate_s=None))
    view.refresh()
    field.value = "per-well"
    assert view.wells_known_block.object.split("\n")[2] == (
        "Time: not known (no timing measured yet); the focus on the cells "
        "(cell_focus=per-well) is not counted"
    )


def _seed_stopped_scan(
    run_doc: Path, params: dict[str, Any], *, checkpoint: dict[str, Any] | None = None
) -> None:
    """A ``scan`` record STOPped, whose ``params`` are the start's (``runner.py`` writes them in the ``running`` record); with a checkpoint it can be continued."""
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt="a2",
            status=StageStatus.stopped,
            started_utc=T0 + timedelta(minutes=2),
            profile="demo",
            dry_run=False,
            smc_version="0",
            params=params,
            checkpoint={"taken": 4} if checkpoint is None else checkpoint,
            reads={"scan-plan": ReadRecord(plugin="scan-plan", attempt="a1")},
        ),
    )


def test_a_stopped_map_scan_says_continue_keeps_its_focus(
    page: PlatePage, run_doc: Path
) -> None:
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    _seed_stopped_scan(
        run_doc,
        {
            "cell_focus": "map",
            "focus_map": "/runs/run.focus-map.json",
            "autofocus": "off",
        },
    )
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    view.tick()
    # The two actions are offered, and under them the line that says which keeps the focus.
    assert view.scan_continue_button.visible is True
    assert view.scan_again_button.visible is True
    assert view.scan_map_note.visible is True
    assert view.scan_map_note.object == MAP_RESUME_NOTE
    scan = view.screens["scan"]
    assert scan.index(view.scan_map_note) == scan.index(view.scan_actions_text) + 1
    # It stays under the confirmation *Start again* asks (that line is another pane).
    _click(view.scan_again_button)
    assert view.scan_actions_text.visible is True
    assert view.scan_map_note.object == MAP_RESUME_NOTE

    # A scan of another focus says nothing of it: `per-field`, `off` and a record that holds no
    # such key are not a map.
    for params in ({"cell_focus": "per-field"}, {"cell_focus": "off"}, {}):
        _seed_stopped_scan(run_doc, params)
        view.refresh()
        assert view.scan_continue_button.visible is True
        assert view.scan_map_note.visible is False, params
        assert view.scan_map_note.object == ""


def test_a_stopped_map_scan_with_no_checkpoint_offers_no_actions_and_no_note(
    page: PlatePage, run_doc: Path
) -> None:
    # The note is about the record the two actions are offered for. A STOP in the first well keeps
    # no checkpoint (the record's own ``checkpoint`` is ``None``): there is nothing to continue.
    _seed_plate(run_doc)
    _seed_plan(run_doc)
    _seed_stopped_scan(run_doc, {"cell_focus": "map", "focus_map": "x.json"})
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt="a3",
            status=StageStatus.stopped,
            started_utc=T0 + timedelta(minutes=3),
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={"cell_focus": "map", "focus_map": "x.json"},
            reads={"scan-plan": ReadRecord(plugin="scan-plan", attempt="a1")},
        ),
    )
    view = PlatePageView(page)
    view.show_step("scan")
    view.refresh()
    view.tick()
    assert view.scan_continue_button.visible is False
    assert view.scan_map_note.visible is False


def test_the_focus_lines_are_plain_text_whatever_the_field_and_the_file_say(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    browser_text: Callable[[Any], str],
) -> None:
    # FM-139: what the operator typed, and a file name from outside, reach the screen as text.
    _page, view = _focus_view(make_page, run_doc)
    view.tool_fields["scan"]["cell_focus"].value = "map"
    view.tool_fields["scan"]["focus_map"].value = HOSTILE
    assert view.focus_map_text.object.split("\n")[0] == (
        f"Focus map: {HOSTILE}, typed on this page."
    )
    for pane in (
        view.cell_focus_words,
        view.cell_focus_from_text,
        view.focus_map_text,
        view.scan_map_note,
    ):
        assert type(pane) is TextPane
        assert browser_text(pane) == (pane.object or " ")


def test_the_kept_focus_map_is_what_its_run_document_says_and_never_raises(
    page: PlatePage, run_doc: Path
) -> None:
    # No file, no map: the Scan screen says so (FOCUS_MAP_NONE) and the click gives nothing.
    assert page.kept_focus_map() is None
    # A folder of that name is no file.
    page.focus_map_path.mkdir()
    assert page.kept_focus_map() is None
    page.focus_map_path.rmdir()

    # The copy of a 10x scan: its plan's wells and objective, and when its scan ended (T0 + 2 min).
    _seed_kept_map(page)
    kept = page.kept_focus_map()
    assert kept == KeptMap(
        file="run.focus-map.json",
        wells=("B11", "B2", "A1"),
        objective="Nikon 10X S Fluor",
        scanned_utc=T0 + timedelta(minutes=2),
        problem=None,
    )

    # A plan that does not say its objective is not guessed.
    plan = _scan_plan_result().model_copy(update={"objective": None})
    page.focus_map_path.unlink()
    _seed(page.focus_map_path, "scan-plan", plan, minute=1)
    _seed_scan(page.focus_map_path, plan, minute=2)
    assert page.kept_focus_map() == dataclasses.replace(kept, objective=None)

    # A copy with a plan and no scan, one that is not JSON and one that is not a run document are
    # each a line and no exception: the screen is drawn from them.
    page.focus_map_path.unlink()
    _seed(page.focus_map_path, "scan-plan", _scan_plan_result(), minute=1)
    held = page.kept_focus_map()
    assert held is not None
    assert held.problem == "it holds no scan"
    assert (held.wells, held.objective, held.scanned_utc) == ((), None, None)
    for text, why in (
        ("not json", "is not valid JSON: Expecting value (line 1, column 1)"),
        ("[1, 2]", "holds a JSON list, not an object"),
    ):
        page.focus_map_path.write_text(text, encoding="utf-8")
        unread = page.kept_focus_map()
        assert unread is not None
        assert unread.problem is not None
        assert unread.problem.startswith(why), unread.problem
        assert (unread.wells, unread.objective, unread.scanned_utc) == ((), None, None)


def _scan_record(result: dict[str, Any] | None) -> StageRecord:
    return StageRecord(
        plugin="scan",
        provides="scan",
        attempt="a2",
        status=StageStatus.done,
        started_utc=T0,
        finished_utc=T0,
        profile="demo",
        dry_run=False,
        smc_version="0",
        params={},
        result=result,
    )


def _frames(*foci: str | tuple[str, Any]) -> dict[str, Any]:
    """A scan result of frames of those ``focus`` states; a pair is a state and the frame's ``cell_focus`` record."""
    frames = []
    for item in foci:
        focus, cell_focus = item if isinstance(item, tuple) else (item, None)
        frame: dict[str, Any] = {"focus": focus}
        if cell_focus is not None:
            frame["cell_focus"] = cell_focus
        frames.append(frame)
    return {"frames": frames}


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        # Only the word `locked` names the plate's bottom (FM-154): an `unlocked` frame's Z is
        # where a search left it, `off` and `none` were never locked.
        (_frames("locked"), True),
        (_frames("unlocked", "none", "off"), False),
        (_frames("unlocked", "locked"), True),
        (_frames("off", "off", "locked"), True),
        # A frame locked and then swept (`cell_focus` per-field or per-well) has the sweep's Z:
        # it is no point of the map, and a scan made of such frames keeps nothing.
        (_frames(("locked", {"source": "swept", "dz_um": -0.02})), False),
        (_frames(("locked", {"source": "swept"}), "locked"), True),
        # What is not the shape of a scan's result is no frame, never an exception (FM-125).
        (None, False),
        ({}, False),
        ({"frames": []}, False),
        ({"frames": "locked"}, False),
        ({"frames": None}, False),
        ({"frames": ["locked", 3, None, ["locked"]]}, False),
        ({"frames": [{"focus": ["locked"]}, {}, {"focus": "locked"}]}, True),
    ],
)
def test_a_scan_is_kept_as_the_map_only_for_a_frame_the_autofocus_held_and_no_sweep_moved(
    result: dict[str, Any] | None, expected: bool
) -> None:
    holds = session_module._holds_a_locked_frame
    assert holds(_scan_record(result)) is expected


def test_the_kept_map_names_when_its_scan_ended_and_not_when_it_began(
    page: PlatePage,
) -> None:
    # A scan of several wells lasts tens of minutes: the line says the end (the plan's map is the
    # scan as it stands then), in another minute than the start.
    _seed_kept_map(page)
    record = RunDocument.load(page.focus_map_path).stages["scan"]
    ended = T0 + timedelta(minutes=17)
    write_stage(page.focus_map_path, record.model_copy(update={"finished_utc": ended}))
    kept = page.kept_focus_map()
    assert kept is not None
    assert kept.scanned_utc == ended
    assert record.started_utc != ended


def test_a_kept_file_the_page_cannot_hold_is_a_line_and_not_an_exception(
    make_page: Callable[..., PlatePage],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-98, FM-125: a hand-copied file nested past the parser's recursion limit, one with an
    # integer past its digit limit and a stat that is refused each end in the screen's line, and
    # never in ``refresh()``, which every run's end calls.
    page, view = _focus_view(make_page, run_doc)
    view.tool_fields["scan"]["cell_focus"].value = "map"
    for text in ("[" * 100_000, '{"schema_version": ' + "9" * 6000 + "}"):
        page.focus_map_path.write_text(text, encoding="utf-8")
        kept = page.kept_focus_map()
        assert kept is not None
        assert kept.problem
        assert (kept.wells, kept.objective, kept.scanned_utc) == ((), None, None)
        view.refresh()
        assert view.focus_map_text.object.split("\n")[0].startswith(
            "The kept focus map run.focus-map.json cannot be read ("
        )

    real_is_file = Path.is_file

    def refused(self: Path) -> bool:
        if self.name.endswith(".focus-map.json"):
            raise PermissionError(13, "Permission denied", str(self))
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", refused)
    # The click and the command read the same stat, and neither raises: the call goes as typed.
    pairs = ["cell_focus=map", "autofocus=off"]
    page.run("scan", pairs)
    assert page.join(BOUND_S)
    outcome = page.status().outcome
    assert outcome is not None
    assert outcome.startswith("scan: ParamsError: ")
    assert "set focus_map to a run document" in outcome
    assert "focus_map=" not in page.command_for("scan", pairs)
    view.refresh()
    assert view.focus_map_text.object.split("\n")[0].startswith(
        "The kept focus map run.focus-map.json cannot be read ("
    )


def test_a_scan_with_no_cell_focus_field_has_no_focus_block(page: PlatePage) -> None:
    # The stub scan of these tests takes no ``cell_focus``: its field is not on the screen, and the
    # lines that are about it are left out with it, as the Wells screen leaves out a tool that did
    # not load.
    view = PlatePageView(page)
    assert "cell_focus" not in view.tool_fields["scan"]
    shown = view.screens["scan"]
    for pane in (
        view.cell_focus_words,
        view.cell_focus_from_text,
        view.focus_map_text,
    ):
        assert pane not in shown
    view.refresh()
    view.tick()
    assert view.focus_map_text.visible is False
