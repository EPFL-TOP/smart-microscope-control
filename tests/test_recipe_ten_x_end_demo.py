"""The recipe's 10x end walked through the operator's tool on the demo-sample stand (m5 §30.12, #946).

After the map, version 7 finds the dark objects on the map's own frames (``objects``), chooses the
40x fields among them and orders them (``fields``) and writes the list for NIS-Elements with the
plate's shift added (``export``), with no ask; version 8 (#947) stops after the fields for the
operator to check them, and the list is written by the press that saves. These walks press the
tool's one button as
``tests/test_tool_demo.py`` does. Two kinds of algorithm run here:

* **Stand-ins under the collaborator's names**: the function the cells stage's ``dark-objects``
  branch calls is replaced by one that finds one object per frame, at its centre, of a class of
  its own; and the selector registry holds a ``low-mag-survey`` that keeps one field per well, at
  its first object. The recipe is not changed: what these walks prove is the stand's plumbing
  (D53), whatever the algorithm does.
* **The algorithm itself, at its defaults**, on cells the 10x sees as ``dark-objects`` reads them
  (``sample_stand.CELL_INTENSITY`` made dark and ``[sample] cell_radius_um = 6``, measured in
  m5 §30.12.1: 9 of 10 found, 8.1 µm across) and with the 40x imaging the plate shifted: the list
  is compared with where the cells are. Should a release of the algorithm find nothing on these
  cells, the sample here is adjusted, never the algorithm's defaults (#946's plan).
"""

from __future__ import annotations

import importlib.util
import math
import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from recipe_stand_ins import (
    STAND_IN_CLASS,
    StandInDetector,
    put_the_stand_ins,
)

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.kept import kept_path, stand_data_root
from smc.plugins.nis_export.format import decode
from smc.plugins.slots import (
    CellsResult,
    NisExportResult,
    ObjectiveShiftResult,
    RouteResult,
)
from smc.recipes.plate_to_nis import (
    NO_OBJECT,
    NO_Z,
    PLATE_TO_NIS,
    SELECTOR,
    WALL_MARGIN_UM,
)
from smc.run import RunDocument, StageStatus
from smc.testing import sample_stand, synthetic
from smc.ui.controller import PlatePage
from smc.ui.guide import SCAN_HALTED
from smc.ui.plate_page import plate_drawing
from smc.ui.tool import LABEL_TRY_AGAIN
from smc.ui.tool_page import ToolView

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
    # The detector's repeated detections are read from the process's memo (#1206).
    pytest.mark.usefixtures("contrast_memo"),
]

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
DARK_SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "dev" / "ui_snap_dark.py"
)
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: Bounded waits (FM-44).
WAIT_S = 600.0
#: The demo's cells as dark round things at the 10x (m5 §30.12.1, the plan's measured values).
DARK_INTENSITY = -2500.0
DARK_RADIUS_UM = 6.0
#: The 40x images the plate shifted by this, the 10x not at all: each axis over half the demo's
#: 40x field (512 px at 0.25 µm, 64 µm), so that a list not corrected misses the cells on both.
FORTY_SHIFT_UM = (80.0, -90.0)


def _profile(folder: Path, *, shifted: bool) -> Path:
    """A copy of ``demo-sample`` with cells of 6 µm, and the 40x shifted when ``shifted``."""
    text = DEMO_SAMPLE.read_text(encoding="utf-8")
    radius = next(
        line for line in text.splitlines() if line.startswith("cell_radius_um = ")
    )
    text = text.replace(radius, f"cell_radius_um = {DARK_RADIUS_UM}")
    if shifted:
        line = next(
            line
            for line in text.splitlines()
            if line.startswith("# objective_shift_um")
        )
        text = text.replace(
            line,
            f'objective_shift_um = {{ "{FORTY}" = [{FORTY_SHIFT_UM[0]}, '
            f"{FORTY_SHIFT_UM[1]}] }}",
        )
    path = folder / ("demo-sample-shifted.toml" if shifted else "demo-sample-dark.toml")
    path.write_text(text, encoding="utf-8")
    loaded = Profile.load(path)
    assert loaded.sample is not None
    assert loaded.sample.cell_radius_um == DARK_RADIUS_UM
    assert loaded.sample.objective_shift_um == (
        {FORTY: FORTY_SHIFT_UM} if shifted else {}
    )
    return path


