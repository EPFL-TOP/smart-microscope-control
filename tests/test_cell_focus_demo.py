"""``focus-on-cells`` on the demo-sample stand: the sweep, its refusals and its failures (m3 §21.7, §21.9).

The demo-sample's camera renders the plate where the stage is, sharp at Z = 0
and blurred by ``|z| / 10`` pixels elsewhere, with fresh noise per snap
(§21.1): a stand-in for defocus. The doubles write out every method of the
capability they stand for, because ``Microscope.override`` refuses a
``__getattr__`` delegate (#380). Positions are compared with readbacks: the
demo rounds a command.
"""

from __future__ import annotations

import errno
import logging
import re
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import tifffile

import smc.plugins.cell_focus.plugin as focus_plugin
from smc.hardware import Microscope
from smc.hardware.capabilities import (
    Autofocus,
    FocusReference,
    FocusStabilized,
    FocusStep,
    Limits,
    ZStage,
)
from smc.hardware.errors import (
    AutofocusUnsupportedError,
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.hardware.profile import Profile
from smc.plugins import PluginRunError, load, run_plugin
from smc.plugins.api import RunContext, StopRequested
from smc.plugins.cell_focus.loop import REREAD_WAIT_S
from smc.plugins.cell_focus.plugin import FocusOnCellsParams, FocusOnCellsPlugin
from smc.plugins.slots import CellFocusResult
from smc.run import RunDocument, StageRecord, StageStatus
from smc.run.files import temporary_path
from smc.testing import fake_mtb as fake_mtb_module
from smc.testing.fake_mtb import FakeMTB
from smc.testing.fixtures import demo_zeiss_toml
from smc.ui.guide import ASSUMED_LINE_CHARS
from smc.ui.session import _assumed_tail_of

pytestmark = pytest.mark.demo

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
NAME = "focus-on-cells"


# ------------------------------------------------------------------ the doubles


class _Z:
    """The stand's focus drive, counting moves; ``fail`` raises at a move, ``off_um`` misreports one.

    Both dicts are keyed by the move's number, counted from 1.
    """

    def __init__(self, inner: ZStage, af: Autofocus | None = None) -> None:
        self._inner = inner
        self._af = af
        self.moves: list[float] = []
        self.engaged_at_move: list[bool] = []
        self.fail: dict[int, BaseException] = {}
        self.off_um: dict[int, float] = {}
        #: The same, for the read of ``position_um()`` after that move: the read
        #: again of a readback that was off (#622).
        self.reread_off_um: dict[int, float] = {}
        #: The soft limits this drive reports; ``None``: the stand's.
        self.limits: Limits | None = None
        #: Called with the move's number after each move.
        self.after_move: Callable[[int], None] | None = None

    def position_um(self) -> float:
        return self._inner.position_um() + self.reread_off_um.get(len(self.moves), 0.0)

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        assert keep_autofocus is False, "the sweep moves Z with the autofocus off"
        self.moves.append(z_um)
        if self._af is not None:
            self.engaged_at_move.append(self._af.is_engaged())
        n = len(self.moves)
        if n in self.fail:
            raise self.fail[n]
        readback = self._inner.move_to_um(z_um, keep_autofocus=keep_autofocus)
        if self.after_move is not None:
            self.after_move(n)
        return readback + self.off_um.get(n, 0.0)

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        raise AssertionError("the sweep makes no relative move")

    def wait(self, timeout_s: float | None = None) -> None:
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> Limits | None:
        return self.limits if self.limits is not None else self._inner.limits_um()


class _Autofocus:
    """An autofocus that records every call; ``locked`` is what it reads while engaged.

    With ``can_engage=False`` it is one that holds focus one shot at a time (DF2):
    ``engaged`` stands for its periodic mode, and ``engage`` is refused.
    """

    def __init__(self, *, engaged: bool, locked: bool, can_engage: bool = True) -> None:
        self.engaged = engaged
        self.locked = locked
        self._can_engage = can_engage
        self.calls: list[str] = []
        self.engage_result: bool = True

    def can_engage(self) -> bool:
        return self._can_engage

    def is_engaged(self) -> bool:
        self.calls.append("is_engaged")
        return self.engaged

    def is_locked(self) -> bool:
        self.calls.append("is_locked")
        return self.engaged and self.locked

    def is_in_range(self) -> bool | None:
        return None

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        self.calls.append("engage")
        if not self._can_engage:
            raise AutofocusUnsupportedError("engage() on the stub: one shot at a time")
        self.engaged = self.locked = self.engage_result
        return self.engage_result

    def disengage(self) -> None:
        self.calls.append("disengage")
        self.engaged = self.locked = False

    def offset_native(self) -> float:
        self.calls.append("offset_native")
        return 4242.0

    def set_offset_native(self, value: float) -> float:
        raise AssertionError("the sweep never moves the offset")

    def offset_by_native(self, delta: float, *, force: bool = False) -> float:
        raise AssertionError("the sweep never moves the offset")

    def offset_unit(self) -> str:
        return ""

    def offset_limits_native(self) -> tuple[float, float] | None:
        return None

    def focus_by_um(self, dz_um: float, *, force: bool = False) -> FocusStep:
        raise AssertionError("the sweep never focuses through the autofocus")

    def learn_reference(self) -> FocusReference:
        raise AutofocusUnsupportedError("PFS holds focus continuously (the fake)")

    def stabilize_now(self, reference: FocusReference | None = None) -> FocusStabilized:
        raise AutofocusUnsupportedError("PFS holds focus continuously (the fake)")


class _StuckAutofocus(_Autofocus):
    """An autofocus that still reads on after it was switched off."""

    def disengage(self) -> None:
        self.calls.append("disengage")


# ------------------------------------------------------------------ the stands


@pytest.fixture
def open_stand(mm_available: bool) -> Iterator[Callable[..., Microscope]]:
    """Opens ``demo-sample``; closes what it opened."""
    opened: list[Microscope] = []

    def make(*, dry_run: bool = False) -> Microscope:
        if not mm_available:
            pytest.skip("Micro-Manager demo adapters not installed")
        stand = Microscope.open(Profile.load(DEMO_SAMPLE), dry_run=dry_run)
        opened.append(stand)
        return stand

    yield make
    for stand in opened:
        stand.close()


def _run(stand: Microscope, run_doc: Path, **params: Any) -> StageRecord:
    # The tool's default sweep is 21 planes (m3 §21.11.6 D11); a test that counts
    # the planes of a sweep, or the 12th move, passes ``range_um=5.0`` (11 planes).
    return run_plugin(
        FocusOnCellsPlugin(), stand, FocusOnCellsParams(**params), run_doc
    )


def _result(record: StageRecord) -> CellFocusResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return CellFocusResult.model_validate(record.result)


def _refused(stand: Microscope, run_doc: Path, **params: Any) -> str:
    with pytest.raises(PluginRunError) as raised:
        _run(stand, run_doc, **params)
    stored = RunDocument.load(run_doc).stages[NAME]
    assert stored.status is StageStatus.failed
    return raised.value.reason


def _tiffs(run_doc: Path) -> list[Path]:
    return sorted((run_doc.parent / "cell-focus").rglob("*.tif"))


def _meta(path: Path) -> dict[str, Any]:
    with tifffile.TiffFile(path) as tiff:
        stored = tiff.shaped_metadata
    assert stored is not None
    return dict(stored[0])


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The seconds the tool asked its context to wait, recorded (the wait still happens).

    The reread's wait must be the context's ``wait_s``, never ``time.sleep``
    (FM-83) and never nothing, so that a stop ends it (FM-64) and a slow drive
    has the time (FM-188): only the context is watched here.
    """
    asked: list[float] = []
    real = RunContext.wait_s

    def record(self: RunContext, seconds: float) -> None:
        asked.append(seconds)
        real(self, seconds)

    monkeypatch.setattr(RunContext, "wait_s", record)
    return asked


# ---------------------------------------------------------------- the tool


def test_the_entry_point_loads_focus_on_cells() -> None:
    entry = load(NAME)

    assert entry.plugin.provides == "cell-focus"
    assert entry.plugin.requires == (ZStage, focus_plugin.Camera)
    assert entry.plugin.reads == ()
    assert entry.target == "smc.plugins.cell_focus.plugin:FocusOnCellsPlugin"


def test_a_sweep_from_10_um_finds_the_sharp_plane_within_one_step(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    # From 20 µm, as before #622, the sharp plane is the sweep's second of 11
    # and the sweep is at-edge (§21.11 D8): the smoothed curve has no score on
    # the end planes, so it will not call a peak there.
    stand = open_stand()
    z = stand.require(ZStage)
    start = z.move_to_um(10.0)

    result = _result(_run(stand, run_doc, range_um=25.0, step_um=5.0))

    sweep = result.sweep
    assert sweep.centre_um == start
    assert len(sweep.z_um) == 11
    assert sweep.z_um[0] == pytest.approx(-15.0, abs=0.01)
    assert sweep.outcome == "peak"
    assert sweep.best_z_um is not None
    # Measured -0.04 (§21.11); a sweep that kept its centre would end at 10.
    assert abs(sweep.best_z_um) <= 5.0
    assert result.z_um == pytest.approx(sweep.best_z_um, abs=1.25)
    assert z.position_um() == result.z_um
    # The stack is kept, one frame per plane in the sweep's order, and the best
    # is one of them: no frame of its own (§21.13 D26).
    assert result.folder.startswith("cell-focus/")
    assert result.files == tuple(f"{result.folder}/{k:03d}.tif" for k in range(11))
    assert result.best_file in result.files
    assert len(_tiffs(run_doc)) == 11
    for k, (relative, readback, score) in enumerate(
        zip(result.files, sweep.z_um, sweep.scores, strict=True)
    ):
        meta = _meta(run_doc.parent / relative)
        assert meta["z_um"] == readback
        assert meta["z_command_um"] == pytest.approx(-15.0 + 5.0 * k)
        assert meta["score"] == score
        assert meta["score_name"] == "brenner"
    best = _meta(run_doc.parent / result.best_file)
    assert best["z_um"] == pytest.approx(sweep.best_z_um, abs=2.5)
    # The demo's autofocus is off at open: not used, not touched.
    assert result.autofocus == "off"
    assert result.pfs_offset is None
    assert result.relocked is None
    assert result.assumed == ()


def test_a_sweep_past_the_soft_limit_is_refused_before_any_move(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    # The demo's DStage refuses a Z of 500 µm, so the plan's "Z at 990 under a
    # limit of 1000" is played 10 µm under a limit the double reports.
    stand = open_stand()
    start = stand.require(ZStage).move_to_um(20.0)
    z = _Z(stand.require(ZStage))
    z.limits = Limits(-1000.0, 30.0)
    stand.override(ZStage, z)

    reason = _refused(stand, run_doc, range_um=25.0, step_um=5.0)

    # §21.6's check 4 names the first plane past the limit (first_outside).
    assert reason == (
        f"the focus sweep around {start:g} µm would reach 35 µm, outside the "
        "soft limits [-1000, 30] µm"
    )
    assert z.moves == []
    assert z.position_um() == start
    assert not (run_doc.parent / "cell-focus").exists()


def test_a_range_above_the_z_jog_limit_is_refused(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    stand.profile = stand.profile.model_copy(
        update={"safety": stand.profile.safety.model_copy(update={"max_z_jog_um": 4.0})}
    )
    z = _Z(stand.require(ZStage))
    stand.override(ZStage, z)

    reason = _refused(stand, run_doc, range_um=5.0)

    assert reason == (
        "range_um=5 µm is above the stand's Z jog limit of 4 µm ([safety] "
        "max_z_jog_um): a sweep reaches no farther than a Z jog may"
    )
    assert z.moves == []


def test_a_guard_trip_ends_the_sweep_and_keeps_the_frames(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    af = _Autofocus(engaged=True, locked=True)
    stand.override(Autofocus, af)
    z = _Z(stand.require(ZStage), af)
    z.fail[3] = SafetyRefusedError("Z 3.0 µm is outside the soft limits")
    stand.override(ZStage, z)

    reason = _refused(stand, run_doc, range_um=5.0)

    assert re.fullmatch(
        r"the focus sweep ended at plane 3 of 11 \(SafetyRefusedError: Z 3\.0 µm is "
        r"outside the soft limits\); the 2 frames taken are kept in "
        r"cell-focus/[0-9a-f]{12}/; the autofocus was left off; Z was left where "
        r"it stopped",
        reason,
    ), reason
    assert len(_tiffs(run_doc)) == 2
    assert "engage" not in af.calls
    assert af.engaged is False


def test_a_locked_autofocus_is_switched_off_for_the_sweep_and_relocked(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    af = stand.require(Autofocus)
    assert af.engage() is True
    offset = af.offset_native()
    z = _Z(stand.require(ZStage), af)
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc))

    assert z.engaged_at_move
    assert not any(z.engaged_at_move)
    assert af.is_locked() is True
    assert result.relocked is True
    assert result.autofocus == "locked"
    assert result.pfs_offset == offset
    assert result.assumed == ()


def test_relock_false_leaves_it_off_at_the_best_plane(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    af = _Autofocus(engaged=True, locked=True)
    stand.override(Autofocus, af)

    result = _result(_run(stand, run_doc, relock=False))

    assert result.sweep.outcome == "peak"
    assert "engage" not in af.calls
    assert af.engaged is False
    assert result.relocked is None
    assert result.assumed == ("the autofocus was left off, at the best plane",)


def test_focus_on_cells_on_a_one_shot_autofocus_reports_none_and_never_relocks(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    """DF2 holds focus one shot at a time: it is no lock to switch off or to take again (m4 §11.9 D3)."""
    stand = open_stand()
    af = _Autofocus(engaged=False, locked=False, can_engage=False)
    stand.override(Autofocus, af)

    result = _result(_run(stand, run_doc))

    assert result.sweep.outcome == "peak"
    assert result.autofocus == "none"
    assert result.pfs_offset is None
    assert result.relocked is None
    assert result.assumed == ()
    # Read once for a periodic mode another program left on; not switched off, not engaged.
    assert af.calls == ["is_engaged"]


#: What ``assumed`` says of a periodic mode that was on before the sweep, words pinned (#1115).
_SWITCHED_OFF = (
    "the autofocus's periodic mode, which another program had switched on, was switched "
    "off during the focus sweep; smc does not switch it on again"
)
_STILL_ON = (
    "the autofocus's periodic mode, which another program switched on, still reads on "
    "after the focus sweep: switch it off before imaging"
)


#: The same for a read that failed, before the sweep and after it.
_UNREAD_BEFORE = (
    "check the autofocus's periodic mode before imaging: whether another program had "
    "switched it on could not be read ({error})"
)
_UNREAD_AFTER = (
    "check the autofocus's periodic mode before imaging: another program had switched it "
    "on, and whether it is off now could not be read ({error})"
)


@pytest.mark.parametrize(
    ("after", "read_on", "asked"),
    [
        ("HardwareError: " + "x" * 500, False, "periodic mode before imaging"),
        ("HardwareError: " + "x" * 500, True, "periodic mode before imaging"),
        (True, True, "switch it off before imaging"),
    ],
    ids=["unread-before", "unread-after", "still-on"],
)
def test_what_an_unread_periodic_mode_asks_is_in_what_the_strip_shows(
    after: bool | str, read_on: bool, asked: str
) -> None:
    """The strip and a chain's line cut a line's end, and a read's error is as long as the device makes it (#1191, FM-205)."""
    line = focus_plugin._periodic_mode_line(after, read_on=read_on)

    assert asked in _assumed_tail_of((line,))
    assert asked in line[:ASSUMED_LINE_CHARS]


@pytest.fixture
def zeiss_demo(
    mm_available: bool, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Microscope, FakeMTB]]:
    """``demo-zeiss`` with the ``FakeMTB`` that serves it: DF2 and the real Z interlock."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    made: list[FakeMTB] = []

    class Recorded(FakeMTB):
        def __init__(self, **kwargs: float) -> None:
            super().__init__(**kwargs)
            made.append(self)

    # ``fake_mtb_session`` builds its fake from this module's name at call time.
    monkeypatch.setattr(fake_mtb_module, "FakeMTB", Recorded)
    stand = Microscope.open(Profile.load(demo_zeiss_toml()))
    try:
        yield stand, made[0]
    finally:
        stand.close()


@pytest.mark.parametrize("left_on", [True, False], ids=["left-on", "left-off"])
def test_focus_on_cells_says_the_periodic_mode_it_switched_off(
    zeiss_demo: tuple[Microscope, FakeMTB], run_doc: Path, left_on: bool
) -> None:
    """Another MTB client's periodic mode is switched off by the Z interlock during the sweep, and said (#1115)."""
    stand, fake = zeiss_demo
    # After the open, whose initialisation switches it off.
    fake.stabilizer.periodic_on = left_on

    result = _result(_run(stand, run_doc))

    stopped = [c for c in fake.calls if c[1] == "stop_periodic"]
    assert result.assumed == ((_SWITCHED_OFF,) if left_on else ())
    assert result.autofocus == "none"
    assert fake.stabilizer.periodic_on is False
    assert bool(stopped) is left_on


