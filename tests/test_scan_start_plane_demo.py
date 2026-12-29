"""``scan``'s check of its start plane against the registration's focus, on the demo devices (m3 §29, #731).

At the Ti2-E the operator focused the 40x on a plane 47 µm above the cells on the glass, and the
scan, its route and its NIS list were taken there. The profile now says under which objective's
focus an objective's glass plane lies, ``plate-walls`` records the Z it ran at, and ``scan`` refuses
a start Z above it before anything moves.

The demo has one objective in place (the 10X), so the relation is the demo's own, a profile copy
that puts the 10X's glass plane under the 40X's focus (the same sign as the Ti2-E's 40x under its
10x, with the roles of the labels the demo has), and the plate is a seed registered under the 40X
with a Z of 10.0 µm. The plan is a real ``scan-plan`` run at the 10X in place: it ends ``done``
with ``objective_shift_um`` ``None``, so the scan's plate check skips and the rig needs none. The
camera and the stages are the doubles of ``test_scan_demo.py``, written again here because this
module's rig is its own. Every expected text is written here, from §29, and never read from the
code under test (FM-124).
"""

from __future__ import annotations

import logging
import math
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import pytest
from pymmcore_plus import CMMCorePlus

import smc.plugins.scan.plugin as scan_plugin
from smc.hardware import Microscope
from smc.hardware.capabilities import XY, Camera, Limits, XYStage, ZStage
from smc.hardware.errors import HardwareError
from smc.hardware.profile import FocusPlaneSection, Profile
from smc.plugins import PluginRunError, RunContext, run_plugin
from smc.plugins.errors import UpstreamError
from smc.plugins.scan.plugin import ScanParams, ScanPlugin
from smc.plugins.scan_plan.plugin import ScanPlanParams, ScanPlanPlugin
from smc.plugins.slots import PlateResult, ScanPlanResult, ScanResult
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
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
#: The Z `plate-walls` ran at under the 40X, in the seeded plate (µm).
REFERENCE_Z_UM = 10.0
#: The profile's relation: the 10X's glass plane lies under the 40X's focus.
UNDER = {IN_PLACE: FORTY}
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
    """A sample camera that counts snaps."""

    def __init__(self, microscope: Microscope) -> None:
        super().__init__(microscope, PlateSample(), pixel_size_um=PIXEL_UM, shape=SHAPE)
        self.snaps = 0

    def snap(self) -> npt.NDArray[np.uint16]:
        self.snaps += 1
        return super().snap()


class _Z:
    """The stand's focus drive, counting what is asked of it; ``reads_as`` replaces what the check reads.

    The sample camera and the scan itself read Z through the stand too, so the
    replacement and the count are those of the reads made by the check
    (``_check_start_plane``), told by the caller's name: ``check_reads`` is how many
    times the check read Z. It implements the seven methods of ``ZStage``:
    ``Microscope.override`` refuses an implementation that lacks one.
    """

    def __init__(self, inner: ZStage, *, reads_as: float | None = None) -> None:
        self._inner = inner
        self._reads_as = reads_as
        self.check_reads = 0
        self.moves = 0

    def position_um(self) -> float:
        if sys._getframe(1).f_code.co_name == "_check_start_plane":
            self.check_reads += 1
            if self._reads_as is not None:
                return self._reads_as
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

    @property
    def run_dir(self) -> Path:
        return self.run_doc.parent


