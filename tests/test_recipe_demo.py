"""The recipe from the plate to the NIS list, end to end on the demo-sample stand (m5 §28.5, #772).

What the Ti2-E's next visit times as the baseline (ADR-0012 *The time budget*), with the
operator's three answers supplied by the test: the plate chosen and B2, B3 clicked, then a press
of *Run the recipe* at each of the three asks. The stand is ``demo-sample`` with the demo stage's
``Velocity`` raised, as ``test_plate_page_forty_walk_demo.py``'s ``Rig`` has it; it is opened by
the page's own Connect, the recipe's first step. The kept calibrations come first, from a
measurement of ``camera-calibration`` at each objective into a scratch run document (a
measurement that succeeds is kept, m3 §30.5); ``SMC_STAND_DATA`` is the test's own folder (the
autouse fixture of ``tests/conftest.py``).
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.kept import kept_path, stand_data_root
from smc.plugins.nis_export.format import decode
from smc.plugins.slots import NisExportResult, PlateResult, RouteResult
from smc.recipes import PLATE_TO_NIS, timeline_summary
from smc.recipes.plate_to_nis import ASK_FOCUS_REGISTER, ASK_FOCUS_SCAN, ASK_PLATE_ON
from smc.run import RecipeEvent, RunDocument, StageStatus
from smc.run.files import retry_on_permission_error
from smc.ui.controller import PlatePage
from smc.ui.guide import RECIPE_DRY_RUN_END

pytestmark = pytest.mark.demo

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: Bounded waits (FM-44): a 40x scan of two wells at the profile's coverage is about a minute.
WAIT_S = 600.0
ASKS = {
    "plate-on": ASK_PLATE_ON.format(register=TEN, scan=FORTY),
    "focus-register": ASK_FOCUS_REGISTER.format(well="B2", register=TEN),
    "focus-scan": ASK_FOCUS_SCAN.format(well="B2", scan=FORTY),
}


def _open(*, dry_run: bool = False) -> Microscope:
    stand = Microscope.open(Profile.load(DEMO_SAMPLE), dry_run=dry_run)
    # The demo moves at 10 mm/s, and a registration from the walls would take minutes.
    stand.core.setProperty("XY", "Velocity", "100000")
    return stand


def _keep_calibrations(scratch: Path) -> None:
    """A camera calibration measured at each objective, which the stand keeps (m3 §30.5)."""
    entry = load("camera-calibration")
    stand = _open()
    try:
        turret = stand.require(ObjectiveTurret)
        for label in (FORTY, TEN):
            turret.select(label, confirm=True)
            record = run_plugin(
                entry.plugin,
                stand,
                parse_params(entry.plugin.Params, []),
                scratch,
                plugin_version=entry.version,
            )
            assert record.status is StageStatus.done, record.error
            assert kept_path(
                stand_data_root(), "camera-calibration", "demo-sample", label
            ).is_file()
    finally:
        stand.close()


@pytest.fixture
def opened(mm_available: bool, tmp_path: Path) -> Iterator[list[Microscope]]:
    """The stands the page's Connect opened; each closed after the test. The calibrations are kept first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json")
    found: list[Microscope] = []
    try:
        yield found
    finally:
        for stand in found:
            stand.close()


@pytest.fixture
def make_page(
    opened: list[Microscope], tmp_path: Path
) -> Iterator[Callable[..., PlatePage]]:
    pages: list[PlatePage] = []

    def make(*, dry_run: bool = False) -> PlatePage:
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(dry_run=dry_run)
            opened.append(stand)
            return stand

        page = PlatePage.closed(
            Profile.load(DEMO_SAMPLE), run_doc, dry_run=dry_run, opener=opener
        )
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()


def _click(page: PlatePage) -> str:
    page.run_recipe()
    assert page.join(WAIT_S), "the recipe did not end"
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


def _events(page: PlatePage) -> list[RecipeEvent]:
    timeline = RunDocument.load(page.run_doc).recipe
    assert timeline is not None
    return list(timeline.events)


def _to_the_focus_at_the_forty(page: PlatePage) -> None:
    """The first three clicks: the stand, the plate and B2, B3 clicked, the focus at the 10x."""
    assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
    assert page.connected
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASKS['focus-register']}"
    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"


