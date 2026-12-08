"""A Z move's end read, compared with its target (m2 §16, #838).

At Ti2-E session 8 smc's own read at the end of a Z move lay about 8 µm from
its target and smc said nothing: only an intermediate segment's read was
compared. Every stand here is the Ti2-E's layout (``test_mm_channels.ti2``)
whose ``ZDrive`` reads 8 µm off for a few reads after a set
(``FakeCore.make_landings_off``), with the clock the waits read put in the
place of ``safety.time`` so that nothing sleeps (FM-44). The callbacks that
stop or halt are instance attributes, removed after (FM-98's test hazards).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from test_mm_channels import FakeClock, ti2, ti2_core, ti2_profile

import smc.hardware.backends.mm as mm
import smc.hardware.safety as safety
from smc.hardware.capabilities import XYStage, ZStage
from smc.hardware.errors import (
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    StopNote,
    StopOutcome,
    StopRefusedError,
    stop_notes,
)
from smc.hardware.safety import (
    MAX_Z_LANDING_WAIT_S,
    POLL_INTERVAL_S,
    SEGMENT_END_TOLERANCE_UM,
    Landing,
    Safety,
    Step,
)
from smc.testing import FakeCore

LOGGER = "smc.hardware.microscope"
#: A refused stop, a cut move: the Ti2-E's own keys for Z (m2 §11.12).
CUT = {"stop_refused_by": ["focus"], "max_z_segment_um": 100.0}
OFF_UM = 8.0  # session 8: 7.28 to 8.06 µm


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """A clock the test owns in the place of ``safety.time``; ``sleep`` only advances it."""
    fake = FakeClock()
    monkeypatch.setattr(safety, "time", fake)
    return fake


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def _infos(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.INFO and r.name == LOGGER
    ]


def _z_sets(core: FakeCore) -> list[str]:
    return [line for line in core.log if line.startswith("setPosition('ZDrive'")]


@contextmanager
def _counted_reads(core: FakeCore) -> Iterator[list[float]]:
    """Every ``getPosition`` of ``ZDrive`` made inside, with what it returned."""
    reads: list[float] = []
    real = core.getPosition

    def counted(label: str | None = None) -> float:
        value = real(label)
        reads.append(value)
        return value

    core.getPosition = counted  # type: ignore[method-assign]
    try:
        yield reads
    finally:
        del core.getPosition


@contextmanager
def _off_from_set(
    core: FakeCore, n: int, *, reads: int | None, offset_um: float = OFF_UM
) -> Iterator[None]:
    """``ZDrive`` reads ``offset_um`` off after its ``n``-th set and every set after it.

    ``make_landings_off`` applies to every set, so a test of the last segment
    registers it just before that segment is sent.
    """
    real = core.setPosition
    count = [0]

    def set_position(label: str, z_um: float) -> None:
        count[0] += 1
        if count[0] == n:
            core.make_landings_off(label, offset_um, reads=reads)
        real(label, z_um)

    core.setPosition = set_position  # type: ignore[method-assign]
    try:
        yield
    finally:
        del core.setPosition


def _wait(wait_s: float | None, **more: object) -> dict[str, object]:
    return {**more} if wait_s is None else {"z_landing_wait_s": wait_s, **more}


WARNING_TAIL = (
    "; the drive may have stopped elsewhere or read wrong (m2 §16): read Z again "
    "before relying on it"
)

# --- an end read on target costs nothing ---------------------------------------------


def test_an_end_read_on_target_is_read_once_and_logs_nothing(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    with ti2(ti2_profile(safety=_wait(0.5))) as (core, microscope):
        with _counted_reads(core) as reads, caplog.at_level(logging.INFO):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert (landed, reads) == (100.0, [100.0])
        assert clock.sleeps == []
        assert _infos(caplog) == ["z: move_to 100.0 µm"]
        assert _warnings(caplog) == []


def test_an_end_read_exactly_at_the_tolerance_is_on_target(clock: FakeClock) -> None:
    assert SEGMENT_END_TOLERANCE_UM == 1.0
    core = ti2_core()
    core.make_landings_off("ZDrive", SEGMENT_END_TOLERANCE_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        assert microscope.require(ZStage).move_to_um(100.0) == 101.0
        assert clock.sleeps == []


# --- off target, with and without the wait -------------------------------------------


def test_an_off_target_end_read_is_read_again_until_on_target(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=3)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert landed == 100.0
        assert clock.sleeps == [POLL_INTERVAL_S] * 3
        assert _infos(caplog) == [
            "z: move_to 100.0 µm",
            "`z: move_to 100.0 µm`: z ZDrive read 108.0 µm at its end and 100.0 µm, "
            "on its target, 0.03 s later ([safety] z_landing_wait_s)",
        ]
        assert _warnings(caplog) == []


def test_the_return_is_the_read_that_ended_the_wait_never_the_first(
    clock: FakeClock,
) -> None:
    # A late arrival reads below as well as above (11 of the 19 misses read low).
    core = ti2_core()
    core.make_landings_off("ZDrive", -OFF_UM, reads=1)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        assert microscope.require(ZStage).move_to_um(100.0) == 100.0
        assert clock.sleeps == [POLL_INTERVAL_S]


def test_without_the_key_an_off_end_read_is_read_once_and_warned(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=3)
    with ti2(core=core) as (_, microscope):
        with _counted_reads(core) as reads, caplog.at_level(logging.INFO):
            landed = microscope.require(ZStage).move_to_um(100.0)
        # The unset key is today's behaviour: one read, no sleep, the off read.
        assert (landed, reads, clock.sleeps) == (108.0, [108.0], [])
        assert _warnings(caplog) == [
            "`z: move_to 100.0 µm`: z ZDrive read 108.0 µm at its end, 8 µm from its "
            "target 100.0 µm, beyond 1 µm" + WARNING_TAIL
        ]


def test_a_last_segment_off_its_target_warns_with_both_numbers(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # Segment 2 of 2 is the one the segment check never looked at (FM-195).
    with ti2(ti2_profile(safety=CUT)) as (core, microscope):
        with _off_from_set(core, 2, reads=1), caplog.at_level(logging.INFO):
            landed = microscope.require(ZStage).move_to_um(150.0)
        assert landed == 158.0
        assert _z_sets(core) == [
            "setPosition('ZDrive', 75.0)",
            "setPosition('ZDrive', 150.0)",
        ]
        assert _warnings(caplog) == [
            "`z: move_to 150.0 µm, segment 2 of 2 to 150.0 µm`: z ZDrive read 158.0 µm "
            "at its end, 8 µm from its target 150.0 µm, beyond 1 µm" + WARNING_TAIL
        ]


def test_a_move_sent_whole_off_its_target_warns_too(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # No max_z_segment_um: one move, one end read, and the wait ran out on it.
    core = ti2_core()
    core.make_landings_off("ZDrive", -OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with caplog.at_level(logging.WARNING):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert landed == 92.0
        assert _warnings(caplog) == [
            "`z: move_to 100.0 µm`: z ZDrive read 92.0 µm at its end, 8 µm from its "
            "target 100.0 µm, beyond 1 µm, and still 0.5 s later" + WARNING_TAIL
        ]


def test_a_move_by_warns_with_the_target_it_computed(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    core = ti2_core()
    core.setPosition("ZDrive", 40.0)
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(core=core) as (_, microscope):
        with caplog.at_level(logging.WARNING):
            landed = microscope.require(ZStage).move_by_um(20.0)
        assert landed == 68.0
        assert _warnings(caplog) == [
            "`z: move_by 20.0 µm to 60.0 µm`: z ZDrive read 68.0 µm at its end, 8 µm "
            "from its target 60.0 µm, beyond 1 µm" + WARNING_TAIL
        ]


# --- an intermediate segment ---------------------------------------------------------


def test_a_segment_that_ends_late_does_not_refuse(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    with ti2(ti2_profile(safety={**CUT, "z_landing_wait_s": 0.5})) as (
        core,
        microscope,
    ):
        with _off_from_set(core, 1, reads=2), caplog.at_level(logging.INFO):
            landed = microscope.require(ZStage).move_to_um(150.0)
        assert landed == 150.0
        assert _z_sets(core) == [
            "setPosition('ZDrive', 75.0)",
            "setPosition('ZDrive', 150.0)",
        ]
        assert _warnings(caplog) == []
        late = [m for m in _infos(caplog) if "s later" in m]
        assert late == [
            "`z: move_to 150.0 µm, segment 1 of 2 to 75.0 µm`: z ZDrive read 83.0 µm "
            "at its end and 75.0 µm, on its target, 0.02 s later ([safety] "
            "z_landing_wait_s)",
            "`z: move_to 150.0 µm, segment 2 of 2 to 150.0 µm`: z ZDrive read 158.0 µm "
            "at its end and 150.0 µm, on its target, 0.02 s later ([safety] "
            "z_landing_wait_s)",
        ]


def test_a_segment_that_never_lands_still_refuses_after_the_wait(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    with ti2(ti2_profile(safety={**CUT, "z_landing_wait_s": 0.5})) as (
        core,
        microscope,
    ):
        with (
            _off_from_set(core, 1, reads=None),
            caplog.at_level(logging.WARNING),
            pytest.raises(HardwareError) as refused,
        ):
            microscope.require(ZStage).move_to_um(150.0)
        # The next segment was never sent, and the refusal said it, not a WARNING.
        assert _z_sets(core) == ["setPosition('ZDrive', 75.0)"]
        assert _warnings(caplog) == []
    assert str(refused.value) == (
        "`z: move_to 150.0 µm`: segment 1 of 2 read 83.0 µm 0.5 s after its call had "
        "returned and z ZDrive read idle, 8 µm from its target 75.0 µm, beyond 1 µm; "
        "the stand may report a move as ended before it has, so segments cannot "
        "bound its moves ([safety] max_z_segment_um), and the rest of the move was "
        "not sent. Read the position before the next move, and report it: "
        "max_z_segment_um may have to go (m2 §11.12)"
    )
    assert stop_notes(refused.value) == (
        StopNote("z ZDrive", StopOutcome.rest_not_sent),
    )


def test_a_segment_that_never_lands_without_the_wait_refuses_as_before(
    clock: FakeClock,
) -> None:
    with (
        ti2(ti2_profile(safety=CUT)) as (core, microscope),
        _off_from_set(core, 1, reads=None),
        pytest.raises(HardwareError) as refused,
    ):
        microscope.require(ZStage).move_to_um(150.0)
    assert str(refused.value).startswith(
        "`z: move_to 150.0 µm`: segment 1 of 2 read 83.0 µm once its call had returned "
        "and z ZDrive read idle, 8 µm from its target 75.0 µm, beyond 1 µm;"
    )
    assert clock.sleeps == []


# --- the bound of the wait -----------------------------------------------------------


@pytest.mark.parametrize("wait_s", [0.3, 0.5, 0.7])
def test_the_wait_is_bounded_by_z_landing_wait_s(
    wait_s: float, clock: FakeClock
) -> None:
    # A drive that never lands holds the lock for the profile's wait and no longer.
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(wait_s)), core=core) as (_, microscope):
        with _counted_reads(core) as reads:
            microscope.require(ZStage).move_to_um(100.0)
        slept = sum(clock.sleeps)
        assert wait_s <= slept < wait_s + 2 * POLL_INTERVAL_S
        assert set(clock.sleeps) == {POLL_INTERVAL_S}
        assert len(reads) == len(clock.sleeps) + 1


def test_the_wait_reaches_the_executor_from_the_profile(clock: FakeClock) -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        assert microscope.profile.safety.z_landing_wait_s == 0.5
        microscope.require(ZStage).move_to_um(100.0)
        assert 0.5 <= sum(clock.sleeps) < 0.5 + 2 * POLL_INTERVAL_S


def test_safety_built_directly_carries_its_wait() -> None:
    assert Safety(max_jog_um=5000.0).z_landing_wait_s is None
    assert Safety(max_jog_um=5000.0, z_landing_wait_s=0.3).z_landing_wait_s == 0.3
    assert Safety(max_jog_um=5000.0, z_landing_wait_s=3).z_landing_wait_s == 3.0


@pytest.mark.parametrize(
    "wait_s",
    [True, 0.0, -1.0, math.inf, math.nan, MAX_Z_LANDING_WAIT_S + 0.001],
    ids=["true", "zero", "negative", "inf", "nan", "above-the-bound"],
)
def test_safety_refuses_a_wait_that_is_not_a_bounded_positive_number(
    wait_s: float,
) -> None:
    with pytest.raises(ValueError, match="z_landing_wait_s must be"):
        Safety(max_jog_um=5000.0, z_landing_wait_s=wait_s)


def test_safety_accepts_the_largest_wait() -> None:
    safety_at_the_bound = Safety(
        max_jog_um=5000.0, z_landing_wait_s=MAX_Z_LANDING_WAIT_S
    )
    assert safety_at_the_bound.z_landing_wait_s == 120.0


# --- a halt or a stop ends the wait --------------------------------------------------


def test_a_halt_during_the_wait_ends_it(clock: FakeClock) -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        reads: list[float] = []
        real = core.getPosition

        def halting(label: str | None = None) -> float:
            value = real(label)
            reads.append(value)
            if len(reads) == 2:
                microscope.stop()  # nothing here refuses it: the halt is the result
            return value

        core.getPosition = halting  # type: ignore[method-assign]
        try:
            with pytest.raises(MicroscopeHaltedError):
                microscope.require(ZStage).move_to_um(100.0)
        finally:
            del core.getPosition
            microscope.resume()
        # No read after the halt: one sleep more, then the check, then nothing.
        assert len(reads) == 2
        assert len(clock.sleeps) == 2


def test_a_stop_during_the_wait_ends_it_and_the_next_segment_is_not_sent(
    clock: FakeClock,
) -> None:
    core = ti2_core()
    core.stop_refused = {"ZDrive"}
    with ti2(ti2_profile(safety={**CUT, "z_landing_wait_s": 0.5}), core=core) as (
        _,
        microscope,
    ):
        z = microscope.require(ZStage)
        reads: list[float] = []
        real = core.getPosition

        def stopping(label: str | None = None) -> float:
            value = real(label)
            reads.append(value)
            if len(reads) == 2:
                with pytest.raises(StopRefusedError):
                    z.stop()
            return value

        with _off_from_set(core, 1, reads=None):
            core.getPosition = stopping  # type: ignore[method-assign]
            try:
                with pytest.raises(MotionStoppedError) as stopped:
                    z.move_to_um(150.0)
            finally:
                del core.getPosition
        assert _z_sets(core) == ["setPosition('ZDrive', 75.0)"]
        assert len(reads) == 2
    assert stopped.value.detail == (
        "segment 1 of 2: it was stopped while its end read was read again, 8 µm from "
        "its target; the profile cuts a move into segments of at most 100 µm "
        "([safety] max_z_segment_um), and the segments after it were not sent"
    )
    assert stop_notes(stopped.value) == (
        StopNote("z ZDrive", StopOutcome.rest_not_sent),
    )


def test_a_stop_during_the_wait_of_a_move_sent_whole_is_a_stop_too(
    clock: FakeClock,
) -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    core.stop_refused = {"ZDrive"}
    with ti2(
        ti2_profile(safety={"stop_refused_by": ["focus"], "z_landing_wait_s": 0.5}),
        core=core,
    ) as (_, microscope):
        z = microscope.require(ZStage)
        reads: list[float] = []
        real = core.getPosition

        def stopping(label: str | None = None) -> float:
            value = real(label)
            reads.append(value)
            if len(reads) == 3:
                with pytest.raises(StopRefusedError):
                    z.stop()
            return value

        core.getPosition = stopping  # type: ignore[method-assign]
        try:
            with pytest.raises(MotionStoppedError) as stopped:
                z.move_to_um(100.0)
        finally:
            del core.getPosition
        assert len(reads) == 3
    assert stopped.value.detail == (
        "it was stopped while its end read was read again, 8 µm from its target"
    )
    assert stop_notes(stopped.value) == ()


# --- what is not compared ------------------------------------------------------------


def test_a_dry_run_reads_nothing_after_the_move(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core, dry_run=True) as (
        _,
        microscope,
    ):
        with _counted_reads(core) as reads, caplog.at_level(logging.INFO):
            landed = microscope.require(ZStage).move_to_um(100.0)
        # The dry result is the target: nothing moved, nothing was compared.
        assert (landed, reads, clock.sleeps) == (100.0, [], [])
        assert _warnings(caplog) == []
        assert _z_sets(core) == []


def test_an_xy_move_carries_no_landing(clock: FakeClock) -> None:
    # XY landed within 0.1 µm at every read of sessions 1 to 8 (m2 §16 D1).
    with ti2(ti2_profile(safety=_wait(0.5))) as (core, microscope):
        core.setXYPosition("XYStage", 5.0, 5.0)
        core.log.clear()
        assert microscope.require(XYStage).move_to_um(100.0, 100.0).x_um == 100.0
        assert clock.sleeps == []


def test_a_step_with_no_landing_returns_its_readback_unchanged() -> None:
    assert (
        Step(log="x", send=lambda: None, readback=lambda: 1, dry_result=0).landing
        is None
    )
    assert Landing((1.0,), lambda z: (z,), None).say_off is True


# --- the autofocus relock ------------------------------------------------------------


def test_the_relock_gets_the_read_the_wait_ended_on(
    clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Under PFS the move runs inside the interlock's compound (m2 §3.4): the relock
    # is told where Z is, and where it is is the read on target, not the first.
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=2)
    core.autofocus_lockable = True
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        core.enableContinuousFocus(True)
        relocks: list[object] = []
        real = mm.MMAutofocus.relock

        def recording(self: mm.MMAutofocus, reason: str, *, z_um: float | None) -> None:
            relocks.append(z_um)
            real(self, reason, z_um=z_um)

        monkeypatch.setattr(mm.MMAutofocus, "relock", recording)
        landed = microscope.require(ZStage).move_to_um(100.0)
        assert (landed, relocks) == (100.0, [100.0])
        assert clock.sleeps[:2] == [POLL_INTERVAL_S] * 2


# --- a failing read ------------------------------------------------------------------


def test_a_read_that_fails_during_the_wait_is_the_moves_error_and_sends_no_stop(
    clock: FakeClock,
) -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        real = core.getPosition
        reads: list[float] = []

        def failing(label: str | None = None) -> float:
            reads.append(0.0)
            if len(reads) == 2:
                raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.getPosition = failing  # type: ignore[method-assign]
        try:
            with pytest.raises(HardwareError, match="no answer"):
                microscope.require(ZStage).move_to_um(100.0)
        finally:
            del core.getPosition
        # The move had ended (the drive read idle): nothing to give up on.
        assert not any(line.startswith("stop") for line in core.log)