def _seed_plate(
    path: Path, *, objective: str | None, focus_z_um: float | None, method: str
) -> None:
    """A ``plate`` record as an earlier registration would have left it, ``done``."""
    plate = PlateResult.model_validate(
        {
            "plate": "96-well",
            "a1_center_xy_um": (0.0, 0.0),  # PlateSample puts A1 at the origin
            "rotation_deg": 0.0,
            "method": method,
            "residual_um": None,
            "scale_error": None,
            "n_refs": 0,
            "objective": objective,
            "focus_z_um": focus_z_um,
        }
    )
    then = datetime(2026, 12, 2, 9, 30, tzinfo=timezone.utc)
    write_stage(
        path,
        StageRecord(
            plugin="plate-walls" if method == "wall-images" else "plate-registration",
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


@pytest.fixture
def open_rig(demo_core: CMMCorePlus, tmp_path: Path) -> Iterator[Callable[..., _Rig]]:
    """A factory of the demo stand with a seeded plate and a plan of 12 fields, closed afterwards.

    ``relation`` puts ``[focus_plane]`` in the profile copy (the way
    ``tests/test_condenser_demo.py`` gives the demo another section); ``start_z_um``
    is where the focus drive stands before the scan, and cannot be set in a dry run
    (a dry run skips every mutation), where Z stays at the demo's 0.0 µm.
    """
    opened: list[Microscope] = []

    def make(
        *,
        relation: bool = True,
        plate_objective: str | None = FORTY,
        focus_z_um: float | None = REFERENCE_Z_UM,
        method: str = "wall-images",
        start_z_um: float | None = None,
        dry_run: bool = False,
        reads_as: float | None = None,
    ) -> _Rig:
        profile = Profile.demo()
        if relation:
            profile = profile.model_copy(
                update={
                    "focus_plane": FocusPlaneSection(
                        glass_under_focus_of=UNDER, measured="test"
                    )
                }
            )
        microscope = Microscope.from_core(demo_core, profile, dry_run=dry_run)
        opened.append(microscope)
        run_doc = tmp_path / "run.json"
        _seed_plate(
            run_doc, objective=plate_objective, focus_z_um=focus_z_um, method=method
        )
        camera = _Camera(microscope)
        microscope.override(Camera, camera)
        stage = _Stage(microscope.require(XYStage))
        microscope.override(XYStage, stage)
        if start_z_um is not None:
            microscope.require(ZStage).move_to_um(start_z_um)
        z = _Z(microscope.require(ZStage), reads_as=reads_as)
        microscope.override(ZStage, z)
        rig = _Rig(microscope, stage, camera, z, run_doc)
        plan = _plan(rig)
        assert len(plan.fields) == 12
        assert plan.objective == IN_PLACE
        assert plan.plate_objective == plate_objective
        return rig

    yield make
    for microscope in opened:
        microscope.close()


def _plan(rig: _Rig) -> ScanPlanResult:
    """Run ``scan-plan`` on the rig as it is; it moves nothing."""
    record = run_plugin(
        ScanPlanPlugin(),
        rig.microscope,
        ScanPlanParams(**PLAN),  # type: ignore[arg-type]
        rig.run_doc,
    )
    assert record.status is StageStatus.done
    assert record.result is not None
    return ScanPlanResult.model_validate(record.result)


def _scan(rig: _Rig, **params: Any) -> StageRecord:
    return run_plugin(ScanPlugin(), rig.microscope, ScanParams(**params), rig.run_doc)


def _result(record: StageRecord) -> ScanResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return ScanResult.model_validate(record.result)


def _stored(rig: _Rig) -> StageRecord:
    return RunDocument.load(rig.run_doc).stages["scan"]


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
    stored = _stored(rig)
    assert stored.status is StageStatus.failed
    assert stored.checkpoint is None
    return raised.value.reason


def _start_lines(assumed: tuple[str, ...]) -> list[str]:
    return [line for line in assumed if line.startswith(START_PREFIX)]


def _above_text(z_um: str, above_um: str) -> str:
    return (
        f"the start Z {z_um} µm lies {above_um} µm above the Z plate-walls ran at "
        f"under {FORTY} (10.00 µm), and the profile's [focus_plane] puts the glass "
        f"plane under {IN_PLACE} under that focus: this is probably a plane above "
        "the glass (#731)"
    )


def test_a_start_above_the_registrations_focus_is_refused_before_anything_moves(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(start_z_um=12.0)

    reason = _refused(rig)

    assert reason == _above_text("12.00", "2.0") + WAY_PAST
    # The check read Z once, and no frame was taken.
    assert rig.z.check_reads == 1


def test_a_start_above_is_refused_in_a_dry_run_too(
    open_rig: Callable[..., _Rig],
) -> None:
    # A dry run reads: the stand's Z stays at the demo's 0.0 µm, 2.0 µm above a
    # registration that ran at -2.0 µm.
    rig = open_rig(dry_run=True, focus_z_um=-2.0)

    reason = _refused(rig)

    assert reason == (
        f"the start Z 0.00 µm lies 2.0 µm above the Z plate-walls ran at under {FORTY} "
        f"(-2.00 µm), and the profile's [focus_plane] puts the glass plane under "
        f"{IN_PLACE} under that focus: this is probably a plane above the glass "
        f"(#731){WAY_PAST}"
    )


def test_a_start_under_the_registrations_focus_scans_and_says_so(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    rig = open_rig(start_z_um=8.0)
    line = (
        f"the start Z 8.00 µm lies 2.0 µm under the Z plate-walls ran at under {FORTY} "
        f"(10.00 µm), as the profile's [focus_plane] has the glass plane under "
        f"{IN_PLACE}; whether it is the glass's first sharp plane was not measured"
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        record = _scan(rig)

    result = _result(record)
    assert _start_lines(result.assumed) == [line]
    # The compared pass is INFO, once: the plane is a finding, not a warning.
    messages = [(r.levelno, r.getMessage()) for r in caplog.records if r.name == LOGGER]
    assert messages.count((logging.INFO, line)) == 1
    assert (logging.WARNING, line) not in messages
    assert len(result.frames) == 12
    # Z was read once before the first frame, and the scan moved it nowhere.
    assert rig.z.check_reads == 1
    assert rig.z.moves == 0


def test_the_start_planes_line_follows_the_plate_checks_and_precedes_the_rest(
    open_rig: Callable[..., _Rig],
) -> None:
    # After the plate's line (here the check's skip: the seed's walls were not
    # measured), before the lines of the frames' places in their wells.
    rig = open_rig(start_z_um=8.0, method="seed")

    result = _result(_scan(rig))

    # The whole list: the plate's line, the start plane's, then the offsets' (the
    # plan was not moved to the 10X's frame: its shift is not measured).
    assert result.assumed == (
        "the plate was not checked: it was registered by seed, which measures no "
        "well's walls (plate-walls does)",
        f"the start Z 8.00 µm lies 2.0 µm under the Z plate-walls ran at under {FORTY} "
        f"(10.00 µm), as the profile's [focus_plane] has the glass plane under "
        f"{IN_PLACE}; whether it is the glass's first sharp plane was not measured",
        "the frames' offsets from their well's centre (well_dx_um, well_dy_um) are "
        f"against the plate as the plan holds it, registered with {FORTY} and not "
        f"moved to the frame of {IN_PLACE}: they carry any difference between the "
        "two (scan-plan's assumed says why)",
    )


def _logged(caplog: pytest.LogCaptureFixture, line: str) -> list[int]:
    """The levels at which the scan logged ``line``: a skip is one WARNING, once."""
    return [
        r.levelno for r in caplog.records if r.name == LOGGER and r.getMessage() == line
    ]


def test_check_start_plane_false_scans_and_says_the_plane_was_not_checked(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    # Z 12.0 would be refused; the operator says this plane is the one meant.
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


def test_a_registration_without_a_z_scans_and_says_why_it_was_not_checked(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    rig = open_rig(start_z_um=12.0, focus_z_um=None, method="seed")
    line = (
        "the start plane was not checked against the registration's focus: a "
        "registration by seed records no Z"
    )

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_scan(rig))

    assert _start_lines(result.assumed) == [line]
    # A skip is a WARNING, once.
    assert [r.getMessage() for r in caplog.records if r.getMessage() == line] == [line]


def test_a_wall_registration_without_a_z_says_what_plate_walls_may_have_done(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(start_z_um=12.0, focus_z_um=None, method="wall-images")

    result = _result(_scan(rig))

    assert _start_lines(result.assumed) == [
        "the start plane was not checked against the registration's focus: "
        "plate-walls recorded no Z for it (an smc before #731, a Z it could not "
        "read, or an autofocus it switched off)"
    ]


def test_a_stand_whose_profile_names_no_relation_says_nothing(
    open_rig: Callable[..., _Rig],
) -> None:
    # The demo's and the Zeiss's results read as they did: no line, no read of Z.
    rig = open_rig(relation=False, start_z_um=12.0)

    result = _result(_scan(rig))

    assert _start_lines(result.assumed) == []
    assert rig.z.check_reads == 0


def test_a_scan_at_the_registrations_objective_says_nothing(
    open_rig: Callable[..., _Rig],
) -> None:
    # One objective: nothing to compare, whatever the profile names and wherever Z is.
    rig = open_rig(plate_objective=IN_PLACE, start_z_um=12.0)

    result = _result(_scan(rig))

    assert _start_lines(result.assumed) == []
    assert rig.z.check_reads == 0


def test_a_z_read_that_is_not_a_number_is_refused(
    open_rig: Callable[..., _Rig],
) -> None:
    rig = open_rig(reads_as=math.nan)

    reason = _refused(rig)

    assert reason == (
        "the focus drive read Z nan µm before the scan: not a number; nothing moved"
    )


def test_a_z_that_cannot_be_read_passes_as_the_layers_error(
    open_rig: Callable[..., _Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Its errors pass as §8's reads do: the runner records the run `failed`, and
    # nothing moved.
    rig = open_rig(start_z_um=8.0)
    fault = HardwareError("the focus drive does not answer")

    def fails() -> float:
        raise fault

    monkeypatch.setattr(rig.z, "position_um", fails)

    with pytest.raises(HardwareError) as raised:
        _scan(rig)

    assert raised.value is fault
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0
    assert _stored(rig).status is StageStatus.failed


def test_a_plate_record_of_another_registration_than_the_plans_is_not_compared(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    # The plate was registered again, under the 10X, after the plan was made from a
    # registration under the 40X: the plan's frame is not this record's.
    rig = open_rig(start_z_um=12.0)
    _seed_plate(rig.run_doc, objective=IN_PLACE, focus_z_um=1.0, method="wall-images")
    line = (
        "the start plane was not checked: the plan was made from a registration "
        f"under {FORTY}, the plate record is under {IN_PLACE}"
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        result = _result(_scan(rig))

    assert _start_lines(result.assumed) == [line]
    assert _logged(caplog, line) == [logging.WARNING]
    assert rig.z.check_reads == 0


def test_a_stand_without_a_focus_drive_says_so(
    open_rig: Callable[..., _Rig],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    rig = open_rig(start_z_um=12.0)
    real_get = rig.microscope.get
    monkeypatch.setattr(
        rig.microscope,
        "get",
        lambda wanted: None if wanted is ZStage else real_get(wanted),
    )
    line = "the start plane was not checked: this stand has no focus drive"

    with caplog.at_level(logging.INFO, logger=LOGGER):
        result = _result(_scan(rig))

    assert _start_lines(result.assumed) == [line]
    assert _logged(caplog, line) == [logging.WARNING]


def test_a_resumed_map_scan_does_not_check_its_start_plane(
    open_rig: Callable[..., _Rig],
) -> None:
    """A map scan resumed keeps the anchor its first attempt read, and Z may lie on a sweep plane (§21.12 D18)."""
    rig = open_rig(start_z_um=12.0)
    plan = _plan(rig)
    ctx = cast("RunContext", None)  # the resumed-map branch touches no run context

    line = scan_plugin._check_start_plane(
        ctx, rig.microscope, plan, ScanParams(), resumed_map=True
    )

    assert line == (
        "the start plane was not checked: a resumed map scan keeps the anchor its "
        "first attempt read (m3 §21.12 D18)"
    )
    assert rig.z.check_reads == 0


class _Ctx:
    """The two reads of a run context that the check makes of the plate slot, and nothing else."""

    def __init__(
        self,
        *,
        plate: PlateResult | None = None,
        unreadable: str | None = None,
        why_not_read: str = "",
    ) -> None:
        self._plate = plate
        self._unreadable = unreadable
        self._why_not_read = why_not_read

    def upstream_or_none(
        self, slot: str, model: type[PlateResult]
    ) -> PlateResult | None:
        assert (slot, model) == ("plate", PlateResult)
        if self._unreadable is not None:
            raise UpstreamError("scan", "plate", self._unreadable)
        return self._plate

    def why_not_read(self, slot: str) -> str:
        assert slot == "plate"
        return self._why_not_read


def test_a_plan_with_no_objective_is_not_asked(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    # A stand with no turret has no objective to compare: no line, no read, no log.
    rig = open_rig(start_z_um=12.0)
    plan = _plan(rig).model_copy(update={"objective": None})

    with caplog.at_level(logging.INFO, logger=LOGGER):
        line = scan_plugin._check_start_plane(
            cast("RunContext", _Ctx()),
            rig.microscope,
            plan,
            ScanParams(),
            resumed_map=False,
        )

    assert line is None
    assert rig.z.check_reads == 0
    assert [r for r in caplog.records if r.name == LOGGER] == []


def test_a_plate_record_this_smc_cannot_read_is_a_line_and_not_a_refusal(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    # The plate check refuses it on its own terms (m3 §27.5): this check only says it
    # could not compare, and reads no Z (FM-263).
    rig = open_rig(start_z_um=12.0)
    ctx = _Ctx(unreadable="the plate name '96-wel' is not one useq knows")
    line = (
        "the start plane was not checked: the plate record cannot be read (the plate "
        "name '96-wel' is not one useq knows)"
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        got = scan_plugin._check_start_plane(
            cast("RunContext", ctx),
            rig.microscope,
            _plan(rig),
            ScanParams(),
            resumed_map=False,
        )

    assert got == line
    assert _logged(caplog, line) == [logging.WARNING]
    assert rig.z.check_reads == 0


def test_a_plate_that_was_not_read_says_why_and_reads_no_z(
    open_rig: Callable[..., _Rig], caplog: pytest.LogCaptureFixture
) -> None:
    rig = open_rig(start_z_um=12.0)
    ctx = _Ctx(why_not_read="plate-walls ended failed: run it again")
    line = (
        "the start plane was not checked: plate not read: plate-walls ended failed: "
        "run it again"
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        got = scan_plugin._check_start_plane(
            cast("RunContext", ctx),
            rig.microscope,
            _plan(rig),
            ScanParams(),
            resumed_map=False,
        )

    assert got == line
    assert _logged(caplog, line) == [logging.WARNING]
    assert rig.z.check_reads == 0
