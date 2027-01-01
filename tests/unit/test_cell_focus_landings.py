"""``focus-on-cells`` when a Z read lands off its target in its sweep or after it (m3 §21.13, #1062).

``well-planes`` lost a sweep that had found its peak to a late Z read on a move made only for a
picture (#1044); ``focus-on-cells`` had the same move. These tests run on the rig of
``test_well_planes_seen.py``: the stage and the lock in B3, the lock's plane at 0 µm and the
cells at +15 µm, the lock moving Z on the core's store and not through ``setPosition``. So the 31
planes of the sweep and the move after it are the tool's only Z sets, and a landing made off from
the camera's frame source after the snap before a move reaches exactly the move a test names.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import tifffile
from test_well_planes_landings import _miss_next, _on_snap, _plane_index
from test_well_planes_seen import _Rig

from smc.plugins import PluginRunError, load, parse_params, run_plugin
from smc.plugins.api import RunContext
from smc.plugins.slots import CellFocusResult
from smc.run import RunDocument, StageRecord, StageStatus

#: The sweep in B3: ±30 µm at 2 µm around the lock's plane there, 0 µm.
SWEEP = ("range_um=30", "step_um=2")
PLANES = 31
_NAME = "focus-on-cells"
_LOGGER = f"smc.plugins.{_NAME}"
#: What a read 8 µm off says, after a move to ``target`` of a 2 µm step's sweep.
_TWO_READS = (
    r"Z read {read} µm after a move to {target} µm and {read} µm 0 s later, more than "
    r"0\.50 µm away"
)


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Rig]:
    # 31 missed planes would otherwise wait 9.3 s for their second reads.
    monkeypatch.setattr("smc.plugins.cell_focus.loop.REREAD_WAIT_S", 0.0)
    made = _Rig(tmp_path)
    try:
        made.lock_in("B3")
        yield made
    finally:
        made.microscope.close()


def _record(rig: _Rig) -> StageRecord:
    return RunDocument.load(rig.run_doc).stages[_NAME]


def _result(rig: _Rig, *pairs: str) -> CellFocusResult:
    rig.run(_NAME, *SWEEP, *pairs)
    record = _record(rig)
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return CellFocusResult.model_validate(record.result)


def _refused(rig: _Rig, *pairs: str) -> str:
    with pytest.raises(PluginRunError) as raised:
        rig.run(_NAME, *SWEEP, *pairs)
    assert _record(rig).status is StageStatus.failed
    return raised.value.reason


def _run_with_stop(rig: _Rig, stop: threading.Event) -> StageRecord:
    entry = load(_NAME)
    return run_plugin(
        entry.plugin,
        rig.microscope,
        parse_params(entry.plugin.Params, list(SWEEP)),
        rig.run_doc,
        stop=stop,
    )


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == _LOGGER and r.levelno == logging.WARNING
    ]


def _z_sets(rig: _Rig) -> list[float]:
    """The positions sent to the focus drive, in the core's log."""
    label = rig.core.getFocusDevice()
    prefix = f"setPosition({label!r}, "
    return [
        float(line.removeprefix(prefix).removesuffix(")"))
        for line in rig.core.log
        if line.startswith(prefix)
    ]


def _meta(path: Path) -> dict[str, Any]:
    with tifffile.TiffFile(path) as tiff:
        stored = tiff.shaped_metadata
    assert stored is not None
    return dict(stored[0])


def _tiffs(rig: _Rig) -> list[str]:
    return sorted(p.name for p in (rig.run_doc.parent / "cell-focus").rglob("*.tif"))


# --- the move after the sweep (D27) ------------------------------------------


