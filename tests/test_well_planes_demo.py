"""``well-planes`` on ``demo-sample`` with each well's cells at its own Z and a lock that follows the offset (m5 §30.13).

The stand is a written variant of ``demo-sample`` (D66): B2's cells at 0, B3's at +15 µm, B4's
at +45 µm, the lock following the offset (``SampleLock``, D67) at 10 units/µm under both
objectives, and an offset jog of 100 units (10 µm a correction). The plate is registered from
the sample's own references, the stage is put in B2 and locked there, as the map step's
``GoTo`` and ``Engage`` leave it, and the tool runs through ``run_plugin`` (the seam, FM-124).
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import Autofocus, Camera, XYStage, ZStage
from smc.hardware.errors import CoreError
from smc.hardware.profile import Profile
from smc.plugins import PluginRunError, load, parse_params, run_plugin
from smc.plugins.api import StopRequested
from smc.plugins.plate_registration.plugin import (
    PlateRegistrationParams,
    PlateRegistrationPlugin,
)
from smc.plugins.slots import (
    PlateResult,
    ScanResult,
    WellPlanesCheckpoint,
    WellPlanesResult,
    well_geometry,
)
from smc.plugins.well_planes import plugin as planes_plugin
from smc.plugins.well_planes.algorithm import PLANE_TOLERANCE_UM
from smc.plugins.well_planes.plugin import (
    _FOCUS_AGAIN_WAITING,
    _NOTHING_TO_FOCUS_AGAIN,
    Z_MOVED_UNLOCKED,
    WellPlanesParams,
    WellPlanesPlugin,
    _write,
)
from smc.run import RunDocument, StageRecord, StageStatus
from smc.run.files import AtomicWriteError
from smc.testing.sample_stand import sample_refs
from well_planes_stand import (
    DEMO_SAMPLE,
    OFFSET_JOG,
    PLANES_UM,
    variant,
    variant_text,
)

pytestmark = pytest.mark.demo


class _Stand:
    """A stand on the variant, its plate registered in ``run_doc``, the stage in B2 and locked."""

    def __init__(
        self, folder: Path, *, dry_run: bool = False, profile: Path | None = None
    ) -> None:
        self.profile = Profile.load(variant(folder) if profile is None else profile)
        self.run_doc = folder / "run.json"
        self.stand = Microscope.open(self.profile)
        self.stand.core.setProperty("XY", "Velocity", "100000")
        assert self.profile.sample is not None
        record = run_plugin(
            PlateRegistrationPlugin(),
            self.stand,
            PlateRegistrationParams(
                plate="96-well", refs=sample_refs(self.profile.sample)
            ),
            self.run_doc,
        )
        assert record.status is StageStatus.done, record.error
        assert record.result is not None
        self.plate = PlateResult.model_validate(record.result)
        self.xy = self.stand.require(XYStage)
        self.z = self.stand.require(ZStage)
        self.af = self.stand.require(Autofocus)
        self.go_to("B2")
        assert self.af.engage()
        if dry_run:
            # A dry run sends no move: the new stand is put in B2 and locked through its core.
            x_um, y_um = self.xy.position_um().x_um, self.xy.position_um().y_um
            self.stand.close()
            self.stand = Microscope.open(self.profile, dry_run=True)
            self.stand.core.setProperty("XY", "Velocity", "100000")
            self.stand.core.setXYPosition(x_um, y_um)
            self.stand.core.waitForSystem()
            self.stand.core.enableContinuousFocus(True)
            self.xy = self.stand.require(XYStage)
            self.z = self.stand.require(ZStage)
            self.af = self.stand.require(Autofocus)

    def go_to(self, well: str) -> None:
        self.af.disengage()
        self.xy.move_to_um(*self.plate.well_center_um(well))

    def run(
        self,
        *wells: str,
        resume: bool = False,
        refocus_first: bool = False,
        **kwargs: Any,
    ) -> StageRecord:
        return run_plugin(
            WellPlanesPlugin(),
            self.stand,
            WellPlanesParams(wells=list(wells), refocus_first=refocus_first),
            self.run_doc,
            resume=resume,
            **kwargs,
        )

    def asked(
        self,
        *wells: str,
        resume: bool = False,
        refocus_first: bool = False,
        **kwargs: Any,
    ) -> str:
        """The run's question: its error, which a ``PluginRunError`` carries."""
        with pytest.raises(PluginRunError) as raised:
            self.run(*wells, resume=resume, refocus_first=refocus_first, **kwargs)
        return raised.value.reason

    def record(self) -> StageRecord:
        return RunDocument.load(self.run_doc).stages["well-planes"]

    def checkpoint(self) -> WellPlanesCheckpoint:
        saved = self.record().checkpoint
        assert saved is not None
        return WellPlanesCheckpoint.model_validate(saved)


