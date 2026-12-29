"""A well no anchor sweep found a peak in, asked of the operator and scanned at their focus, on the demo (m3 §21.12.8, #804).

With ``unanchored=ask`` a ``map`` scan anchors every well before its first field, and
a well with no anchor ends the attempt with one question naming it; the resume reads
the operator's focus in that well as its anchor, before anything moves, and asks the
next such well or scans.

The rig is ``tests/test_scan_map_start_plane_demo.py``'s: plan A1, A2, B2 of 2 x 2
fields, a map of locked frames at ``MAP_Z_UM`` over each well, the operator's start in
A1. Its camera gives a flat frame while the stage stands within 3000 µm of a well's
centre named in ``flat``: no sweep there finds a peak. Every expected text is written
here, from m3 §21.12.8, and never read from the code under test (FM-124).
"""

from __future__ import annotations

import shutil
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from pydantic import ValidationError
from pymmcore_plus import CMMCorePlus

from smc.hardware import Microscope
from smc.hardware.capabilities import XY, Camera, Limits, XYStage, ZStage
from smc.hardware.profile import Profile
from smc.plugins import PluginRunError, Progress, run_plugin
from smc.plugins.geometry import pixel_matrix
from smc.plugins.scan import plugin as scan_plugin
from smc.plugins.scan.plugin import ScanCheckpoint, ScanParams, ScanPlugin
from smc.plugins.scan_plan.plugin import ScanPlanParams, ScanPlanPlugin
from smc.plugins.slots import (
    FocusAnchor,
    FocusMapUse,
    PlateResult,
    ScanFrame,
    ScanPlanResult,
    ScanResult,
)
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.run.document import ReadRecord
from smc.testing.synthetic import PlateSample, SampleCamera

pytestmark = [
    pytest.mark.demo,
    # The demo's XY travels at 100 000 mm/s, not its 10: no test sleeps on it (#1206).
    pytest.mark.usefixtures("fast_demo_xy"),
]

SHAPE = (96, 128)  # (height, width): not square, on purpose (FM-73)
PIXEL_UM = 1.0
IN_PLACE = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
PLAN = {"wells": "A1,A2,B2", "rows": 2, "columns": 2, "clip_to_well": False}
#: The wells' centres on the demo's 96-well plate, A1 at the stage's origin.
CENTRES_UM = {"A1": (0.0, 0.0), "A2": (9000.0, 0.0), "B2": (9000.0, -9000.0)}
#: The map's locked frames: a 5 x 5 grid, 100 µm apart, over each well.
MAP_GRID_UM = (-200.0, -100.0, 0.0, 100.0, 200.0)
#: The map's Z everywhere.
MAP_Z_UM = 10.0
#: Where the operator focuses at the start, in A1: on the sample's sharp plane (Z 0,
#: ``SampleCamera``'s), 10.0 µm under the map, so that every anchor's sweep is
#: centred on it.
START_Z_UM = 0.0
#: The operator's answer: 9.0 µm under the map, in the asked well.
ANSWER_Z_UM = MAP_Z_UM - 9.0
#: The sweeps of the anchors: small, so that a scan stays short.
FOCUS: dict[str, object] = {"focus_range_um": 10.0, "focus_step_um": 2.0}
#: How near a well's centre the camera sees nothing: the well, not its neighbours.
FLAT_WITHIN_UM = 3000.0


class _Stage:
    """The demo's XY stage, counting moves; ``before_move`` runs before each one."""

    def __init__(self, inner: XYStage) -> None:
        self.inner = inner
        self.moves = 0
        self.before_move: Callable[[], None] | None = None

    def position_um(self) -> XY:
        return self.inner.position_um()

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        if self.before_move is not None:
            self.before_move()
        self.moves += 1
        return self.inner.move_to_um(x_um, y_um)

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        raise AssertionError("the scan makes no relative move")

    def wait(self, timeout_s: float | None = None) -> None:
        self.inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self.inner.is_busy()

    def stop(self) -> None:
        self.inner.stop()

    def limits_um(self) -> tuple[Limits, Limits] | None:
        return self.inner.limits_um()