def test_a_miss_on_the_move_after_the_sweep_is_a_warning_and_the_lock_comes_back(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    # The move after 31 planes that all landed (the Ti2-E's late reads, #838): before #1062
    # it was the move to the best plane, made for a picture, and it ended the run.
    _on_snap(rig, {PLANES: _miss_next(rig)})

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        result = _result(rig)

    sweep = result.sweep
    assert len(sweep.z_um) == PLANES
    assert sweep.left_out_um == ()
    assert sweep.outcome == "peak"
    assert sweep.best_z_um is not None
    assert abs(sweep.best_z_um - 15.0) <= 1.0
    assert result.relocked is True
    assert result.assumed == ()
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert re.fullmatch(
        r"focus-on-cells: Z did not read the centre after the sweep \("
        + _TWO_READS.format(read=r"8\.00", target=r"0\.00")
        + r"\)",
        warnings[0],
    ), warnings


@pytest.mark.parametrize(
    "locked_at_start", [True, False], ids=["relock-false", "autofocus-off"]
)
def test_a_miss_on_the_move_to_the_best_plane_with_no_lock_after_it_asks_to_check_z(
    rig: _Rig, locked_at_start: bool
) -> None:
    pairs = ("relock=false",)
    if not locked_at_start:
        rig.core.enableContinuousFocus(False)
        pairs = ()
    _on_snap(rig, {PLANES: _miss_next(rig)})

    result = _result(rig, *pairs)

    assert result.sweep.outcome == "peak"
    assert result.relocked is None
    check = result.assumed[-1]
    assert check.startswith(
        "check Z before imaging: it did not read the best plane after the sweep (Z read "
    ), result.assumed
    assert check.endswith("0 s later, more than 0.50 µm away)")
    # The autofocus' own line only when it was used, and it names no place: Z was not
    # read there.
    left_off = ("the autofocus was left off",) if locked_at_start else ()
    assert result.assumed[:-1] == left_off


@pytest.mark.parametrize(
    ("pairs", "last_um"),
    [((), 0.0), (("relock=false",), 15.0)],
    ids=["relock", "no-relock"],
)
def test_z_goes_back_to_the_centre_before_the_relock_and_to_the_best_plane_without_one(
    rig: _Rig, pairs: tuple[str, ...], last_um: float
) -> None:
    result = _result(rig, *pairs)

    assert result.sweep.outcome == "peak"
    sets = _z_sets(rig)
    assert len(sets) == PLANES + 1
    assert sets[-1] == pytest.approx(last_um, abs=1.0)


# --- the picture of the best plane (D26) -------------------------------------


def test_the_best_file_is_the_sweeps_own_frame_and_nothing_is_snapped_after_it(
    rig: _Rig,
) -> None:
    snaps = _on_snap(rig, {})

    result = _result(rig)

    assert snaps[0] == PLANES
    assert len(result.files) == PLANES
    # 15 µm lies between the planes at 14 and 16 µm: the 22nd or the 23rd.
    assert result.best_file in (
        f"{result.folder}/022.tif",
        f"{result.folder}/023.tif",
    )
    assert "best.tif" not in _tiffs(rig)
    assert len(_tiffs(rig)) == PLANES
    best = _meta(rig.run_doc.parent / result.best_file)
    assert result.sweep.best_z_um is not None
    assert abs(best["z_um"] - result.sweep.best_z_um) <= 1.0 + 1e-6


# --- a plane left out of the sweep (D28) -------------------------------------


@pytest.mark.parametrize("target_um", [0.0, 14.0], ids=["far", "next-to-the-peak"])
def test_a_plane_off_its_target_is_left_out_and_the_peak_is_found(
    rig: _Rig, caplog: pytest.LogCaptureFixture, target_um: float
) -> None:
    _on_snap(rig, {_plane_index(target_um): _miss_next(rig)})

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        result = _result(rig)

    sweep = result.sweep
    assert sweep.left_out_um == (target_um,)
    assert len(sweep.z_um) == PLANES - 1
    assert len(result.files) == PLANES - 1
    assert sweep.outcome == "peak"
    assert sweep.best_z_um is not None
    assert abs(sweep.best_z_um - 15.0) <= 1.0
    # A file keeps its plane's number in the plan: a plane left out is a gap in the names.
    number = _plane_index(target_um)
    missing = f"{number:03d}.tif"
    assert missing not in _tiffs(rig)
    assert result.files == tuple(
        f"{result.folder}/{k:03d}.tif" for k in range(PLANES) if k != number
    )
    # The best file is the best plane's, found by its place among the planes that landed.
    assert result.best_file is not None
    best = _meta(rig.run_doc.parent / result.best_file)
    assert best["z_um"] == sweep.z_um[result.files.index(result.best_file)]
    assert abs(best["z_um"] - sweep.best_z_um) <= 1.0 + 1e-6
    assert best["score"] == max(sweep.scores)
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert re.fullmatch(
        rf"focus-on-cells: the plane at {re.escape(f'{target_um:.2f}')} µm of the sweep "
        r"is left out: "
        + _TWO_READS.format(
            read=re.escape(f"{target_um + 8.0:.2f}"),
            target=re.escape(f"{target_um:.2f}"),
        ),
        warnings[0],
    ), warnings


def test_two_planes_left_out_next_to_the_peak_end_the_run_with_the_frames_kept(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    _on_snap(rig, {_plane_index(12.0): _miss_next(rig, sets=2)})

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        reason = _refused(rig)

    assert re.fullmatch(
        r"the focus sweep ended \(2 planes next to the peak at 17\.00 µm did not land "
        r"\(12\.00, 14\.00 µm\): the peak is not bracketed\); the 29 frames taken are "
        r"kept in cell-focus/[0-9a-f]{12}/; the autofocus was left off; Z was left "
        r"where it stopped",
        reason,
    ), reason
    assert len(_tiffs(rig)) == PLANES - 2
    # Nothing moves after the last plane, and nothing locks, and that is logged too.
    assert len(_z_sets(rig)) == PLANES
    assert not rig.core.isContinuousFocusEnabled()
    assert any("the autofocus was left off" in line for line in _warnings(caplog))


def test_a_drive_that_never_lands_ends_the_run_with_too_few_planes(
    rig: _Rig,
) -> None:
    # No Z set precedes the first plane (the lock moves Z on the store): every plane misses.
    _miss_next(rig, sets=None)()

    reason = _refused(rig)

    assert re.fullmatch(
        r"the focus sweep ended \(only 0 of 31 planes of the sweep landed on their "
        r"target, fewer than 9\); the 0 frames taken are kept in cell-focus/"
        r"[0-9a-f]{12}/; the autofocus was left off; Z was left where it stopped",
        reason,
    ), reason
    assert len(_z_sets(rig)) == PLANES
    assert not rig.core.isContinuousFocusEnabled()


# --- a stop and a drive error (D27, D29) -------------------------------------


def test_a_stop_in_the_last_plane_is_seen_before_z_moves_again(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    stop = threading.Event()
    _on_snap(rig, {PLANES: stop.set})

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        record = _run_with_stop(rig, stop)

    assert record.status is StageStatus.stopped
    # Nothing is put back after a stop (FM-88): Z stays on the last plane, the autofocus off.
    assert len(_z_sets(rig)) == PLANES
    assert not rig.core.isContinuousFocusEnabled()
    assert any("the autofocus was left off" in line for line in _warnings(caplog))


def test_a_stop_during_the_second_read_of_the_move_passes(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The move reads Z again through the run's own wait (FM-83): a STOP there is a STOP.
    # The first read is stale and the second is good, so only the wait can see it.
    stop = threading.Event()
    z_label = rig.core.getFocusDevice()
    send = rig.core.setPosition
    sets = [0]

    def setting(label: str, z_um: float) -> None:
        if label == z_label:
            sets[0] += 1
            if sets[0] == PLANES + 1:
                rig.core.make_landings_off(z_label, 8.0, reads=1, sets=1)
                stop.set()
        send(label, z_um)

    monkeypatch.setattr(rig.core, "setPosition", setting)

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        record = _run_with_stop(rig, stop)

    assert record.status is StageStatus.stopped
    assert not rig.core.isContinuousFocusEnabled()
    assert any("the autofocus was left off" in line for line in _warnings(caplog))


def test_a_stop_after_the_wait_of_a_missed_move_locks_nothing(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pressed too late for the wait to see it: the move ends as a miss, and the STOP is
    # looked at again before the autofocus is engaged.
    stop = threading.Event()
    wait = RunContext.wait_s

    def waited(self: RunContext, seconds: float) -> None:
        wait(self, seconds)
        stop.set()

    monkeypatch.setattr(RunContext, "wait_s", waited)
    _on_snap(rig, {PLANES: _miss_next(rig)})

    record = _run_with_stop(rig, stop)

    assert record.status is StageStatus.stopped
    assert not rig.core.isContinuousFocusEnabled()


def test_the_stop_checks_of_a_missed_move_are_not_raised_inside_its_handler(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-98: a StopRequested raised inside the handler would carry the drive's error, and
    # its traceback's frames, with it.
    handled: list[type[BaseException] | None] = []
    check = RunContext.raise_if_stopped

    def checked(self: RunContext) -> None:
        handled.append(sys.exc_info()[0])
        check(self)

    monkeypatch.setattr(RunContext, "raise_if_stopped", checked)
    _on_snap(rig, {PLANES: _miss_next(rig)})

    _result(rig)

    # Every plane, then before the move, then again after its miss.
    assert len(handled) >= PLANES + 2
    assert set(handled) == {None}


def test_a_drive_error_after_a_sweep_with_no_peak_names_none(rig: _Rig) -> None:
    # ±10 µm never reaches the cells' plane at 15 µm: no peak, and the move back to the
    # centre is the one that fails.
    z_label = rig.core.getFocusDevice()

    def drive_fails() -> None:
        rig.core.failing[z_label] = RuntimeError("the Z drive did not answer")

    _on_snap(rig, {11: drive_fails})
    try:
        with pytest.raises(PluginRunError) as raised:
            rig.run(_NAME, "range_um=10", "step_um=2")
    finally:
        rig.core.failing.clear()

    reason = raised.value.reason
    assert re.fullmatch(
        r"the focus sweep ended at the move back to the centre \(HardwareError: .*the Z "
        r"drive did not answer.*\); the 11 frames taken are kept in cell-focus/"
        r"[0-9a-f]{12}/; the autofocus was left off; Z was left where it stopped",
        reason,
    ), reason


@pytest.mark.parametrize(
    ("pairs", "step"),
    [
        ((), "back to the centre"),
        (("relock=false",), "to the best plane"),
    ],
    ids=["relock", "no-relock"],
)
def test_a_drive_error_on_the_move_after_the_sweep_names_the_peak_it_found(
    rig: _Rig, pairs: tuple[str, ...], step: str
) -> None:
    # D29: a miss on that move is a WARNING; a drive that answers with an error is not.
    z_label = rig.core.getFocusDevice()

    def drive_fails() -> None:
        rig.core.failing[z_label] = RuntimeError("the Z drive did not answer")

    _on_snap(rig, {PLANES: drive_fails})
    try:
        reason = _refused(rig, *pairs)
    finally:
        rig.core.failing.clear()

    assert re.fullmatch(
        rf"the focus sweep ended at the move {step} \(HardwareError: .*the Z drive did "
        r"not answer.*\); the sweep had found its peak at 15\.00 µm; the 31 frames "
        r"taken are kept in cell-focus/[0-9a-f]{12}/; the autofocus was left off; Z "
        r"was left where it stopped",
        reason,
    ), reason
    assert len(_tiffs(rig)) == PLANES