@pytest.fixture
def stand(mm_available: bool, tmp_path: Path) -> Iterator[_Stand]:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    made = _Stand(tmp_path)
    try:
        yield made
    finally:
        made.stand.close()


def _result(record: StageRecord) -> WellPlanesResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return WellPlanesResult.model_validate(record.result)


def test_b3_is_found_at_its_own_plane_and_asked_to_confirm(stand: _Stand) -> None:
    question = stand.asked("B2", "B3")

    assert question.startswith("waiting for the operator in B3: confirm"), question
    saved = stand.checkpoint()
    assert saved.asked_well == "B3"
    assert saved.asked == "confirm"
    assert [plane.well for plane in saved.planes] == ["B2"]
    assert saved.dz_um is not None
    assert abs(saved.dz_um - PLANES_UM["B3"]) <= PLANE_TOLERANCE_UM
    # The lock holds B3's plane in B3, Live showing the cells there (D61).
    assert stand.af.is_locked()
    assert abs(stand.z.position_um() - PLANES_UM["B3"]) <= PLANE_TOLERANCE_UM
    assert saved.sweep_offset == pytest.approx(stand.af.offset_native())
    assert (stand.run_doc.parent / "well-planes" / "B3.tif").is_file()


def test_the_answer_kept_as_it_was_is_the_sweeps_plane(stand: _Stand) -> None:
    stand.asked("B2", "B3")
    sent = stand.af.offset_native()

    result = _result(stand.run("B2", "B3", resume=True))

    reference, b3 = result.planes
    assert reference.source == "reference"
    assert reference.well == "B2"
    assert b3.well == "B3"
    assert b3.source == "sweep"
    assert b3.pfs_offset == pytest.approx(sent)
    assert abs(b3.z_um - PLANES_UM["B3"]) <= PLANE_TOLERANCE_UM
    assert b3.asked == "confirm"
    assert stand.record().checkpoint is None


def test_a_knob_turned_before_the_answer_is_the_operators_plane(
    stand: _Stand,
) -> None:
    stand.asked("B2", "B3")
    stand.af.focus_by_um(2.0)

    b3 = _result(stand.run("B2", "B3", resume=True)).planes[1]

    assert b3.source == "operator"
    assert abs(b3.z_um - (PLANES_UM["B3"] + 2.0)) <= PLANE_TOLERANCE_UM


def test_a_well_beyond_the_sweep_is_asked_by_hand(stand: _Stand) -> None:
    question = stand.asked("B2", "B4")

    saved = stand.checkpoint()
    assert saved.asked_well == "B4"
    assert saved.asked == "at-edge", question
    assert saved.sweep_offset is None
    # B4's cells lie above the sweep: the question says on which side (m5 §30.13.8 D96).
    assert saved.edge == "up"
    assert "the cells are likely higher up" in question
    # Locked again at B2's offset: Live shows B4 at the first well's plane.
    assert stand.af.is_locked()
    assert abs(stand.z.position_um()) <= PLANE_TOLERANCE_UM


def test_without_an_offset_jog_no_lock_is_corrected_and_a_plane_off_the_lock_is_asked_by_hand(
    mm_available: bool, tmp_path: Path
) -> None:
    # A correction moves the offset, and the layer bounds that move by [safety]
    # max_autofocus_offset_jog: a stand with none (the shipped demo-sample has none, nor a
    # factor) is corrected by nothing (#926, Beyond the plan). The lock in B3 at B2's offset
    # holds Z at B2's plane, the sweep finds B3's 15 µm above, and that plane is the operator's
    # to focus by hand, never a guessed move.
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    text = variant_text(DEMO_SAMPLE.read_text(encoding="utf-8"))
    jog = f"max_autofocus_offset_jog = {OFFSET_JOG}\n#"
    assert text.count(jog) == 1
    path = tmp_path / "demo-sample-no-jog.toml"
    path.write_text(text.replace(jog, "#"), encoding="utf-8")
    made = _Stand(tmp_path, profile=path)
    try:
        question = made.asked("B2", "B3")

        saved = made.checkpoint()
        assert saved.asked_well == "B3"
        assert saved.asked == "off-target", question
        assert "the lock did not reach the plane it found" in question
        assert saved.dz_um is not None
        assert abs(saved.dz_um - PLANES_UM["B3"]) <= PLANE_TOLERANCE_UM
        assert saved.sweep_offset is None
        # Nothing moved the offset: it is still B2's, and the lock holds B2's plane in B3.
        assert made.af.offset_native() == pytest.approx(saved.planes[0].pfs_offset)
        assert made.af.is_locked()
        assert abs(made.z.position_um()) <= PLANE_TOLERANCE_UM
    finally:
        made.stand.close()


