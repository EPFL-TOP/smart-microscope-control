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
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest
from test_mm_channels import FakeClock, Thread, ti2, ti2_core, ti2_profile

import smc.hardware.backends.mm as mm
import smc.hardware.safety as safety
from smc.hardware.capabilities import XYStage, ZStage
from smc.hardware.errors import (
    HardwareError,
    MicroscopeHaltedError,
    MotionInProgressError,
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
#: The detail of a stop requested on a drive the profile declares to refuse it.
STOP_DECLARED = (
    "a stop was requested during the move, but the profile declares that it refuses "
    "its stop ([safety] stop_refused_by), so it may have run to its target"
)


@contextmanager
def _end_reads(core: FakeCore, offsets_um: list[float]) -> Iterator[None]:
    """After a set of ``ZDrive``, its next reads lie ``offsets_um`` off the target, one each.

    ``make_landings_off`` has one offset for every read; a drive that comes
    closer by degrees, or answers no number, needs one per read. After the list
    the reads are the stored position's own (on target); a drive that never
    lands ends its list with the offset it stays at.
    """
    real_set, real_get = core.setPosition, core.getPosition
    owed: list[float] = []

    def set_position(label: str, z_um: float) -> None:
        real_set(label, z_um)
        owed[:] = offsets_um

    def get_position(label: str | None = None) -> float:
        value = real_get(label)
        return value + owed.pop(0) if owed else value

    core.setPosition = set_position  # type: ignore[method-assign]
    core.getPosition = get_position  # type: ignore[method-assign]
    try:
        yield
    finally:
        del core.setPosition, core.getPosition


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


@pytest.mark.parametrize(
    ("offset_um", "read", "distance"),
    [(1.5, "101.5", "1.5"), (-3.0, "97.0", "3"), (4.9, "104.9", "4.9")],
)
def test_an_end_read_between_1_and_8_um_off_is_off_too(
    offset_um: float,
    read: str,
    distance: str,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The bound is the layer's 1 µm tolerance, not "about the 8 µm of session 8".
    core = ti2_core()
    core.make_landings_off("ZDrive", offset_um, reads=None)
    with ti2(core=core) as (_, microscope):
        with caplog.at_level(logging.WARNING):
            microscope.require(ZStage).move_to_um(100.0)
        assert _warnings(caplog) == [
            f"`z: move_to 100.0 µm`: z ZDrive read {read} µm at its end, {distance} µm "
            "from its target 100.0 µm, beyond 1 µm" + WARNING_TAIL
        ]


def test_a_read_that_comes_closer_but_is_still_off_does_not_end_the_wait(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # 8 µm off, then 3 µm off, then on target: the 3 µm read is not on target.
    core = ti2_core()
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with _end_reads(core, [8.0, 3.0, 0.0]), caplog.at_level(logging.INFO):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert landed == 100.0
        assert clock.sleeps == [POLL_INTERVAL_S] * 2
        assert _infos(caplog)[-1] == (
            "`z: move_to 100.0 µm`: z ZDrive read 108.0 µm at its end and 100.0 µm, "
            "on its target, 0.02 s later ([safety] z_landing_wait_s)"
        )
        assert _warnings(caplog) == []


def test_a_wait_that_runs_out_returns_the_last_read_and_warns_with_it(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # 8, 5, then 3 µm off to the end of the wait: the read returned, and the one the
    # WARNING names, is the last, which is the nearest to the target.
    core = ti2_core()
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        offsets = [8.0, 5.0] + [3.0] * 500
        with _end_reads(core, offsets), caplog.at_level(logging.WARNING):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert landed == 103.0
        assert _warnings(caplog) == [
            "`z: move_to 100.0 µm`: z ZDrive read 103.0 µm at its end, 3 µm from its "
            "target 100.0 µm, beyond 1 µm, and still 0.5 s later" + WARNING_TAIL
        ]


def test_an_end_read_that_is_no_number_is_off_and_warned(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # nan compares false against every bound (FM-104): never "on target".
    core = ti2_core()
    with ti2(core=core) as (_, microscope):
        with _end_reads(core, [math.nan]), caplog.at_level(logging.WARNING):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert math.isnan(landed)
        assert clock.sleeps == []
        assert _warnings(caplog) == [
            "`z: move_to 100.0 µm`: z ZDrive read nan µm at its end, nan µm from its "
            "target 100.0 µm, beyond 1 µm" + WARNING_TAIL
        ]


def test_a_drive_that_reads_no_number_all_through_the_wait_is_waited_for_and_warned(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    core = ti2_core()
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with _end_reads(core, [math.nan] * 500), caplog.at_level(logging.WARNING):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert math.isnan(landed)
        assert 0.5 <= sum(clock.sleeps) < 0.5 + 2 * POLL_INTERVAL_S
        assert _warnings(caplog) == [
            "`z: move_to 100.0 µm`: z ZDrive read nan µm at its end, nan µm from its "
            "target 100.0 µm, beyond 1 µm, and still 0.5 s later" + WARNING_TAIL
        ]


def test_a_late_landing_is_never_logged_as_no_time_on_a_coarse_clock(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Windows' monotonic ticks every 15.625 ms below Python 3.13: the one poll of
    # 10 ms that the read again took can measure as 0.00 s (FM-197).
    coarse = FakeClock(tick_s=0.015625)
    monkeypatch.setattr(safety, "time", coarse)
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=1)
    with ti2(ti2_profile(safety=_wait(2.0)), core=core) as (_, microscope):
        with caplog.at_level(logging.INFO):
            assert microscope.require(ZStage).move_to_um(100.0) == 100.0
        assert coarse.sleeps == [POLL_INTERVAL_S]
        assert _infos(caplog)[-1] == (
            "`z: move_to 100.0 µm`: z ZDrive read 108.0 µm at its end and 100.0 µm, "
            "on its target, 0.01 s later ([safety] z_landing_wait_s)"
        )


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
        # The wait's "waiting for" went with it (m2 §16.7 D13).
        assert microscope._executor.moving() == ()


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
    # The profile declares that the drive refuses its stop, so the text never says
    # it was stopped (FM-117).
    assert stopped.value.detail == (
        f"segment 1 of 2: {STOP_DECLARED}; its end read, read again, lay 8 µm from "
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
        f"{STOP_DECLARED}; its end read, read again, lay 8 µm from its target"
    )
    assert stop_notes(stopped.value) == ()


def test_a_stop_the_drive_accepts_during_the_wait_says_it_was_stopped(
    clock: FakeClock,
) -> None:
    # No refusal declared: the stop reached the drive, and the text says so.
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        z = microscope.require(ZStage)
        reads: list[float] = []
        real = core.getPosition

        def stopping(label: str | None = None) -> float:
            value = real(label)
            reads.append(value)
            if len(reads) == 3:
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
    assert microscope._executor.moving() == ()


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


def test_an_xy_move_carries_no_landing(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # XY landed within 0.1 µm at every read of sessions 1 to 8 (m2 §16 D1): the
    # landing is Z's. An XY read 8 µm off is read once, not waited for, not warned.
    with ti2(ti2_profile(safety=_wait(0.5))) as (core, microscope):
        core.setXYPosition("XYStage", 5.0, 5.0)
        core.log.clear()
        real = core.getXPosition

        def off_in_x(label: str) -> float:
            return real(label) + OFF_UM

        core.getXPosition = off_in_x  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.WARNING):
                moved = microscope.require(XYStage).move_to_um(100.0, 100.0)
        finally:
            del core.getXPosition
        assert moved.x_um == 108.0
        assert clock.sleeps == []
        assert _warnings(caplog) == []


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


#: What a read that raises ``RuntimeError("ZDrive: no answer")`` is once the core's
#: wrapper has named the role (``as_hardware_errors``): the cause the lines carry.
NO_ANSWER = (
    "focus: getPosition('ZDrive') failed (ZDrive: no answer); check the device: "
    "power, cable, another program holding it"
)


@contextmanager
def _failing_from_read(
    core: FakeCore, n: int, error: BaseException
) -> Iterator[list[float]]:
    """From the ``n``-th read of ``ZDrive`` after its next set, every read raises ``error``.

    The read before the set (a plan's, a guard's) is not counted: read 1 is the
    move's end read, read 2 the first read again. It may be nested in another
    hook of ``setPosition`` and ``getPosition``: each is put back as it was, an
    instance attribute or the class's method, never both ``del``ed twice and never
    left as a bound method of the core that holds the core (FM-92).
    """
    was_set, was_get = vars(core).get("setPosition"), vars(core).get("getPosition")
    real_set, real_get = core.setPosition, core.getPosition
    reads: list[float] = []
    armed = [False]

    def set_position(label: str, z_um: float) -> None:
        real_set(label, z_um)
        armed[0] = True

    def get_position(label: str | None = None) -> float:
        if armed[0]:
            reads.append(0.0)
            if len(reads) >= n:
                raise error
        return real_get(label)

    core.setPosition = set_position  # type: ignore[method-assign]
    core.getPosition = get_position  # type: ignore[method-assign]
    try:
        yield reads
    finally:
        for name, before in (("setPosition", was_set), ("getPosition", was_get)):
            if before is None:
                delattr(core, name)
            else:
                setattr(core, name, before)


def test_a_read_that_fails_during_the_wait_returns_the_last_read_and_sends_no_stop(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # The move had ended and its end read, 8 µm off, was in hand: a failure of the
    # read again is not the move's error (m2 §16.7 D12). The first read stands, the
    # WARNING says that the read again failed and why.
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with (
            _failing_from_read(core, 2, RuntimeError("ZDrive: no answer")) as reads,
            caplog.at_level(logging.WARNING),
        ):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert landed == 108.0
        assert len(reads) == 2  # the wait read no further
        assert clock.sleeps == [POLL_INTERVAL_S]
        assert _warnings(caplog) == [
            "`z: move_to 100.0 µm`: z ZDrive read 108.0 µm at its end, 8 µm from its "
            f"target 100.0 µm, beyond 1 µm, and a read again 0.01 s later failed "
            f"({NO_ANSWER})" + WARNING_TAIL
        ]
        # The move had ended (the drive read idle): nothing to give up on.
        assert not any(line.startswith("stop") for line in core.log)
        assert microscope._executor.moving() == ()


def test_a_read_that_fails_after_a_read_again_returns_that_read(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # 8 µm off, then 4 µm off, then a read that fails: the last read that worked is
    # returned and named, not the first (D12).
    core = ti2_core()
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with (
            _end_reads(core, [8.0, 4.0]),
            _failing_from_read(core, 3, RuntimeError("ZDrive: no answer")),
            caplog.at_level(logging.WARNING),
        ):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert landed == 104.0
        assert _warnings(caplog) == [
            "`z: move_to 100.0 µm`: z ZDrive read 104.0 µm at its end, 4 µm from its "
            f"target 100.0 µm, beyond 1 µm, and a read again 0.02 s later failed "
            f"({NO_ANSWER})" + WARNING_TAIL
        ]
        assert not any(line.startswith("stop") for line in core.log)


def test_a_read_that_fails_during_the_wait_still_relocks_the_autofocus(
    clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Under PFS the move runs inside the interlock's compound (m2 §3.4): a failed
    # move never relocks, and a failed read again used to be one. The relock is told
    # the read that worked, the first one here (D12).
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    core.autofocus_lockable = True
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        core.enableContinuousFocus(True)
        relocks: list[object] = []
        real = mm.MMAutofocus.relock

        def recording(self: mm.MMAutofocus, reason: str, *, z_um: float | None) -> None:
            relocks.append(z_um)
            real(self, reason, z_um=z_um)

        monkeypatch.setattr(mm.MMAutofocus, "relock", recording)
        with _failing_from_read(core, 2, RuntimeError("ZDrive: no answer")):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert (landed, relocks) == (108.0, [108.0])


def test_a_segment_whose_read_again_fails_warns_and_refuses_as_before(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # An intermediate segment's own check refuses (§11.12 D5) on the read the wait
    # ended on: the WARNING says why the wait ended, and the next segment is never sent.
    with ti2(ti2_profile(safety={**CUT, "z_landing_wait_s": 0.5})) as (
        core,
        microscope,
    ):
        with (
            _off_from_set(core, 1, reads=None),
            _failing_from_read(core, 2, RuntimeError("ZDrive: no answer")),
            caplog.at_level(logging.WARNING),
            pytest.raises(HardwareError) as refused,
        ):
            microscope.require(ZStage).move_to_um(150.0)
        assert _z_sets(core) == ["setPosition('ZDrive', 75.0)"]
        assert _warnings(caplog) == [
            "`z: move_to 150.0 µm, segment 1 of 2 to 75.0 µm`: z ZDrive: a read again "
            f"of its end 0.01 s later failed ({NO_ANSWER})"
        ]
    assert str(refused.value).startswith(
        "`z: move_to 150.0 µm`: segment 1 of 2 read 83.0 µm "
    )
    assert "the rest of the move was not sent" in str(refused.value)


def test_a_first_end_read_that_fails_is_still_the_moves_error(
    clock: FakeClock,
) -> None:
    # There is no read to return: the move's own error, as before, and no stop (the
    # drive read idle).
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with (
            _failing_from_read(core, 1, RuntimeError("ZDrive: no answer")),
            pytest.raises(HardwareError, match="no answer"),
        ):
            microscope.require(ZStage).move_to_um(100.0)
        assert clock.sleeps == []
        assert not any(line.startswith("stop") for line in core.log)


def test_a_ctrl_c_during_a_read_again_passes_unchanged(clock: FakeClock) -> None:
    # Only an Exception ends the wait with the last read: an interrupt is not a failed
    # read, and the wait's "waiting for" is cleared as it passes (D13).
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with (
            _failing_from_read(core, 2, KeyboardInterrupt()),
            pytest.raises(KeyboardInterrupt),
        ):
            microscope.require(ZStage).move_to_um(100.0)
        assert not any(line.startswith("stop") for line in core.log)
        assert microscope._executor.moving() == ()


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (ValueError("garbled"), "garbled"),
        (OSError("pipe"), "pipe"),
        (ValueError(), "ValueError"),
    ],
    ids=["value-error", "os-error", "empty-text"],
)
def test_a_read_that_fails_with_any_exception_returns_the_last_read(
    clock: FakeClock, caplog: pytest.LogCaptureFixture, error: Exception, cause: str
) -> None:
    # The core's translator turns what a read raises into a HardwareError for the
    # errors it knows and passes the others untouched: the wait ends at an
    # ``Exception``, not at a ``HardwareError``, and an exception with no text is
    # named by its type (FM-98).
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with (
            _failing_from_read(core, 2, error),
            caplog.at_level(logging.WARNING),
        ):
            landed = microscope.require(ZStage).move_to_um(100.0)
        assert landed == 108.0
        assert _warnings(caplog) == [
            "`z: move_to 100.0 µm`: z ZDrive read 108.0 µm at its end, 8 µm from its "
            f"target 100.0 µm, beyond 1 µm, and a read again 0.01 s later failed "
            f"({cause})" + WARNING_TAIL
        ]
        assert not any(line.startswith("stop") for line in core.log)


def test_a_failed_read_again_is_never_logged_as_no_time_on_a_coarse_clock(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Windows' monotonic ticks every 15.625 ms below Python 3.13: the poll of 10 ms
    # before the read that failed can measure as 0.00 s (FM-197).
    monkeypatch.setattr(safety, "time", FakeClock(tick_s=0.015625))
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(2.0)), core=core) as (_, microscope):
        with (
            _failing_from_read(core, 2, RuntimeError("ZDrive: no answer")),
            caplog.at_level(logging.WARNING),
        ):
            microscope.require(ZStage).move_to_um(100.0)
        (warning,) = _warnings(caplog)
        assert ", and a read again 0.01 s later failed (" in warning


@contextmanager
def _stopping_in_a_failing_read(
    core: FakeCore, stop: Callable[[], None]
) -> Iterator[None]:
    """The first read again of ``ZDrive`` after its next set presses ``stop``, then raises.

    A drive that blocks for seconds on a read and fails, while the operator
    presses STOP: the stop comes during the read, after the loop's own check.
    """
    was_set, was_get = vars(core).get("setPosition"), vars(core).get("getPosition")
    real_set, real_get = core.setPosition, core.getPosition
    reads: list[float] = []
    armed = [False]

    def set_position(label: str, z_um: float) -> None:
        real_set(label, z_um)
        armed[0] = True

    def get_position(label: str | None = None) -> float:
        if armed[0]:
            reads.append(0.0)
            if len(reads) == 2:
                stop()
                raise RuntimeError("ZDrive: no answer")
        return real_get(label)

    core.setPosition = set_position  # type: ignore[method-assign]
    core.getPosition = get_position  # type: ignore[method-assign]
    try:
        yield
    finally:
        for name, before in (("setPosition", was_set), ("getPosition", was_get)):
            if before is None:
                delattr(core, name)
            else:
                setattr(core, name, before)


def test_a_stop_pressed_during_a_read_again_that_fails_still_ends_the_move_as_stopped(
    clock: FakeClock,
) -> None:
    # The wait's own check of the stop runs before each read, so a stop that came
    # during a read that then failed was lost: the move returned the first read as
    # if nobody had pressed STOP, and a scan went on to its next step (FM-64).
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        z = microscope.require(ZStage)
        with (
            _stopping_in_a_failing_read(core, z.stop),
            pytest.raises(MotionStoppedError) as stopped,
        ):
            z.move_to_um(100.0)
        assert stopped.value.detail == (
            "it was stopped while its end read was read again, 8 µm from its target"
        )
        assert microscope._executor.moving() == ()


def test_a_halt_during_a_read_again_that_fails_still_ends_the_move_as_halted(
    clock: FakeClock,
) -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        with (
            _stopping_in_a_failing_read(core, microscope.stop),
            pytest.raises(MicroscopeHaltedError),
        ):
            microscope.require(ZStage).move_to_um(100.0)
        microscope.resume()
        assert microscope._executor.moving() == ()


# --- the wait refuses a contender at once (m2 §16.7 D13) ------------------------------


def test_another_threads_move_is_refused_at_once_during_the_landing_wait(
    clock: FakeClock,
) -> None:
    # The wait runs under the lock for up to 120 s: a caller behind it used to wait
    # for the lock and be told that the driver may be hung, and ``moving()`` read ()
    # (measured on main, 2026-12-09). It is refused at once, naming the motion.
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        real = core.getPosition
        reads: list[float] = []
        seen: dict[str, object] = {}

        def contended(label: str | None = None) -> float:
            reads.append(0.0)
            if len(reads) == 2:  # the first read again
                contender = Thread(
                    lambda: microscope.require(XYStage).move_by_um(1.0, 0.0)
                )
                contender.join()  # fails after 5 s, not a hang, on main
                seen["error"] = contender.error
                seen["moving"] = microscope._executor.moving()
            return real(label)

        core.getPosition = contended  # type: ignore[method-assign]
        try:
            microscope.require(ZStage).move_to_um(100.0)
        finally:
            del core.getPosition
        error = seen["error"]
        assert isinstance(error, MotionInProgressError)
        assert error.moving == ("z ZDrive",)
        assert error.detail == "`z: move_to 100.0 µm` is waiting for it"
        assert seen["moving"] == ("z ZDrive",)
        assert not any(line.startswith("setXYPosition") for line in core.log)
        # The wait is over: nothing is waited for, and the next caller is not refused.
        assert microscope._executor.moving() == ()
        microscope.require(XYStage).move_by_um(1.0, 0.0)


def test_nothing_is_waited_for_when_the_warning_of_a_wait_that_ran_out_is_logged(
    clock: FakeClock,
) -> None:
    # The line can block on a console (FM-62): from the end of the wait the holder is
    # an ordinary one, whom a caller waits behind rather than is refused by (D13).
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=None)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        seen: list[tuple[str, ...]] = []

        class Probe(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                if record.levelno >= logging.WARNING:
                    seen.append(microscope._executor.moving())

        probe = Probe()
        logger = logging.getLogger(LOGGER)
        logger.addHandler(probe)
        try:
            microscope.require(ZStage).move_to_um(100.0)
        finally:
            logger.removeHandler(probe)
        assert seen == [()]


def test_nothing_is_waited_for_when_the_info_of_a_late_landing_is_logged(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # The same for the line of a landing that came late: it is written after the wait.
    core = ti2_core()
    core.make_landings_off("ZDrive", OFF_UM, reads=2)
    with ti2(ti2_profile(safety=_wait(0.5)), core=core) as (_, microscope):
        seen: list[tuple[str, ...]] = []

        class Probe(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                if "on its target" in record.getMessage():
                    seen.append(microscope._executor.moving())

        probe = Probe()
        logger = logging.getLogger(LOGGER)
        logger.addHandler(probe)
        try:
            with caplog.at_level(logging.INFO, logger=LOGGER):
                microscope.require(ZStage).move_to_um(100.0)
        finally:
            logger.removeHandler(probe)
        assert seen == [()]