def test_the_recipe_runs_from_connect_to_the_nis_file_with_three_answers(
    make_page: Callable[..., PlatePage], capsys: pytest.CaptureFixture[str]
) -> None:
    page = make_page()
    _to_the_focus_at_the_forty(page)

    outcome = _click(page)

    doc = RunDocument.load(page.run_doc)
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    file = page.run_doc.parent / exported.file
    assert outcome.startswith("Run the recipe: done in "), outcome
    assert outcome.endswith(f" min, 3 operator actions: {file}"), outcome
    # The thirteen steps, each ended done once; the three answers are the operator's actions.
    timeline = doc.recipe
    assert timeline is not None
    summary = timeline_summary(timeline)
    assert [step.step for step in summary.steps] == [s.key for s in PLATE_TO_NIS.steps]
    assert all(step.ends == ("done",) for step in summary.steps), summary.steps
    assert summary.operator_actions == 3
    assert summary.total_minutes is not None
    assert all(step.minutes >= step.operator_minutes >= 0 for step in summary.steps)
    # The registration's wells are smc's (m5 §28.2 D3, m3 §33): no reference was given, and
    # the wells measured are the rule's for the demo-sample's 96-well plate, not turned, with
    # the holder at the origin and no soft limits: the corner A1, the opposite corner H12,
    # then A9 (68.5 mm from the nearer of the two, as H4 is, and A9 first in the plate's
    # order). The wells clicked, B2 and B3, are the wells scanned only.
    walls = doc.stages["plate-walls"]
    assert walls.status is StageStatus.done
    plate = PlateResult.model_validate(walls.result)
    assert plate.method == "wall-images"
    assert plate.objective == TEN
    assert walls.params["refs"] == []
    assert plate.walls is not None
    assert plate.walls.chosen is True
    assert plate.walls.passed_over == ()
    assert [ref.well for ref in plate.refs] == ["A1", "H12", "A9"]
    # The scan is the 40x's, of the wells clicked, its plan from the 40x's own calibration.
    plan = doc.stages["scan-plan"]
    assert plan.params["objective"] == FORTY
    assert plan.params["wells"] == "B2,B3"
    assert plan.params["calibration"] is not None
    assert doc.stages["camera-calibration"].result is not None
    assert doc.stages["camera-calibration"].result["objective"] == TEN
    assert doc.stages["cells"].status is StageStatus.done
    # The list decodes, one point per stop of the route, in the route's order.
    routed = RouteResult.model_validate(doc.stages["route"].result)
    assert routed.objective == FORTY
    points: Any = decode(file.read_bytes())
    stops = sorted(routed.positions, key=lambda stop: stop.order)
    assert [point.name for point in points] == [stop.name for stop in stops]
    assert len(stops) > 0
    # What the hardware session reports: the thirteen steps and the three actions.
    script = _recipe_times()
    assert script.main([str(page.run_doc)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "recipe plate-to-nis v1"
    assert [line.split()[0] for line in printed[2:-1]] == [
        s.key for s in PLATE_TO_NIS.steps
    ]
    assert printed[-1].endswith(" min, 3 operator actions")


def _recipe_times() -> ModuleType:
    """``scripts/dev/recipe_times.py``, loaded as ``tests/test_dev_point.py`` loads ``point.py``."""
    path = Path(__file__).resolve().parents[1] / "scripts" / "dev" / "recipe_times.py"
    spec = importlib.util.spec_from_file_location("recipe_times_demo", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_a_missing_kept_calibration_stops_at_calibrate_scan_and_the_next_click_resumes_there(
    make_page: Callable[..., PlatePage],
) -> None:
    kept = kept_path(stand_data_root(), "camera-calibration", "demo-sample", FORTY)
    aside = kept.with_name(kept.name + ".aside")
    # Retried as the writers retry a replace: the file was written a moment ago (FM-24).
    retry_on_permission_error(lambda: kept.rename(aside))
    page = make_page()
    _to_the_focus_at_the_forty(page)

    outcome = _click(page)

    title = f"The camera at {FORTY}"
    assert outcome.startswith(f"Run the recipe stopped at {title}: "), outcome
    # The plugin's own words, which name the expert (D4).
    assert (
        f"no camera calibration is kept for demo-sample at {FORTY}: an expert runs "
        "camera-calibration there, on a field with cells"
    ) in outcome
    walls_attempt = RunDocument.load(page.run_doc).stages["plate-walls"].attempt

    # Put back, the next click resumes at that step: no ask, no registration again. The wells
    # emptied after it stop the recipe at the fields, which is all this test needs.
    retry_on_permission_error(lambda: aside.rename(kept))
    page.select_text("")
    outcome = _click(page)

    assert outcome == (
        "Run the recipe stopped at The fields: Field layout: click the wells to scan on "
        "the map"
    )
    events = _events(page)
    calibrated = [e for e in events if e.step == "calibrate-scan" and e.action is None]
    assert [(e.kind, e.how) for e in calibrated] == [
        ("started", None),
        ("ended", "failed"),
        ("started", None),
        ("ended", "done"),
    ]
    assert sum(1 for e in events if e.kind == "asked") == 3
    assert [e.action for e in events if e.action == "plate-walls"] == [
        "plate-walls",
        "plate-walls",
    ]
    assert RunDocument.load(page.run_doc).stages["plate-walls"].attempt == walls_attempt
    held = page.calibrations_folder / "position-1.json"
    calibration = RunDocument.load(held).stages["camera-calibration"]
    assert calibration.status is StageStatus.done
    assert calibration.result is not None
    assert calibration.result["objective"] == FORTY


def test_a_dry_run_recipe_ends_after_the_scan_and_says_why(
    make_page: Callable[..., PlatePage], opened: list[Microscope]
) -> None:
    page = make_page(dry_run=True)
    assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASKS['focus-register']}"

    # A dry run turns no turret: it stops at the turn and says so (the layer logs the turn).
    outcome = _click(page)
    assert outcome == (
        f"Run the recipe stopped at {FORTY} in place: a dry run turns no turret: {TEN} "
        f"is in place, not {FORTY}, so the steps from here need the stand"
    )
    doc = RunDocument.load(page.run_doc)
    # The registration is plate-registration from the same references (D9).
    assert doc.stages["plate-registration"].status is StageStatus.done
    assert "plate-walls" not in doc.stages

    # The operator turns it at the stand (the core, below the layer that a dry run holds back):
    # the next click goes on from the turn, through the 40x's kept calibration, unchecked.
    [stand] = opened
    stand.core.setStateLabel("Objective", FORTY)
    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"
    outcome = _click(page)

    assert outcome == f"Run the recipe: {RECIPE_DRY_RUN_END}"
    doc = RunDocument.load(page.run_doc)
    assert doc.stages["scan"].status is StageStatus.done
    assert doc.stages["scan"].dry_run is True
    for stage in ("cells", "density", "route", "report", "nis-export"):
        assert stage not in doc.stages
    # Nothing of the steps after the scan is in the timeline: a dry run makes none.
    assert {e.step for e in _events(page)} <= {s.key for s in PLATE_TO_NIS.steps[:11]}
