"""``well-planes`` when a Z read lands off its target in a well's sweep (m5 §30.13.7, #1044).

Ti2-E session 10 (2026-12-15, F12, F13): the first ``well-planes`` at the stand failed twice in
C3 on an 8 µm Z read, once on the move to the peak after a sweep that had found it, and the curve
was lost. These tests run on the rig of ``test_well_planes_seen.py`` (B2 the reference at 0, B3's
cells at +15 µm, the lock moving Z on the core's store, not through ``setPosition``): the 31
planes of a well and the move after them are its only Z sets, so a landing made off for the next
set only, from the camera's frame source after the snap before it, reaches exactly the move a
test names.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile
from test_well_planes_seen import _Rig

from smc.hardware.capabilities import Camera
from smc.plugins import PluginRunError, load, parse_params, run_plugin
from smc.plugins.api import RunContext
from smc.plugins.cell_focus.algorithm import score_frame
from smc.plugins.slots import WellPlanesCheckpoint
from smc.plugins.well_planes.algorithm import PLANE_TOLERANCE_UM
from smc.run import RunDocument, StageRecord, StageStatus
from smc.run.document import RunDocumentError

WELLS = 'wells=["B2", "B3"]'
#: The rig's sweep in B3: ±30 µm at 2 µm around the lock's plane there, 0 µm.
PLANES = 31
_LOGGER = "smc.plugins.well-planes"


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Rig]:
    # 31 missed planes would otherwise wait 9.3 s for their second reads.
    monkeypatch.setattr("smc.plugins.cell_focus.loop.REREAD_WAIT_S", 0.0)
    made = _Rig(tmp_path)
    try:
        made.lock_in("B2")
        yield made
    finally:
        made.microscope.close()


def _on_snap(rig: _Rig, actions: dict[int, Callable[[], None]]) -> list[int]:
    """Count the camera's snaps from now on, and run ``actions[n]`` after the ``n``-th."""
    source = rig.core.frame_source
    assert source is not None
    snaps = [0]

    def counted(x_um: float, y_um: float, z_um: float) -> np.ndarray:
        snaps[0] += 1
        action = actions.get(snaps[0])
        frame = source(x_um, y_um, z_um)
        if action is not None:
            action()
        return frame

    rig.core.frame_source = counted
    return snaps


def _miss_next(rig: _Rig, sets: int | None = 1) -> Callable[[], None]:
    """The next ``sets`` Z sets read 8 µm off, twice: the move's end read and the one after."""
    z_label = rig.core.getFocusDevice()
    return lambda: rig.core.make_landings_off(z_label, 8.0, reads=2, sets=sets)


def _planned() -> tuple[float, ...]:
    """The sweep's 31 targets in B3, which the rig's Z reads back exactly when it lands."""
    return tuple(float(z) for z in range(-30, 31, 2))


def _plane_index(target_um: float) -> int:
    """The sweep's index of the plane at ``target_um``: the snaps before its set."""
    return round((target_um + 30.0) / 2.0)


def _record(rig: _Rig) -> StageRecord:
    return RunDocument.load(rig.run_doc).stages["well-planes"]


def _checkpoint(rig: _Rig) -> WellPlanesCheckpoint:
    saved = _record(rig).checkpoint
    assert saved is not None
    return WellPlanesCheckpoint.model_validate(saved)


def _asked(rig: _Rig, *, resume: bool = False) -> str:
    with pytest.raises(PluginRunError) as raised:
        rig.run("well-planes", WELLS, resume=resume)
    return raised.value.reason


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == _LOGGER and r.levelno == logging.WARNING
    ]


