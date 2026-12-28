"""A ``map`` scan's start plane against the focus map's Z in the operator's well, on the demo (m3 §29.11, #777).

The recipe locks the autofocus at the registration's objective before its focus map, so
``plate-walls`` records no Z and §29's check has nothing to compare with. A ``map`` scan
compares the operator's start with the map's Z in the well where the operator focused: its
start anchor (``z_start - map.z_at(start_well, x0, y0)``) above 0 is refused, by the
profile's relation, before anything moves; the plate's ``focus_z_um`` is not read.

The demo has one objective in place (the 10X), so the relation is a profile copy that puts the
10X's glass plane under the 40X's focus, and the map is a scan seeded as taken under the 40X's
lock, as ``tests/test_scan_demo.py``'s map tests seed one: a 5 x 5 grid of locked frames over
each well of the plan, all at ``MAP_Z_UM``. The operator's start is 2.0 µm from it, against a
margin of 0. Every expected text is written here, from §29.11, and never read from the code
under test (FM-124).
"""

from __future__ import annotations

import logging
import shutil
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from pymmcore_plus import CMMCorePlus

import smc.plugins.scan.map_focus as map_focus_module
from smc.hardware import Microscope
from smc.hardware.capabilities import XY, Camera, Limits, XYStage, ZStage
from smc.hardware.profile import FocusPlaneSection, Profile
from smc.plugins import PluginRunError, Progress, run_plugin
from smc.plugins.geometry import pixel_matrix
from smc.plugins.scan.plugin import ScanParams, ScanPlugin
from smc.plugins.scan_plan.plugin import ScanPlanParams, ScanPlanPlugin
from smc.plugins.slots import PlateResult, ScanFrame, ScanPlanResult, ScanResult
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
#: The map's Z everywhere: the 40X's focus under its lock, as the seed has it.
MAP_Z_UM = 10.0
#: The profile's relation: the 10X's glass plane lies under the 40X's focus.
UNDER = {IN_PLACE: FORTY}
#: The sweeps of the anchors: small, so that the scan that passes stays short.
FOCUS: dict[str, object] = {"focus_range_um": 10.0, "focus_step_um": 2.0}
WAY_PAST = (
    "; nothing moved: lower Z under the glass, focus up to the first sharp plane and "
    "run scan again, or run it with check_start_plane=false if this plane is the one "
    "meant"
)
START_PREFIX = "the start"
LOGGER = "smc.plugins.scan"


class _Stage:
    """The demo's XY stage, counting moves; it implements the seven methods of ``XYStage``."""

    def __init__(self, inner: XYStage) -> None:
        self.inner = inner
        self.moves = 0

    def position_um(self) -> XY:
        return self.inner.position_um()

    def move_to_um(self, x_um: float, y_um: float) -> XY:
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
    """A sample camera that counts snaps, and sees nothing within 3000 µm of ``flat_at`` (#804)."""

    def __init__(self, microscope: Microscope) -> None:
        super().__init__(microscope, PlateSample(), pixel_size_um=PIXEL_UM, shape=SHAPE)
        self.snaps = 0
        self.flat_at: tuple[float, float] | None = None
        self.where: Callable[[], XY] | None = None

    def snap(self) -> npt.NDArray[np.uint16]:
        self.snaps += 1
        if self.flat_at is not None and self.where is not None:
            here = self.where()
            cx, cy = self.flat_at
            if np.hypot(here.x_um - cx, here.y_um - cy) <= 3000.0:
                return np.full(SHAPE, 1000, dtype=np.uint16)
        return super().snap()


class _Z:
    """The stand's focus drive, counting moves and the reads of §29.6's plate check.

    ``check_reads`` counts the reads made by ``_check_start_plane`` (told by the
    caller's name): a ``map`` scan must make none, since it does not read the plate's
    Z. It implements the seven methods of ``ZStage``: ``Microscope.override`` refuses an
    implementation that lacks one.
    """

    def __init__(self, inner: ZStage) -> None:
        self._inner = inner
        self.check_reads = 0
        self.moves = 0

    def position_um(self) -> float:
        if sys._getframe(1).f_code.co_name == "_check_start_plane":
            self.check_reads += 1
        return self._inner.position_um()

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        self.moves += 1
        return self._inner.move_to_um(z_um, keep_autofocus=keep_autofocus)

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        self.moves += 1
        return self._inner.move_by_um(dz_um, force=force, keep_autofocus=keep_autofocus)

    def wait(self, timeout_s: float | None = None) -> None:
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> Limits | None:
        return self._inner.limits_um()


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