def test_focus_on_cells_says_a_periodic_mode_that_reads_on_after_the_sweep(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    """The line says what the read after the sweep found, never what was meant to happen (FM-155).

    This autofocus has no Z interlock, so nothing switches its mode off.
    """
    stand = open_stand()
    af = _Autofocus(engaged=True, locked=True, can_engage=False)
    stand.override(Autofocus, af)

    result = _result(_run(stand, run_doc))

    assert result.assumed == (_STILL_ON,)
    assert af.calls == ["is_engaged", "is_engaged"]


class _UnreadableMode(_Autofocus):
    """A one-shot autofocus whose periodic mode cannot be read at the reads named, counted from 1."""

    def __init__(self, fault: Exception, *, at: tuple[int, ...]) -> None:
        super().__init__(engaged=True, locked=True, can_engage=False)
        self._fault = fault
        self._at = at

    def is_engaged(self) -> bool:
        on = super().is_engaged()
        if len(self.calls) in self._at:
            raise self._fault
        return on


@pytest.mark.parametrize(
    ("at", "line"),
    [((1,), _UNREAD_BEFORE), ((2,), _UNREAD_AFTER)],
    ids=["before", "after"],
)
def test_focus_on_cells_says_a_periodic_mode_it_could_not_read(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    at: tuple[int, ...],
    line: str,
) -> None:
    """An unknown is said as unknown, with the read's error; the sweep's result is kept (FM-19)."""
    stand = open_stand()
    af = _UnreadableMode(HardwareError("DF2 did not answer\nand a trace"), at=at)
    stand.override(Autofocus, af)

    result = _result(_run(stand, run_doc))

    assert result.sweep.outcome == "peak"
    assert result.assumed == (line.format(error="HardwareError: DF2 did not answer"),)


@pytest.mark.parametrize(
    "fault",
    [MicroscopeHaltedError(), MotionStoppedError("the stage was stopped")],
    ids=["halt", "motion-stopped"],
)
def test_a_halt_from_the_read_of_the_periodic_mode_passes(
    open_stand: Callable[..., Microscope], run_doc: Path, fault: Exception
) -> None:
    """A halt or a stop is not an unknown periodic mode (FM-64), and nothing moves after it."""
    stand = open_stand()
    stand.override(Autofocus, _UnreadableMode(fault, at=(1,)))
    z = _Z(stand.require(ZStage))
    stand.override(ZStage, z)

    with pytest.raises(type(fault)) as raised:
        _run(stand, run_doc)

    assert raised.value is fault
    assert z.moves == []


def test_a_relock_that_does_not_lock_is_said_and_not_a_failure(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stand = open_stand()
    af = _Autofocus(engaged=True, locked=True)
    af.engage_result = False
    stand.override(Autofocus, af)

    with caplog.at_level(logging.WARNING, logger=f"smc.plugins.{NAME}"):
        result = _result(_run(stand, run_doc))

    assert result.relocked is False
    assert result.assumed == ("the autofocus did not lock again: it is off",)
    assert "the autofocus did not lock again: it is off" in caplog.text


def test_an_autofocus_on_and_not_locked_is_refused(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    af = _Autofocus(engaged=True, locked=False)
    stand.override(Autofocus, af)
    z = _Z(stand.require(ZStage))
    stand.override(ZStage, z)

    reason = _refused(stand, run_doc)

    assert reason == (
        "the autofocus is on and not locked: lock it on the sample, or switch it "
        "off to sweep around the Z where it is"
    )
    assert z.moves == []
    assert "disengage" not in af.calls
    assert not (run_doc.parent / "cell-focus").exists()


def test_an_autofocus_that_stays_on_is_not_swept_under(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    af = _StuckAutofocus(engaged=True, locked=True)
    stand.override(Autofocus, af)
    z = _Z(stand.require(ZStage))
    stand.override(ZStage, z)

    reason = _refused(stand, run_doc)

    assert reason.startswith(
        "the focus sweep ended at the switch-off of the autofocus (AutofocusStillOn: "
        "the autofocus still reads on after it was switched off for the focus "
        "sweep: nothing was moved); the 0 frames taken are kept in cell-focus/"
    )
    # It reads on: the text does not say it was left off.
    assert "left off" not in reason
    assert z.moves == []


def test_a_halt_during_the_sweep_is_not_a_plugin_error(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    z = _Z(stand.require(ZStage))
    z.fail[2] = MicroscopeHaltedError()
    stand.override(ZStage, z)

    with pytest.raises(MicroscopeHaltedError):
        _run(stand, run_doc)

    assert len(_tiffs(run_doc)) == 1
    assert RunDocument.load(run_doc).stages[NAME].status is StageStatus.failed


def test_a_readback_off_its_command_leaves_its_plane_out(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    z = _Z(stand.require(ZStage))
    # Step 1 µm: a quarter step is 0.25 µm. The read again is off too (#622).
    z.off_um[4] = 0.3
    z.reread_off_um[4] = 0.3
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc, range_um=5.0))

    # That plane is left out and the sweep goes on (§21.13 D28).
    assert result.sweep.left_out_um == (z.moves[3],)
    assert len(result.files) == 10
    assert f"{result.folder}/003.tif" not in result.files
    assert len(_tiffs(run_doc)) == 10


def test_a_miss_then_a_relock_that_does_not_lock_says_both(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    # Not on the rig of the landing tests: there an engage that does not lock waits 5 s.
    stand = open_stand()
    af = _Autofocus(engaged=True, locked=True)
    af.engage_result = False
    stand.override(Autofocus, af)
    z = _Z(stand.require(ZStage), af)
    # The 11 planes are moves 1 to 11; the 12th goes back to the centre for the lock.
    z.off_um[12] = 0.3
    z.reread_off_um[12] = 0.3
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc, range_um=5.0))

    assert len(z.moves) == 12
    assert z.moves[11] == result.sweep.centre_um
    assert result.relocked is False
    assert len(result.assumed) == 2
    assert result.assumed[0] == "the autofocus did not lock again: it is off"
    assert re.fullmatch(
        r"check Z before imaging: it did not read the centre after the sweep \(Z read "
        r"-?\d+\.\d\d µm after a move to -?\d+\.\d\d µm and -?\d+\.\d\d µm 0\.3 s "
        r"later, more than 0\.25 µm away\)",
        result.assumed[1],
    ), result.assumed


def test_a_readback_off_once_is_read_again_and_the_sweep_goes_on(
    open_stand: Callable[..., Microscope], run_doc: Path, waits: list[float]
) -> None:
    # F17 (#622): the drive reported the plane before once; the drive itself is
    # where it was told, and a second read says so.
    stand = open_stand()
    z = _Z(stand.require(ZStage))
    z.off_um[4] = 0.3
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc, range_um=5.0))

    assert len(result.files) == 11
    assert len(_tiffs(run_doc)) == 11
    # The fourth plane's readback is the second read: the inner drive's position,
    # not the first read, which was 0.3 µm off.
    assert result.sweep.z_um[3] == pytest.approx(z.moves[3], abs=0.05)
    assert result.sweep.z_um[3] != pytest.approx(z.moves[3] + 0.3, abs=0.05)
    # The wait before it was the context's, asked once, for the one read again.
    assert waits == [REREAD_WAIT_S]


@pytest.mark.parametrize(
    ("start_um", "outcome", "step"),
    [
        pytest.param(0.0, "peak", "the move to the best plane", id="best-plane"),
        pytest.param(20.0, "at-edge", "the move back to the centre", id="centre"),
    ],
)
def test_the_moves_after_the_sweep_read_again_through_the_contexts_wait(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    waits: list[float],
    start_um: float,
    outcome: str,
    step: str,
) -> None:
    # The sweep's 11 moves are 1 to 11; the 12th is the move to the best plane,
    # or, from 20 µm where the sweep is at-edge (D8), the move back to the centre.
    stand = open_stand()
    stand.require(ZStage).move_to_um(start_um)
    z = _Z(stand.require(ZStage))
    z.off_um[12] = 0.3
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc, range_um=5.0))

    assert result.sweep.outcome == outcome, step
    assert len(z.moves) == 12
    assert waits == [REREAD_WAIT_S]