def test_a_miss_on_the_move_after_the_sweep_is_a_warning_and_the_well_is_asked_to_confirm(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    # 2026-12-15 in C3: all 31 planes landed, then the move after them read 8 µm off twice.
    _on_snap(rig, {PLANES: _miss_next(rig)})

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        reason = _asked(rig)

    assert reason.startswith("waiting for the operator in B3: confirm"), reason
    saved = _checkpoint(rig)
    assert saved.asked == "confirm"
    assert saved.sweep is not None
    assert saved.sweep.best_z_um is not None
    assert abs(saved.sweep.best_z_um - 15.0) <= PLANE_TOLERANCE_UM
    assert saved.sweep.left_out_um == ()
    assert saved.failed_sweep is None
    assert _warnings(caplog) == [
        "well-planes: Z did not read the centre after the sweep in B3 (Z read 8.00 µm "
        "after a move to 0.00 µm and 8.00 µm 0 s later, more than 0.50 µm away); "
        "the lock takes Z from where it is"
    ]


def test_the_frame_kept_is_the_sweeps_own_frame_of_its_best_plane(rig: _Rig) -> None:
    snaps = _on_snap(rig, {})

    _asked(rig)

    # D80: no snap after the sweep for the picture.
    assert snaps[0] == PLANES
    saved = _checkpoint(rig)
    assert saved.sweep is not None
    with tifffile.TiffFile(rig.run_doc.parent / "well-planes" / "B3.tif") as tif:
        meta: dict[str, Any] = json.loads(tif.pages[0].description)
        image = tif.asarray()
    assert meta["z_um"] in saved.sweep.z_um
    assert abs(meta["z_um"] - 15.0) <= 1.0
    best = saved.sweep.z_um.index(meta["z_um"])
    assert meta["score"] == pytest.approx(saved.sweep.scores[best])
    assert meta["score"] == max(saved.sweep.scores)
    assert image.shape == rig.core.image_shape
    # The pixels are that plane's own: scored again, the frame gives its score.
    assert score_frame(image, "brenner") == pytest.approx(meta["score"])


class _OneBuffer:
    """The rig's camera, returning every frame in one array it overwrites (``snap`` promises no copy)."""

    def __init__(self, camera: Camera) -> None:
        self._camera = camera
        self._buffer: np.ndarray | None = None

    def snap(self) -> np.ndarray:
        frame = np.asarray(self._camera.snap())
        if self._buffer is None:
            self._buffer = np.empty_like(frame)
        self._buffer[...] = frame
        return self._buffer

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


def test_the_frame_kept_is_its_planes_own_when_the_camera_reuses_its_buffer(
    rig: _Rig,
) -> None:
    # FM-285: a kept frame is a copy, or the last plane's pixels go out under the best's name.
    rig.microscope.override(Camera, _OneBuffer(rig.microscope.require(Camera)))

    _asked(rig)

    with tifffile.TiffFile(rig.run_doc.parent / "well-planes" / "B3.tif") as tif:
        meta: dict[str, Any] = json.loads(tif.pages[0].description)
        image = tif.asarray()
    assert abs(meta["z_um"] - 15.0) <= 1.0
    assert score_frame(image, "brenner") == pytest.approx(meta["score"])


def test_a_miss_on_the_centre_plane_leaves_it_out_and_the_peak_is_found(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    _on_snap(rig, {_plane_index(0.0): _miss_next(rig)})

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        reason = _asked(rig)

    assert reason.startswith("waiting for the operator in B3: confirm"), reason
    sweep = _checkpoint(rig).sweep
    assert sweep is not None
    assert sweep.left_out_um == (0.0,)
    assert len(sweep.z_um) == PLANES - 1
    assert all(abs(z) > 1.0 for z in sweep.z_um)
    assert sweep.best_z_um is not None
    assert abs(sweep.best_z_um - 15.0) <= PLANE_TOLERANCE_UM
    assert _warnings(caplog) == [
        "well-planes: the plane at 0.00 µm of the sweep in B3 is left out: Z read 8.00 µm "
        "after a move to 0.00 µm and 8.00 µm 0 s later, more than 0.50 µm away"
    ]


def test_a_miss_on_the_plane_next_to_the_peak_leaves_it_out_and_the_well_is_asked_to_confirm(
    rig: _Rig,
) -> None:
    _on_snap(rig, {_plane_index(14.0): _miss_next(rig)})

    reason = _asked(rig)

    assert reason.startswith("waiting for the operator in B3: confirm"), reason
    saved = _checkpoint(rig)
    assert saved.asked == "confirm"
    assert saved.sweep is not None
    assert saved.sweep.left_out_um == (14.0,)
    assert saved.sweep.best_z_um is not None
    assert abs(saved.sweep.best_z_um - 15.0) <= PLANE_TOLERANCE_UM
    # The corrections reached it: the plane the lock holds is the sweep's.
    assert saved.dz_um is not None
    assert abs(saved.left_z_um - 15.0) <= PLANE_TOLERANCE_UM


def test_two_misses_where_the_peak_is_made_end_the_well_with_the_curve_in_the_checkpoint(
    rig: _Rig,
) -> None:
    _on_snap(rig, {_plane_index(12.0): _miss_next(rig, sets=2)})

    reason = _asked(rig)

    saved = _checkpoint(rig)
    failed = saved.failed_sweep
    assert failed is not None
    assert failed.well == "B3"
    assert len(failed.z_um) == PLANES - 2
    assert failed.left_out_um == (12.0, 14.0)
    assert failed.best_z_um is not None
    best = f"{failed.best_z_um:.2f}"
    assert failed.error == (
        f"2 planes next to the peak at {best} µm did not land (12.00, 14.00 µm): the "
        "peak is not bracketed"
    )
    assert reason == (
        f"the focus sweep in B3 ended ({failed.error}); the autofocus was left off; Z was "
        f"left where it stopped; the curve read is kept in the checkpoint ({PLANES - 2} "
        f"planes, peak at {best} µm)"
    )
    # No question waits: the well is measured again on a resume.
    assert saved.asked_well is None
    assert [plane.well for plane in saved.planes] == ["B2"]
    assert _record(rig).status is StageStatus.failed
    assert not (rig.run_doc.parent / "well-planes" / "B3.tif").exists()


def test_a_drive_that_never_lands_ends_the_well_with_every_plane_left_out(
    rig: _Rig,
) -> None:
    # No Z set precedes the first plane (the lock moves Z on the store): every plane misses.
    _miss_next(rig, sets=None)()

    reason = _asked(rig)

    failed = _checkpoint(rig).failed_sweep
    assert failed is not None
    assert failed.z_um == ()
    assert failed.scores == ()
    assert len(failed.left_out_um) == PLANES
    assert failed.best_z_um is None
    assert failed.error == (
        f"only 0 of {PLANES} planes of the sweep landed on their target, fewer than 9"
    )
    assert reason.startswith(f"the focus sweep in B3 ended (only 0 of {PLANES} planes")
    assert reason.endswith("the curve read is kept in the checkpoint (0 planes)")


def _camera_fails(rig: _Rig, at: int) -> None:
    def fail() -> None:
        raise RuntimeError("the camera timed out on the fake")

    _on_snap(rig, {at: fail})


def test_a_camera_failure_mid_sweep_keeps_the_planes_read_in_the_checkpoint(
    rig: _Rig,
) -> None:
    _camera_fails(rig, 10)

    reason = _asked(rig)

    saved = _checkpoint(rig)
    failed = saved.failed_sweep
    assert failed is not None
    # The curve itself: the readbacks of the nine planes read (the rig lands exactly), the
    # score of the rig's own frame at each, and the sweep's centre.
    assert failed.z_um == _planned()[:9]
    x_um, y_um = rig.plate.well_center_um("B3")
    assert failed.scores == pytest.approx(
        [score_frame(rig._frame(x_um, y_um, z), "brenner") for z in failed.z_um]
    )
    assert failed.centre_um == 0.0
    assert failed.left_out_um == ()
    assert failed.best_z_um is None
    assert saved.range_um == 30.0
    # The error's type, then the first line of what the layer said.
    assert failed.error.startswith("HardwareError: camera: snapImage() failed"), (
        failed.error
    )
    assert "the camera timed out on the fake" in failed.error
    assert reason.startswith(f"the focus sweep in B3 ended ({failed.error}); "), reason
    assert reason.endswith(
        "the autofocus was left off; Z was left where it stopped; the curve read is "
        "kept in the checkpoint (9 planes)"
    )


def test_a_frame_not_written_keeps_the_whole_curve_and_its_peak_in_the_checkpoint(
    rig: _Rig,
) -> None:
    # A file where the frames' folder goes: the frame cannot be written.
    (rig.run_doc.parent / "well-planes").write_text("not a folder", encoding="utf-8")
    z_label = rig.core.getFocusDevice()

    reason = _asked(rig)

    failed = _checkpoint(rig).failed_sweep
    assert failed is not None
    assert failed.z_um == _planned()
    assert failed.centre_um == 0.0
    # The best score is on the plane nearest the cells' plane at 15 µm, and each score is
    # the rig's own frame's at that plane.
    assert failed.z_um[failed.scores.index(max(failed.scores))] in (14.0, 16.0)
    x_um, y_um = rig.plate.well_center_um("B3")
    assert failed.scores == pytest.approx(
        [score_frame(rig._frame(x_um, y_um, z), "brenner") for z in failed.z_um]
    )
    assert failed.left_out_um == ()
    assert failed.best_z_um is not None
    assert abs(failed.best_z_um - 15.0) <= PLANE_TOLERANCE_UM
    assert failed.error.startswith(
        "PluginRunError: well-planes: the frame well-planes/B3.tif could not be written"
    ), failed.error
    assert reason.startswith("the frame well-planes/B3.tif could not be written"), (
        reason
    )
    assert reason.endswith(
        f"; the autofocus was left off; Z was left where it stopped; the curve read is "
        f"kept in the checkpoint ({PLANES} planes, peak at {failed.best_z_um:.2f} µm)"
    )
    # The frame is written before the return: Z is where the sweep stopped, its last plane.
    assert rig.core.getPosition(z_label) == pytest.approx(30.0)


def _run_with_stop(rig: _Rig, stop: threading.Event) -> StageRecord:
    entry = load("well-planes")
    return run_plugin(
        entry.plugin,
        rig.microscope,
        parse_params(entry.plugin.Params, [WELLS]),
        rig.run_doc,
        stop=stop,
    )


def _z_sets(rig: _Rig) -> int:
    """How many times the focus drive was sent a position, in the core's log."""
    label = rig.core.getFocusDevice()
    return sum(line.startswith(f"setPosition({label!r}") for line in rig.core.log)


def test_a_stop_in_the_sweep_keeps_the_curve_in_the_stopped_record(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    stop = threading.Event()
    _on_snap(rig, {12: stop.set})

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        record = _run_with_stop(rig, stop)

    assert record.status is StageStatus.stopped
    failed = _checkpoint(rig).failed_sweep
    assert failed is not None
    assert failed.z_um == _planned()[:12]
    assert failed.error == "StopRequested"
    # Nothing is put back after a stop (FM-88), and the operator hears it: Z stays on the
    # twelfth plane, no position is sent after it, and the autofocus stays off.
    assert any("the autofocus was left off" in line for line in _warnings(caplog))
    assert not rig.core.isContinuousFocusEnabled()
    assert _z_sets(rig) == 12
    assert rig.core.getPosition(rig.core.getFocusDevice()) == pytest.approx(-8.0)


def test_a_stop_after_the_last_plane_is_seen_before_z_goes_back(
    rig: _Rig,
) -> None:
    stop = threading.Event()
    _on_snap(rig, {PLANES: stop.set})

    record = _run_with_stop(rig, stop)

    assert record.status is StageStatus.stopped
    failed = _checkpoint(rig).failed_sweep
    assert failed is not None
    assert len(failed.z_um) == PLANES
    assert failed.best_z_um is not None
    # The frame was written; the return to the centre was not made.
    assert (rig.run_doc.parent / "well-planes" / "B3.tif").is_file()
    assert _z_sets(rig) == PLANES
    assert not rig.core.isContinuousFocusEnabled()


def test_a_stop_during_the_returns_second_read_passes_with_the_curve(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The return reads Z again through the run's own wait (FM-83): a STOP there is a STOP.
    stop = threading.Event()
    z_label = rig.core.getFocusDevice()
    send = rig.core.setPosition
    sets = [0]

    def setting(label: str, z_um: float) -> None:
        if label == z_label:
            sets[0] += 1
            if sets[0] == PLANES + 1:
                rig.core.make_landings_off(z_label, 8.0, reads=2, sets=1)
                stop.set()
        send(label, z_um)

    monkeypatch.setattr(rig.core, "setPosition", setting)

    record = _run_with_stop(rig, stop)

    assert record.status is StageStatus.stopped
    failed = _checkpoint(rig).failed_sweep
    assert failed is not None
    assert failed.best_z_um is not None
    assert failed.error == "StopRequested"
    assert not rig.core.isContinuousFocusEnabled()


def test_a_drive_error_on_the_return_ends_the_well_with_the_curve_and_its_peak(
    rig: _Rig,
) -> None:
    # D81: a miss on the return is a WARNING; a drive that answers with an error is not.
    z_label = rig.core.getFocusDevice()

    def drive_fails() -> None:
        rig.core.failing[z_label] = RuntimeError("the Z drive did not answer")

    _on_snap(rig, {PLANES: drive_fails})
    try:
        reason = _asked(rig)
    finally:
        rig.core.failing.clear()

    failed = _checkpoint(rig).failed_sweep
    assert failed is not None
    assert len(failed.z_um) == PLANES
    assert failed.best_z_um is not None
    assert failed.error.startswith("HardwareError: "), failed.error
    assert reason.startswith(f"the focus sweep in B3 ended ({failed.error}); ")
    assert reason.endswith(
        f"the curve read is kept in the checkpoint ({PLANES} planes, peak at "
        f"{failed.best_z_um:.2f} µm)"
    )
    assert _record(rig).status is StageStatus.failed


def test_a_ctrl_c_in_the_sweep_keeps_the_curve_and_passes(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    # The command line's stop is Ctrl-C, not the page's event.
    def interrupt() -> None:
        raise KeyboardInterrupt

    _on_snap(rig, {10: interrupt})

    with (
        caplog.at_level(logging.WARNING, logger=_LOGGER),
        pytest.raises(KeyboardInterrupt),
    ):
        rig.run("well-planes", WELLS)

    assert _record(rig).status is StageStatus.stopped
    failed = _checkpoint(rig).failed_sweep
    assert failed is not None
    assert len(failed.z_um) == 9
    assert failed.error == "KeyboardInterrupt"
    assert any("the autofocus was left off" in line for line in _warnings(caplog))


def test_a_resume_after_a_failed_sweep_measures_the_well_again_and_keeps_no_failed_sweep(
    rig: _Rig,
) -> None:
    _camera_fails(rig, 10)
    _asked(rig)
    assert _checkpoint(rig).failed_sweep is not None
    snaps = _on_snap(rig, {})

    reason = _asked(rig, resume=True)

    assert reason.startswith("waiting for the operator in B3: confirm"), reason
    assert snaps[0] == PLANES
    saved = _checkpoint(rig)
    assert saved.failed_sweep is None
    assert saved.asked_well == "B3"
    assert saved.sweep is not None
    assert len(saved.sweep.z_um) == PLANES


def test_a_checkpoint_that_cannot_be_saved_before_a_stop_lets_the_stop_pass(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    save = RunContext.save_checkpoint

    def refusing(self: RunContext, state: Any) -> None:
        if getattr(state, "failed_sweep", None) is not None:
            raise RunDocumentError(rig.run_doc, "the share dropped")
        save(self, state)

    monkeypatch.setattr(RunContext, "save_checkpoint", refusing)
    stop = threading.Event()
    _on_snap(rig, {5: stop.set})
    entry = load("well-planes")

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        record = run_plugin(
            entry.plugin,
            rig.microscope,
            parse_params(entry.plugin.Params, [WELLS]),
            rig.run_doc,
            stop=stop,
        )

    # FM-64: the stop is the outcome, not the save's failure.
    assert record.status is StageStatus.stopped
    assert any(
        "the curve read in B3 could not be kept in the checkpoint" in line
        and "the share dropped" in line
        for line in _warnings(caplog)
    ), _warnings(caplog)
    assert _checkpoint(rig).failed_sweep is None


def test_a_checkpoint_that_cannot_be_saved_before_a_failure_propagates_and_says_what_was_left(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Plan step 5: before a PluginRunError the save propagates, as any save's does; the
    # failure's own text (the autofocus off, Z left mid-sweep) is still said.
    save = RunContext.save_checkpoint

    def refusing(self: RunContext, state: Any) -> None:
        if getattr(state, "failed_sweep", None) is not None:
            raise RunDocumentError(rig.run_doc, "the share dropped")
        save(self, state)

    monkeypatch.setattr(RunContext, "save_checkpoint", refusing)
    _camera_fails(rig, 10)

    with (
        caplog.at_level(logging.WARNING, logger=_LOGGER),
        pytest.raises(RunDocumentError, match="the share dropped"),
    ):
        rig.run("well-planes", WELLS)

    assert any(
        line.startswith("well-planes: the focus sweep in B3 ended (HardwareError: ")
        and "the autofocus was left off; Z was left where it stopped" in line
        and line.endswith("the curve read could not be kept in the checkpoint")
        for line in _warnings(caplog)
    ), _warnings(caplog)
