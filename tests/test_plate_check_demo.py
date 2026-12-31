"""``plate-check`` on the demo-sample stand: a plate that did not move passes, one moved in the record is refused (m3 §27.6, #542).

The stand and the documents are ``plate_check_stand``'s (§20.1's turned stand,
with the objectives' offsets in the profile): a module fixture builds them once
through ``run_plugin``, and each test copies ``run.json``. A plate "moved" is
``plate-walls``' record rewritten turned and slid (§27.1), while the plate on the
stage stays where it is: the check reads the move with its sign reversed. The
numbers expected are written out from the move, never read from the code
(FM-203); positions are compared with the stage's readback, never the target
(FM-142), and the demo's snaps differ per snap, so a distance is held below a
bound and never compared equal.
"""

from __future__ import annotations

import logging
import math
import pickle
import re
import shutil
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import tifffile

from plate_check_stand import (
    FORTY,
    TEN,
    Documents,
    build_documents,
    move_registration,
    move_well,
    open_stand,
    profile,
    set_registration_frame_z,
    set_registration_z,
    truth,
)
from recording_autofocus import RecordingAutofocus
from smc.hardware import Microscope
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Camera,
    Limits,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.profile import Profile
from smc.plugins import PluginRunError, Progress, RunContext, load, run_plugin
from smc.plugins.plate_check.loop import (
    Z_APART_UM,
    PlateMovedError,
    WallsAtAnotherZError,
)
from smc.plugins.plate_check.plugin import AGAIN, PlateCheckParams, PlateCheckPlugin
from smc.plugins.plate_registration.plugin import (
    PlateRegistrationParams,
    PlateRegistrationPlugin,
)
from smc.plugins.plate_walls import loop as loop_module
from smc.plugins.plate_walls.loop import AUTOFOCUS_LEFT_OFF, AUTOFOCUS_OFF_LINE
from smc.plugins.slots import PlateCheckResult
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.run.files import temporary_path
from smc.testing.sample_stand import sample_refs

pytestmark = [pytest.mark.demo, pytest.mark.filterwarnings("error::RuntimeWarning")]

NAME = "plate-check"
NO_LIMITS_LINE = (
    "the stage reports no soft limits, so the frames' moves were not checked "
    "against any travel"
)


# ------------------------------------------------------------------ the doubles


class _Stage:
    """The stand's XY stage, counting the moves; each method is written out."""

    def __init__(self, inner: XYStage, calls: list[str]) -> None:
        self._inner = inner
        self._calls = calls
        self.moves = 0

    def position_um(self) -> XY:
        return self._inner.position_um()

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        self.moves += 1
        self._calls.append("move_to_um")
        return self._inner.move_to_um(x_um, y_um)

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        raise AssertionError("plate-check makes no relative move")

    def wait(self, timeout_s: float | None = None) -> None:
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> tuple[Limits, Limits] | None:
        return self._inner.limits_um()


class _Camera:
    """The stand's camera, counting the snaps; each method is written out."""

    def __init__(self, inner: Camera) -> None:
        self._inner = inner
        self.snaps = 0

    def snap(self) -> npt.NDArray[np.generic]:
        self.snaps += 1
        return self._inner.snap()

    def exposure_ms(self) -> float:
        return self._inner.exposure_ms()

    def set_exposure_ms(self, value_ms: float) -> float:
        return self._inner.set_exposure_ms(value_ms)

    def image_shape(self) -> tuple[int, int]:
        return self._inner.image_shape()

    def bit_depth(self) -> int:
        return self._inner.bit_depth()

    def pixel_size_um(self) -> float:
        return self._inner.pixel_size_um()


@dataclass
class _Rig:
    """A stand with the doubles that count what it does, and the autofocus' calls with the moves among them."""

    stand: Microscope
    stage: _Stage
    camera: _Camera
    calls: list[str]


# ------------------------------------------------------------------ the stands


@pytest.fixture(scope="module")
def documents(
    mm_available: bool, tmp_path_factory: pytest.TempPathFactory
) -> Documents:
    """The 40X's calibration, and the 10X's calibration and registration, through ``run_plugin``."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    return build_documents(tmp_path_factory.mktemp("plate-check"))


@pytest.fixture
def run_doc(documents: Documents, tmp_path: Path) -> Path:
    """A copy of the registration's ``run.json``: each test writes its own result."""
    copy = tmp_path / "run.json"
    shutil.copy(documents.run, copy)
    return copy


@pytest.fixture
def stands(mm_available: bool) -> Iterator[list[Microscope]]:
    """The stands a test opened, closed afterwards."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    opened: list[Microscope] = []
    yield opened
    for stand in opened:
        stand.close()


def _rig(
    stands: list[Microscope],
    the_profile: Profile | None = None,
    *,
    objective: str = TEN,
    dry_run: bool = False,
    autofocus: RecordingAutofocus | None = None,
) -> _Rig:
    """A stand with ``objective`` in place and the counting doubles; the autofocus's calls and the moves in one list."""
    stand = open_stand(
        the_profile if the_profile is not None else profile(), dry_run=dry_run
    )
    stands.append(stand)
    turret = stand.require(ObjectiveTurret)
    if turret.current() != objective:
        turret.select(objective, confirm=True)
    calls: list[str] = autofocus.calls if autofocus is not None else []
    if autofocus is not None:
        stand.override(Autofocus, autofocus)
    stage = _Stage(stand.require(XYStage), calls)
    camera = _Camera(stand.require(Camera))
    stand.override(XYStage, stage)
    stand.override(Camera, camera)
    return _Rig(stand, stage, camera, calls)