class _Camera(SampleCamera):
    """A sample camera that counts snaps, and sees nothing near the centre of a well in ``flat``."""

    def __init__(self, microscope: Microscope) -> None:
        super().__init__(microscope, PlateSample(), pixel_size_um=PIXEL_UM, shape=SHAPE)
        self.snaps = 0
        self.flat: set[str] = set()
        self.where: Callable[[], XY] | None = None

    def snap(self) -> npt.NDArray[np.uint16]:
        self.snaps += 1
        if self.flat and self.where is not None:
            here = self.where()
            for well in self.flat:
                cx, cy = CENTRES_UM[well]
                if np.hypot(here.x_um - cx, here.y_um - cy) <= FLAT_WITHIN_UM:
                    return np.full(SHAPE, 1000, dtype=np.uint16)
        return super().snap()


class _Z:
    """The stand's focus drive, counting moves; it implements the seven methods of ``ZStage``."""

    def __init__(self, inner: ZStage) -> None:
        self.inner = inner
        self.moves = 0

    def position_um(self) -> float:
        return self.inner.position_um()

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        self.moves += 1
        return self.inner.move_to_um(z_um, keep_autofocus=keep_autofocus)

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        self.moves += 1
        return self.inner.move_by_um(dz_um, force=force, keep_autofocus=keep_autofocus)

    def wait(self, timeout_s: float | None = None) -> None:
        self.inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self.inner.is_busy()

    def stop(self) -> None:
        self.inner.stop()

    def limits_um(self) -> Limits | None:
        return self.inner.limits_um()


@dataclass
class _Rig:
    microscope: Microscope
    stage: _Stage
    camera: _Camera
    z: _Z
    run_doc: Path
    focus_map: Path

    @property
    def run_dir(self) -> Path:
        return self.run_doc.parent

    def operator_focuses(self, x_um: float, y_um: float, z_um: float) -> None:
        """The operator at the stand: XY and Z moved by hand, not counted as the scan's."""
        self.stage.inner.move_to_um(x_um, y_um)
        self.z.inner.move_to_um(z_um)

    def reset_counts(self) -> None:
        self.stage.moves = 0
        self.z.moves = 0
        self.camera.snaps = 0


def _seed_plate(path: Path) -> None:
    """A ``plate`` registered under the 40X, ``done``."""
    plate = PlateResult.model_validate(
        {
            "plate": "96-well",
            "a1_center_xy_um": (0.0, 0.0),  # PlateSample puts A1 at the origin
            "rotation_deg": 0.0,
            "method": "wall-images",
            "residual_um": None,
            "scale_error": None,
            "n_refs": 0,
            "objective": FORTY,
            "focus_z_um": None,
        }
    )
    then = datetime(2026, 12, 4, 9, 30, tzinfo=timezone.utc)
    write_stage(
        path,
        StageRecord(
            plugin="plate-walls",
            provides="plate",
            attempt="a1",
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


def _map_frames() -> list[ScanFrame]:
    """The map's locked frames: a grid over each of the plan's wells, all at ``MAP_Z_UM``."""
    frames: list[ScanFrame] = []
    for well, (cx, cy) in CENTRES_UM.items():
        k = 0
        for dy in MAP_GRID_UM:
            for dx in MAP_GRID_UM:
                frames.append(
                    ScanFrame(
                        well=well,
                        index=k,
                        name=f"{well}_{k:04d}",
                        file=f"scan/000000000000/{well}/{well}_{k:04d}.tif",
                        x_um=cx + dx,
                        y_um=cy + dy,
                        z_um=MAP_Z_UM,
                        focus="locked",
                        pfs_offset=4242.0,
                        t_s=float(k),
                    )
                )
                k += 1
    return frames


def _seed_map(run_doc: Path) -> Path:
    """A copy of the run document with a scan under the 40X's lock in it: the focus map."""
    path = run_doc.parent / "run-40x-map.json"
    shutil.copyfile(run_doc, path)
    then = datetime(2026, 12, 4, 9, 40, 5, tzinfo=timezone.utc)
    write_stage(
        path,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt="m1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=ScanResult(
                folder="scan/000000000000",
                objective=FORTY,
                pixel_size_um=PIXEL_UM,
                matrix_um_per_px=pixel_matrix(PIXEL_UM),
                image_shape_px=SHAPE,
                exposure_ms=10.0,
                frames=tuple(_map_frames()),
                failed=(),
            ).model_dump(mode="json"),
            reads={"plate": ReadRecord(plugin="plate-walls", attempt="a1")},
        ),
    )
    return path