def test_a_stop_during_the_reread_wait_ends_the_run_stopped_with_no_read_after_it(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-64: the wait is the context's, so a stop in it is a StopRequested, an
    # outcome and not a failure; and nothing reads Z after it, which would
    # have called the stop a drive that did not arrive.
    stand = open_stand()
    z = _Z(stand.require(ZStage))
    z.off_um[4] = 0.3
    stand.override(ZStage, z)

    def stopped(self: RunContext, seconds: float) -> None:
        raise StopRequested

    monkeypatch.setattr(RunContext, "wait_s", stopped)

    record = _run(stand, run_doc)

    assert record.status is StageStatus.stopped
    assert len(z.moves) == 4
    assert len(_tiffs(run_doc)) == 3


def test_a_dry_run_walk_reads_a_readback_off_its_command_again_through_the_contexts_wait(
    open_stand: Callable[..., Microscope], run_doc: Path, waits: list[float]
) -> None:
    # The layer's dry run answers a move with its command, so the walk never asks
    # for a wait on its own: the double misreports the second plane's, and
    # reads where the command was (the stage stays at the start in a dry run).
    stand = open_stand(dry_run=True)
    inner = stand.require(ZStage)
    start = inner.position_um()
    z = _Z(inner)
    z.off_um[2] = 0.3
    z.reread_off_um[2] = -1.5  # the walk's second plane: start - 1.5 µm
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc, range_um=2.0, step_um=0.5))

    assert waits == [REREAD_WAIT_S]
    assert result.sweep.z_um[1] == pytest.approx(start - 1.5)