def _run(
    rig: _Rig,
    run_doc: Path,
    *,
    stop: threading.Event | None = None,
    on_progress: Any = None,
    **params: Any,
) -> StageRecord:
    return run_plugin(
        PlateCheckPlugin(),
        rig.stand,
        PlateCheckParams(**params),
        run_doc,
        stop=stop,
        on_progress=on_progress,
    )


def _result(record: StageRecord) -> PlateCheckResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return PlateCheckResult.model_validate(record.result)


def _refused(rig: _Rig, run_doc: Path, **params: Any) -> PluginRunError:
    with pytest.raises(PluginRunError) as raised:
        _run(rig, run_doc, **params)
    assert raised.value.plugin == NAME
    # FM-98: a refusal is raised outside the handler of the error it stands for.
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    stored = RunDocument.load(run_doc).stages[NAME]
    assert stored.status is StageStatus.failed
    assert stored.result is None
    return raised.value


def _nothing_moved(rig: _Rig) -> None:
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0


def _here(rig: _Rig) -> tuple[float, float]:
    position = rig.stage.position_um()
    return (position.x_um, position.y_um)


# ---------------------------------------------------------------- registration


def test_the_entry_point_loads_plate_check() -> None:
    entry = load(NAME)

    assert entry.plugin.provides == "plate-check"
    assert entry.plugin.requires == (XYStage, Camera)
    assert entry.plugin.reads == ("plate",)
    assert entry.plugin.reads_optional == ("camera-calibration",)
    assert entry.target == "smc.plugins.plate_check.plugin:PlateCheckPlugin"


def test_the_parameters_are_checked_before_the_stand_opens() -> None:
    with pytest.raises(ValueError, match="wells"):
        PlateCheckParams(wells=tuple("ABCDEFG"))
    with pytest.raises(ValueError, match="max_shift_um"):
        PlateCheckParams(max_shift_um=0.0)
    with pytest.raises(ValueError, match="max_shift_um"):
        PlateCheckParams(max_shift_um=500.5)
    with pytest.raises(ValueError, match="search_um"):
        PlateCheckParams(search_um=1000.5)
    assert PlateCheckParams().max_shift_um == 25.0


# -------------------------------------------------------------------- it passes


def test_a_plate_that_did_not_move_passes_under_its_own_objective(
    stands: list[Microscope], run_doc: Path
) -> None:
    rig = _rig(stands)
    before = datetime.now(timezone.utc)

    result = _result(_run(rig, run_doc))

    after = datetime.now(timezone.utc)
    check = result.check
    # The pair farthest apart of A1, H12 and A12 is the diagonal, in the
    # registration's order.
    assert [w.well for w in check.wells] == ["A1", "H12"]
    assert check.worst_um < 0.1
    assert check.worst_um == max(w.distance_um for w in check.wells)
    # Two walls a side (the walk's first frame finds the wall, the centred one
    # measures it), four sides, two wells.
    assert check.frames == 16
    assert rig.camera.snaps == 16
    assert before <= check.checked_utc <= after
    assert (check.plate, check.plate_objective, check.objective) == (
        "96-well",
        TEN,
        TEN,
    )
    assert check.shift_um == (0.0, 0.0)
    assert check.max_shift_um == 25.0
    assert abs(check.turn_deg) < 0.001
    assert math.hypot(*check.slide_xy_um) < 0.1
    for well in check.wells:
        # Under its own objective the expected centre is the registered one, and both
        # are where the 10X centres the well: the true centre plus its shift.
        assert well.expected_xy_um == well.registered_xy_um
        assert well.fit.recorded_xy_um == well.expected_xy_um
        assert well.registered_xy_um == pytest.approx(
            (truth(well.well)[0] + 5.0, truth(well.well)[1] - 2.5), abs=0.5
        )
        assert well.distance_um == pytest.approx(math.hypot(*well.difference_xy_um))
    assert re.fullmatch(r"plate-check/[0-9a-f]{12}", check.folder or "")
    assert result.assumed == (
        NO_LIMITS_LINE,
        f"the plate was checked under {TEN}: A1 and H12 within "
        f"{check.worst_um:.1f} µm of their registered centres (bound 25 µm)",
    )
    # The stage ends on the last well's fitted centre (FM-142: its readback).
    assert _here(rig) == pytest.approx(check.wells[-1].fit.center_xy_um, abs=0.1)


def test_a_checks_wall_records_carry_the_z_of_their_frames(
    stands: list[Microscope], run_doc: Path
) -> None:
    # m3 §17.9.4 (#837): the drive's readback after each frame, in the record and in
    # the saved frame. The sample's blur grows with |z|: 2.0 µm is 0.2 px.
    rig = _rig(stands)
    rig.stand.require(ZStage).move_to_um(2.0)

    result = _result(_run(rig, run_doc))

    walls = [wall for well in result.check.wells for wall in well.fit.walls]
    assert len(walls) == 8
    assert [wall.z_um for wall in walls] == pytest.approx([2.0] * 8)
    assert result.check.folder is not None
    assert walls[0].file is not None
    saved = run_doc.parent / result.check.folder / walls[0].file
    with tifffile.TiffFile(saved) as tif:
        shaped = tif.shaped_metadata
    assert shaped is not None
    assert shaped[0]["z_um"] == pytest.approx(2.0)