@pytest.fixture
def open_rig(demo_core: CMMCorePlus, tmp_path: Path) -> Iterator[Callable[..., _Rig]]:
    """A factory of the demo stand with a seeded plate, a plan and a map, closed afterwards.

    Z stands at ``START_Z_UM`` and XY at the demo's origin, A1's centre: the operator
    focused in A1. ``flat`` names the wells whose anchor sweeps find no peak.
    """
    opened: list[Microscope] = []

    def make(*, flat: tuple[str, ...] = (), dry_run: bool = False) -> _Rig:
        microscope = Microscope.from_core(demo_core, Profile.demo(), dry_run=dry_run)
        opened.append(microscope)
        run_doc = tmp_path / "run.json"
        _seed_plate(run_doc)
        camera = _Camera(microscope)
        microscope.override(Camera, camera)
        stage = _Stage(microscope.require(XYStage))
        microscope.override(XYStage, stage)
        camera.where = stage.position_um
        camera.flat = set(flat)
        microscope.require(ZStage).move_to_um(START_Z_UM)
        z = _Z(microscope.require(ZStage))
        microscope.override(ZStage, z)
        plan = run_plugin(
            ScanPlanPlugin(),
            microscope,
            ScanPlanParams(**PLAN),  # type: ignore[arg-type]
            run_doc,
        )
        assert plan.status is StageStatus.done
        assert plan.result is not None
        assert ScanPlanResult.model_validate(plan.result).objective == IN_PLACE
        return _Rig(microscope, stage, camera, z, run_doc, _seed_map(run_doc))

    yield make
    for microscope in opened:
        microscope.close()


def _scan(
    rig: _Rig,
    *,
    resume: bool = False,
    stop: threading.Event | None = None,
    on_progress: Callable[[Progress], None] | None = None,
    **params: Any,
) -> StageRecord:
    return run_plugin(
        ScanPlugin(),
        rig.microscope,
        ScanParams(
            cell_focus="map",
            focus_map=rig.focus_map,
            autofocus="off",
            **{**FOCUS, "unanchored": "ask", **params},
        ),
        rig.run_doc,
        resume=resume,
        stop=stop,
        on_progress=on_progress,
    )


def _asked(rig: _Rig, *, resume: bool = False) -> str:
    """Run the scan, expect it to end asking for a well, and return its reason."""
    with pytest.raises(PluginRunError) as raised:
        _scan(rig, resume=resume)
    # FM-98: raised outside any handler, so no device error rides on its traceback.
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    stored = RunDocument.load(rig.run_doc).stages["scan"]
    assert stored.status is StageStatus.failed
    assert stored.error == f"PluginRunError: scan: {raised.value.reason}"
    return raised.value.reason


def _checkpoint(rig: _Rig) -> ScanCheckpoint:
    stored = RunDocument.load(rig.run_doc).stages["scan"]
    assert stored.checkpoint is not None
    return ScanCheckpoint.model_validate(stored.checkpoint)


def _map_use(rig: _Rig) -> FocusMapUse:
    use = _checkpoint(rig).focus_map
    assert use is not None
    return use


def _anchor(use: FocusMapUse, well: str) -> FocusAnchor:
    (found,) = [a for a in use.anchors if a.well == well]
    return found


def _result(record: StageRecord) -> ScanResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return ScanResult.model_validate(record.result)