def test_z_moved_with_the_autofocus_off_is_refused_on_resume(stand: _Stand) -> None:
    stand.asked("B2", "B3")
    before = stand.checkpoint()
    stand.af.disengage()
    stand.z.move_to_um(stand.z.position_um() + 5.0, keep_autofocus=False)

    question = stand.asked("B2", "B3", resume=True)

    assert question == Z_MOVED_UNLOCKED.format(well="B3")
    assert not stand.af.is_engaged()
    assert stand.checkpoint() == before


def test_the_answer_after_a_try_again_from_the_first_well_moves_back_to_the_asked_one(
    stand: _Stand,
) -> None:
    # The step's GoTo and Engage put the stage back in B2, locked, before the tool resumes.
    stand.asked("B2", "B3")
    stand.go_to("B2")
    assert stand.af.engage()

    b3 = _result(stand.run("B2", "B3", resume=True)).planes[1]

    assert b3.source == "sweep"
    assert abs(b3.z_um - PLANES_UM["B3"]) <= PLANE_TOLERANCE_UM
    here = stand.xy.position_um()
    assert well_geometry(stand.plate.to_plan(), "B3").contains(here.x_um, here.y_um)


def test_every_move_between_wells_is_made_with_the_autofocus_off(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A lock carried across a well's wall drives Z on the plastic (FM-12, FM-223): the move
    # into B3, the step's GoTo back to B2 and the move into B3 again after a Try again each
    # read the autofocus off.
    engaged_at_moves: list[bool] = []
    move = stand.xy.move_to_um

    def recording_move(*args: Any, **kwargs: Any) -> Any:
        engaged_at_moves.append(stand.af.is_engaged())
        return move(*args, **kwargs)

    monkeypatch.setattr(stand.xy, "move_to_um", recording_move)
    stand.asked("B2", "B3")
    stand.go_to("B2")
    assert stand.af.engage()

    _result(stand.run("B2", "B3", resume=True))

    assert engaged_at_moves == [False, False, False]


def test_an_autofocus_that_will_not_switch_off_is_refused_before_the_stage_moves(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stand.af, "disengage", lambda: None)
    here = stand.xy.position_um()

    question = stand.asked("B2", "B3")

    assert question.endswith("switch it off at the stand"), question
    assert stand.xy.position_um() == here
    assert stand.af.is_locked()


def test_an_autofocus_that_will_not_switch_off_for_the_sweep_is_said_to_be_on(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The move into B3 switches it off; the switch-off for the sweep, under the lock in B3,
    # does not hold. Saying it was left off would have the operator image under a lock.
    switch_off = stand.af.disengage
    calls: list[int] = []

    def first_only() -> None:
        calls.append(1)
        if len(calls) == 1:
            switch_off()

    monkeypatch.setattr(stand.af, "disengage", first_only)

    reason = stand.asked("B2", "B3")

    assert len(calls) == 2
    assert "AutofocusStillOn" in reason, reason
    assert "the autofocus still reads on and nothing was swept" in reason
    assert "left off" not in reason
    assert stand.af.is_engaged()
    # Nothing was swept, so no curve is kept and none is claimed (m5 §30.13.7 D83).
    assert "curve read is kept" not in reason
    assert stand.checkpoint().failed_sweep is None


def test_a_camera_failure_in_the_sweep_says_the_autofocus_was_left_off(
    stand: _Stand,
) -> None:
    camera = _FailAtSnap(stand.stand.require(Camera), threading.Event(), at=3)
    stand.stand.override(Camera, camera)

    reason = stand.asked("B2", "B3")

    assert reason.startswith("the focus sweep in B3 ended (CoreError: "), reason
    # The two planes read before the camera failed are kept (m5 §30.13.7 D83).
    assert reason.endswith(
        "the autofocus was left off; Z was left where it stopped; the curve read is "
        "kept in the checkpoint (2 planes)"
    ), reason
    assert not stand.af.is_engaged()
    assert stand.record().status is StageStatus.failed


def test_a_frame_not_written_after_the_sweep_says_the_autofocus_was_left_off(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(path: Path, data: bytes) -> None:
        raise AtomicWriteError(OSError(28, "No space left on device", str(path)))

    monkeypatch.setattr("smc.plugins.well_planes.plugin.write_atomically", full)

    reason = stand.asked("B2", "B3")

    assert reason.startswith(
        "the frame well-planes/B3.tif could not be written (No space left on device)"
    ), reason
    assert "; the autofocus was left off; Z was left where it stopped; " in reason
    # The whole curve and its peak are kept (m5 §30.13.7 D83).
    assert "; the curve read is kept in the checkpoint (31 planes, peak at " in reason
    assert not stand.af.is_engaged()


def test_a_frame_another_program_holds_open_is_said_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows refuses to replace a file a viewer holds open: no disk is full, no share dropped.
    def held(path: Path, data: bytes) -> None:
        raise AtomicWriteError(
            PermissionError(13, "Access is denied", str(path)),
            kept=path.with_suffix(".tmp"),
        )

    monkeypatch.setattr("smc.plugins.well_planes.plugin.write_atomically", held)

    with pytest.raises(PluginRunError) as raised:
        _write(tmp_path, "well-planes/B3.tif", np.zeros((4, 4), np.uint16), {})

    reason = raised.value.reason
    assert "another program holds it open" in reason, reason
    assert "disk is full" not in reason
    assert str(tmp_path) not in reason


def test_a_fresh_run_whose_lock_cannot_be_read_is_refused_as_not_locked(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A read that fails is not locked (FM-19): nothing is taken as the reference.
    def unreadable() -> bool:
        raise CoreError("is_engaged failed on the stand")

    monkeypatch.setattr(stand.af, "is_engaged", unreadable)

    assert stand.asked("B2", "B3") == "lock the autofocus on the cells in B2 first"


def test_a_well_where_no_lock_comes_is_asked_before_any_sweep(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        stand.af, "engage", lambda timeout_s=None, first_lock=True: False
    )

    stand.asked("B2", "B3")

    saved = stand.checkpoint()
    assert saved.asked_well == "B3"
    assert saved.asked == "no-lock"
    assert saved.sweep is None
    assert not (stand.run_doc.parent / "well-planes" / "B3.tif").exists()


def test_an_answer_with_no_lock_in_the_asked_well_is_refused_and_kept(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand.asked("B2", "B3")
    before = stand.checkpoint()
    stand.af.disengage()
    monkeypatch.setattr(
        stand.af, "engage", lambda timeout_s=None, first_lock=True: False
    )

    question = stand.asked("B2", "B3", resume=True)

    assert question == "lock the autofocus on the cells in B3, then press Try again"
    assert stand.checkpoint() == before


def test_a_plane_focused_by_hand_in_b4_is_the_operators(stand: _Stand) -> None:
    # B4's cells lie beyond the sweep: the operator turns the knob under the lock to them.
    stand.asked("B2", "B4")
    for _ in range(5):
        stand.af.focus_by_um(PLANES_UM["B4"] / 5)

    b4 = _result(stand.run("B2", "B4", resume=True)).planes[1]

    assert b4.source == "operator"
    assert b4.asked == "at-edge"
    assert abs(b4.z_um - PLANES_UM["B4"]) <= PLANE_TOLERANCE_UM
    assert b4.pfs_offset == pytest.approx(stand.af.offset_native())


def test_the_sweeps_range_and_step_are_the_params(stand: _Stand) -> None:
    with pytest.raises(PluginRunError):
        run_plugin(
            WellPlanesPlugin(),
            stand.stand,
            WellPlanesParams(wells=["B2", "B3"], range_um=20.0, step_um=2.0),
            stand.run_doc,
        )

    saved = stand.checkpoint()
    assert saved.range_um == 20.0
    assert saved.sweep is not None
    assert len(saved.sweep.z_um) == 21
    assert saved.asked == "confirm"


class _StopAtSnap:
    """The camera, which sets ``stop`` at its ``at``-th snap and counts every snap."""

    def __init__(self, camera: Camera, stop: threading.Event, at: int) -> None:
        self._camera = camera
        self._stop = stop
        self._at = at
        self.snaps = 0

    def snap(self) -> np.ndarray:
        self.snaps += 1
        if self.snaps == self._at:
            self._stop.set()
        return self._camera.snap()

    def exposure_ms(self) -> float:
        return self._camera.exposure_ms()

    def set_exposure_ms(self, value_ms: float) -> float:
        return self._camera.set_exposure_ms(value_ms)

    def image_shape(self) -> tuple[int, int]:
        return self._camera.image_shape()

    def bit_depth(self) -> int:
        return self._camera.bit_depth()

    def pixel_size_um(self) -> float:
        return self._camera.pixel_size_um()


class _FailAtSnap(_StopAtSnap):
    """The camera, whose ``at``-th snap raises a fresh ``CoreError`` (a camera that timed out)."""

    def snap(self) -> np.ndarray:
        self.snaps += 1
        if self.snaps == self._at:
            raise CoreError("the camera timed out on the fake")
        return self._camera.snap()


def test_a_stop_in_the_second_wells_sweep_resumes_without_the_first_measured_again(
    stand: _Stand, caplog: pytest.LogCaptureFixture
) -> None:
    stand.asked("B2", "B3", "B4")
    stand.run_doc.parent.joinpath("well-planes", "B3.tif").unlink()
    stop = threading.Event()
    camera = _StopAtSnap(stand.stand.require(Camera), stop, at=5)
    stand.stand.override(Camera, camera)

    with caplog.at_level(logging.WARNING, logger="smc.plugins.well-planes"):
        record = stand.run("B2", "B3", "B4", resume=True, stop=stop)

    assert record.status is StageStatus.stopped
    # Nothing is put back after a stop (FM-88): the operator hears the lock is off.
    assert any(
        "well-planes ended early in B4: the autofocus was left off" in line
        for line in caplog.messages
    ), caplog.messages
    assert not stand.af.is_engaged()
    saved = stand.checkpoint()
    assert [plane.well for plane in saved.planes] == ["B2", "B3"]
    assert saved.asked_well is None

    camera.snaps = 0
    question = stand.asked("B2", "B3", "B4", resume=True)

    assert question.startswith("waiting for the operator in B4"), question
    # One sweep, whose own frame is the frame of its decision (m5 §30.13.7 D80): B4's
    # only, B3 kept as it was answered.
    assert camera.snaps == 31
    assert not stand.run_doc.parent.joinpath("well-planes", "B3.tif").exists()
    assert [plane.well for plane in stand.checkpoint().planes] == ["B2", "B3"]


#: How far under B2's cells the operator's wrong first focus is (the Ti2-E's C3 was 56 µm
#: under, session 10): four locked moves of 10 µm, each within the offset's jog of 100 units.
_LOW_UM = 40.0


def _turn_the_knob(stand: _Stand, dz_um: float) -> None:
    """The knob under the lock: locked ``focus_by_um`` moves of at most 10 µm each."""
    steps = round(abs(dz_um) / 10.0)
    for _ in range(steps):
        stand.af.focus_by_um(dz_um / steps)


def _focused_again(stand: _Stand, *wells: str) -> WellPlanesCheckpoint:
    """B2 locked 40 µm under its cells, B3 asked at its edge, then the focus again pressed."""
    _turn_the_knob(stand, -_LOW_UM)
    stand.asked(*wells)
    assert stand.asked(*wells, resume=True, refocus_first=True) == (
        _FOCUS_AGAIN_WAITING.format(first="B2")
    )
    return stand.checkpoint()


def test_a_first_focus_40_um_low_asks_b3_at_edge_up(stand: _Stand) -> None:
    _turn_the_knob(stand, -_LOW_UM)
    assert abs(stand.z.position_um() + _LOW_UM) <= PLANE_TOLERANCE_UM

    question = stand.asked("B2", "B3")

    saved = stand.checkpoint()
    assert saved.asked_well == "B3"
    assert saved.asked == "at-edge"
    assert saved.edge == "up"
    assert question == "waiting for the operator in B3: the cells are likely higher up"


def test_refocus_first_without_a_checkpoint_is_refused_before_anything_moves(
    stand: _Stand,
) -> None:
    here = stand.xy.position_um()
    z_before = stand.z.position_um()

    for resume in (False, True):
        question = stand.asked("B2", "B3", resume=resume, refocus_first=True)
        assert question == _NOTHING_TO_FOCUS_AGAIN

    assert stand.xy.position_um() == here
    assert stand.z.position_um() == pytest.approx(z_before)
    assert stand.af.is_locked()


def test_refocus_first_locks_again_in_b2_at_the_first_offset_and_asks_there(
    stand: _Stand,
) -> None:
    _turn_the_knob(stand, -_LOW_UM)
    first_offset = stand.af.offset_native()
    stand.asked("B2", "B3")
    # The operator turned the knob in B3 before pressing: the offset is no longer B2's.
    _turn_the_knob(stand, 10.0)
    assert stand.af.offset_native() != pytest.approx(first_offset)

    question = stand.asked("B2", "B3", resume=True, refocus_first=True)

    assert question == _FOCUS_AGAIN_WAITING.format(first="B2")
    here = stand.xy.position_um()
    assert well_geometry(stand.plate.to_plan(), "B2").contains(here.x_um, here.y_um)
    assert stand.af.is_locked()
    assert stand.af.offset_native() == pytest.approx(first_offset)
    # The lock holds the first focus, 40 µm under the cells, which Live shows.
    assert abs(stand.z.position_um() + _LOW_UM) <= PLANE_TOLERANCE_UM
    saved = stand.checkpoint()
    assert saved.refocus
    assert saved.asked_well == "B2"
    assert saved.asked is None
    assert saved.sweep is None
    assert saved.edge is None
    # The planes are kept until the answer: a STOP or a refusal loses nothing.
    assert [plane.well for plane in saved.planes] == ["B2"]
    assert saved.planes[0].pfs_offset == pytest.approx(first_offset)
    assert saved.replaced == ()


def test_the_answer_after_refocus_without_a_lock_is_refused_and_the_question_kept(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _focused_again(stand, "B2", "B3")
    engaged: list[bool] = []
    real_engage = stand.af.engage

    def counted(*args: Any, **kwargs: Any) -> bool:
        engaged.append(True)
        return real_engage(*args, **kwargs)

    stand.af.disengage()
    monkeypatch.setattr(stand.af, "engage", counted)

    question = stand.asked("B2", "B3", resume=True)

    assert question == "lock the autofocus on the cells in B2, then press Try again"
    # No engage at the answer (D92): it would lock at the offset in place, maybe wrong.
    assert engaged == []
    assert not stand.af.is_engaged()
    assert stand.checkpoint() == before

    # Out of B2, it is refused too, and nothing moves back.
    stand.xy.move_to_um(*stand.plate.well_center_um("B3"))
    question = stand.asked("B2", "B3", resume=True)
    assert question.startswith("the stage is not in B2 (it is at ("), question
    assert question.endswith(
        "µm): go to B2, lock the autofocus on its cells, then press Try again"
    )
    assert engaged == []
    assert stand.checkpoint() == before


def test_the_answer_after_refocus_takes_the_knobs_offset_as_the_reference_and_sweeps_b3_again(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    old = _focused_again(stand, "B2", "B3")
    _turn_the_knob(stand, _LOW_UM)
    knob_offset = stand.af.offset_native()
    assert abs(stand.z.position_um()) <= PLANE_TOLERANCE_UM
    engaged_in: list[str] = []
    real_engage = stand.af.engage
    plan = stand.plate.to_plan()

    def where(*args: Any, **kwargs: Any) -> bool:
        here = stand.xy.position_um()
        inside = [
            w
            for w in ("B2", "B3")
            if well_geometry(plan, w).contains(here.x_um, here.y_um)
        ]
        engaged_in.append(inside[0] if inside else "outside")
        return real_engage(*args, **kwargs)

    monkeypatch.setattr(stand.af, "engage", where)

    with caplog.at_level(logging.WARNING, logger="smc.plugins.well-planes"):
        question = stand.asked("B2", "B3", resume=True)

    assert question.startswith("waiting for the operator in B3: confirm"), question
    # No engage in B2 at the answer: the reference is the operator's own lock (D92).
    assert "B2" not in engaged_in
    assert engaged_in
    assert set(engaged_in) == {"B3"}
    saved = stand.checkpoint()
    (reference,) = saved.planes
    assert reference.well == "B2"
    assert reference.source == "reference"
    assert reference.pfs_offset == pytest.approx(knob_offset)
    assert [plane.pfs_offset for plane in saved.replaced] == [
        plane.pfs_offset for plane in old.planes
    ]
    assert saved.asked == "confirm"
    assert saved.dz_um is not None
    assert abs(saved.dz_um - PLANES_UM["B3"]) <= PLANE_TOLERANCE_UM
    assert abs(stand.z.position_um() - PLANES_UM["B3"]) <= PLANE_TOLERANCE_UM
    assert any(
        message.startswith("well-planes: B2 focused again: the planes of B2 taken from")
        and message.endswith("are replaced and measured again")
        for message in caplog.messages
    ), caplog.messages


def test_replaced_reaches_the_result_after_three_wells(
    mm_available: bool, tmp_path: Path
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    made = _Stand(tmp_path, profile=variant(tmp_path, {"B3": 15.0, "B4": 25.0}))
    wells = ("B2", "B3", "B4")
    try:
        assert made.asked(*wells).startswith("waiting for the operator in B3")
        assert made.asked(*wells, resume=True).startswith(
            "waiting for the operator in B4"
        )
        made.asked(*wells, resume=True, refocus_first=True)
        # The planes of B2 and B3, taken from the first focus, are kept until the answer.
        assert [plane.well for plane in made.checkpoint().planes] == ["B2", "B3"]
        assert made.asked(*wells, resume=True).startswith(
            "waiting for the operator in B3"
        )
        assert made.asked(*wells, resume=True).startswith(
            "waiting for the operator in B4"
        )
        result = _result(made.run(*wells, resume=True))
    finally:
        made.stand.close()

    assert [plane.well for plane in result.planes] == ["B2", "B3", "B4"]
    assert [plane.well for plane in result.replaced] == ["B2", "B3"]
    assert result.replaced[0].source == "reference"
    assert "replaced" in result.model_dump(mode="json")


def test_a_second_focus_again_keeps_the_planes_the_first_replaced(
    stand: _Stand,
) -> None:
    # FM-70: each batch of planes replaced is carried on, the first focus's and the second's.
    stand.asked("B2", "B3")
    first = stand.checkpoint().planes
    stand.asked("B2", "B3", resume=True, refocus_first=True)
    _turn_the_knob(stand, 10.0)
    assert stand.asked("B2", "B3", resume=True).startswith(
        "waiting for the operator in B3"
    )
    second = stand.checkpoint().planes
    assert second[0].pfs_offset != pytest.approx(first[0].pfs_offset)

    stand.asked("B2", "B3", resume=True, refocus_first=True)

    # The second focus again's own save carries the first batch (its planes are kept until
    # the answer).
    assert stand.checkpoint().replaced == first
    _turn_the_knob(stand, -10.0)
    assert stand.asked("B2", "B3", resume=True).startswith(
        "waiting for the operator in B3"
    )
    assert stand.checkpoint().replaced == (*first, *second)
    result = _result(stand.run("B2", "B3", resume=True))
    assert result.replaced == (*first, *second)


def test_a_stop_before_the_focus_again_moves_nothing_and_keeps_the_question(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand.asked("B2", "B3")
    before = stand.checkpoint()
    here = stand.xy.position_um()
    stop = threading.Event()
    real_check = planes_plugin._check_saved

    def checked_then_stopped(*args: Any, **kwargs: Any) -> None:
        real_check(*args, **kwargs)
        stop.set()

    monkeypatch.setattr(planes_plugin, "_check_saved", checked_then_stopped)

    record = stand.run("B2", "B3", resume=True, refocus_first=True, stop=stop)

    assert record.status is StageStatus.stopped
    assert stand.xy.position_um() == here
    assert stand.af.is_locked()
    assert stand.checkpoint() == before


def test_a_stop_after_the_focus_agains_move_waits_in_the_first_well_and_asks_b3_again(
    stand: _Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The adversarial review of #1046: B3's checkpoint left behind a STOP after the move would
    # be taken by the next resume as B3's answer, from the old reference and with no question.
    stand.asked("B2", "B3")
    before = stand.checkpoint()

    def stopped(*args: Any, **kwargs: Any) -> bool:
        raise StopRequested()

    with monkeypatch.context() as patched:
        patched.setattr(planes_plugin, "_engage", stopped)
        record = stand.run("B2", "B3", resume=True, refocus_first=True)

    assert record.status is StageStatus.stopped
    saved = stand.checkpoint()
    assert saved.refocus
    assert saved.asked_well == "B2"
    assert saved.planes == before.planes
    here = stand.xy.position_um()
    assert well_geometry(stand.plate.to_plan(), "B2").contains(here.x_um, here.y_um)
    # The restart of the step locks again in B2, as the map step's Engage does.
    stand.af.engage()

    question = stand.asked("B2", "B3", resume=True)

    assert question.startswith("waiting for the operator in B3"), question
    assert stand.checkpoint().replaced == before.planes


def test_a_stop_in_the_sweep_after_the_new_reference_keeps_replaced_and_resumes_without_asking_b2_again(
    stand: _Stand,
) -> None:
    _focused_again(stand, "B2", "B3", "B4")
    _turn_the_knob(stand, _LOW_UM)
    stop = threading.Event()
    camera = _StopAtSnap(stand.stand.require(Camera), stop, at=5)
    stand.stand.override(Camera, camera)

    record = stand.run("B2", "B3", "B4", resume=True, stop=stop)

    assert record.status is StageStatus.stopped
    saved = stand.checkpoint()
    assert [plane.well for plane in saved.planes] == ["B2"]
    assert saved.failed_sweep is not None
    # FM-70: the save of the curve carried the planes replaced on.
    assert [plane.well for plane in saved.replaced] == ["B2"]
    assert not saved.refocus

    question = stand.asked("B2", "B3", "B4", resume=True)

    assert question.startswith("waiting for the operator in B3"), question
    again = stand.checkpoint()
    assert [plane.well for plane in again.replaced] == ["B2"]
    assert again.planes == saved.planes


def test_one_well_is_the_reference_only(stand: _Stand) -> None:
    z_before = stand.z.position_um()

    result = _result(stand.run("B2"))

    assert [plane.source for plane in result.planes] == ["reference"]
    assert result.planes[0].z_um == pytest.approx(z_before)
    assert stand.af.is_locked()


def test_a_fresh_run_not_locked_is_refused_before_anything_moves(
    stand: _Stand,
) -> None:
    stand.af.disengage()
    here = stand.xy.position_um()

    question = stand.asked("B2", "B3")

    assert question == "lock the autofocus on the cells in B2 first"
    assert stand.xy.position_um() == here


def test_a_fresh_run_outside_the_first_well_is_refused(stand: _Stand) -> None:
    question = stand.asked("B3", "B2")

    assert question.startswith("the stage is not in B3"), question


def test_a_dry_run_reads_the_reference_and_sweeps_nothing(
    mm_available: bool, tmp_path: Path
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    made = _Stand(tmp_path, dry_run=True)
    try:
        result = _result(made.run("B2", "B3"))
    finally:
        made.stand.close()

    assert [plane.well for plane in result.planes] == ["B2"]
    assert any(line.startswith("dry run:") for line in result.assumed)


def _scan(stand: _Stand, *pairs: str) -> StageRecord:
    """``camera-calibration`` where the stage is, ``scan-plan`` on B2 and B3, then ``scan`` with ``pairs``."""
    for name, given in (
        ("camera-calibration", ()),
        ("scan-plan", ("wells=B2,B3", "rows=2", "columns=2")),
    ):
        entry = load(name)
        record = run_plugin(
            entry.plugin,
            stand.stand,
            parse_params(entry.plugin.Params, list(given)),
            stand.run_doc,
        )
        assert record.status is StageStatus.done, record.error
    entry = load("scan")
    return run_plugin(
        entry.plugin,
        stand.stand,
        parse_params(entry.plugin.Params, ["check_plate=false", *pairs]),
        stand.run_doc,
    )


def test_the_scan_maps_each_well_at_its_own_plane(stand: _Stand) -> None:
    stand.asked("B2", "B3")
    planes = _result(stand.run("B2", "B3", resume=True)).planes
    offsets = {plane.well: plane.pfs_offset for plane in planes}

    record = _scan(stand, "autofocus=required", f"well_offsets={json.dumps(offsets)}")

    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    frames = ScanResult.model_validate(record.result).frames
    assert {frame.well for frame in frames} == {"B2", "B3"}
    for frame in frames:
        assert frame.focus == "locked"
        assert frame.pfs_offset == pytest.approx(offsets[frame.well])
        assert frame.z_um is not None
        assert abs(frame.z_um - PLANES_UM.get(frame.well, 0.0)) <= 2.0
    assert record.params["well_offsets"] == offsets


def test_without_the_offsets_the_scan_maps_b3_at_b2s_plane(stand: _Stand) -> None:
    # The stand as it was before #926: one lock, one plane, B3 15 µm out of focus.
    record = _scan(stand, "autofocus=required")

    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    b3 = [f for f in ScanResult.model_validate(record.result).frames if f.well == "B3"]
    assert b3
    assert all(f.z_um is not None and abs(f.z_um) <= 2.0 for f in b3)


def test_the_scan_refuses_offsets_that_miss_a_well_before_anything_moves(
    stand: _Stand,
) -> None:
    here = stand.xy.position_um()

    with pytest.raises(PluginRunError) as refused:
        _scan(stand, "autofocus=required", 'well_offsets={"B2": 0}')

    assert "well_offsets gives no offset for B3" in refused.value.reason
    assert stand.xy.position_um() == here


def test_the_scan_refuses_offsets_of_a_well_it_does_not_scan(stand: _Stand) -> None:
    here = stand.xy.position_um()

    with pytest.raises(PluginRunError) as refused:
        _scan(stand, "autofocus=required", 'well_offsets={"B2": 0, "B3": 0, "C5": 0}')

    assert "well_offsets names C5, which the plan does not scan" in refused.value.reason
    assert stand.xy.position_um() == here


def test_the_scan_refuses_offsets_with_no_lock_to_engage_them(stand: _Stand) -> None:
    # if-engaged with the lock off scans at the Z where it stands: the offsets would be a lie.
    stand.af.disengage()

    with pytest.raises(PluginRunError) as refused:
        _scan(stand, "autofocus=if-engaged", 'well_offsets={"B2": 0, "B3": 0}')

    assert refused.value.reason.startswith(
        "well_offsets are engaged by the autofocus, which is not locked"
    ), refused.value.reason