def test_the_check_is_recorded_in_its_slot_with_when(
    stands: list[Microscope], run_doc: Path
) -> None:
    rig = _rig(stands)

    _run(rig, run_doc)

    document = RunDocument.load(run_doc)
    record = document.stages[NAME]
    assert record.provides == "plate-check"
    assert (
        document.unusable("plate-check", profile=record.profile, dry_run=False) is None
    )
    assert record.result is not None
    stored = PlateCheckResult.model_validate(record.result)
    assert stored.check.checked_utc.tzinfo is not None


def test_a_plate_that_did_not_move_passes_under_the_40x_with_the_profiles_offset(
    stands: list[Microscope], run_doc: Path, documents: Documents
) -> None:
    rig = _rig(stands, objective=FORTY)

    result = _result(_run(rig, run_doc, calibration=documents.forty))

    check = result.check
    assert (check.plate_objective, check.objective) == (TEN, FORTY)
    # The profile's offsets from the 20X: the 40X's (-32.5, 9.75) minus the 10X's
    # (5.0, -2.5), written out.
    assert check.shift_um == pytest.approx((-37.5, 12.25), abs=1e-9)
    assert check.worst_um < 0.1
    for well in check.wells:
        assert well.expected_xy_um == pytest.approx(
            (well.registered_xy_um[0] - 37.5, well.registered_xy_um[1] + 12.25),
            abs=1e-9,
        )
    assert result.assumed[-1].startswith(f"the plate was checked under {FORTY}: ")


def test_the_wells_given_are_measured_in_their_order(
    stands: list[Microscope], run_doc: Path
) -> None:
    rig = _rig(stands)

    result = _result(_run(rig, run_doc, wells=("a12", "A01", "h12")))

    assert [w.well for w in result.check.wells] == ["A12", "A1", "H12"]
    assert result.assumed[-1].startswith(
        f"the plate was checked under {TEN}: A12, A1 and H12 within "
    )


def test_progress_counts_every_side_of_both_wells(
    stands: list[Microscope], run_doc: Path
) -> None:
    rig = _rig(stands)
    seen: list[Progress] = []

    _run(rig, run_doc, on_progress=seen.append)

    assert [(p.done, p.total) for p in seen] == [(n, 8) for n in range(1, 9)]
    assert seen[0].message == "A1 +X"


def test_no_frame_is_written_without_save_frames(
    stands: list[Microscope], run_doc: Path
) -> None:
    rig = _rig(stands)

    result = _result(_run(rig, run_doc, save_frames=False))

    assert result.check.folder is None
    assert not (run_doc.parent / "plate-check").exists()


# ------------------------------------------------------------------ it refuses


def test_a_plate_moved_50_um_in_the_record_is_refused_naming_both_wells(
    stands: list[Microscope], run_doc: Path, caplog: pytest.LogCaptureFixture
) -> None:
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands)

    with caplog.at_level(logging.WARNING, logger="smc"):
        refused = _refused(rig, run_doc)

    # The record says the wells lie 50 µm further +X than they do: each well is
    # found 50 µm -X of where it was expected.
    match = re.fullmatch(
        r"the plate moved since plate-walls registered it: A1 lies (\d+\.\d) µm from "
        r"its registered centre \(([+-]\d+\.\d), ([+-]\d+\.\d)\) and H12 (\d+\.\d) µm "
        rf"\(([+-]\d+\.\d), ([+-]\d+\.\d)\) under {TEN}, more than 25 µm; it turned "
        r"about ([+-]\d\.\d{3})° and slid about \(([+-]\d+\.\d), ([+-]\d+\.\d)\) µm: "
        + re.escape(AGAIN),
        refused.reason,
    )
    assert match is not None, refused.reason
    numbers = [float(n) for n in match.groups()]
    assert numbers[0] == pytest.approx(50.0, abs=0.2)
    assert numbers[1:3] == pytest.approx([-50.0, 0.0], abs=0.2)
    assert numbers[3] == pytest.approx(50.0, abs=0.2)
    assert numbers[4:6] == pytest.approx([-50.0, 0.0], abs=0.2)
    assert numbers[6] == pytest.approx(0.0, abs=0.002)
    assert numbers[7:9] == pytest.approx([-50.0, 0.0], abs=0.2)
    # Both wells were measured before the verdict, and the stage is left there.
    assert rig.camera.snaps == 16
    assert any("plate-check stopped at H12's" in m for m in caplog.messages)


def test_a_plate_moved_under_the_40x_is_refused_naming_the_offset_its_distances_are_from(
    stands: list[Microscope], run_doc: Path, documents: Documents
) -> None:
    # Under another objective the distance is to the registered centre plus the
    # 10x -> 40x offset, (-37.5, +12.25) written out: not to the record's own
    # centre, which is what the sentence used to say it was (#576, item 9).
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands, objective=FORTY)

    refused = _refused(rig, run_doc, calibration=documents.forty)

    match = re.search(
        r"A1 lies (\d+\.\d) µm from its registered centre plus the offset "
        r"\(-37\.5, \+12\.2\) µm to "
        + re.escape(FORTY)
        + r" \(([+-]\d+\.\d), ([+-]\d+\.\d)\) and H12 (\d+\.\d) µm ",
        refused.reason,
    )
    assert match is not None, refused.reason
    assert float(match[1]) == pytest.approx(50.0, abs=0.2)
    assert [float(match[2]), float(match[3])] == pytest.approx([-50.0, 0.0], abs=0.2)
    assert float(match[4]) == pytest.approx(50.0, abs=0.2)
    # The offset is named once, in the first well's clause.
    assert refused.reason.count("plus the offset") == 1


