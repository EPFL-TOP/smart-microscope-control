"""Engaging an autofocus that drives Z to its offset's plane, on the Ti2-E's layout (m2 §12, #205).

Run 1 of session 1 (#208): PFS engaged at a stale offset read locked at
once, then drove Z +235 µm, past the 4350 µm soft limit, in under 100 ms.
The fake reproduces it with ``autofocus_target_um`` and
``autofocus_drive_after_reads`` (m2 §12.7). Unless a test says otherwise:
``z_soft_limits_um = [10, 4350]``, Z at 4269.44 µm (the dish at 10x),
``max_engage_excursion_um = 50``, ``settle_s = 0.05``, objective ``10x``,
``lock_timeout_s = LOCK_TIMEOUT_S``. "Declared" is
``[autofocus] engage_drives_z_to_offset = true``.

A test whose point is that something happens *inside* the settle window
widens the window, so that a slow poll (Windows sleeps in 15.6 ms steps)
cannot let the window end first. A test that expects the lock to come waits
under a deadline of ``LOCK_TIMEOUT_S``, since a runner can be late by 0.15 s
(measured, #275); a test whose point is the deadline passes
``lock_timeout_s=LOCK_S``, and one that also needs a poll before it runs on
a clock it owns. Threads meet on events (FM-44); messages are compared whole
(FM-45).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from pymmcore_plus import DeviceType
from test_mm_autofocus import (
    JOIN_S,
    LOCK_S,
    OFF,
    ON,
    Stand,
    _profile,
    _Thread,
    _ti2,
    _ti2_core,
)

import smc.hardware.backends.mm as mm
import smc.hardware.safety as safety
from log_lines import said
from smc.drive import DriveResult, set_autofocus_offset
from smc.hardware.capabilities import ObjectiveTurret, XYStage
from smc.hardware.errors import (
    AutofocusExcursionError,
    AutofocusLostError,
    DeviceTimeoutError,
    HardwareError,
    MotionInProgressError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.hardware.profile import Profile
from smc.hardware.safety import Safety
from smc.testing import FakeCore, FakeDevice, FakeProperty

Z0 = 4269.44
TEN_X = 1  # the Nosepiece position of "10x"
SEEN_OFFSET = 7927.0  # run 2's offset, set on the sample (#208)
STALE_OFFSET = 9370.0  # run 1's, left from an earlier use
LIMITS = {"z_soft_limits_um": (10.0, 4350.0), "max_engage_excursion_um": 50.0}
UNSEEN = (
    "autofocus PFS: not engaged: on this stand engaging drives Z to the plane the "
    "offset names ([autofocus] engage_drives_z_to_offset, m2 §12), and offset "
    "{offset}{unit} has not been seen locked with objective {objective!r} since the "
    "stand was opened (seen: {seen}); each smc command and each Connect of the page "
    "opens the stand anew, so a lock read by another one does not count{switched}. "
    "{advice}"
)
# The advice of m2 §12.10.5: it never names the stand's button (#331).
NO_FIRST_LOCK = (
    "A first lock from below (m2 §12.10) needs {missing}, which this stand does not "
    "have; until then smc engages only at an offset it has read locked"
)
# What _guarded's profile lacks: it has a focus drive and E.
LACKS = "[safety] autofocus_offset_soft_limits and [safety] z_away_from_sample"
FROM_BELOW = (
    "Lock it from below (m2 §12.10): with PFS off, focus on the sample by eye, set "
    "the offset to its floor (5000 PFSOffset units), engage, then turn the knob with "
    "PFS on until the sample is sharp; smc then reads the lock"
)
SWITCHED = "; it was on and searching, so it was switched off"
OUTSIDE = "outside the soft limits [10, 4350] µm"
BEYOND = "more than [safety] max_engage_excursion_um (50 µm) beyond where it started"
# A deadline a stalled runner cannot reach, as the settle-window tests' 2-3 s (#275).
LOCK_TIMEOUT_S = 3.0


def _unseen(
    offset: float = STALE_OFFSET,
    objective: str = "10x",
    seen: str = "none",
    switched: str = "",
    advice: str = NO_FIRST_LOCK.format(missing=LACKS),
    unit: str = "",
) -> str:
    return UNSEEN.format(
        offset=f"{offset:g}",
        unit=unit,
        objective=objective,
        seen=seen,
        switched=switched,
        advice=advice,
    )


def _guarded(*, declared: bool = False, **autofocus: Any) -> Profile:
    return _profile(
        autofocus={
            "settle_s": 0.05,
            "settle_tolerance_um": 0.5,
            "engage_drives_z_to_offset": declared,
            "lock_timeout_s": LOCK_TIMEOUT_S,
            **autofocus,
        },
        safety=LIMITS,
    )


@contextmanager
def _stand(
    profile: Profile | None = None,
    *,
    offset: float = SEEN_OFFSET,
    z_um: float = Z0,
    dry_run: bool = False,
    core: FakeCore | None = None,
) -> Iterator[Stand]:
    """The Ti2-E fake at ``z_um``, ``offset`` and 10x, PFS off; the log cleared."""
    fake = core or _ti2_core()
    fake.setPosition("ZDrive", z_um)
    fake.setPosition("PFSOffset", offset)
    fake.setState("Nosepiece", TEN_X)
    with _ti2(profile or _guarded(), dry_run=dry_run, core=fake) as stand:
        yield stand


def _see(stand: Stand) -> None:
    """The operator's lock at the stand, read by ``is_locked()``, then PFS off."""
    stand.engage_directly()
    assert stand.af.is_locked() is True
    stand.af.disengage()
    stand.core.log.clear()


def _jumps_to(stand: Stand, target_um: float, *, after_reads: int = 0) -> None:
    stand.core.autofocus_target_um = lambda: target_um
    stand.core.autofocus_drive_after_reads = after_reads


# --- D1: only at a seen offset, on a declared stand ---------------------------


def test_an_unseen_offset_is_refused_with_nothing_sent() -> None:
    with _stand(_guarded(declared=True), offset=STALE_OFFSET) as stand:
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen()
        assert refused.value.how_to_force == ""
        assert stand.core.log == []
        assert stand.core.getPosition("ZDrive") == Z0


def test_the_operators_lock_read_by_is_locked_makes_its_offset_seen() -> None:
    with _stand(_guarded(declared=True)) as stand:
        _see(stand)
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_a_seen_offset_with_another_objective_in_place_is_refused() -> None:
    with _stand(_guarded(declared=True)) as stand:
        _see(stand)
        stand.core.setState("Nosepiece", 2)  # 40x, turned at the stand
        stand.core.log.clear()
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen(SEEN_OFFSET, objective="40x")
        assert stand.core.log == []


def test_an_unseen_offset_while_searching_is_switched_off_then_refused() -> None:
    with _stand(_guarded(declared=True), offset=STALE_OFFSET) as stand:
        stand.engage_directly(lockable=False)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen(switched=SWITCHED)
        assert stand.core.log == [OFF]
        assert stand.af.is_engaged() is False


def test_an_offset_moved_with_pfs_off_is_unseen_until_put_back() -> None:
    with _stand(_guarded(declared=True)) as stand:
        _see(stand)
        stand.core.setPosition("PFSOffset", 7937.0)
        stand.core.log.clear()
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen(7937.0, seen="7927")
        stand.core.setPosition("PFSOffset", SEEN_OFFSET)
        stand.core.log.clear()
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_an_undeclared_stand_engages_an_unseen_offset_as_before() -> None:
    with _stand(offset=STALE_OFFSET) as stand:
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_dry_run_engage_at_an_unseen_offset_is_refused_too() -> None:
    with _stand(_guarded(declared=True), offset=STALE_OFFSET, dry_run=True) as stand:
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen()
        assert stand.core.log == []


def test_the_relock_at_an_unseen_offset_raises_autofocus_lost_error_with_pfs_off() -> (
    None
):
    with _stand(_guarded(declared=True), offset=STALE_OFFSET) as stand:
        stand.engage_directly(lockable=False)
        with pytest.raises(AutofocusLostError) as lost:
            stand.z.move_to_um(4260.0)
        reason = _unseen().removeprefix("autofocus PFS: not engaged: ")
        assert str(lost.value) == (
            f"z: moved to 4260.00 µm, but autofocus PFS was not engaged again: "
            f"{reason}; it is off, or move Z with keep_autofocus=False"
        )
        assert lost.value.z_um == 4260.0
        assert stand.core.log == [OFF, "setPosition('ZDrive', 4260.0)"]
        assert stand.af.is_engaged() is False


def test_a_z_move_under_the_operators_lock_relocks_without_a_prior_read() -> None:
    # suspend() reads the lock before the move ends it (m2 §12.4). No band:
    # with one, suspend() would read the lock for z_held anyway.
    profile = _profile(
        autofocus={
            "engage_drives_z_to_offset": True,
            "lock_timeout_s": LOCK_TIMEOUT_S,
        },
        safety={"z_soft_limits_um": (10.0, 4350.0)},
    )
    with _stand(profile) as stand:
        stand.engage_directly()
        assert stand.z.move_to_um(4260.0) == 4260.0
        assert stand.core.log == [OFF, "setPosition('ZDrive', 4260.0)", ON]
        assert stand.af.is_locked() is True