def test_a_readback_within_a_quarter_step_passes(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand()
    z = _Z(stand.require(ZStage))
    z.off_um[4] = 0.2
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc, range_um=5.0))

    assert len(result.files) == 11


def test_a_frame_that_cannot_be_written_ends_the_run_and_says_why(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stand = open_stand()
    calls = 0
    real = focus_plugin.write_atomically

    def full_disk(path: Path, data: bytes, *, make_parents: bool = True) -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path, data, make_parents=make_parents)

    monkeypatch.setattr(focus_plugin, "write_atomically", full_disk)

    reason = _refused(stand, run_doc)

    assert re.fullmatch(
        r"the frame cell-focus/[0-9a-f]{12}/002\.tif could not be written \(No space "
        r"left on device\): free some space if the disk is full, or check the "
        r"network share, then run focus-on-cells again",
        reason,
    ), reason
    assert len(_tiffs(run_doc)) == 2


def test_a_frame_not_written_after_the_switch_off_says_the_autofocus_is_off(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # FM-88: the run ends with PFS off and Z off its plane; the operator who
    # frees the disk and runs it again must know to lock PFS first.
    stand = open_stand()
    af = _Autofocus(engaged=True, locked=True)
    stand.override(Autofocus, af)
    calls = 0
    real = focus_plugin.write_atomically

    def full_disk(path: Path, data: bytes, *, make_parents: bool = True) -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path, data, make_parents=make_parents)

    monkeypatch.setattr(focus_plugin, "write_atomically", full_disk)

    with caplog.at_level(logging.WARNING, logger=f"smc.plugins.{NAME}"):
        reason = _refused(stand, run_doc)

    assert reason.endswith(
        "then run focus-on-cells again; the autofocus was left off; Z was left "
        "where it stopped"
    )
    assert af.engaged is False
    assert "engage" not in af.calls
    assert _left_off_warnings(caplog) == 1