def test_a_plate_moved_under_its_own_objective_names_no_offset(
    stands: list[Microscope], run_doc: Path
) -> None:
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands)

    refused = _refused(rig, run_doc)

    assert "plus the offset" not in refused.reason
    assert re.search(
        r"A1 lies \d+\.\d µm from its registered centre \([+-]\d+\.\d, ", refused.reason
    )


def test_a_plate_that_moved_is_a_plate_moved_error_and_another_refusal_is_not(
    stands: list[Microscope], run_doc: Path
) -> None:
    # The verdict is about the plate; a check that finds no wall is about the
    # check, and the scan words the advice for each apart (#576, item 2).
    moved = _rig(stands)
    move_registration(run_doc, slide_um=(50.0, 0.0))

    with pytest.raises(PluginRunError) as verdict:
        _run(moved, run_doc)

    assert isinstance(verdict.value, PlateMovedError)
    assert verdict.value.plugin == NAME
    assert verdict.value.reason.startswith("the plate moved since plate-walls ")
    # The slide of 1100 µm puts the wall out of the 1000 µm search.
    move_registration(run_doc, slide_um=(1050.0, 0.0))
    blind = _rig(stands)

    with pytest.raises(PluginRunError) as no_wall:
        _run(blind, run_doc)

    assert not isinstance(no_wall.value, PlateMovedError)
    assert no_wall.value.reason.startswith("no wall found on A1's ")


# ------------------------------------------- walls at another Z (m3 §27.10, #1045)

#: How far under the registration's the walls were imaged at the Ti2-E on 2026-12-09.
APART_UM = 1186.6
_WELLS_CLAUSE = (
    r"A1 lies \d+\.\d µm from its registered centre \([+-]\d+\.\d, [+-]\d+\.\d\) and "
    r"H12 \d+\.\d µm \([+-]\d+\.\d, [+-]\d+\.\d\)"
)


def _check_z(rig: _Rig) -> float:
    return rig.stand.require(ZStage).position_um()


@pytest.mark.parametrize(
    "side", [1.0, -1.0], ids=["registered-above", "registered-below"]
)
def test_a_check_at_another_z_than_the_registration_says_so_before_the_plate_moved(
    stands: list[Microscope], run_doc: Path, side: float
) -> None:
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands)
    z = _check_z(rig)
    set_registration_z(run_doc, z + side * APART_UM)

    with pytest.raises(PluginRunError) as raised:
        _run(rig, run_doc)

    refused = raised.value
    assert isinstance(refused, WallsAtAnotherZError)
    assert not isinstance(refused, PlateMovedError)
    assert refused.plugin == NAME
    assert refused.__context__ is None
    assert re.fullmatch(
        rf"the walls were imaged at Z {z:.1f} µm, 1186\.6 µm from the "
        rf"{z + side * APART_UM:.1f} µm plate-walls imaged them at under {re.escape(TEN)}, so "
        r"this check cannot tell whether the plate moved: focus on the cells again, then "
        r"check again; if the cells were already sharp, the registration was not: "
        rf"{re.escape(AGAIN)}; it measured {_WELLS_CLAUSE}",
        refused.reason,
    ), refused.reason
    assert "the plate moved since" not in refused.reason
    assert RunDocument.load(run_doc).stages[NAME].status is StageStatus.failed


def test_the_z_refusal_names_the_wells_in_the_verdicts_own_words(
    stands: list[Microscope], run_doc: Path
) -> None:
    # One clause for both texts (m3 §27.10 D6): the Z refusal's wells are the verdict's.
    move_registration(run_doc, slide_um=(50.0, 0.0))
    verdict = _refused(_rig(stands), run_doc)
    rig = _rig(stands)
    set_registration_z(run_doc, _check_z(rig) + APART_UM)

    with pytest.raises(WallsAtAnotherZError) as raised:
        _run(rig, run_doc)

    wells = re.search(_WELLS_CLAUSE, verdict.reason)
    assert wells is not None
    assert raised.value.reason.endswith(f"{AGAIN}; it measured {wells[0]}")


def test_a_check_30_um_from_the_registrations_z_still_says_the_plate_moved(
    stands: list[Microscope], run_doc: Path
) -> None:
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands)
    assert Z_APART_UM == 50.0
    set_registration_z(run_doc, _check_z(rig) + 30.0)

    with pytest.raises(PluginRunError) as raised:
        _run(rig, run_doc)

    assert isinstance(raised.value, PlateMovedError)
    assert raised.value.reason.startswith("the plate moved since plate-walls ")