def _seed_plate(path: Path, *, focus_z_um: float | None) -> None:
    """A ``plate`` registered under the 40X, ``done``, with the Z its walls ran at."""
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
            "focus_z_um": focus_z_um,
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


def _map_frames(map_z_um: float) -> list[ScanFrame]:
    """The map's locked frames: a grid over each of the plan's wells, all at ``map_z_um``."""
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
                        z_um=map_z_um,
                        focus="locked",
                        pfs_offset=4242.0,
                        t_s=float(k),
                    )
                )
                k += 1
    return frames


def _seed_map(run_doc: Path, *, map_z_um: float) -> Path:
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
                frames=tuple(_map_frames(map_z_um)),
                failed=(),
            ).model_dump(mode="json"),
            reads={"plate": ReadRecord(plugin="plate-walls", attempt="a1")},
        ),
    )
    return path


@pytest.fixture
def open_rig(demo_core: CMMCorePlus, tmp_path: Path) -> Iterator[Callable[..., _Rig]]:
    """A factory of the demo stand with the relation, a seeded plate, a plan and a map, closed afterwards.

    ``start_z_um`` is where the focus drive stands before the scan, and cannot be set
    in a dry run (a dry run skips every mutation), where Z stays at the demo's 0.0 µm;
    ``map_z_um`` moves the map instead. XY stays at the demo's origin, A1's centre:
    the operator focused in A1.
    """
    opened: list[Microscope] = []

    def make(
        *,
        start_z_um: float | None = None,
        map_z_um: float = MAP_Z_UM,
        plate_focus_z_um: float | None = None,
        dry_run: bool = False,
        relation: dict[str, str] | None = None,
    ) -> _Rig:
        profile = Profile.demo().model_copy(
            update={
                "focus_plane": FocusPlaneSection(
                    glass_under_focus_of=UNDER if relation is None else relation,
                    measured="test",
                )
            }
        )
        microscope = Microscope.from_core(demo_core, profile, dry_run=dry_run)
        opened.append(microscope)
        run_doc = tmp_path / "run.json"
        _seed_plate(run_doc, focus_z_um=plate_focus_z_um)
        camera = _Camera(microscope)
        microscope.override(Camera, camera)
        stage = _Stage(microscope.require(XYStage))
        microscope.override(XYStage, stage)
        camera.where = stage.position_um
        if start_z_um is not None:
            microscope.require(ZStage).move_to_um(start_z_um)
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
        focus_map = _seed_map(run_doc, map_z_um=map_z_um)
        return _Rig(microscope, stage, camera, z, run_doc, focus_map)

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
            **{**FOCUS, **params},
        ),
        rig.run_doc,
        resume=resume,
        stop=stop,
        on_progress=on_progress,
    )


def _result(record: StageRecord) -> ScanResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return ScanResult.model_validate(record.result)


def _refused(rig: _Rig, **params: Any) -> str:
    """Run the scan, expect a refusal before anything moved, and return its reason."""
    with pytest.raises(PluginRunError) as raised:
        _scan(rig, **params)
    # FM-98: raised outside any handler, so no device error rides on its traceback.
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    assert rig.stage.moves == 0
    assert rig.z.moves == 0
    assert rig.camera.snaps == 0
    assert not (rig.run_dir / "scan").exists()
    stored = RunDocument.load(rig.run_doc).stages["scan"]
    assert stored.status is StageStatus.failed
    assert stored.checkpoint is None
    return raised.value.reason


def _start_lines(assumed: tuple[str, ...]) -> list[str]:
    return [line for line in assumed if line.startswith(START_PREFIX)]


def _logged(caplog: pytest.LogCaptureFixture, line: str) -> list[int]:
    return [
        r.levelno for r in caplog.records if r.name == LOGGER and r.getMessage() == line
    ]