def _left_off_warnings(caplog: pytest.LogCaptureFixture) -> int:
    return sum(
        r.name == f"smc.plugins.{NAME}"
        and r.levelno == logging.WARNING
        and "the autofocus was left off and Z was left where it stopped"
        in r.getMessage()
        for r in caplog.records
    )


def test_a_stop_during_the_sweep_ends_it_at_the_next_plane(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stand = open_stand()
    af = _Autofocus(engaged=True, locked=True)
    stand.override(Autofocus, af)
    z = _Z(stand.require(ZStage), af)
    stand.override(ZStage, z)
    stop = threading.Event()
    z.after_move = lambda n: stop.set() if n == 3 else None

    with caplog.at_level(logging.WARNING, logger=f"smc.plugins.{NAME}"):
        record = run_plugin(
            FocusOnCellsPlugin(), stand, FocusOnCellsParams(), run_doc, stop=stop
        )

    # A stop is an outcome, not a failure (FM-64), honoured before the 4th move.
    assert record.status is StageStatus.stopped
    assert len(z.moves) == 3
    assert len(_tiffs(run_doc)) == 3
    # Nothing is put back after a stop (FM-88), and that is said.
    assert "engage" not in af.calls
    assert af.engaged is False
    assert _left_off_warnings(caplog) == 1


def test_a_sweep_without_a_peak_moves_back_to_the_centre(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    # From 20 µm, ±5 µm never reaches the sharp plane at 0: the best is the
    # sweep's lowest plane, an edge, and the centre is kept (D4).
    stand = open_stand()
    start = stand.require(ZStage).move_to_um(20.0)

    result = _result(_run(stand, run_doc, range_um=5.0))

    assert result.sweep.outcome == "at-edge"
    assert result.sweep.best_z_um is None
    assert result.best_file is None
    assert len(result.files) == 11
    assert not (run_doc.parent / result.folder / "best.tif").exists()
    # Back at the centre, not left at the sweep's last plane (25 µm).
    assert result.z_um == pytest.approx(start, abs=0.25)


def _longest_write_chars(run_doc: Path) -> int:
    """The longest path the tool writes, as Windows counts it: a frame's temporary file."""
    frame = run_doc.parent / "cell-focus" / ("0" * 12) / "000.tif"
    return len(str(temporary_path(frame)))


def test_a_frame_path_too_long_for_windows_is_refused_before_any_move(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stand = open_stand()
    z = _Z(stand.require(ZStage))
    stand.override(ZStage, z)
    n = _longest_write_chars(run_doc)
    monkeypatch.setattr(focus_plugin, "ON_WINDOWS", True)
    monkeypatch.setattr(focus_plugin, "MAX_PATH", n)

    reason = _refused(stand, run_doc)

    assert reason == (
        f"a frame's path would reach {n} characters while it is written, and "
        f"Windows takes {n - 1} at most unless long paths are enabled (not "
        "assumed): move the run document to a shorter folder, then run "
        "focus-on-cells again"
    )
    assert z.moves == []
    assert not (run_doc.parent / "cell-focus").exists()


def test_a_frame_path_one_character_under_the_limit_is_written(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stand = open_stand()
    monkeypatch.setattr(focus_plugin, "ON_WINDOWS", True)
    monkeypatch.setattr(focus_plugin, "MAX_PATH", _longest_write_chars(run_doc) + 1)

    assert len(_result(_run(stand, run_doc, range_um=5.0)).files) == 11


def test_a_dry_run_moves_nothing_and_writes_nothing(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    stand = open_stand(dry_run=True)
    z = stand.require(ZStage)
    start = z.position_um()

    result = _result(_run(stand, run_doc, range_um=2.0, step_um=0.5))

    assert result.sweep.z_um == tuple(start + 0.5 * i for i in range(-4, 5))
    assert result.sweep.scores == (0.0,) * 9
    assert result.sweep.outcome == "flat"
    assert result.files == ()
    assert result.best_file is None
    assert result.relocked is None
    assert result.assumed == ("dry run: 9 planes walked, no frame taken",)
    assert z.position_um() == start
    assert not (run_doc.parent / "cell-focus").exists()


def test_params_refuse_a_step_above_the_range_and_too_many_planes() -> None:
    with pytest.raises(ValueError, match=r"step_um=2 is above range_um=1"):
        FocusOnCellsParams(range_um=1.0, step_um=2.0)
    with pytest.raises(ValueError, match=r"range_um=50 with step_um=0\.1 makes 1001"):
        FocusOnCellsParams(range_um=50.0, step_um=0.1)
    FocusOnCellsParams(range_um=5.0, step_um=0.1)  # 101 planes, the bound
    # Fewer than 9 planes cannot tell a peak's curvature from noise (#622).
    with pytest.raises(
        ValueError,
        match=r"range_um=3 with step_um=1 makes 7 planes, fewer than 9",
    ):
        FocusOnCellsParams(range_um=3.0, step_um=1.0)
    FocusOnCellsParams(range_um=4.0, step_um=1.0)  # 9 planes, the bound


@pytest.mark.parametrize(
    ("given", "accepted"),
    [
        ({"range_um": 50.0}, True),
        ({"range_um": 50.1}, False),
        ({"step_um": 0.1, "range_um": 5.0}, True),
        ({"step_um": 0.09}, False),
        ({"step_um": 10.0, "range_um": 40.0}, True),
        ({"step_um": 10.1, "range_um": 20.0}, False),
    ],
)
def test_params_hold_the_bounds_from_both_sides(
    given: dict[str, float], accepted: bool
) -> None:
    if accepted:
        FocusOnCellsParams(**given)
    else:
        with pytest.raises(ValueError, match=r"should be (less|greater) than or equal"):
            FocusOnCellsParams(**given)