def test_one_wall_frame_far_from_the_others_does_not_move_the_registrations_z(
    stands: list[Microscope], run_doc: Path
) -> None:
    # The median of the frames (m3 §27.10 D6): one frame of A1 at 2 mm, seven at
    # the check's Z. A mean would put the registration 250 µm away and say "another Z".
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands)
    z = _check_z(rig)
    set_registration_frame_z(
        run_doc, lambda well, n: z + 2000.0 if (well, n) == ("A1", 0) else z
    )

    with pytest.raises(PluginRunError) as raised:
        _run(rig, run_doc)

    assert isinstance(raised.value, PlateMovedError)
    assert raised.value.reason.startswith("the plate moved since plate-walls ")


def test_only_the_checked_wells_frames_give_the_registrations_z(
    stands: list[Microscope], run_doc: Path
) -> None:
    # A1 at the check's Z and H12 at +80 µm, so the checked wells' median is
    # 40 µm away (the plate moved); A12, not checked, at 1186.6 µm would
    # bring the median of all twelve frames to +80 µm, another Z (m3 §27.10 D6).
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands)
    z = _check_z(rig)
    away = {"A1": 0.0, "H12": 80.0, "A12": APART_UM}
    set_registration_frame_z(run_doc, lambda well, n: z + away[well])

    with pytest.raises(PluginRunError) as raised:
        _run(rig, run_doc)

    assert [w for w in ("A1", "H12") if w in raised.value.reason] == ["A1", "H12"]
    assert isinstance(raised.value, PlateMovedError)
    assert raised.value.reason.startswith("the plate moved since plate-walls ")


def test_a_registration_that_names_a_well_twice_gives_its_last_fit_to_both(
    stands: list[Microscope], run_doc: Path
) -> None:
    # One record a well (m3 §27.10 D6, #1090). A1's copy, first in the list, has its centre
    # 300 µm off and its frames at +200 µm; A1's own are at +80 µm and H12's at the check's Z.
    # The eight frames of the last fits have their median at +40 µm: the plate moved. With the
    # copy's four counted too it was +80 µm, another Z, while the centre was the last fit's.
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands)
    z = _check_z(rig)
    above = {"A1": 80.0, "H12": 0.0, "A12": 0.0}
    set_registration_frame_z(run_doc, lambda well, n: z + above[well])
    record = RunDocument.load(run_doc).stages["plate-walls"].model_dump(mode="json")
    wells = record["result"]["walls"]["wells"]
    [a1] = [well for well in wells if well["well"] == "A1"]
    x_um, y_um = a1["center_xy_um"]
    copy = {
        **a1,
        "center_xy_um": [x_um - 300.0, y_um],
        "walls": [{**frame, "z_um": z + 200.0} for frame in a1["walls"]],
    }
    record["result"]["walls"]["wells"] = [copy, *wells]
    write_stage(run_doc, StageRecord.model_validate(record))

    with pytest.raises(PluginRunError) as raised:
        _run(rig, run_doc)

    assert isinstance(raised.value, PlateMovedError), raised.value.reason
    match = re.search(r"A1 lies (\d+\.\d) µm from its registered", raised.value.reason)
    assert match is not None, raised.value.reason
    assert float(match[1]) == pytest.approx(50.0, abs=0.2)


def test_a_check_that_passes_at_another_z_says_nothing_of_z(
    stands: list[Microscope], run_doc: Path
) -> None:
    # A fit that held is a fit (m3 §27.10 D6): Z is judged only when the check would refuse.
    rig = _rig(stands)
    set_registration_z(run_doc, _check_z(rig) + APART_UM)

    result = _result(_run(rig, run_doc))

    assert result.check.worst_um < 0.1
    assert not [line for line in result.assumed if "Z" in line]


def test_a_check_under_another_objective_compares_no_z(
    stands: list[Microscope], run_doc: Path, documents: Documents
) -> None:
    # Under another objective Z differs by the turn (m3 §27.10 D6).
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands, objective=FORTY)
    set_registration_z(run_doc, _check_z(rig) + APART_UM)

    with pytest.raises(PluginRunError) as raised:
        _run(rig, run_doc, calibration=documents.forty)

    assert isinstance(raised.value, PlateMovedError)
    assert raised.value.reason.startswith("the plate moved since plate-walls ")


def test_a_registration_with_no_z_compares_no_z(
    stands: list[Microscope], run_doc: Path
) -> None:
    # A record from before #837 holds no Z: unknown, never guessed (m3 §27.10 D6).
    move_registration(run_doc, slide_um=(50.0, 0.0))
    set_registration_z(run_doc, None)
    rig = _rig(stands)

    with pytest.raises(PluginRunError) as raised:
        _run(rig, run_doc)

    assert isinstance(raised.value, PlateMovedError)
    assert raised.value.reason.startswith("the plate moved since plate-walls ")


def test_walls_at_another_z_survives_a_worker_process() -> None:
    error = WallsAtAnotherZError(NAME, "the walls were imaged at Z 3065.0 µm")
    again = pickle.loads(pickle.dumps(error))
    assert isinstance(again, WallsAtAnotherZError)
    assert (again.plugin, again.reason) == (NAME, error.reason)


def test_a_plate_moved_error_survives_a_worker_process() -> None:
    # PluginRunError's own __reduce__ rebuilds the subclass from (plugin, reason).
    error = PlateMovedError("scan", "the plate moved since plate-walls registered it")

    again = pickle.loads(pickle.dumps(error))

    assert type(again) is PlateMovedError
    assert (again.plugin, again.reason) == (error.plugin, error.reason)