def _open(profile: Path) -> Microscope:
    stand = Microscope.open(Profile.load(profile))
    # The demo moves at 10 mm/s, and a registration from the walls would take minutes.
    stand.core.setProperty("XY", "Velocity", "100000")
    return stand


def _keep_calibrations(profile: Path, scratch: Path) -> None:
    """A camera calibration measured at each objective, which the stand keeps (m3 §30.5)."""
    entry = load("camera-calibration")
    stand = _open(profile)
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


def _dark_script() -> ModuleType:
    """``scripts/dev/ui_snap_dark.py``, the one definition of the walks' glass (FM-368).

    Loaded under a name of the walks' own, so that a test module that loads the script for itself
    is not handed this one.
    """
    spec = importlib.util.spec_from_file_location("ui_snap_dark_walks", DARK_SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _draw_the_walks_glass(monkeypatch: pytest.MonkeyPatch) -> None:
    """The demo's cells drawn dark and its glass as ``/ui-check`` draws it, before any stand opens; undone at the end of the test.

    ``scatter_cells`` reads ``CELL_INTENSITY`` when it draws. The glass is two, chosen by the
    pixel size of the frame (``ui_snap_dark.smooth_glass``): the 10x's frames, which
    low-mag-survey reads, over texture 20 and noise 55, and the 40x's over the demo's own,
    texture 40 over noise 20. On the demo's own glass every tile of a 10x frame reads rough
    (above ``max_texture``, 0.32) and no field is kept, while texture 20 over noise 60 reads 0.25
    (measured for #946). Over the survey's glass the check of the scan objective's kept
    calibration could not tell its two peaks apart on some draws: every snap draws the next noise
    of one generator, and 5 walks of 48 failed over offsets of it, against 0 of 80 over the demo's
    own glass for the 40x (#1119). The survey's own margin, over 48 offsets: the 800 µm choice
    keeps 3 to 6 fields in B2 and 5 to 10 in B3. The sample is adjusted, never the algorithm's
    defaults.
    """
    monkeypatch.setattr(sample_stand, "CELL_INTENSITY", DARK_INTENSITY)
    # ``smooth_glass`` assigns the name itself: set to itself here, it is put back after the test.
    monkeypatch.setattr(sample_stand, "PlateSample", sample_stand.PlateSample)
    _dark_script().smooth_glass()


@pytest.fixture(autouse=True)
def _a_sample_the_survey_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """The walks' glass, before any stand opens (``_draw_the_walks_glass``)."""
    _draw_the_walks_glass(monkeypatch)


@pytest.fixture
def make_view(
    mm_available: bool, tmp_path: Path
) -> Iterator[Callable[[Path], ToolView]]:
    """The tool over a new run document on a copy of ``demo-sample``, its calibrations kept first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    opened: list[Microscope] = []
    pages: list[PlatePage] = []

    def make(profile: Path) -> ToolView:
        _keep_calibrations(profile, tmp_path / "scratch.json")
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(profile)
            opened.append(stand)
            return stand

        page = PlatePage.closed(Profile.load(profile), run_doc, opener=opener)
        pages.append(page)
        view = ToolView(page)
        view.tick()
        return view

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in opened:
            stand.close()


def _press(view: ToolView) -> list[str]:
    """Press the one button and tick until the worker ends; the screens drawn, in order, with no repeat."""
    view.on_button()
    assert view.state is not None
    seen = [view.state.screen]
    deadline = time.monotonic() + WAIT_S
    while not view.page.join(0.05):
        view.tick()
        assert view.state is not None
        if view.state.screen != seen[-1]:
            seen.append(view.state.screen)
        assert time.monotonic() < deadline, "the recipe did not end"
    view.tick()
    if view.state.screen != seen[-1]:
        seen.append(view.state.screen)
    return seen


def _tap(view: ToolView, well: str) -> None:
    drawing = plate_drawing(view.page.view(), label=None, frame_wells=())
    x_um, y_um = next(w for w in drawing.wells if w.name == well).center_um
    view.on_tap(SimpleNamespace(x=x_um, y=y_um))


def _to_the_lock(view: ToolView) -> None:
    """The tool's first two presses, B2 and B3 tapped, and the operator's lock at the 10x."""
    assert _press(view) == ["going", "plate"]
    _tap(view, "B2")
    _tap(view, "B3")
    assert _press(view) == ["going", "focus"]
    view.lock_button.clicks += 1
    assert view.page.join(WAIT_S), "the engage did not end"


def _to_the_focus_at_the_scan_objective(view: ToolView) -> None:
    """The third and fourth presses: the registration and B3's plane, to its confirmation (#926), then the map and the turn, to the question of the scan objective's focus (m5 §30.14 D71)."""
    assert _press(view) == ["going", "focus"], view.ended_outcome.object
    assert view.state is not None
    assert view.state.ask == "well-plane B3"
    assert _press(view) == ["going", "focus"], view.ended_outcome.object
    assert view.state is not None
    assert view.state.ask == "focus-scan"


def _to_the_choice(view: ToolView) -> None:
    """The presses to the scan objective's focus, then the one that answers it: the check, the shift, the objects and the fields, to the question of the fields' choice (#947, #988)."""
    _to_the_focus_at_the_scan_objective(view)
    assert _press(view) == ["going", "choice"], view.ended_outcome.object


def _save_the_list(view: ToolView) -> None:
    """The last press: the operator saves the list of the choice shown; the recipe ends."""
    assert _press(view) == ["going", "done"], view.ended_outcome.object


@pytest.fixture
def stand_in(monkeypatch: pytest.MonkeyPatch) -> StandInDetector:
    return put_the_stand_ins(monkeypatch)


def _defaults_with(plugin: str, *pairs: str) -> dict[str, Any]:
    """What a stage record's ``params`` holds for a run given ``pairs`` alone: every other field its default."""
    entry = load(plugin)
    dumped: dict[str, Any] = parse_params(entry.plugin.Params, list(pairs)).model_dump(
        mode="json"
    )
    return dumped


def _ended(view: ToolView, step: str) -> list[str | None]:
    timeline = RunDocument.load(view.page.run_doc).recipe
    assert timeline is not None
    return [
        e.how
        for e in timeline.events
        if e.step == step and e.action is None and e.kind == "ended"
    ]


def test_the_recipe_runs_a_stand_in_detector_and_selector_under_their_names(
    make_view: Callable[[Path], ToolView], stand_in: StandInDetector, tmp_path: Path
) -> None:
    view = make_view(_profile(tmp_path, shifted=False))
    _to_the_lock(view)

    # The third press goes from the registration to B3's plane (#926), the fourth to the scan
    # objective's focus, the fifth from there to the fields' choice with no question between
    # (D51); the last saves the list (m5 §34 D1).
    _to_the_choice(view)
    _save_the_list(view)

    doc = RunDocument.load(view.page.run_doc)
    timeline = doc.recipe
    assert timeline is not None
    assert (timeline.recipe, timeline.version) == ("plate-to-nis", PLATE_TO_NIS.version)
    assert [e.action for e in timeline.events if e.kind == "asked"] == [
        "ask plate-on",
        "ask focus-map",
        "ask well-plane B3",
        "ask focus-scan",
        "ask choice",
    ]
    # The detector by its name, run on the map's frames, its class read back by the route.
    # Only the recipe's pair, every other parameter the stage's own default: the profile's
    # [suggest.cells] (detector=blobs on demo-sample) is not read (D52).
    cells = doc.stages["cells"]
    assert cells.params == _defaults_with("cells", "detector=dark-objects")
    found = CellsResult.model_validate(cells.result)
    assert found.model == "dark-objects"
    assert found.classes == (STAND_IN_CLASS,)
    assert stand_in.calls, "the stand-in was not called"
    # The selector by its name, at the scan objective, with the wall margin and the labels the
    # record holds; no other pair of the profile's or the preset's.
    route = doc.stages["route"]
    assert route.params == _defaults_with(
        "route",
        f"selector={SELECTOR}",
        f"objective={FORTY}",
        f"wall_margin_um={WALL_MARGIN_UM:g}",
        f'labels=["{STAND_IN_CLASS}"]',
    )
    assert route.params["labels"] == [STAND_IN_CLASS]
    routed = RouteResult.model_validate(route.result)
    assert routed.labels == (STAND_IN_CLASS,)
    assert routed.objective == FORTY
    # D54: the stand-in's name and its parameters with the default resolved; the orderer too.
    assert routed.selector is not None
    assert (routed.selector.name, routed.selector.params) == (
        "low-mag-survey",
        {"per_well": 1},
    )
    assert routed.orderer is not None
    assert routed.orderer.name == "nearest"
    assert {stop.well for stop in routed.positions} == {"B2", "B3"}
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    assert exported.positions == len(routed.positions)
    assert exported.z_mode == "none"
    # The done screen says what the list does not carry (D57); no well is left out.
    assert view.done_notes.object == NO_Z.format(scan=FORTY)
    assert view.done_notes.visible
    assert 'href="/run-files/' in view.done_link.object


def test_a_stop_in_objects_is_ended_and_try_again_resumes_the_count_and_reaches_the_list(
    make_view: Callable[[Path], ToolView], stand_in: StandInDetector, tmp_path: Path
) -> None:
    # D58: STOP at the first frame of the second well the stage reads. The step ends `stopped`
    # and the fields are not chosen; after Resume, Try again continues the cells from their
    # checkpoint, and the first well's frames are not read again.
    view = make_view(_profile(tmp_path, shifted=False))
    _to_the_lock(view)
    _to_the_focus_at_the_scan_objective(view)
    page = view.page

    def stop_in_the_second_well(well: str) -> None:
        if stand_in.calls and well != stand_in.calls[0] and not page.status().halted:
            page.stop()
            stand_in.on_call = lambda well: None

    stand_in.on_call = stop_in_the_second_well

    screens = _press(view)

    assert screens[-1] == "ended"
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "objects")
    assert view.button.label == LABEL_TRY_AGAIN
    assert _ended(view, "objects") == ["stopped"]
    assert _ended(view, "fields") == []
    stopped = RunDocument.load(page.run_doc).stages["cells"]
    assert stopped.status is StageStatus.stopped
    first = stand_in.calls[0]
    assert stopped.checkpoint is not None
    assert stopped.checkpoint["wells_done"] == [first]
    read_in_the_first = stand_in.calls.count(first)

    # Before Resume the press says so and writes nothing; after it, the same button continues.
    view.button.clicks += 1
    assert view.message.object == SCAN_HALTED
    view.resume_button.clicks += 1
    assert not page.status().halted
    assert _press(view)[-1] == "choice"
    _save_the_list(view)

    assert stand_in.calls.count(first) == read_in_the_first
    doc = RunDocument.load(page.run_doc)
    assert doc.stages["cells"].status is StageStatus.done
    assert _ended(view, "objects") == ["stopped", "done"]
    routed = RouteResult.model_validate(doc.stages["route"].result)
    assert {stop.well for stop in routed.positions} == {"B2", "B3"}


def test_a_well_with_no_object_is_named_and_the_other_wells_list_is_written(
    make_view: Callable[[Path], ToolView], stand_in: StandInDetector, tmp_path: Path
) -> None:
    # D57: a well is never a reason to fail the fields or the list.
    stand_in.empty = {"B3"}
    view = make_view(_profile(tmp_path, shifted=False))
    _to_the_lock(view)

    _to_the_choice(view)
    _save_the_list(view)

    doc = RunDocument.load(view.page.run_doc)
    routed = RouteResult.model_validate(doc.stages["route"].result)
    assert {stop.well for stop in routed.positions} == {"B2"}
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    points: Any = decode((view.page.run_doc.parent / exported.file).read_bytes())
    assert len(points) == len(routed.positions)
    assert all("_B2_" in point.name for point in points)
    left_out = NO_OBJECT.format(well="B3", map=TEN)
    assert view.done_notes.object.splitlines() == [
        left_out,
        NO_Z.format(scan=FORTY),
    ]
    # The session's last line names the well too, after the file.
    status = view.page.status()
    assert status.outcome is not None
    assert status.outcome.endswith(f"; left out of the list: {left_out}"), (
        status.outcome
    )
    # A click after the end (the bench's) says the same wells again, and runs nothing.
    view.page.session.run_recipe(PLATE_TO_NIS)
    assert view.page.join(WAIT_S), "the click after the end did not end"
    again = view.page.status().outcome
    assert again is not None
    assert again.endswith(
        f"; left out of the list: {left_out}; start a new plate on the operator's tool"
    ), again


def test_the_walks_draw_each_objectives_frames_over_the_glass_it_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Under the walks' own autouse fixture, which this calls no helper of: the 10x's frames (1 um
    # a pixel) over the survey's glass, the 40x's (0.25 um) over the demo's own, where the check of
    # the kept calibration has room, and the cells dark. One glass for both passed on the draw of
    # the noise it had (FM-368, #1119: 5 walks of 48 over offsets). No stand is opened.
    drawn: list[tuple[float, float, float]] = []

    def spy(self: Any, *args: Any, pixel_size_um: float, **kwargs: Any) -> None:
        drawn.append((pixel_size_um, self.texture_std, self.noise_std))

    monkeypatch.setattr(synthetic.PlateSample, "render", spy)
    sample = sample_stand.PlateSample("96-well")

    for pixel_um in (1.0, 0.25):
        sample.render(0.0, 0.0, 0.0, shape=(8, 8), pixel_size_um=pixel_um)

    assert drawn == [(1.0, 20.0, 55.0), (0.25, 40.0, 20.0)]
    assert sample_stand.CELL_INTENSITY == DARK_INTENSITY


# --- the algorithm itself ------------------------------------------------------------------


def test_the_list_lands_on_the_cells_with_the_objective_shift(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    # The first test that compares the list with where the cells are (#946): the real
    # dark-objects and low-mag-survey at their defaults, #924's step measuring the 40x's shift,
    # and nis-export adding it. Under the 40x a cell is centred at its position plus the shift,
    # so that is where each point of the list must be, within half a 40x field.
    profile = _profile(tmp_path, shifted=True)
    view = make_view(profile)
    _to_the_lock(view)

    _to_the_choice(view)
    _save_the_list(view)

    doc = RunDocument.load(view.page.run_doc)
    shift = ObjectiveShiftResult.model_validate(doc.stages["objective-shift"].result)
    assert shift.shift_xy_um is not None, shift.problem
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    assert exported.offset_um == shift.shift_xy_um
    routed = RouteResult.model_validate(doc.stages["route"].result)
    assert routed.selector is not None
    assert routed.selector.name == "low-mag-survey"
    points: Any = decode((view.page.run_doc.parent / exported.file).read_bytes())
    assert points, "the list is empty"
    loaded = Profile.load(profile)
    assert loaded.sample is not None
    cells = [
        (blob.x_um, blob.y_um) for blob in sample_stand.scatter_cells(loaded.sample)
    ]
    half_x, half_y = routed.fov_um[0] / 2.0, routed.fov_um[1] / 2.0
    dx, dy = FORTY_SHIFT_UM

    def lands(x_um: float, y_um: float) -> bool:
        return any(
            abs(x_um - (cx + dx)) <= half_x and abs(y_um - (cy + dy)) <= half_y
            for cx, cy in cells
        )

    missed = [p.name for p in points if not lands(p.x_um, p.y_um)]
    assert missed == [], (missed, shift.shift_xy_um, routed.fov_um)
    # The route's own stops, not corrected, do not all land: the test can fail without the
    # shift.
    stops = sorted(routed.positions, key=lambda stop: stop.order)
    assert not all(lands(stop.x_um, stop.y_um) for stop in stops)
    assert math.dist(shift.shift_xy_um, FORTY_SHIFT_UM) < 5.0, shift.shift_xy_um
    # The shift was measured, so the done screen says only what the list does not carry.
    assert view.done_notes.object == NO_Z.format(scan=FORTY)