def _sweeps(anchor: FocusAnchor) -> int:
    """The planes the anchor's tries swept: each one a snap and a Z move."""
    return sum(len(t.sweep.z_um) for t in anchor.tries if t.sweep is not None)


def _ask_text(well: str, tried: int, waiting: str) -> str:
    return (
        f"focus by eye on the cells in {well}, then run scan --resume: no sweep near "
        f"the centre of {well} found a peak ({tried} tried), and the 10x -> 40x "
        f"difference there is not known; the wells waiting for the operator's focus: "
        f"{waiting}"
    )


def _waits(well: str) -> str:
    return (
        f"focus by eye on the cells in {well}, then run scan --resume: the scan waits "
        f"for the operator's focus in {well}, and the stage "
    )


def test_unanchored_ask_without_the_map_is_refused(tmp_path: Path) -> None:
    for cell_focus in ("off", "per-field", "per-well"):
        with pytest.raises(ValidationError) as raised:
            ScanParams(cell_focus=cell_focus, unanchored="ask")  # type: ignore[arg-type]
        assert "unanchored is read only with cell_focus=map" in str(raised.value)
    # skip is the default, read nowhere else: it is refused with nothing.
    assert ScanParams().unanchored == "skip"
    ScanParams(cell_focus="per-well", unanchored="skip")
    given = ScanParams(
        cell_focus="map", focus_map=tmp_path / "map.json", unanchored="ask"
    )
    assert given.unanchored == "ask"