def test_a_plate_turned_0_06_degrees_in_the_record_is_refused(
    stands: list[Microscope], run_doc: Path
) -> None:
    move_registration(run_doc, turn_deg=0.06)
    rig = _rig(stands)

    refused = _refused(rig, run_doc)

    match = re.search(
        r"A1 lies (\d+\.\d) µm .* and H12 (\d+\.\d) µm .* it turned about "
        r"([+-]\d\.\d{3})°",
        refused.reason,
    )
    assert match is not None, refused.reason
    # A turn of 0.06° about the origin moves a well 58.7 mm away by 61.5 µm
    # (2 * r * sin(0.03°)), both A1 and H12 alike; the check reads it back.
    assert float(match[1]) == pytest.approx(61.4, abs=0.5)
    assert float(match[2]) == pytest.approx(61.5, abs=0.5)
    assert float(match[3]) == pytest.approx(-0.06, abs=0.002)
    assert refused.reason.endswith(AGAIN)


@pytest.mark.parametrize("moved", ["A1", "H12"])
def test_one_well_moved_alone_is_refused_and_named(
    stands: list[Microscope], run_doc: Path, moved: str
) -> None:
    # A plate bumped at one corner: one well 40 µm off, the other where it was. The
    # verdict is the farther well's, whichever of the two it is (§27.2 D3).
    move_well(run_doc, moved, (0.0, 40.0))
    rig = _rig(stands)

    refused = _refused(rig, run_doc)

    distances = dict(re.findall(r"(A1|H12)(?: lies)? (\d+\.\d) µm", refused.reason))
    still = "H12" if moved == "A1" else "A1"
    assert float(distances[moved]) == pytest.approx(40.0, abs=0.2)
    assert float(distances[still]) < 0.2


def test_wells_each_within_the_bound_pass_on_the_farther_ones_distance(
    stands: list[Microscope], run_doc: Path
) -> None:
    # 20 µm and 0: within 25 one by one, though their sum is not a distance a well moved.
    move_well(run_doc, "H12", (20.0, 0.0))
    move_well(run_doc, "A1", (0.0, -12.0))
    rig = _rig(stands)

    result = _result(_run(rig, run_doc))

    assert result.check.worst_um == pytest.approx(20.0, abs=0.2)
    assert result.check.wells[0].distance_um == pytest.approx(12.0, abs=0.2)