# --- D2: the Z guard -----------------------------------------------------------


def test_z_outside_the_soft_limits_before_the_switch_on_refuses_with_nothing_sent() -> (
    None
):
    with _stand(z_um=4400.0) as stand:
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == (
            "autofocus PFS: not engaged: Z is at 4400.00 µm, outside the soft limits "
            "[10, 4350] µm"
        )
        assert refused.value.how_to_force == ""
        assert stand.core.log == []


def _excursion(z_start: float, z_um: float, why: str, *, declared: bool) -> str:
    again = (
        "; on this stand, lock PFS on the sample at the stand before engaging again"
        if declared
        else ""
    )
    return (
        f"autofocus PFS: Z went from {z_start:.2f} µm to {z_um:.2f} µm while it "
        f"engaged, {why}; it was switched off. The guard reads Z every 10 ms: it "
        f"stops PFS once a jump is read, it does not prevent one. Check the sample "
        f"and the objective{again}"
    )


def test_the_jump_of_run_1_trips_the_guard_inside_the_settle_window(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Locked read True three times, then Z at 4504.76 µm: without the window,
    # the first locked read would have ended the wait (the control below).
    profile = _guarded(settle_s=0.5, lock_timeout_s=2.0)
    with _stand(profile, offset=STALE_OFFSET) as stand:
        _jumps_to(stand, 4504.76, after_reads=3)
        with (
            caplog.at_level(logging.WARNING),
            pytest.raises(AutofocusExcursionError) as jumped,
        ):
            stand.af.engage()
        assert str(jumped.value) == _excursion(Z0, 4504.76, OUTSIDE, declared=False)
        assert (jumped.value.z_start_um, jumped.value.z_um) == (Z0, 4504.76)
        assert stand.core.log == [ON, OFF]
        assert stand.af.is_engaged() is False
        assert (
            "autofocus PFS: switched off: Z left its bound while it engaged "
            "(4504.76 µm)"
        ) in caplog.messages
        # Given up and switched off: nothing stays registered as moving.
        assert stand.microscope.state().moving == ()


def test_an_engage_at_a_seen_offset_is_guarded_by_the_z_soft_limits() -> None:
    # 40 µm up: inside the band (50 µm), past the soft limit (4350 µm).
    with _stand(_guarded(declared=True), z_um=4330.0) as stand:
        _see(stand)
        _jumps_to(stand, 4370.0)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == _excursion(4330.0, 4370.0, OUTSIDE, declared=True)
        assert stand.core.log == [ON, OFF]


def test_a_tripped_guard_forgets_the_offset_so_the_next_engage_is_refused() -> None:
    with _stand(_guarded(declared=True)) as stand:
        _see(stand)
        # Out of the band, inside the soft limits: the next engage meets the
        # seen-offset check, not the limits.
        _jumps_to(stand, Z0 + 60.0)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == _excursion(Z0, Z0 + 60.0, BEYOND, declared=True)
        assert stand.core.log == [ON, OFF]
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen(SEEN_OFFSET)
        assert stand.core.log == [ON, OFF]


def _relock_drives_to(stand: Stand, target_um: float) -> None:
    """PFS holds Z where it is until the relock's switch-on, then drives it to ``target_um``."""
    held = stand.core.getPosition("ZDrive")
    log = stand.core.log
    stand.core.autofocus_target_um = lambda: target_um if ON in log else held


def test_a_relock_back_to_where_pfs_held_is_inside_the_band() -> None:
    # The band holds where PFS held Z before the move: without it, it would be
    # [4139.44, 4239.44] around the landing, and the way back would trip it.
    with _stand() as stand:
        stand.engage_directly()
        _relock_drives_to(stand, Z0)
        assert stand.z.move_to_um(Z0 - 80.0) == Z0 - 80.0
        assert stand.core.log == [OFF, f"setPosition('ZDrive', {Z0 - 80.0})", ON]
        assert stand.z.position_um() == Z0
        assert stand.af.is_locked() is True


def test_a_relock_back_down_to_where_pfs_held_is_inside_the_band() -> None:
    # The mirror of the test above: Z moved up, so where PFS held is the
    # band's lower side.
    with _stand() as stand:
        stand.engage_directly()
        _relock_drives_to(stand, Z0)
        assert stand.z.move_to_um(Z0 + 70.0) == Z0 + 70.0
        assert stand.core.log == [OFF, f"setPosition('ZDrive', {Z0 + 70.0})", ON]
        assert stand.z.position_um() == Z0


def test_a_relock_on_a_declared_stand_back_to_where_pfs_held_is_inside_the_band() -> (
    None
):
    # The Ti2-E's case: the guard of a seen offset is built at its own return in the
    # engage check (#349), and it must take where PFS held Z too (adversarial review
    # of #349: a `None` there survived the suite).
    with _stand(_guarded(declared=True)) as stand:
        _see(stand)
        stand.engage_directly()
        _relock_drives_to(stand, Z0)
        assert stand.z.move_to_um(Z0 - 80.0) == Z0 - 80.0
        assert stand.core.log == [OFF, f"setPosition('ZDrive', {Z0 - 80.0})", ON]
        assert stand.z.position_um() == Z0
        assert stand.af.is_locked() is True


def test_a_relock_that_overshoots_where_pfs_held_trips_the_guard() -> None:
    with _stand() as stand:
        stand.engage_directly()
        _relock_drives_to(stand, Z0 + 60.0)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.z.move_to_um(Z0 - 80.0)
        assert str(jumped.value) == _excursion(
            Z0 - 80.0, Z0 + 60.0, BEYOND, declared=False
        )
        assert stand.core.log == [OFF, f"setPosition('ZDrive', {Z0 - 80.0})", ON, OFF]
        assert stand.af.is_engaged() is False


def test_a_z_read_that_fails_during_the_engage_switches_off_and_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _stand() as stand:
        core = stand.core
        read = core.getPosition

        def unreadable_once_on(label: str | None = None) -> float:
            if label == "ZDrive" and core.isContinuousFocusEnabled():
                raise RuntimeError("ZDrive: no answer")
            return read(label)

        # An instance attribute: the facade's proxy looks it up at each call.
        monkeypatch.setattr(core, "getPosition", unreadable_once_on)
        with pytest.raises(HardwareError) as failed:
            stand.af.engage()
        assert type(failed.value) is HardwareError
        assert str(failed.value) == (
            "autofocus PFS: Z could not be read while it engaged (focus: "
            "getPosition('ZDrive') failed (ZDrive: no answer); check the device: "
            "power, cable, another program holding it); it was switched off, since "
            "unread it could drive Z past any bound (m2 §12)"
        )
        assert core.log == [ON, OFF]
        assert core.isContinuousFocusEnabled() is False


def test_a_trip_whose_switch_off_fails_says_pfs_may_still_move_z(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-127: a trip and a failed switch-off never read "switched off".
    with _stand() as stand:
        _jumps_to(stand, 4504.76)
        switch = stand.core.enableContinuousFocus

        def stuck_on(enable: bool) -> None:
            if enable:
                switch(True)
                return
            stand.core.log.append(OFF)
            raise RuntimeError("PFS: stuck on")

        monkeypatch.setattr(stand.core, "enableContinuousFocus", stuck_on)
        with pytest.raises(DeviceTimeoutError) as stuck:
            stand.af.engage()
        assert not isinstance(stuck.value, AutofocusExcursionError)
        assert str(stuck.value) == (
            f"autofocus PFS: Z went from {Z0:.2f} µm to 4504.76 µm while it engaged, "
            f"{OUTSIDE}, and it could not be switched off (the switch-off failed: "
            "autofocus: enableContinuousFocus(False) failed (PFS: stuck on); check "
            "the device: power, cable, another program holding it); it may still "
            "move Z: stop() and check the stand, then resume()"
        )
        # Registered while it may move Z: the stand refuses actions.
        assert stand.microscope.state().moving == ("autofocus PFS",)
        with pytest.raises(MotionInProgressError):
            stand.microscope.require(XYStage).move_to_um(1.0, 0.0)
        monkeypatch.setattr(stand.core, "enableContinuousFocus", switch)
        stand.microscope.resume()


def test_a_deadline_whose_switch_off_fails_stays_registered_whatever_z_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-127: the give-up's busy check comes after the stop; PFS still on may
    # move Z, so it counts as moving even when Z can no longer be read.
    with _stand(_guarded(lock_timeout_s=LOCK_S)) as stand:
        stand.core.autofocus_lockable = False  # searching until the deadline
        switch, read = stand.core.enableContinuousFocus, stand.core.getPosition
        stuck: list[bool] = []

        def stuck_on(enable: bool) -> None:
            if enable:
                switch(True)
                return
            stuck.append(True)
            raise RuntimeError("PFS: stuck on")

        def unreadable_once_stuck(label: str | None = None) -> float:
            if label == "ZDrive" and stuck:
                raise RuntimeError("ZDrive: no answer")
            return read(label)

        monkeypatch.setattr(stand.core, "enableContinuousFocus", stuck_on)
        monkeypatch.setattr(stand.core, "getPosition", unreadable_once_stuck)
        with pytest.raises(DeviceTimeoutError) as stuck_error:
            stand.af.engage()
        assert str(stuck_error.value).endswith(
            "; it may still move Z: stop() and check the stand, then resume()"
        )
        assert stand.core.isContinuousFocusEnabled() is True
        assert stand.microscope.state().moving == ("autofocus PFS",)
        monkeypatch.setattr(stand.core, "enableContinuousFocus", switch)
        monkeypatch.setattr(stand.core, "getPosition", read)
        stand.microscope.resume()


def test_an_unseen_offset_whose_switch_off_fails_says_it_may_still_move_z(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _stand(_guarded(declared=True), offset=STALE_OFFSET) as stand:
        stand.engage_directly(lockable=False)
        switch = stand.core.enableContinuousFocus

        def stuck_on(enable: bool) -> None:
            if enable:
                switch(True)
                return
            raise RuntimeError("PFS: stuck on")

        monkeypatch.setattr(stand.core, "enableContinuousFocus", stuck_on)
        with pytest.raises(HardwareError) as stuck:
            stand.af.engage()
        reason = _unseen().removeprefix("autofocus PFS: not engaged: ")
        reason = reason.split(". A first lock from below")[0]
        assert not isinstance(stuck.value, SafetyRefusedError)
        assert str(stuck.value) == (
            f"autofocus PFS: not engaged: {reason}; it was on and searching, and it "
            "could not be switched off (autofocus: enableContinuousFocus(False) "
            "failed (PFS: stuck on); check the device: power, cable, another "
            "program holding it); it may still move Z: stop() and check the stand, "
            "then resume()"
        )
        monkeypatch.setattr(stand.core, "enableContinuousFocus", switch)


def test_no_focus_drive_engages_without_a_guard_and_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    devices = [
        FakeDevice("PFS", DeviceType.AutoFocus),
        FakeDevice("PFSOffset", DeviceType.Stage),
        FakeDevice("XYStage", DeviceType.XYStage),
        FakeDevice("Camera-1", DeviceType.Camera),
        FakeDevice("Nosepiece", DeviceType.State, state_labels=("4x", "10x", "40x")),
    ]
    core = FakeCore(devices, camera="Camera-1", xy_stage="XYStage", autofocus="PFS")
    core.setPosition("PFSOffset", SEEN_OFFSET)
    with _ti2(_guarded(), core=core) as stand:
        with caplog.at_level(logging.WARNING):
            assert stand.af.engage() is True
        assert stand.core.log == [ON]
        assert said(caplog, "smc.hardware") == [
            "autofocus PFS: no focus drive to read, so Z is not guarded while it "
            "engages (m2 §12)"
        ]


# --- D3: settled, not only locked ------------------------------------------------


def test_engage_returns_true_only_once_z_has_settled() -> None:
    # Inside the band and the limits: the jump is allowed, but True waits for it.
    profile = _guarded(settle_s=0.3, lock_timeout_s=2.0)
    with _stand(profile) as stand:
        _jumps_to(stand, Z0 + 20.0, after_reads=3)
        assert stand.af.engage() is True
        assert stand.z.position_um() == Z0 + 20.0


def test_a_settle_window_alone_still_waits_for_z() -> None:
    # No soft limit and no band: the window is enough for the guard to read Z.
    profile = _profile(autofocus={"settle_s": 0.3, "lock_timeout_s": 2.0})
    with _stand(profile) as stand:
        _jumps_to(stand, Z0 + 20.0, after_reads=3)
        assert stand.af.engage() is True
        assert stand.z.position_um() == Z0 + 20.0


@pytest.mark.wallclock
def test_a_lock_lost_in_the_settle_window_starts_it_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m2 §12.2 D3: True needs settle_s of stillness since the last relock, not
    # since the first lock.
    settle_s = 1.0
    profile = _guarded(settle_s=settle_s, lock_timeout_s=3.0)
    with _stand(profile) as stand:
        real = stand.core.isContinuousFocusLocked
        reads: list[float] = []

        def lost_once() -> bool:
            reads.append(time.monotonic())
            if len(reads) == 10:
                return False
            return real()

        monkeypatch.setattr(stand.core, "isContinuousFocusLocked", lost_once)
        assert stand.af.engage() is True
        assert time.monotonic() - reads[9] >= settle_s


def test_a_poll_late_by_more_than_the_window_still_compares_z_with_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A stall longer than settle_s (an antivirus pause, a slow read) must not
    # leave a window of one read, which would read as still (m2 §12.2 D3).
    clock = [0.0]
    monkeypatch.setattr(mm.time, "monotonic", lambda: clock[0])
    z = [Z0]

    class _Read:
        def _read_engaged(self) -> bool:
            return True

        def _read_locked(self, *, record: bool = True) -> bool:
            return True

        def position_um(self) -> float:
            return z[0]

    read = _Read()
    guard = mm._EngageGuard(
        read,  # type: ignore[arg-type]
        read,  # type: ignore[arg-type]
        z_start_um=Z0,
        z_held_um=None,
        limits_um=None,
        excursion_um=None,
        settle_s=0.05,
        tolerance_um=0.5,
        limit_s=10.0,
    )
    for step in range(3):
        clock[0], z[0] = 0.016 * step, Z0 + step
        assert guard.is_busy() is True
    clock[0], z[0] = 0.092, Z0 + 7.0
    assert guard.is_busy() is True
    assert guard.spread_um >= 5.0


def test_without_a_settle_window_engage_returns_at_the_first_locked_read() -> None:
    # The control of the test above: the same fake, settle_s = 0.
    with _stand(_guarded(settle_s=0.0)) as stand:
        _jumps_to(stand, Z0 + 20.0, after_reads=3)
        assert stand.af.engage() is True
        assert stand.z.position_um() == Z0


def test_a_first_poll_late_by_more_than_lock_s_does_not_end_the_engage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One stall of 0.3 s, on the first poll after the switch-on: more than
    # LOCK_S, so it closes the short deadline on any runner, and a tenth of
    # LOCK_TIMEOUT_S. No elapsed time is asserted (FM-44, #275).
    with _stand() as stand:
        real = stand.core.isContinuousFocusEnabled
        stalled: list[bool] = []

        def late_once_on() -> bool:
            if ON in stand.core.log and not stalled:
                stalled.append(True)
                time.sleep(0.3)
            return real()

        # An instance attribute: the facade's proxy looks it up at each call.
        monkeypatch.setattr(stand.core, "isContinuousFocusEnabled", late_once_on)
        assert stand.af.engage() is True
        assert stalled == [True]


def test_a_lock_whose_z_never_settles_is_given_up_switched_off_and_named(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _stand(_guarded(lock_timeout_s=LOCK_S)) as stand:
        reads: list[int] = []

        def creeping() -> float:
            reads.append(1)
            return Z0 + 1.0 * len(reads)

        stand.core.autofocus_target_um = creeping
        # The wait needs a poll before its 0.2 s deadline, to read "locked, not
        # settled", and a stalled runner gives none: the clock is the test's and only
        # the wait's own sleeps move it (FM-44). The name `time` of the two modules
        # that wait, never the shared `time.monotonic`.
        now = [0.0]
        asked: list[float] = []

        def monotonic() -> float:
            # A wait that spins without a sleep would never reach the deadline:
            # it fails here instead of hanging.
            asked.append(now[0])
            assert len(asked) < 1000, "the wait did not end"
            return now[0]

        def sleep(seconds: float) -> None:
            now[0] += seconds

        with monkeypatch.context() as clock, caplog.at_level(logging.WARNING):
            owned = SimpleNamespace(monotonic=monotonic, sleep=sleep)
            clock.setattr(mm, "time", owned)
            clock.setattr(safety, "time", owned)
            assert stand.af.engage() is False
        assert stand.core.log == [ON, OFF]
        assert stand.af.is_engaged() is False
        pattern = (
            r"autofocus PFS: locked, but Z did not settle within 0\.2 s \(it moved "
            r"\d+\.\d\d µm in the last 0\.05 s\); switched off"
        )
        assert [m for m in caplog.messages if re.fullmatch(pattern, m)], caplog.messages
        assert not [m for m in caplog.messages if "no lock within" in m]


def test_a_lock_timeout_not_above_settle_s_is_refused_before_anything_is_sent() -> None:
    with _stand() as stand:
        with pytest.raises(ValueError, match=re.escape("must be above")) as refused:
            stand.af.engage(timeout_s=0.05)
        assert str(refused.value) == (
            "the lock timeout (0.05 s) must be above [autofocus] settle_s (0.05 s), "
            "since it bounds the settling too"
        )
        assert stand.core.log == []


def test_disengage_during_the_settle_window_cancels_the_engage() -> None:
    profile = _guarded(settle_s=1.0, lock_timeout_s=3.0)
    with _stand(profile) as stand:
        locked = threading.Event()

        def holding() -> float:
            locked.set()
            return Z0

        stand.core.autofocus_target_um = holding
        engage: Callable[[], object] = stand.af.engage
        caller = _Thread(engage)
        assert locked.wait(JOIN_S), "the lock never came"
        stand.af.disengage()
        caller.join()
        assert isinstance(caller.error, MotionStoppedError), caller.error
        assert stand.af.is_engaged() is False


# --- D4, D5: a first lock from below (m2 §12.10) ----------------------------------
#
# Unless a test says otherwise: declared, the offset's soft limits [5000, 12000]
# (the floor 5000), z_away_from_sample "decreasing", and PFS drives Z to
# Z0 + (offset - 7927) / 6 once locked: the floor's plane is 3781.61 µm, 487.8 µm
# below Z0, more than E (measured on main 43b8e79, the plan of #331).

FLOOR = 5000.0
FLOOR_PLANE = Z0 + (FLOOR - SEEN_OFFSET) / 6.0
UNIT = " PFSOffset units"
TOWARD = (
    "autofocus PFS: Z went from {z_start:.2f} µm to {z_um:.2f} µm while it engaged "
    "from the offset's floor, more than [safety] {bound} toward the sample; it was "
    "switched off. The floor's plane is not below where Z started: focus on the "
    "sample by eye before a first lock; if Z was already there, the floor's plane "
    "lies above the focus at this place (m2 §12.11), and no offset smc may set names "
    "a lower one: do not engage PFS here with this objective. The guard reads Z "
    "every 10 ms: it stops PFS once a jump is read, it does not prevent one"
)
# The same trip on an "increasing" stand: its three words follow the direction
# (m2 §12.12 D15).
TOWARD_INCREASING = (
    "autofocus PFS: Z went from {z_start:.2f} µm to {z_um:.2f} µm while it engaged "
    "from the offset's floor, more than [safety] {bound} toward the sample; it was "
    "switched off. The floor's plane is not above where Z started: focus on the "
    "sample by eye before a first lock; if Z was already there, the floor's plane "
    "lies below the focus at this place (m2 §12.11), and no offset smc may set names "
    "a higher one: do not engage PFS here with this objective. The guard reads Z "
    "every 10 ms: it stops PFS once a jump is read, it does not prevent one"
)
E_BOUND = "max_engage_excursion_um (50 µm)"
R_BOUND = "first_lock_max_rise_um (5 µm)"


def _first_lock(
    *,
    declared: bool = True,
    factors: dict[str, float] | None = None,
    **safety: Any,
) -> Profile:
    return _profile(
        autofocus={
            "settle_s": 0.05,
            "settle_tolerance_um": 0.5,
            "engage_drives_z_to_offset": declared,
            "lock_timeout_s": LOCK_TIMEOUT_S,
            "offset_unit": "PFSOffset units",
            "offset_per_um": factors or {},
        },
        safety={
            **LIMITS,
            "autofocus_offset_soft_limits": (FLOOR, 12000.0),
            "z_away_from_sample": "decreasing",
            **safety,
        },
    )


def _plane_follows_the_offset(stand: Stand) -> None:
    """PFS, once locked, drives Z to the plane the offset now set names."""
    core = stand.core
    core.autofocus_target_um = lambda: (
        Z0 + (core.getPosition("PFSOffset") - SEEN_OFFSET) / 6.0
    )


def _unseen_at(offset: float = FLOOR, **kwargs: Any) -> str:
    return _unseen(offset, unit=UNIT, **kwargs)


def test_a_first_lock_at_the_floor_drops_z_away_from_the_sample_and_returns_true(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D2's symmetric band would trip on this drop (measured on main): only the
    # one-sided band lets it through.
    with _stand(_first_lock(), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        with caplog.at_level(logging.INFO, logger="smc.hardware.backends.mm"):
            assert stand.af.engage() is True
        assert stand.z.position_um() == FLOOR_PLANE
        assert Z0 - FLOOR_PLANE > 50.0
        assert stand.core.log == [ON]
        assert (
            "autofocus PFS: a first lock from the offset's floor (5000 PFSOffset "
            "units, m2 §12.10): Z may move away from the sample, and at most 50 µm "
            "toward it"
        ) in caplog.messages


def test_a_first_lock_makes_the_floor_a_seen_offset() -> None:
    # The relock never takes a first lock (the test below): it engages at the
    # floor only because the first lock's lock was read, and so seen.
    with _stand(_first_lock(), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        assert stand.af.engage() is True
        stand.core.log.clear()
        assert stand.z.move_by_um(1.0) == FLOOR_PLANE + 1.0
        assert stand.core.log == [
            OFF,
            f"setPosition('ZDrive', {FLOOR_PLANE + 1.0})",
            ON,
        ]
        assert stand.af.is_locked() is True


def test_the_relock_at_an_unseen_offset_at_the_floor_raises_autofocus_lost_error() -> (
    None
):
    with _stand(_first_lock(), offset=FLOOR) as stand:
        stand.engage_directly(lockable=False)  # searching: no lock read, none seen
        with pytest.raises(AutofocusLostError) as lost:
            stand.z.move_to_um(4260.0)
        reason = _unseen_at(advice=FROM_BELOW).removeprefix(
            "autofocus PFS: not engaged: "
        )
        assert str(lost.value) == (
            f"z: moved to 4260.00 µm, but autofocus PFS was not engaged again: "
            f"{reason}; it is off, or move Z with keep_autofocus=False"
        )
        assert stand.core.log == [OFF, "setPosition('ZDrive', 4260.0)"]


def test_a_first_lock_whose_plane_is_toward_the_sample_trips_and_says_so() -> None:
    # Inside the soft limits, beyond E: the floor's plane was not below Z.
    with _stand(_first_lock(), offset=FLOOR) as stand:
        _jumps_to(stand, Z0 + 60.0)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == TOWARD.format(
            z_start=Z0, z_um=Z0 + 60.0, bound=E_BOUND
        )
        assert (jumped.value.z_start_um, jumped.value.z_um) == (Z0, Z0 + 60.0)
        assert stand.core.log == [ON, OFF]
        assert stand.af.is_engaged() is False


def test_a_first_lock_that_drops_past_the_z_soft_limit_trips_and_says_raise_the_floor() -> (
    None
):
    with _stand(_first_lock(z_soft_limits_um=(4000.0, 4350.0)), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == (
            f"autofocus PFS: Z went from {Z0:.2f} µm to {FLOOR_PLANE:.2f} µm while it "
            "engaged from the offset's floor, outside the soft limits [4000, 4350] "
            "µm; it was switched off. The floor's plane lies past the Z soft limits, "
            "away from the sample: raise the floor ([safety] "
            "autofocus_offset_soft_limits) by steps until a first lock stays inside "
            "them (m2 §12.10.7). The guard reads Z every 10 ms: it stops PFS once a "
            "jump is read, it does not prevent one"
        )
        assert stand.core.log == [ON, OFF]


def _no_focus_drive_core() -> FakeCore:
    """The stand of ``test_no_focus_drive_engages_without_a_guard_and_warns``, at the floor."""
    devices = [
        FakeDevice("PFS", DeviceType.AutoFocus),
        FakeDevice("PFSOffset", DeviceType.Stage),
        FakeDevice("XYStage", DeviceType.XYStage),
        FakeDevice("Camera-1", DeviceType.Camera),
        FakeDevice("Nosepiece", DeviceType.State, state_labels=("4x", "10x", "40x")),
    ]
    core = FakeCore(devices, camera="Camera-1", xy_stage="XYStage", autofocus="PFS")
    core.setPosition("PFSOffset", FLOOR)
    core.setState("Nosepiece", TEN_X)
    return core


@pytest.mark.parametrize(
    ("safety", "missing"),
    [
        (
            {"autofocus_offset_soft_limits": None},
            "[safety] autofocus_offset_soft_limits",
        ),
        ({}, "a focus drive to read"),
        ({"max_engage_excursion_um": None}, "[safety] max_engage_excursion_um"),
        ({"z_away_from_sample": None}, "[safety] z_away_from_sample"),
        # Nothing else bounds Z on the band's open side (m2 §12.12 D11).
        ({"z_soft_limits_um": None}, "[safety] z_soft_limits_um"),
    ],
    ids=["floor", "focus", "excursion", "direction", "z-soft-limits"],
)
def test_a_first_lock_with_a_condition_missing_is_refused_with_nothing_sent(
    safety: dict[str, Any], missing: str
) -> None:
    no_focus = missing == "a focus drive to read"
    with (
        _ti2(_first_lock(**safety), core=_no_focus_drive_core())
        if no_focus
        else _stand(_first_lock(**safety), offset=FLOOR)
    ) as stand:
        if not no_focus:
            _plane_follows_the_offset(stand)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(
            advice=NO_FIRST_LOCK.format(missing=missing)
        )
        assert refused.value.how_to_force == ""
        assert stand.core.log == []


def test_a_first_lock_with_every_condition_missing_names_all_five_in_order() -> None:
    # The Z soft limits come last (m2 §12.12 D11): each one-condition text stays.
    profile = _first_lock(
        autofocus_offset_soft_limits=None,
        max_engage_excursion_um=None,
        z_away_from_sample=None,
        z_soft_limits_um=None,
    )
    with _ti2(profile, core=_no_focus_drive_core()) as stand:
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(
            advice=NO_FIRST_LOCK.format(
                missing="[safety] autofocus_offset_soft_limits, a focus drive to "
                "read, [safety] max_engage_excursion_um, [safety] "
                "z_away_from_sample and [safety] z_soft_limits_um"
            )
        )
        assert stand.core.log == []


def test_one_engage_reads_the_z_soft_limits_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The property reads the stand: a second read could take from the guard the limits
    # that allowed the first lock (m4 §15.4 D15). Four reads before #1096.
    reads: list[tuple[float, float] | None] = []

    def counting(self: Safety) -> tuple[float, float] | None:
        reads.append(self.declared_z_soft_limits_um)
        return reads[-1]

    with _stand(_first_lock(), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        monkeypatch.setattr(Safety, "z_soft_limits_um", property(counting))
        assert stand.af.engage() is True
    assert reads == [LIMITS["z_soft_limits_um"]]


def test_limits_declared_and_not_in_force_are_named_so_in_a_first_locks_refusal() -> (
    None
):
    core = _ti2_core()
    core._devices["ZDrive"].properties["Frame"] = FakeProperty("in doubt")
    with _stand(_first_lock(), offset=FLOOR, core=core) as stand:
        assert stand.z.limits_um() is None
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(
            advice=NO_FIRST_LOCK.format(
                missing="[safety] z_soft_limits_um in force (the frame of Z is in doubt)"
            )
        )
        assert stand.core.log == []


def test_an_unseen_offset_one_unit_above_the_floor_is_refused_with_the_lock_from_below_advice() -> (
    None
):
    with _stand(_first_lock(), offset=FLOOR + 1.0) as stand:
        _plane_follows_the_offset(stand)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(FLOOR + 1.0, advice=FROM_BELOW)
        assert stand.core.log == []


def test_an_unseen_offset_half_a_unit_above_the_floor_is_refused() -> None:
    # Between whole units, on a device that would hold them: `<= floor + 0.5` dies.
    with _stand(_first_lock(), offset=FLOOR + 0.5) as stand:
        _plane_follows_the_offset(stand)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(FLOOR + 0.5, advice=FROM_BELOW)
        assert stand.core.log == []


def test_an_unseen_offset_at_the_floor_engages() -> None:
    # With the test above, `<` and `<= floor + 1` both die.
    with _stand(_first_lock(), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_an_unseen_offset_below_the_floor_engages_as_a_first_lock() -> None:
    # Written through the fake, as the stand's last user may have left it.
    with _stand(_first_lock(), offset=4000.0) as stand:
        _plane_follows_the_offset(stand)
        assert stand.af.engage() is True
        assert stand.z.position_um() == Z0 + (4000.0 - SEEN_OFFSET) / 6.0
        assert stand.core.log == [ON]


def test_a_first_lock_at_an_autofocus_left_searching_is_switched_off_and_refused() -> (
    None
):
    # z_start must be where the operator focused, not where a search took Z.
    with _stand(_first_lock(), offset=FLOOR) as stand:
        stand.engage_directly(lockable=False)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(switched=SWITCHED, advice=FROM_BELOW)
        assert stand.core.log == [OFF]
        assert stand.af.is_engaged() is False


def test_an_increasing_stand_mirrors_the_first_lock_band() -> None:
    profile = _first_lock(z_away_from_sample="increasing")
    # 400 µm above Z: away from the sample on this stand, past E, inside the limits.
    with _stand(profile, offset=FLOOR, z_um=3000.0) as stand:
        _jumps_to(stand, 3400.0)
        assert stand.af.engage() is True
        assert stand.z.position_um() == 3400.0
    # 60 µm below Z: toward the sample. The words follow the direction (m2 §12.12
    # D15); the Ti2-E's test above keeps the "decreasing" ones.
    with _stand(profile, offset=FLOOR, z_um=3000.0) as stand:
        _jumps_to(stand, 2940.0)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == TOWARD_INCREASING.format(
            z_start=3000.0, z_um=2940.0, bound=E_BOUND
        )
        assert stand.core.log == [ON, OFF]


def test_an_undeclared_stand_keeps_the_symmetric_band_whatever_z_away_from_sample_says() -> (
    None
):
    with _stand(_first_lock(declared=False), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == _excursion(Z0, FLOOR_PLANE, BEYOND, declared=False)


def test_dry_run_first_lock_returns_true_and_sends_nothing() -> None:
    with _stand(_first_lock(), offset=FLOOR, dry_run=True) as stand:
        _plane_follows_the_offset(stand)
        assert stand.af.engage() is True
        assert stand.core.log == []
        assert stand.z.position_um() == Z0


def test_dry_run_first_lock_with_a_condition_missing_is_refused_too() -> None:
    profile = _first_lock(z_away_from_sample=None)
    with _stand(profile, offset=FLOOR, dry_run=True) as stand:
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(
            advice=NO_FIRST_LOCK.format(missing="[safety] z_away_from_sample")
        )
        assert stand.core.log == []


def test_z_outside_the_soft_limits_is_refused_before_the_first_lock_check() -> None:
    # FM-43: both checks would refuse; the Z text wins.
    profile = _first_lock(z_away_from_sample=None)
    with _stand(profile, offset=FLOOR, z_um=4400.0) as stand:
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == (
            "autofocus PFS: not engaged: Z is at 4400.00 µm, outside the soft limits "
            "[10, 4350] µm"
        )
        assert stand.core.log == []


# --- D8, D9, D10: a first lock whose floor lies above the focus (m2 §12.11) ---------
#
# F11 (#402): at the 40x, the floor locked 46.9 µm below the focus in one well
# and named a plane at least 56.8 µm above it in the next.

RISE = {"first_lock_max_rise_um": 5.0}


def test_a_first_lock_that_rises_more_than_first_lock_max_rise_um_trips_and_names_it() -> (
    None
):
    # Measured on main caaa60e: without R, the same +8 µm locks and returns True.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _jumps_to(stand, Z0 + 8.0)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == TOWARD.format(
            z_start=Z0, z_um=Z0 + 8.0, bound=R_BOUND
        )
        assert (jumped.value.z_start_um, jumped.value.z_um) == (Z0, Z0 + 8.0)
        assert stand.core.log == [ON, OFF]
        assert stand.af.is_engaged() is False


def test_a_first_lock_that_rises_less_than_first_lock_max_rise_um_locks() -> None:
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _jumps_to(stand, Z0 + 3.0)
        assert stand.af.engage() is True
        assert stand.z.position_um() == Z0 + 3.0
        assert stand.core.log == [ON]


def test_a_first_lock_without_first_lock_max_rise_um_keeps_e_toward_the_sample() -> (
    None
):
    with _stand(_first_lock(), offset=FLOOR) as stand:
        _jumps_to(stand, Z0 + 8.0)
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_the_first_lock_info_line_names_the_rise_bound_in_force(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        with caplog.at_level(logging.INFO, logger="smc.hardware.backends.mm"):
            assert stand.af.engage() is True
        assert (
            "autofocus PFS: a first lock from the offset's floor (5000 PFSOffset "
            "units, m2 §12.10): Z may move away from the sample, and at most 5 µm "
            "toward it"
        ) in caplog.messages


def _floor_seen_then_back_at_z0(stand: Stand, caplog: pytest.LogCaptureFixture) -> None:
    """A first lock at the floor that locks (one well), then PFS off and Z back at Z0."""
    _plane_follows_the_offset(stand)
    assert stand.af.engage() is True  # the floor is now seen
    stand.af.disengage()
    stand.core.setPosition("ZDrive", Z0)
    stand.core.log.clear()
    caplog.clear()


def test_an_engage_at_a_floor_seen_locked_elsewhere_is_a_first_lock_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Measured on main: without D9, this second engage, a seen offset under
    # D2's symmetric band, returns True at Z0 + 40 with no word.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _floor_seen_then_back_at_z0(stand, caplog)
        _jumps_to(stand, Z0 + 40.0)
        with (
            caplog.at_level(logging.INFO, logger="smc.hardware.backends.mm"),
            pytest.raises(AutofocusExcursionError) as jumped,
        ):
            stand.af.engage()
        assert str(jumped.value) == TOWARD.format(
            z_start=Z0, z_um=Z0 + 40.0, bound=R_BOUND
        )
        assert stand.core.log == [ON, OFF]
        assert any("a first lock from the offset's floor" in m for m in caplog.messages)
        assert stand.af.is_engaged() is False
        # The trip forgot the floor (D9: "one that trips forgets it"): searching
        # there now, it is unseen, so refused and switched off, not D1's engage.
        stand.engage_directly(lockable=False)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(switched=SWITCHED, advice=FROM_BELOW)
        assert stand.core.log == [OFF]


def test_a_state_read_that_fails_at_a_seen_floor_engages_nothing(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Counted as on, it would take D1's band (±E) at a seen floor and lock 40 µm
    # toward the sample (adversarial review of #402): a read that decides the
    # band refuses with nothing sent, as an offset move's does (FM-19).
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _floor_seen_then_back_at_z0(stand, caplog)
        _jumps_to(stand, Z0 + 40.0)
        autofocus = stand.af
        real = autofocus._read_engaged  # type: ignore[attr-defined]
        reads: list[str] = []

        def fails_once() -> bool:
            reads.append("engaged")
            if len(reads) == 1:
                raise RuntimeError("no answer")
            return bool(real())

        monkeypatch.setattr(autofocus, "_read_engaged", fails_once)
        with pytest.raises(SafetyRefusedError) as refused:
            autofocus.engage()
        assert str(refused.value) == (
            "autofocus PFS: not engaged: its state could not be read (no answer); at "
            "the offset's floor (5000 PFSOffset units), whether it is off decides how "
            "far Z may move toward the sample (m2 §12.11 D9), so nothing was sent"
        )
        assert refused.value.how_to_force == ""
        assert stand.core.log == []
        assert stand.z.position_um() == Z0
        assert reads == ["engaged"]


def test_a_state_read_that_fails_at_an_unseen_floor_is_counted_as_on_and_refused(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As before #402: unknown counts as on (FM-19), so it is switched off and
    # refused; the state is read once, and the refusal reuses it.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        autofocus = stand.af
        reads: list[str] = []

        def fails() -> bool:
            reads.append("engaged")
            raise RuntimeError("no answer")

        monkeypatch.setattr(autofocus, "_read_engaged", fails)
        with (
            caplog.at_level(logging.DEBUG, logger="smc.hardware.backends.mm"),
            pytest.raises(SafetyRefusedError) as refused,
        ):
            autofocus.engage()
        assert str(refused.value) == _unseen_at(switched=SWITCHED, advice=FROM_BELOW)
        assert stand.core.log == [OFF]
        assert reads == ["engaged"]
        assert (
            "autofocus PFS: its state could not be read (no answer); counted as on"
        ) in caplog.messages


def test_an_increasing_stand_bounds_a_first_locks_rise_by_first_lock_max_rise_um() -> (
    None
):
    profile = _first_lock(z_away_from_sample="increasing", **RISE)
    # 8 µm below Z: toward the sample on this stand, inside E, beyond R.
    with _stand(profile, offset=FLOOR, z_um=3000.0) as stand:
        _jumps_to(stand, 2992.0)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == TOWARD_INCREASING.format(
            z_start=3000.0, z_um=2992.0, bound=R_BOUND
        )
        assert stand.core.log == [ON, OFF]


def test_a_seen_floor_whose_plane_lies_far_below_engages_as_a_first_lock(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Without D9, D2's symmetric band trips at Z0 - 50.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _floor_seen_then_back_at_z0(stand, caplog)
        _jumps_to(stand, Z0 - 80.0)
        assert stand.af.engage() is True
        assert stand.z.position_um() == Z0 - 80.0
        assert stand.core.log == [ON]


def test_a_seen_floor_with_the_autofocus_locked_is_engaged_as_a_seen_offset(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D9 needs the autofocus off: locked, Z already sits where PFS holds it.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        assert stand.af.engage() is True
        stand.core.log.clear()
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="smc.hardware.backends.mm"):
            assert stand.af.engage() is True
        assert stand.core.log == [ON]
        assert "autofocus: engage" in caplog.messages
        assert not any(
            "a first lock from the offset's floor" in m for m in caplog.messages
        )


def test_a_relock_at_a_seen_floor_is_not_a_first_lock() -> None:
    # D9 is engage()'s only: a relock brings Z back to where PFS held it, so
    # its band is D2's, widened to there, and a jump beyond it trips as before.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        assert stand.af.engage() is True
        stand.core.log.clear()
        # 3 µm down, the relock comes back 8 µm above where PFS held Z: inside
        # D2's band (E 50), beyond R. As a first lock it would trip.
        _relock_drives_to(stand, FLOOR_PLANE + 8.0)
        assert stand.z.move_by_um(-3.0) == FLOOR_PLANE - 3.0
        assert stand.core.log == [
            OFF,
            f"setPosition('ZDrive', {FLOOR_PLANE - 3.0})",
            ON,
        ]
        assert stand.z.position_um() == FLOOR_PLANE + 8.0
        assert stand.af.is_locked() is True


# --- D9 amended by #421: a searching autofocus at a seen floor ---------------------
#
# D9's first reading sent a seen floor with the autofocus on and not locked to D1's
# band (±E). Searching, PFS drives Z to the floor's plane at *this* place the moment
# it finds the reference, and one floor named planes 104 µm apart (F11) against E = 50.

SEEN_FLOOR_SEARCHING = (
    "autofocus PFS: not engaged: at the offset's floor (5000 PFSOffset units), a "
    "lock seen at one place says nothing of the floor's plane at another (m2 §12.11 "
    "D9); it was on and searching, so it was switched off. " + FROM_BELOW
)


def _finds_the_reference_once_switched_on(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PFS left searching locks once smc sends the switch-on, as PFS that finds the sample."""
    core = stand.core
    switch = core.enableContinuousFocus

    def enable(on: bool) -> None:
        if on:
            core.autofocus_lockable = True
        switch(on)

    monkeypatch.setattr(core, "enableContinuousFocus", enable)


def test_a_seen_floor_with_the_autofocus_searching_is_switched_off_and_refused(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Measured on main: the plane 40 µm toward the sample is inside ±E and outside R,
    # so D1's band passes it, the switch-on locks there and engage() returns True.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _floor_seen_then_back_at_z0(stand, caplog)
        _jumps_to(stand, Z0 + 40.0)
        stand.engage_directly(lockable=False)
        _finds_the_reference_once_switched_on(stand, monkeypatch)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == SEEN_FLOOR_SEARCHING
        assert refused.value.how_to_force == ""
        assert stand.core.log == [OFF]
        assert stand.z.position_um() == Z0
        assert stand.af.is_engaged() is False


def test_a_seen_floor_searching_whose_switch_off_fails_says_it_may_still_move_z(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _floor_seen_then_back_at_z0(stand, caplog)
        stand.engage_directly(lockable=False)
        switch = stand.core.enableContinuousFocus

        def stuck_on(enable: bool) -> None:
            if enable:
                switch(True)
                return
            raise RuntimeError("PFS: stuck on")

        monkeypatch.setattr(stand.core, "enableContinuousFocus", stuck_on)
        with pytest.raises(HardwareError) as stuck:
            stand.af.engage()
        assert not isinstance(stuck.value, SafetyRefusedError)
        assert str(stuck.value) == (
            "autofocus PFS: not engaged: at the offset's floor (5000 PFSOffset units), "
            "a lock seen at one place says nothing of the floor's plane at another "
            "(m2 §12.11 D9); it was on and searching, and it could not be switched off "
            "(autofocus: enableContinuousFocus(False) failed (PFS: stuck on); check the "
            "device: power, cable, another program holding it); it may still move Z: "
            "stop() and check the stand, then resume()"
        )
        monkeypatch.setattr(stand.core, "enableContinuousFocus", switch)


def test_after_a_searching_seen_floor_is_refused_the_next_engage_is_a_first_lock(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nothing is forgotten by the refusal (nothing moved), and the advice leads to a
    # first lock: with the autofocus off, the floor is one whether or not it is seen.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _floor_seen_then_back_at_z0(stand, caplog)
        _jumps_to(stand, Z0 + 40.0)
        stand.engage_directly(lockable=False)
        _finds_the_reference_once_switched_on(stand, monkeypatch)
        with pytest.raises(SafetyRefusedError):
            stand.af.engage()
        seen = stand.af._seen  # type: ignore[attr-defined]
        assert seen == {"10x": frozenset({FLOOR})}
        stand.core.log.clear()
        _jumps_to(stand, Z0 + 40.0)
        with (
            caplog.at_level(logging.INFO, logger="smc.hardware.backends.mm"),
            pytest.raises(AutofocusExcursionError),
        ):
            stand.af.engage()
        assert any("a first lock from the offset's floor" in m for m in caplog.messages)
        assert stand.core.log == [ON, OFF]


def test_a_floor_forgotten_by_a_trip_is_seen_again_by_the_lock_a_relock_suspends(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D9's last bullet (#421): forgetting the floor for the whole objective costs
    # nothing, since a relock needs a lock to suspend and that lock read makes the
    # floor seen again. It holds on main too: this pins it.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _floor_seen_then_back_at_z0(stand, caplog)
        _jumps_to(stand, Z0 + 40.0)
        with pytest.raises(AutofocusExcursionError):
            stand.af.engage()
        forgotten = stand.af._seen  # type: ignore[attr-defined]
        assert forgotten == {"10x": frozenset()}
        stand.core.setPosition("ZDrive", Z0)
        stand.core.autofocus_target_um = None
        stand.engage_directly()
        assert stand.z.move_by_um(-3.0) == Z0 - 3.0
        assert stand.core.log == [OFF, f"setPosition('ZDrive', {Z0 - 3.0})", ON]
        # The lock read of suspend() recorded it: read before is_locked(), which
        # would record it too.
        seen_again = stand.af._seen  # type: ignore[attr-defined]
        assert seen_again == {"10x": frozenset({FLOOR})}
        assert stand.af.is_locked() is True


def test_a_seen_floor_with_a_condition_missing_is_d1s_even_with_the_autofocus_searching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D9 applies only where a first lock's four conditions are met: with one
    # missing (here z_away_from_sample), a seen floor is any seen offset, D1's, in
    # every state, so the searching autofocus is engaged and not refused.
    with _stand(_first_lock(z_away_from_sample=None), offset=FLOOR) as stand:
        _see(stand)
        stand.engage_directly(lockable=False)
        _finds_the_reference_once_switched_on(stand, monkeypatch)
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_a_seen_offset_above_the_floor_with_the_autofocus_searching_still_engages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Not widened (#421, D9 "Not chosen"): the scan's engage() after a lost lock is
    # a searching autofocus at the operator's offset, above the floor, and D1's.
    with _stand(_first_lock(), offset=SEEN_OFFSET) as stand:
        _see(stand)
        stand.engage_directly(lockable=False)
        _finds_the_reference_once_switched_on(stand, monkeypatch)
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_a_lock_reached_between_the_two_reads_at_a_seen_floor_counts_as_searching(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The lock read is made first and decides (D9, "What decides it"): a lock that
    # PFS reaches after it is read as searching, refused on the safe side.
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _floor_seen_then_back_at_z0(stand, caplog)
        _jumps_to(stand, Z0 + 40.0)
        stand.engage_directly(lockable=False)
        autofocus = stand.af
        real = autofocus._read_engaged  # type: ignore[attr-defined]

        def locks_after_the_state_read() -> bool:
            on = bool(real())
            if on:
                stand.core.autofocus_lockable = True
            return on

        monkeypatch.setattr(autofocus, "_read_engaged", locks_after_the_state_read)
        with pytest.raises(SafetyRefusedError) as refused:
            autofocus.engage()
        assert str(refused.value) == SEEN_FLOOR_SEARCHING
        assert stand.core.log == [OFF]
        assert stand.z.position_um() == Z0


# --- a turn forgets no seen offset, and records none (m2 §12.10.2 D7, #407) ---------
#
# Session 3 read an offset of the stand's own come back across a turn: 9370 at the
# 10x, 17794 at the 40x, and the 4x leaves the number as it is. ``set_offset_on_turn``
# is the stand's quirk; it is registered *after* ``_stand``, which turns the Nosepiece
# to the 10x itself (a knob registered before it would fire there). The guard is
# ``mm.py``'s and is not edited by #407: these tests pin what it already does.


def _turn_to(stand: Stand, objective: str) -> None:
    """Turn the nosepiece through the facade, confirmed, and clear the log."""
    stand.microscope.require(ObjectiveTurret).select(objective, confirm=True)
    stand.core.log.clear()


def _the_stand_restores(stand: Stand, *, at_10x: float) -> None:
    """The stand puts ``at_10x`` back at the 10x and 17794 at the 40x; the 4x registers nothing."""
    stand.core.set_offset_on_turn("10x", at_10x, device="PFSOffset")
    stand.core.set_offset_on_turn("40x", 17794.0, device="PFSOffset")


def test_a_seen_offset_the_stand_restores_after_a_turn_away_and_back_is_still_seen() -> (
    None
):
    # Seen locked at the 10x: the plane PFS held there on this sample is D1's premise,
    # and forgetting it at every turn would make "turn away and back, then engage" a
    # first lock again for no gain in safety.
    with _stand(_first_lock(), offset=9370.0) as stand:
        _the_stand_restores(stand, at_10x=9370.0)
        _see(stand)
        _turn_to(stand, "4x")
        assert stand.core.getPosition("PFSOffset") == 9370.0  # the 4x leaves it
        # At the 4x the same number is no seen offset: the seen offsets are keyed
        # by objective.
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(
            9370.0, objective="4x", advice=FROM_BELOW
        )
        stand.af.set_offset_native(8000.0)  # the operator, PFS off: moves no Z
        _turn_to(stand, "10x")
        assert stand.core.getPosition("PFSOffset") == 9370.0  # put back by the stand

        assert stand.af.engage() is True

        assert stand.core.log == [ON]


def test_an_offset_the_stand_restores_that_was_never_read_locked_is_refused_with_the_first_lock_advice() -> (
    None
):
    with _stand(_first_lock(), offset=9370.0) as stand:
        _the_stand_restores(stand, at_10x=9370.0)
        _see(stand)  # 9370 is seen at the 10x, and says nothing of the 40x's
        _turn_to(stand, "40x")
        assert stand.core.getPosition("PFSOffset") == 17794.0

        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()

        assert str(refused.value) == _unseen_at(
            17794.0, objective="40x", advice=FROM_BELOW
        )
        assert refused.value.how_to_force == ""
        assert stand.core.log == []


def test_a_turn_records_no_seen_offset() -> None:
    # 7927 was never read locked with the 10x. Turning away and back, the stand puts
    # it back, and the turn records nothing (it switches PFS off first, so no read
    # after it finds a lock): the offset is still unseen.
    with _stand(_first_lock(), offset=7927.0) as stand:
        _the_stand_restores(stand, at_10x=7927.0)
        _turn_to(stand, "40x")
        _turn_to(stand, "10x")
        assert stand.core.getPosition("PFSOffset") == 7927.0

        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()

        assert str(refused.value) == _unseen_at(7927.0, advice=FROM_BELOW)
        assert stand.core.log == []


# --- D12-D14: first-lock follow-ups (m2 §12.12, #349) -----------------------------
#
# D12: the floor's plane lies away from the sample iff (factor > 0) ==
# (z_away_from_sample == "decreasing"). The four sign/direction pairs each have
# a test, so that a check on the factor's sign alone, or on the direction alone,
# dies.

CONTRADICTS = (
    "autofocus PFS: not engaged: a first lock from the offset's floor (m2 §12.10) "
    "needs the lowest offset to name the plane farthest from the sample, but "
    "[autofocus.offset_per_um] for objective '10x' ({factor}) says a larger offset "
    'gives a {larger} Z and [safety] z_away_from_sample is "{direction}", so the '
    "floor's plane lies toward the sample (m2 §12.12 D12). One of the two is wrong "
    "for this stand: check both at the stand; until then smc takes no first lock "
    "from the offset's floor"
)


def test_a_positive_factor_on_an_increasing_stand_refuses_the_first_lock_with_nothing_sent() -> (
    None
):
    profile = _first_lock(z_away_from_sample="increasing", factors={"10x": 6.0})
    with _stand(profile, offset=FLOOR, z_um=3000.0) as stand:
        _jumps_to(stand, 3400.0)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == CONTRADICTS.format(
            factor="6", larger="larger", direction="increasing"
        )
        assert refused.value.how_to_force == ""
        assert stand.core.log == []


def test_a_negative_factor_on_a_decreasing_stand_refuses_the_first_lock_with_nothing_sent() -> (
    None
):
    with _stand(_first_lock(factors={"10x": -6.0}), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == CONTRADICTS.format(
            factor="-6", larger="smaller", direction="decreasing"
        )
        assert refused.value.how_to_force == ""
        assert stand.core.log == []


def test_a_negative_factor_on_an_increasing_stand_takes_the_first_lock() -> None:
    profile = _first_lock(z_away_from_sample="increasing", factors={"10x": -6.0})
    with _stand(profile, offset=FLOOR, z_um=3000.0) as stand:
        _jumps_to(stand, 3400.0)
        assert stand.af.engage() is True
        assert stand.z.position_um() == 3400.0
        assert stand.core.log == [ON]


def test_a_positive_factor_on_a_decreasing_stand_takes_the_first_lock() -> None:
    # The Ti2-E's case: 5.9 units/µm at the 10x, "decreasing" (m2 §12.12.1).
    with _stand(_first_lock(factors={"10x": 6.0}), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        assert stand.af.engage() is True
        assert stand.z.position_um() == FLOOR_PLANE
        assert stand.core.log == [ON]


def test_a_factor_for_another_objective_does_not_refuse_the_first_lock() -> None:
    # D12 reads the factor of the objective in place only (m2 §12.12.3).
    profile = _first_lock(z_away_from_sample="increasing", factors={"40x": 6.0})
    with _stand(profile, offset=FLOOR, z_um=3000.0) as stand:
        _jumps_to(stand, 3400.0)
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_dry_run_first_lock_with_a_contradicting_factor_is_refused_too() -> None:
    profile = _first_lock(factors={"10x": -6.0})
    with _stand(profile, offset=FLOOR, dry_run=True) as stand:
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == CONTRADICTS.format(
            factor="-6", larger="smaller", direction="decreasing"
        )
        assert stand.core.log == []


def test_a_contradicting_factor_refuses_the_first_lock_at_a_floor_that_was_read_locked() -> (
    None
):
    # The closing clause used to say "smc engages only at an offset it has read
    # locked" here, where the floor was read locked and D12 still refuses (m2
    # §12.12 D12, amended by #487): the clause is true whether or not it was seen.
    with _stand(_first_lock(factors={"10x": -6.0}), offset=FLOOR) as stand:
        _see(stand)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == CONTRADICTS.format(
            factor="-6", larger="smaller", direction="decreasing"
        )
        assert refused.value.how_to_force == ""
        assert stand.core.log == []


def test_a_first_lock_on_a_stand_with_no_turret_skips_the_factors_check_and_logs_only_its_own_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # No objective turret: the label reads None, no factor can exist, so D12 does
    # not apply and nothing is logged for it (m2 §12.12 D12, amended by #487). A
    # contradicting factor is declared on purpose: it must not be read.
    core = _ti2_core(turret=False)
    core.setPosition("ZDrive", Z0)
    core.setPosition("PFSOffset", FLOOR)
    with _ti2(_first_lock(factors={"10x": -6.0}), core=core) as stand:
        _plane_follows_the_offset(stand)
        with caplog.at_level(logging.DEBUG, logger="smc.hardware.backends.mm"):
            assert stand.af.engage() is True
        assert stand.core.log == [ON]
        assert [
            record.getMessage()
            for record in caplog.records
            if record.name == "smc.hardware.backends.mm"
        ] == [
            "autofocus PFS: a first lock from the offset's floor (5000 PFSOffset "
            "units, m2 §12.10): Z may move away from the sample, and at most 50 µm "
            "toward it"
        ]


def test_a_first_lock_whose_turret_cannot_be_read_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Not the no-turret case: the read raises before D12 is reached (FM-19), so a
    # turret that does not answer is a fault and not "no factor".
    with _stand(_first_lock(factors={"10x": 6.0}), offset=FLOOR) as stand:
        _plane_follows_the_offset(stand)
        read_label = stand.core.getStateLabel

        def get_state_label(label: str) -> str:
            if label == "Nosepiece":
                raise RuntimeError("turret does not answer")
            return read_label(label)

        monkeypatch.setattr(stand.core, "getStateLabel", get_state_label)
        with pytest.raises(HardwareError) as unread:
            stand.af.engage()
        assert str(unread.value) == (
            "objective_turret: getStateLabel('Nosepiece') failed (turret does not "
            "answer); check the device: power, cable, another program holding it"
        )
        assert stand.core.log == []


# D12 is read only where the one-sided band would be built (m2 §12.12 D12, "Where"):
# with a contradicting factor, every other path keeps its own outcome. A check
# hoisted earlier survived the suite (adversarial review of #349).
CONTRADICTING = {"10x": -6.0}  # on a "decreasing" stand


def test_a_contradicting_factor_with_the_autofocus_searching_at_the_floor_keeps_d9s_switch_off() -> (
    None
):
    # D12's refusal sends nothing: here it would leave PFS searching toward the
    # floor's plane (FM-19).
    with _stand(_first_lock(factors=CONTRADICTING), offset=FLOOR) as stand:
        stand.engage_directly(lockable=False)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(switched=SWITCHED, advice=FROM_BELOW)
        assert stand.core.log == [OFF]
        assert stand.af.is_engaged() is False


def test_a_contradicting_factor_with_a_condition_missing_names_the_condition() -> None:
    profile = _first_lock(z_away_from_sample=None, factors={"10x": 6.0})
    with _stand(profile, offset=FLOOR) as stand:
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()
        assert str(refused.value) == _unseen_at(
            advice=NO_FIRST_LOCK.format(missing="[safety] z_away_from_sample")
        )
        assert stand.core.log == []


def test_a_contradicting_factor_does_not_refuse_the_floor_with_the_autofocus_locked() -> (
    None
):
    # Locked at the floor by the operator: D1's seen offset, no first lock.
    with _stand(_first_lock(factors=CONTRADICTING), offset=FLOOR) as stand:
        stand.engage_directly()
        assert stand.af.is_locked() is True
        stand.core.log.clear()
        assert stand.af.engage() is True
        assert stand.core.log == [ON]


def test_a_contradicting_factor_does_not_refuse_a_seen_offset_or_its_relock() -> None:
    with _stand(_first_lock(factors=CONTRADICTING), offset=SEEN_OFFSET) as stand:
        _see(stand)
        assert stand.af.engage() is True
        assert stand.core.log == [ON]
        stand.core.log.clear()
        assert stand.z.move_by_um(1.0) == Z0 + 1.0
        assert stand.core.log == [OFF, f"setPosition('ZDrive', {Z0 + 1.0})", ON]
        assert stand.af.is_locked() is True


def test_a_retry_after_a_first_locks_trip_is_a_first_lock_again() -> None:
    # D13: nothing refuses a retry. It starts where the trip left Z, so a series
    # rises by R each time, bounded by the Z soft limits alone (D11).
    with _stand(_first_lock(**RISE), offset=FLOOR) as stand:
        _jumps_to(stand, Z0 + 8.0)
        with pytest.raises(AutofocusExcursionError) as first:
            stand.af.engage()
        assert (first.value.z_start_um, first.value.z_um) == (Z0, Z0 + 8.0)
        stand.core.log.clear()
        _jumps_to(stand, Z0 + 16.0)
        with pytest.raises(AutofocusExcursionError) as second:
            stand.af.engage()
        assert str(second.value) == TOWARD.format(
            z_start=Z0 + 8.0, z_um=Z0 + 16.0, bound=R_BOUND
        )
        assert second.value.z_start_um == first.value.z_um
        assert stand.core.log == [ON, OFF]


def test_a_first_lock_below_the_floor_that_drops_past_the_z_soft_limit_says_set_the_floor() -> (
    None
):
    # Measured in planning #349: from 4269.44 to 3614.94 µm. "Raise the floor" cannot
    # help an offset that is already below it (m2 §12.12 D14).
    profile = _first_lock(z_soft_limits_um=(4000.0, 4350.0))
    with _stand(profile, offset=4000.0) as stand:
        _plane_follows_the_offset(stand)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert str(jumped.value) == (
            f"autofocus PFS: Z went from {Z0:.2f} µm to 3614.94 µm while it engaged "
            "from the offset's floor, outside the soft limits [4000, 4350] µm; it was "
            "switched off. The offset (4000 PFSOffset units) is below its floor (5000 "
            "PFSOffset units), and its plane lies past the Z soft limits, away from the "
            "sample: set the offset to its floor and engage again (m2 §12.12 D14). The "
            "guard reads Z every 10 ms: it stops PFS once a jump is read, it does not "
            "prevent one"
        )
        assert (jumped.value.z_start_um, jumped.value.z_um) == (
            Z0,
            Z0 + (4000.0 - SEEN_OFFSET) / 6.0,
        )
        assert stand.core.log == [ON, OFF]


def test_the_advice_to_set_the_floor_on_a_device_that_truncates_is_followed_to_the_same_offset_and_says_so_each_time() -> (
    None
):
    # The circle of m2 §12.12.1 end to end, on the real autofocus over a core that holds
    # whole units: the floor 7927.5 reads 7927, a first lock from there drops Z past the
    # 4000 µm soft limit and says "set the offset to its floor" (D14), and following it
    # lands at 7927 again. D16 says so each time, before any engage (FM-237).
    core = _ti2_core()
    core.hold_whole_units("PFSOffset")
    profile = _first_lock(
        autofocus_offset_soft_limits=(7927.5, 12000.0),
        z_soft_limits_um=(4000.0, 4350.0),
    )
    with _stand(profile, offset=7927.0, core=core) as stand:
        _jumps_to(stand, 3614.94)
        with pytest.raises(AutofocusExcursionError) as jumped:
            stand.af.engage()
        assert "set the offset to its floor and engage again" in str(jumped.value)

        for _ in range(2):
            assert set_autofocus_offset(stand.microscope, None) == DriveResult(
                "offset 7927 PFSOffset units, although 7927.5 was asked: below the "
                "floor, so setting the floor again may change nothing; either this "
                "device does not hold the floor as written (set the floor, [safety] "
                "autofocus_offset_soft_limits, to a value it holds) or it did not "
                "take the write (read the offset again and check the stand) (m2 "
                "§12.12 D16)",
                reached=False,
            )
            assert stand.core.getPosition("PFSOffset") == 7927.0