def test_a_flat_well_with_ask_ends_the_scan_before_any_field_naming_it(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(flat=("A2",))

    reason = _asked(rig)

    assert reason == _ask_text("A2", 4, "A2")
    checkpoint = _checkpoint(rig)
    assert checkpoint.wells_done == ()
    assert checkpoint.frames == ()
    assert checkpoint.failed == ()
    use = checkpoint.focus_map
    assert use is not None
    assert use.asked_well == "A2"
    assert [(a.well, a.source) for a in use.anchors] == [
        ("A1", "swept"),
        ("A2", "none"),
        ("B2", "swept"),
    ]
    # No frame was written: the question comes before the first field.
    assert list(rig.run_dir.rglob("*.tif")) == []
    # The XY moves are the anchor tries' only: one per try, no field's.
    assert rig.stage.moves == sum(len(a.tries) for a in use.anchors)
    # Every snap is a plane of an anchor's sweep.
    assert rig.camera.snaps == sum(_sweeps(a) for a in use.anchors)


def test_a_resume_with_the_stage_in_the_asked_well_takes_the_operators_focus_and_scans_it(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(flat=("A2",))
    _asked(rig)
    asked = _map_use(rig)
    rig.camera.flat.clear()
    rig.operator_focuses(9100.0, 50.0, ANSWER_Z_UM)
    here = rig.stage.inner.position_um()
    answered_z = rig.z.inner.position_um()

    record = _scan(rig, resume=True)

    result = _result(record)
    use = result.focus_map
    assert use is not None
    a2 = _anchor(use, "A2")
    assert a2.source == "operator"
    assert a2.anchor_um == pytest.approx(-9.0, abs=1e-9)
    assert a2.operator is not None
    assert (a2.operator.x_um, a2.operator.y_um) == (here.x_um, here.y_um)
    assert a2.operator.z_um == answered_z
    assert a2.operator.map_z_um == pytest.approx(MAP_Z_UM, abs=1e-9)
    # Its tries are the "none" anchor's, kept.
    assert a2.tries == _anchor(asked, "A2").tries
    # In scan order, in place of the "none" anchor.
    assert [a.well for a in use.anchors] == ["A1", "A2", "B2"]
    # A2's frames at the operator's focus, within a quarter step.
    a2_frames = [f for f in result.frames if f.well == "A2"]
    assert len(a2_frames) == 4
    for frame in a2_frames:
        assert frame.z_um == pytest.approx(MAP_Z_UM - 9.0, abs=0.5)
    assert len(result.frames) == 12
    # The start anchor and start_well stay the first attempt's (D18).
    assert use.start_anchor_um == asked.start_anchor_um
    assert use.start_anchor_um == pytest.approx(START_Z_UM - MAP_Z_UM, abs=1e-9)
    assert use.start_well == "A1"
    # The operator's line in assumed, this attempt's (no "an earlier attempt").
    line = (
        "A2: no sweep near its centre found a peak (4 tried): the operator focused in "
        f"it at ({here.x_um:.1f}, {here.y_um:.1f}) µm, -9.00 µm from the map"
    )
    assert line in result.assumed
    earlier = [x for x in result.assumed if x.endswith("(an earlier attempt)")]
    assert [x.split(":")[0] for x in earlier] == ["A1", "B2"]
    # The asked well is gone from what was written.
    assert record.result is not None
    assert "asked_well" not in record.result["focus_map"]
    assert use.asked_well is None


def test_the_operators_anchor_is_saved_before_the_first_move(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(flat=("A2",))
    _asked(rig)
    rig.camera.flat.clear()
    rig.operator_focuses(9100.0, 50.0, ANSWER_Z_UM)
    stop = threading.Event()
    # The first move of the resume: after it, Z is no longer the operator's focus.
    rig.stage.before_move = stop.set

    record = _scan(rig, resume=True, stop=stop)

    assert record.status is StageStatus.stopped
    assert record.checkpoint is not None
    assert "asked_well" not in record.checkpoint["focus_map"]
    use = _map_use(rig)
    assert use.asked_well is None
    a2 = _anchor(use, "A2")
    assert a2.source == "operator"
    assert a2.anchor_um == pytest.approx(-9.0, abs=1e-9)


def test_a_resume_with_the_stage_in_another_well_is_refused_with_nothing_moved(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(flat=("A2",))
    _asked(rig)
    before = RunDocument.load(rig.run_doc).stages["scan"].checkpoint
    rig.operator_focuses(0.0, 0.0, ANSWER_Z_UM)
    rig.reset_counts()

    reason = _asked(rig, resume=True)

    assert reason == (
        f"{_waits('A2')}at (0.0, 0.0) µm is 0.0 µm from the map's nearest locked frame "
        "(A1_0012 in A1)"
    )
    assert (rig.stage.moves, rig.z.moves, rig.camera.snaps) == (0, 0, 0)
    # The checkpoint is the asked one, so the next --resume reads again.
    assert RunDocument.load(rig.run_doc).stages["scan"].checkpoint == before


def test_a_resume_with_the_stage_far_from_the_map_is_refused_with_nothing_moved(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(flat=("A2",))
    _asked(rig)
    before = RunDocument.load(rig.run_doc).stages["scan"].checkpoint
    # In A2, and its nearest locked frame is A2's: 400 µm from the frame at
    # (9000, 200), beyond the field side of 128 µm (D25's distance, not its well).
    rig.operator_focuses(9000.0, 600.0, ANSWER_Z_UM)
    rig.reset_counts()

    reason = _asked(rig, resume=True)

    assert reason == (
        f"{_waits('A2')}at (9000.0, 600.0) µm is 400.0 µm from the map's nearest "
        "locked frame (A2_0022 in A2)"
    )
    assert (rig.stage.moves, rig.z.moves, rig.camera.snaps) == (0, 0, 0)
    assert RunDocument.load(rig.run_doc).stages["scan"].checkpoint == before


def test_a_dry_run_with_ask_anchors_nothing_and_asks_nothing(
    open_rig: Callable[..., _Rig],
) -> None:
    # A dry run sweeps no anchor, so it has no well to ask for: a question there
    # could not be answered, the stage having moved nowhere.
    rig = open_rig(flat=("A2",), dry_run=True)

    record = _scan(rig)

    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    assert "asked_well" not in record.result["focus_map"]
    assert (rig.z.moves, rig.camera.snaps) == (0, 0)


def test_the_first_frames_time_counts_from_after_the_anchor_pass(
    open_rig: Callable[..., _Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    # #576 item 7: t_s counts from the attempt's first field. The clock here is the
    # camera's snaps, 100 s each, so the pass's sweeps would show in the first t_s.
    rig = open_rig()
    clock = SimpleNamespace(
        perf_counter=scan_plugin.time.perf_counter,
        monotonic=lambda: 100.0 * rig.camera.snaps,
    )
    monkeypatch.setattr(scan_plugin, "time", clock)

    result = _result(_scan(rig))

    assert result.focus_map is not None
    swept = sum(_sweeps(a) for a in result.focus_map.anchors)
    assert swept > 0
    # The first frame's own snap only.
    assert result.frames[0].t_s == 100.0


def test_two_flat_wells_are_asked_one_at_a_time_in_scan_order(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(flat=("A2", "B2"))

    assert _asked(rig) == _ask_text("A2", 4, "A2, B2")
    assert _map_use(rig).asked_well == "A2"

    # The answer for A2: the resume takes it, and asks B2 with nothing swept again.
    rig.camera.flat.clear()
    rig.operator_focuses(9100.0, 50.0, ANSWER_Z_UM)
    rig.reset_counts()
    assert _asked(rig, resume=True) == _ask_text("B2", 4, "B2")
    use = _map_use(rig)
    assert use.asked_well == "B2"
    assert [(a.well, a.source) for a in use.anchors] == [
        ("A1", "swept"),
        ("A2", "operator"),
        ("B2", "none"),
    ]
    assert rig.camera.snaps == 0

    # The answer for B2: every field is scanned.
    rig.operator_focuses(9050.0, -9050.0, ANSWER_Z_UM)
    result = _result(_scan(rig, resume=True))
    assert result.focus_map is not None
    assert [(a.well, a.source) for a in result.focus_map.anchors] == [
        ("A1", "swept"),
        ("A2", "operator"),
        ("B2", "operator"),
    ]
    assert len(result.frames) == 12
    assert result.failed == ()


def test_a_skip_scan_dumps_its_checkpoint_and_result_as_before(
    open_rig: Callable[..., _Rig],
) -> None:
    # FM-107: unanchored left at skip writes no key an older smc does not know.
    rig = open_rig(flat=("A2",))
    stop = threading.Event()

    def at_b2(progress: Progress) -> None:
        if progress.message.startswith("anchoring B2"):
            stop.set()

    stopped = _scan(rig, unanchored="skip", stop=stop, on_progress=at_b2)

    assert stopped.status is StageStatus.stopped
    assert stopped.checkpoint is not None
    saved = stopped.checkpoint["focus_map"]
    assert "asked_well" not in saved
    assert [a["source"] for a in saved["anchors"]] == ["swept", "none"]
    assert all("operator" not in a for a in saved["anchors"])

    record = _scan(rig, unanchored="skip", resume=True)

    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    written = record.result["focus_map"]
    assert "asked_well" not in written
    assert all("operator" not in a for a in written["anchors"])
    # D23 as before: A2 is not scanned.
    assert {f["well"] for f in record.result["failed"]} == {"A2"}


def test_a_stop_during_the_anchor_pass_keeps_the_anchors_measured(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig()
    stop = threading.Event()

    def at_a2(progress: Progress) -> None:
        if progress.message.startswith("anchoring A2"):
            stop.set()

    stopped = _scan(rig, stop=stop, on_progress=at_a2)
    assert stopped.status is StageStatus.stopped
    kept = _map_use(rig)
    assert [a.well for a in kept.anchors] == ["A1"]
    rig.reset_counts()

    result = _result(_scan(rig, resume=True))

    assert result.focus_map is not None
    a1, a2, b2 = result.focus_map.anchors
    assert a1 == _anchor(kept, "A1")
    # A1 was not swept again: the snaps are A2's and B2's sweeps and the 12 frames.
    assert rig.camera.snaps == _sweeps(a2) + _sweeps(b2) + 12