def test_a_map_scan_started_above_the_maps_z_is_refused_with_nothing_moved(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(start_z_um=12.0)

    reason = _refused(rig)

    assert reason == (
        "the start Z 12.00 µm lies 2.0 µm above the focus map's Z here in A1 under "
        f"{FORTY} (10.00 µm), and the profile's [focus_plane] puts the glass plane "
        f"under {IN_PLACE} under that focus: this is probably a plane above the glass "
        f"(#731){WAY_PAST}"
    )
    # §29.6's read of the plate's Z was not made.
    assert rig.z.check_reads == 0


def test_a_map_scan_started_above_the_maps_z_is_refused_with_nothing_moved_dry_run(
    open_rig: Callable[..., _Rig],
) -> None:
    # A dry run reads: Z stays at the demo's 0.0 µm, 2.0 µm above a map at -2.0 µm.
    rig = open_rig(dry_run=True, map_z_um=-2.0)

    reason = _refused(rig)

    assert reason == (
        "the start Z 0.00 µm lies 2.0 µm above the focus map's Z here in A1 under "
        f"{FORTY} (-2.00 µm), and the profile's [focus_plane] puts the glass plane "
        f"under {IN_PLACE} under that focus: this is probably a plane above the glass "
        f"(#731){WAY_PAST}"
    )


def test_a_map_scan_started_under_the_maps_z_passes_with_its_line(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    rig = open_rig(start_z_um=8.0)
    line = (
        "the start Z 8.00 µm lies 2.0 µm under the focus map's Z here in A1 under "
        f"{FORTY} (10.00 µm), as the profile's [focus_plane] has the glass plane under "
        f"{IN_PLACE}; whether it is the glass's first sharp plane was not measured"
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        result = _result(_scan(rig))

    assert _start_lines(result.assumed) == [line]
    # The compared pass is INFO, once.
    assert _logged(caplog, line) == [logging.INFO]
    assert result.focus_map is not None
    assert result.focus_map.start_well == "A1"
    assert result.focus_map.start_anchor_um == pytest.approx(-2.0, abs=1e-9)
    assert rig.z.check_reads == 0


def test_the_plates_z_is_not_read_by_a_map_scan(
    open_rig: Callable[..., _Rig],
) -> None:
    # The plate's walls ran 50 µm under the start: §29 would refuse this start, and a
    # map scan compares it with the map only.
    rig = open_rig(start_z_um=8.0, plate_focus_z_um=-42.0)

    result = _result(_scan(rig))

    lines = _start_lines(result.assumed)
    assert len(lines) == 1
    assert "under the focus map's Z here in A1" in lines[0]
    assert "plate-walls" not in lines[0]
    assert rig.z.check_reads == 0


def test_check_start_plane_false_skips_the_maps_check_with_its_line(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    # Z 12.0 would be refused against the map; the operator says this plane is meant.
    rig = open_rig(start_z_um=12.0)
    line = (
        "the start plane was not checked against the registration's focus "
        "(check_start_plane=false)"
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        result = _result(_scan(rig, check_start_plane=False))

    assert _start_lines(result.assumed) == [line]
    assert _logged(caplog, line) == [logging.WARNING]
    assert rig.z.check_reads == 0


def _at(done: int, action: Callable[[], object]) -> Callable[[Progress], None]:
    """A progress callback that runs ``action`` once, when ``done`` fields are done."""

    def callback(progress: Progress) -> None:
        if progress.done == done:
            action()

    return callback


def test_a_resumed_map_scan_keeps_its_resumed_line_and_is_not_compared_again(
    open_rig: Callable[..., _Rig],
) -> None:
    # #777's review: a resume keeps the anchor its first attempt read, and Z may lie on a
    # sweep plane (m3 §21.12 D18): comparing it with `z_start - that anchor` would print a
    # map Z nobody measured as the map's.
    rig = open_rig(start_z_um=8.0)
    stop = threading.Event()
    # Stopped in A2, after A1's four fields.
    stopped = _scan(rig, stop=stop, on_progress=_at(5, stop.set))
    assert stopped.status is StageStatus.stopped
    # The operator moves Z before the resume: refocusing changes nothing on a resume.
    rig.z.move_to_um(20.0)

    result = _result(_scan(rig, resume=True))

    assert _start_lines(result.assumed) == [
        "the start plane was not checked: a resumed map scan keeps the anchor its "
        "first attempt read (m3 §21.12 D18)"
    ]
    assert not [line for line in result.assumed if "focus map's Z here" in line]


def test_a_map_scanned_under_another_objective_than_the_profile_names_is_said_not_refused(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    # The relation names another reference than the map's objective: nothing to compare,
    # and the line says why, once at WARNING, where §29.6's line goes. Z 12.0 would be
    # refused against a map under the right objective.
    rig = open_rig(start_z_um=12.0, relation={IN_PLACE: "Nikon 4X"})
    line = (
        "the start plane was not checked against the registration's focus: the focus "
        f"map was scanned under {FORTY}, and the profile's [focus_plane] puts the glass "
        f"plane under {IN_PLACE} under Nikon 4X's focus"
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        result = _result(_scan(rig))

    assert _start_lines(result.assumed) == [line]
    assert _logged(caplog, line) == [logging.WARNING]


def test_a_z_the_comparison_cannot_read_is_refused_with_nothing_moved(
    open_rig: Callable[..., _Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-104: a Z that is not a number never compares as "not above"; the refusal is
    # raised outside the handler (FM-98, checked by `_refused`).
    rig = open_rig(start_z_um=8.0)

    def not_a_number(*args: object) -> None:
        raise ValueError("Z nan µm is not a number")

    monkeypatch.setattr(map_focus_module, "start_plane_on_map", not_a_number)

    reason = _refused(rig)

    assert reason == "Z nan µm is not a number before the scan; nothing moved"


# --- the operator's focus in a well the scan asked for (m3 §21.12.8 D25, #804) -------


def _asked_for_a2(rig: _Rig) -> dict[str, Any] | None:
    """A2's sweeps find nothing: the ``ask`` scan ends asking for it; its checkpoint."""
    rig.camera.flat_at = CENTRES_UM["A2"]
    with pytest.raises(PluginRunError) as raised:
        _scan(rig, unanchored="ask")
    assert raised.value.reason.startswith("focus by eye on the cells in A2, then run")
    rig.camera.flat_at = None
    stored = RunDocument.load(rig.run_doc).stages["scan"]
    assert stored.checkpoint is not None
    assert stored.checkpoint["focus_map"]["asked_well"] == "A2"
    return stored.checkpoint


def _answer_in_a2(rig: _Rig, z_um: float) -> None:
    """The operator in A2, by hand: neither move is the scan's."""
    rig.stage.inner.move_to_um(9050.0, 25.0)
    rig.z._inner.move_to_um(z_um)
    rig.stage.moves = 0
    rig.z.moves = 0
    rig.camera.snaps = 0


def test_an_operators_focus_above_the_map_in_the_asked_well_is_refused_with_nothing_moved(
    open_rig: Callable[..., _Rig],
) -> None:
    # The start (Z 0.0) lies under the map; the answer in A2 lies 2.0 µm above it.
    rig = open_rig(start_z_um=0.0)
    asked = _asked_for_a2(rig)
    _answer_in_a2(rig, MAP_Z_UM + 2.0)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, unanchored="ask", resume=True)

    assert raised.value.__context__ is None
    assert raised.value.reason == (
        "lower Z under the glass, focus up to the first sharp plane of cells in A2, "
        "then run scan --resume: the start Z 12.00 µm lies 2.0 µm above the focus "
        f"map's Z here in A2 under {FORTY} (10.00 µm), and the profile's [focus_plane] "
        f"puts the glass plane under {IN_PLACE} under that focus: this is probably a "
        "plane above the glass (#731); nothing moved"
    )
    assert (rig.stage.moves, rig.z.moves, rig.camera.snaps) == (0, 0, 0)
    # The checkpoint is the asked one: the next --resume reads the focus again.
    assert RunDocument.load(rig.run_doc).stages["scan"].checkpoint == asked


def test_an_operators_focus_under_the_map_in_the_asked_well_passes_with_its_line(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    rig = open_rig(start_z_um=0.0)
    _asked_for_a2(rig)
    _answer_in_a2(rig, MAP_Z_UM - 2.0)
    line = (
        "the start Z 8.00 µm lies 2.0 µm under the focus map's Z here in A2 under "
        f"{FORTY} (10.00 µm), as the profile's [focus_plane] has the glass plane under "
        f"{IN_PLACE}; whether it is the glass's first sharp plane was not measured"
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        result = _result(_scan(rig, unanchored="ask", resume=True))

    # After the resume's own line: the start's anchor is the first attempt's.
    assert _start_lines(result.assumed) == [
        "the start plane was not checked: a resumed map scan keeps the anchor its "
        "first attempt read (m3 §21.12 D18)",
        line,
    ]
    assert _logged(caplog, line) == [logging.INFO]
    assert result.focus_map is not None
    (a2,) = [a for a in result.focus_map.anchors if a.well == "A2"]
    assert a2.source == "operator"
    assert a2.anchor_um == pytest.approx(-2.0, abs=1e-9)