def test_check_frames_that_cannot_be_saved_are_said_and_the_check_stands(
    stands: list[Microscope], run_doc: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A file where the folder goes: every frame's write fails, the measure does not.
    (run_doc.parent / "plate-check").write_text("not a folder", encoding="utf-8")
    rig = _rig(stands)

    with caplog.at_level(logging.WARNING, logger="smc"):
        result = _result(_run(rig, run_doc))

    assert result.check.worst_um < 0.1
    assert result.assumed[-2] == (
        "8 frames of the plate check could not be saved (the log says why)"
    )
    assert any(
        m.startswith("plate-check: 8 frames of the plate check could not be saved: ")
        for m in caplog.messages
    )


def test_a_larger_bound_lets_the_moved_plate_through(
    stands: list[Microscope], run_doc: Path
) -> None:
    move_registration(run_doc, slide_um=(50.0, 0.0))
    rig = _rig(stands)

    result = _result(_run(rig, run_doc, max_shift_um=60.0))

    assert result.check.worst_um == pytest.approx(50.0, abs=0.2)
    assert result.check.max_shift_um == 60.0


def test_a_settle_time_is_waited_before_every_frame_of_the_check(
    stands: list[Microscope], run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _rig(stands)
    waited: list[float] = []
    monkeypatch.setattr(RunContext, "wait_s", lambda _self, s: waited.append(s))

    _result(_run(rig, run_doc, settle_ms=250.0))

    # One wait before each frame, of the parameter in seconds (plate-check waits
    # nowhere else).
    assert rig.camera.snaps == 16
    assert waited == [0.25] * rig.camera.snaps


def test_a_narrower_search_is_the_one_used_and_named_in_the_refusal(
    stands: list[Microscope], run_doc: Path
) -> None:
    # The record slid 50 µm: the wall lies 50 µm from where it is looked for. A
    # search of 20 µm around the well's radius does not reach it; the default
    # one reads the same slide as a verdict.
    move_registration(run_doc, slide_um=(50.0, 0.0))
    narrow = _rig(stands)

    refused = _refused(narrow, run_doc, search_um=20.0)

    assert not isinstance(refused, PlateMovedError)
    assert refused.reason.startswith(
        "no wall found on A1's +X side in 1 frames, from 3180 to 3220 µm"
    )
    assert "a plate moved by more than 20 µm" in refused.reason
    default = _rig(stands)

    verdict = _refused(default, run_doc)

    assert isinstance(verdict, PlateMovedError)


def test_a_check_that_finds_no_wall_keeps_its_frames_in_the_check_folder(
    stands: list[Microscope], run_doc: Path
) -> None:
    # The same record slid 50 µm and the same search of 20 µm: the one frame of
    # A1's +X walk (the nominal wall) holds no wall. The loop is plate-walls', so
    # the frame is kept where the check puts the walls it finds (m3 §17.8.3).
    move_registration(run_doc, slide_um=(50.0, 0.0))
    narrow = _rig(stands)

    refused = _refused(narrow, run_doc, search_um=20.0)

    (folder,) = (run_doc.parent / NAME).iterdir()
    assert [p.name for p in folder.iterdir()] == ["A1_+X_walk1.tif"]
    assert (
        "; +X is the first side walked, so no wall of A1 was seen; the frame at the "
        "nominal wall "
    ) in refused.reason
    assert (
        f"; 1 of its 1 frames are kept in {NAME}/{folder.name}/ as A1_+X_walk*.tif: "
    ) in refused.reason


def test_the_far_end_of_the_checks_search_is_what_the_soft_limits_are_checked_against(
    stands: list[Microscope], run_doc: Path
) -> None:
    """The check's own search is 1000 µm, so its far end is 4200 µm out of a well's centre (m3 §17.11 D1).

    The upper x limit lies 968 µm past the nominal wall of H12: between the walk's
    furthest frame (5 steps of 187.2 µm, 936 µm) and the search's far end (1000 µm), so
    that every frame of the walk is allowed and the search is not. The check is refused
    before anything moves, whatever the autofocus.
    """
    # The registration's centre of H12 is where the 10X centres it: the truth and the shift.
    h12_x, h12_y = truth("H12")[0] + 5.0, truth("H12")[1] - 2.5
    base = profile()
    limited = base.model_copy(
        update={
            "safety": base.safety.model_copy(
                update={
                    "xy_soft_limits_um": (
                        (-1_000_000.0, h12_x + 3200.0 + 968.0),
                        (-1_000_000.0, 1_000_000.0),
                    )
                }
            )
        }
    )
    af = RecordingAutofocus(engaged=True)
    rig = _rig(stands, limited, autofocus=af)

    refused = _refused(rig, run_doc)

    found = re.fullmatch(
        r"H12's \+X wall would be looked for at \((-?\d+\.\d), (-?\d+\.\d)\) µm \(the "
        r"far end of its search of 1000 µm, 4200 µm out of the recorded centre\), "
        r"outside the stage's soft limits",
        refused.reason,
    )
    assert found is not None, refused.reason
    assert float(found[1]) == pytest.approx(h12_x + 4200.0, abs=2.0)
    assert float(found[2]) == pytest.approx(h12_y, abs=2.0)
    _nothing_moved(rig)
    assert "disengage" not in af.calls
    assert af.engaged is True


def _temporary_length(run_dir: Path, name: str) -> int:
    """The length of the temporary file's path that ``write_atomically`` makes for ``name`` in a check's folder (a token of 12 characters): written out from the path, never read from the check."""
    return len(str(temporary_path(run_dir.resolve() / NAME / ("0" * 12) / name)))


def _too_long_text(length: int, limit: int) -> str:
    """The refusal of a path that reaches the limit (m3 §17.11.5), with the check's own remedy, whole."""
    return (
        f"a frame's path would reach {length} characters while it is written, and "
        f"Windows takes {limit - 1} at most unless long paths are enabled (not "
        "assumed): move the run document to a shorter folder, or give "
        "save_frames=false, then run plate-check again"
    )


def test_a_run_folder_too_long_for_windows_is_refused_before_anything_moves(
    stands: list[Microscope], run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The longest file is the seventh frame of H12's +X walk, written through its temporary name (FM-24); the check is refused before the autofocus is touched, as the soft limits are (#922)."""
    af = RecordingAutofocus(engaged=True)
    rig = _rig(stands, autofocus=af)
    longest = _temporary_length(run_doc.parent, "H12_+X_walk7.tif")
    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "MAX_PATH", longest)

    refused = _refused(rig, run_doc)

    assert refused.reason == _too_long_text(longest, longest)
    _nothing_moved(rig)
    assert not (run_doc.parent / NAME).exists()
    assert "disengage" not in af.calls
    assert af.engaged is True


def test_a_frame_path_one_character_under_the_limit_is_written_by_the_check(
    stands: list[Microscope], run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _rig(stands)
    longest = _temporary_length(run_doc.parent, "H12_+X_walk7.tif")
    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "MAX_PATH", longest + 1)

    result = _result(_run(rig, run_doc))

    assert result.check.folder is not None
    assert len(list((run_doc.parent / result.check.folder).iterdir())) == 8


def test_a_long_path_is_not_refused_when_the_check_saves_no_frame(
    stands: list[Microscope], run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _rig(stands)
    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "MAX_PATH", 10)

    result = _result(_run(rig, run_doc, save_frames=False))

    assert result.check.folder is None
    assert not (run_doc.parent / NAME).exists()


def test_an_unmeasured_offset_is_refused_before_anything_moves(
    stands: list[Microscope], run_doc: Path, documents: Documents
) -> None:
    rig = _rig(stands, profile(forty=False), objective=FORTY)

    refused = _refused(rig, run_doc, calibration=documents.forty)

    assert refused.reason == (
        f"the offset between {TEN} and {FORTY} is not measured (the profile's "
        f"[objectives]): check the plate with {TEN} in place, or measure the offsets "
        "(objective-offsets)"
    )
    _nothing_moved(rig)


def test_a_plate_registered_by_eye_is_refused_before_anything_moves(
    stands: list[Microscope], tmp_path: Path, documents: Documents
) -> None:
    # Positions nobody measured: a difference of them would be a difference of
    # guesses. The 10X's calibration is given from the registration's document, so
    # that the refusal is the plate's and not the missing calibration's.
    eye = tmp_path / "eye.json"
    rig = _rig(stands)
    section = profile().sample
    assert section is not None
    record = run_plugin(
        PlateRegistrationPlugin(),
        rig.stand,
        PlateRegistrationParams(plate="96-well", refs=sample_refs(section)),
        eye,
    )
    assert record.status is StageStatus.done

    refused = _refused(rig, eye, calibration=documents.run)

    assert refused.reason == (
        "the plate was registered with references: the check compares the centres "
        "plate-walls measured, so register it with plate-walls"
    )
    _nothing_moved(rig)


def test_a_well_the_registration_did_not_measure_is_refused(
    stands: list[Microscope], run_doc: Path
) -> None:
    rig = _rig(stands)

    refused = _refused(rig, run_doc, wells=("a1", "B2"))

    assert refused.reason == (
        "B2 was not measured by the registration: give wells among A1, H12, A12"
    )
    _nothing_moved(rig)


def test_one_well_is_not_enough_and_a_well_given_twice_is_refused(
    stands: list[Microscope], run_doc: Path
) -> None:
    rig = _rig(stands)

    one = _refused(rig, run_doc, wells=("A1",))
    twice = _refused(rig, run_doc, wells=("A1", "a01"))

    assert one.reason == (
        "give at least two wells: one well shows a slide, and not a turn about itself"
    )
    assert twice.reason == "A1 is given twice in wells"
    _nothing_moved(rig)


def test_a_dry_run_is_refused(stands: list[Microscope], run_doc: Path) -> None:
    rig = _rig(stands, dry_run=True)

    refused = _refused(rig, run_doc)

    assert refused.reason == (
        "a dry run cannot image the walls; run it without --dry-run"
    )
    _nothing_moved(rig)


def test_the_10xs_calibration_under_the_40x_is_refused_before_anything_moves(
    stands: list[Microscope], run_doc: Path
) -> None:
    # The run document's own calibration is the registration's, of the 10X: under
    # the 40X it would look for every wall with the wrong scale and turn.
    rig = _rig(stands, objective=FORTY)

    refused = _refused(rig, run_doc)

    assert refused.reason == (
        f"the camera calibration is not of this stand: it is of {TEN}, the camera "
        f"is at {FORTY}; run camera-calibration with {FORTY} in place, on a field "
        "with texture: a well's wall will do"
    )
    _nothing_moved(rig)


def test_no_calibration_at_all_is_refused_with_what_to_give(
    stands: list[Microscope], run_doc: Path
) -> None:
    document = RunDocument.load(run_doc)
    record = document.stages["camera-calibration"]
    # A calibration that did not end done is no calibration (the runner does not read it).
    write_stage(
        run_doc,
        StageRecord.model_validate(
            {**record.model_dump(mode="json"), "status": "failed", "result": None}
        ),
    )
    rig = _rig(stands)

    refused = _refused(rig, run_doc)

    assert refused.reason == (
        f"no camera calibration of {TEN}: give calibration=<a run document whose "
        "camera-calibration was made with it in place> (m5 §18.6)"
    )
    _nothing_moved(rig)


# --------------------------------------------------------------- the autofocus


def test_an_engaged_autofocus_is_switched_off_before_the_first_move_and_said_first(
    stands: list[Microscope], run_doc: Path
) -> None:
    af = RecordingAutofocus(engaged=True)
    rig = _rig(stands, autofocus=af)

    result = _result(_run(rig, run_doc))

    # Switched off and read back once, before any move; never engaged again.
    first_move = af.calls.index("move_to_um")
    assert af.calls[:first_move] == ["is_engaged", "disengage", "is_engaged"]
    assert af.calls.count("disengage") == 1
    assert "engage" not in af.calls
    assert af.engaged is False
    assert result.assumed[0] == AUTOFOCUS_OFF_LINE
    assert result.assumed[1] == NO_LIMITS_LINE


def test_a_refusal_after_the_switch_off_says_the_autofocus_was_left_off(
    stands: list[Microscope], run_doc: Path
) -> None:
    move_registration(run_doc, slide_um=(50.0, 0.0))
    af = RecordingAutofocus(engaged=True)
    rig = _rig(stands, autofocus=af)

    refused = _refused(rig, run_doc)

    assert refused.reason.startswith("the plate moved since plate-walls registered it")
    assert refused.reason.endswith(AGAIN + AUTOFOCUS_LEFT_OFF)
    assert af.engaged is False


def test_a_refusal_before_anything_moves_leaves_the_autofocus_on(
    stands: list[Microscope], run_doc: Path
) -> None:
    af = RecordingAutofocus(engaged=True)
    rig = _rig(stands, autofocus=af)

    refused = _refused(rig, run_doc, wells=("A1", "B2"))

    assert not refused.reason.endswith(AUTOFOCUS_LEFT_OFF)
    assert "disengage" not in af.calls
    assert af.engaged is True
    _nothing_moved(rig)


def test_a_stop_before_the_first_move_keeps_the_autofocus_on(
    stands: list[Microscope], run_doc: Path
) -> None:
    stop = threading.Event()
    stop.set()
    af = RecordingAutofocus(engaged=True)
    rig = _rig(stands, autofocus=af)

    record = _run(rig, run_doc, stop=stop)

    assert record.status is StageStatus.stopped
    assert "disengage" not in af.calls
    _nothing_moved(rig)
