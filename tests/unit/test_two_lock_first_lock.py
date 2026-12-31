"""Two locks: the first reads the place's constant, the second lands 10 µm under (m2 §12.14.4, #1047).

The harness of ``test_seeded_first_lock.py``: the Ti2-E fake, Z by eye 4234.60 µm, the offset at
the floor with PFS off, intercept 3020.3 µm, 0.1575 µm per unit, R 5 µm, E 50 µm, the offset's
soft limits (0, 20000), and PFS once locked driving Z to ``3020.3 + shift + 0.1575 x offset``. The
law here has ``probe_below_um = 80.0`` unless a test names another. The plates of 2026-12-09 to
2026-12-15 put the constant -66 to +57 µm off the law (m2 §12.14.1). Messages are compared whole
(FM-45).
"""

from __future__ import annotations

import logging
import sys
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import pytest
from test_engage_guard import _stand
from test_mm_autofocus import LOCK_S, OFF, ON, Stand
from test_seeded_first_lock import (
    EYE_Z_UM,
    LAW,
    LOGGER,
    _at_the_floor,
    _lines,
    _seeded_profile,
    _state,
    _write,
)

from smc.hardware.backends import mm
from smc.hardware.errors import (
    AutofocusExcursionError,
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.hardware.profile import Profile
from smc.hardware.safety import Safety

PROBE_LAW = {**LAW, "probe_below_um": 80.0}
PROBE = 7201.0  # floor((4234.60 - 80 - 3020.3) / 0.1575)
RETURN = "setPosition('ZDrive', 4234.6)"
PROBE_LINE = (
    "autofocus PFS: a first lock seeded from the offset law of '10x' (session 8 (#839)): "
    "offset {offset} PFSOffset units for Z {target} µm, {below} µm under Z 4234.60 µm, the "
    "first of two locks; Z may move away from the sample, and at most 5 µm toward it"
)
READ_LINE = (
    "autofocus PFS: the first lock reads Z {z} µm at offset 7201 PFSOffset units (3 reads "
    "within 0.00 µm): here the law's constant is {c} µm, not 3020.30 µm ({d} µm); off, and Z "
    "back to 4234.60 µm for the second lock"
)
SECOND_LINE = (
    "autofocus PFS: a second lock from this place's constant ({c} µm): offset {offset} "
    "PFSOffset units for Z 4224.60 µm, 10 µm under Z 4234.60 µm; Z may move away from the "
    "sample, and at most 5 µm toward it"
)
LANDED_LINE = "autofocus PFS: the second lock reads Z {z} µm, {d} µm under Z 4234.60 µm"
NOT_TAKEN = (
    "autofocus PFS: the second lock is not taken: {why}; the first lock holds at offset 7201 "
    "PFSOffset units, 80 µm under Z 4234.60 µm by the law's aim: finish with the knob"
)
GUARDS = "The guard reads Z every 10 ms: it stops PFS once a jump is read, it does not prevent one"
STOPPED = (
    "`z ZDrive`: it was stopped during autofocus: engage, so autofocus PFS was left off; read "
    "the position before moving on"
)


@pytest.fixture(autouse=True)
def no_read_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    # Read at call time: the three reads under the first lock need no pause on a fake.
    monkeypatch.setattr(mm, "_CONSTANT_READ_GAP_S", 0.0)


def _probe_profile(*, law: dict[str, Any] | None = None, **safety: Any) -> Profile:
    return _seeded_profile(laws={"10x": law or PROBE_LAW}, **safety)


def _two_locks(
    *, shift_um: float = 0.0, profile: Profile | None = None, dry_run: bool = False
) -> AbstractContextManager[Stand]:
    return _at_the_floor(
        profile or _probe_profile(), shift_um=shift_um, dry_run=dry_run
    )


def _plane(stand: Stand, shift_um: float) -> None:
    """PFS, once locked, drives Z to the law's plane moved by ``shift_um``."""
    core = stand.core
    core.autofocus_target_um = lambda: (
        3020.3 + shift_um + 0.1575 * core.getPosition("PFSOffset")
    )


def _after_the_first_lock(
    monkeypatch: pytest.MonkeyPatch,
    stand: Stand,
    arm: Callable[[], None],
    *,
    after: int = 1,
) -> None:
    """Run ``arm`` once the ``after``-th ``_engage`` of the next ``engage()`` has returned."""
    autofocus = _state(stand)
    original = autofocus._engage
    calls = [0]

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        ended = original(*args, **kwargs)
        calls[0] += 1
        if calls[0] == after:
            arm()
        return ended

    monkeypatch.setattr(autofocus, "_engage", wrapper)


def _info(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The autofocus's INFO lines about the locks, in order."""
    return [line for line in _lines(caplog, logging.INFO) if "lock" in line]


# --- the plates of #1047 ---------------------------------------------------------------------


def test_a_plate_66_um_under_the_law_ends_10_um_under_the_eye_after_two_locks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _two_locks(shift_um=-66.0) as stand:
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.af.offset_native() == 8065.0
        z_um = stand.z.position_um()
        assert z_um == pytest.approx(4224.5375)
        assert 9.0 < EYE_Z_UM - z_um < 11.0
        assert stand.core.log == [
            _write(PROBE),
            ON,
            OFF,
            RETURN,
            _write(8065.0),
            ON,
        ]
        assert _info(caplog) == [
            PROBE_LINE.format(offset="7201", target="4154.60", below="80"),
            READ_LINE.format(z="4088.46", c="2954.30", d="-66.00"),
            SECOND_LINE.format(c="2954.30", offset="8065"),
            LANDED_LINE.format(z="4224.54", d="10.06"),
        ]
        assert _state(stand)._seeds == {}
        assert stand.af.is_locked() is True


def test_a_plate_57_um_over_the_law_ends_10_um_under_the_eye_after_two_locks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _two_locks(shift_um=57.0) as stand:
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.af.offset_native() == 7284.0
        assert stand.z.position_um() == pytest.approx(4224.53)
        assert stand.core.log == [
            _write(PROBE),
            ON,
            OFF,
            RETURN,
            _write(7284.0),
            ON,
        ]
        assert READ_LINE.format(z="4211.46", c="3077.30", d="+57.00") in _info(caplog)


def test_the_probe_is_aimed_at_the_laws_own_probe_below_um(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # floor((4234.60 - 60 - 3020.3) / 0.1575) = 7328: the key, not a number in code.
    profile = _probe_profile(law={**LAW, "probe_below_um": 60.0})
    with _two_locks(profile=profile) as stand:
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.core.log[0] == _write(7328.0)
        assert stand.z.position_um() == pytest.approx(4224.545)
        assert _info(caplog)[0] == PROBE_LINE.format(
            offset="7328", target="4174.60", below="60"
        )


def test_two_locks_read_the_z_soft_limits_once_per_seed_check_and_second_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The seed, its engage's check, the second lock, its engage's check (m4 §15.4 D15).
    reads: Counter[str] = Counter()

    def counting(self: Safety) -> tuple[float, float] | None:
        reads[sys._getframe(1).f_code.co_name] += 1
        return self.declared_z_soft_limits_um

    with _two_locks(shift_um=-66.0) as stand:
        monkeypatch.setattr(Safety, "z_soft_limits_um", property(counting))
        assert stand.af.engage() is True
    # The offset's write reads them too (``_check_implied_z``), outside an engage.
    assert reads.pop("_check_implied_z") == 2
    assert reads == {"_seed_first_lock": 1, "_check_engage": 2, "_second_lock": 1}


def test_a_law_without_probe_below_um_takes_one_seeded_lock() -> None:
    with _two_locks(profile=_seeded_profile()) as stand:
        assert stand.af.engage() is True

        assert stand.core.log == [_write(7646.0), ON]


def test_a_probe_whose_plane_lies_above_the_eye_by_more_than_r_trips_and_names_the_law() -> (
    None
):
    # The plane 90 µm over the law: the probe's lands at 4244.46, past R above Z by eye.
    with _two_locks(shift_um=90.0) as stand:
        with pytest.raises(AutofocusExcursionError) as tripped:
            stand.af.engage()

        z_um = 3020.3 + 90.0 + 0.1575 * PROBE
        assert str(tripped.value) == (
            f"autofocus PFS: Z went from 4234.60 µm to {z_um:.2f} µm while it engaged at "
            "the offset law's seed, more than [safety] first_lock_max_rise_um (5 µm) toward "
            "the sample; it was switched off. The seed's plane is not below where Z started: "
            "the offset law of '10x' misses by more than [safety] first_lock_max_rise_um "
            "(5 µm) here. Engage again: the next first lock at this objective goes from the "
            f"floor (m2 §12.14 D24). {GUARDS}"
        )
        assert stand.core.log == [_write(PROBE), ON, OFF]
        assert _state(stand)._seed_tripped == frozenset({"10x"})

        stand.core.setPosition("ZDrive", EYE_Z_UM)
        stand.core.log.clear()
        assert stand.af.engage() is True
        assert stand.core.log == [_write(0.0), ON]


# --- D32: no second lock, the first one holds --------------------------------------------------


def _reads_under_the_lock(
    monkeypatch: pytest.MonkeyPatch, stand: Stand, reads: list[Callable[[float], float]]
) -> None:
    """Once the first lock returned, the next Z reads are ``reads`` applied to the stored Z."""
    core = stand.core
    real = core.getPosition
    left: list[Callable[[float], float]] = []

    def reading(label: str | None = None) -> float:
        value = real(label)
        if left and label in (None, "ZDrive"):
            return left.pop(0)(value)
        return value

    monkeypatch.setattr(core, "getPosition", reading)
    _after_the_first_lock(monkeypatch, stand, lambda: left.extend(reads))


def test_lock_z_reads_that_disagree_keep_the_first_lock_and_warn(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _two_locks(shift_um=-66.0) as stand:
        _reads_under_the_lock(
            monkeypatch,
            stand,
            [lambda _: 4088.00, lambda _: 4089.20, lambda _: 4088.10],
        )
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.af.offset_native() == PROBE
        assert stand.core.log == [_write(PROBE), ON]
        why = (
            "Z read 4088.00, 4089.20 and 4088.10 µm under the lock, more than [autofocus] "
            "settle_tolerance_um (0.5 µm) apart"
        )
        assert _lines(caplog, logging.WARNING) == [NOT_TAKEN.format(why=why)]
        assert not [line for line in _info(caplog) if "constant" in line]
        assert stand.af.is_locked() is True


def test_one_late_lock_z_read_keeps_the_first_lock(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One read 8 µm late (#1044) among three: refused by the spread, never outvoted (D30).
    with _two_locks(shift_um=-66.0) as stand:
        _reads_under_the_lock(
            monkeypatch,
            stand,
            [lambda z: z - 8.0, lambda z: z, lambda z: z],
        )
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.core.log == [_write(PROBE), ON]
        why = (
            "Z read 4080.46, 4088.46 and 4088.46 µm under the lock, more than [autofocus] "
            "settle_tolerance_um (0.5 µm) apart"
        )
        assert _lines(caplog, logging.WARNING) == [NOT_TAKEN.format(why=why)]


def test_a_lock_z_read_that_is_no_number_keeps_the_first_lock(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _two_locks(shift_um=-66.0) as stand:
        _reads_under_the_lock(
            monkeypatch,
            stand,
            [lambda z: z, lambda _: float("nan"), lambda z: z],
        )
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.core.log == [_write(PROBE), ON]
        why = "Z could not be read under the lock (it read 4088.46, nan and 4088.46 µm)"
        assert _lines(caplog, logging.WARNING) == [NOT_TAKEN.format(why=why)]


def test_a_lock_z_read_that_fails_keeps_the_first_lock_and_warns(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(_: float) -> float:
        raise RuntimeError("ZDrive: no answer")

    with _two_locks(shift_um=-66.0) as stand:
        _reads_under_the_lock(monkeypatch, stand, [lambda z: z, fails])
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.core.log == [_write(PROBE), ON]
        why = (
            "Z could not be read under the lock (focus: getPosition('ZDrive') failed (ZDrive: "
            "no answer); check the device: power, cable, another program holding it)"
        )
        assert _lines(caplog, logging.WARNING) == [NOT_TAKEN.format(why=why)]
        assert stand.af.is_locked() is True


def test_a_second_seed_above_the_offsets_soft_limit_keeps_the_first_lock(
    caplog: pytest.LogCaptureFixture,
) -> None:
    profile = _probe_profile(autofocus_offset_soft_limits=(0.0, 8000.0))
    with _two_locks(shift_um=-66.0, profile=profile) as stand:
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.core.log == [_write(PROBE), ON]
        why = (
            "with this place's constant (2954.30 µm), the law gives offset 8065 for Z "
            "4224.60 µm, above the offset's soft limits (8000)"
        )
        assert _lines(caplog, logging.WARNING) == [NOT_TAKEN.format(why=why)]


def test_a_probes_plane_past_the_z_soft_limits_takes_the_floor_and_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The probe's plane 4154.60 under the lower Z limit 4200, Z by eye inside: no probe is
    # written (FM-90), and the floor's first lock is taken, one lock (D30: no constant from it).
    profile = _probe_profile(z_soft_limits_um=(4200.0, 4350.0))
    with _two_locks(profile=profile) as stand:
        with (
            caplog.at_level(logging.WARNING, logger=LOGGER),
            pytest.raises(AutofocusExcursionError),
        ):
            stand.af.engage()

        assert _write(PROBE) not in stand.core.log
        assert RETURN not in stand.core.log
        why = (
            "the law puts the seed's plane at Z 4154.60 µm, outside the Z soft limits "
            "[4200, 4350] µm"
        )
        assert (
            "autofocus PFS: the first lock is not seeded from the offset law of '10x': "
            f"{why}; it goes from the floor (0 PFSOffset units), and Z drops to the floor's "
            "plane"
        ) in _lines(caplog, logging.WARNING)


def test_a_second_seeds_plane_past_the_z_soft_limits_keeps_the_first_lock(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The limits are read again for the second lock, and a read can differ (m4 §15.4 D15): with
    # one value the plane would always lie between two that were checked inside (m2 §12.14.6).
    def narrowed(self: Safety) -> tuple[float, float] | None:
        if sys._getframe(1).f_code.co_name == "_second_lock":
            return (4230.0, 4350.0)
        return self.declared_z_soft_limits_um

    with _two_locks(shift_um=-66.0) as stand:
        monkeypatch.setattr(Safety, "z_soft_limits_um", property(narrowed))
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.core.log == [_write(PROBE), ON]
        assert stand.af.offset_native() == PROBE
        why = (
            "with this place's constant (2954.30 µm), the seed's plane lies at Z 4224.60 µm, "
            "outside the Z soft limits [4230, 4350] µm"
        )
        assert _lines(caplog, logging.WARNING) == [NOT_TAKEN.format(why=why)]
        assert stand.af.is_locked() is True


# --- D33: failures between the locks and in the second -----------------------------------------


def test_a_z_stop_between_the_locks_leaves_it_off_and_the_probe_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _two_locks(shift_um=-66.0) as stand:
        _after_the_first_lock(monkeypatch, stand, stand.z.stop)
        with pytest.raises(MotionStoppedError) as stopped:
            stand.af.engage()

        assert str(stopped.value) == STOPPED
        assert stand.af.is_engaged() is False
        assert _state(stand)._seeds == {"10x": PROBE}
        assert _write(8065.0) not in stand.core.log
        assert RETURN not in stand.core.log

        # The next press is a first lock again, from Z now: a new probe, 6274 from Z 4088.46.
        monkeypatch.undo()
        monkeypatch.setattr(mm, "_CONSTANT_READ_GAP_S", 0.0)
        stand.core.log.clear()
        assert stand.af.engage() is True
        assert stand.core.log[0] == _write(6274.0)


@pytest.mark.parametrize(
    "when",
    [
        "before the first read",
        "between two reads",
        "before its switch-off",
        "while the lock is read",
    ],
)
def test_a_halt_during_the_reads_of_the_constant_is_raised_and_the_probe_pending(
    caplog: pytest.LogCaptureFixture, when: str
) -> None:
    # The emergency stop switches PFS off: read as a lost lock (FM-64), it ended the engage in
    # ``False`` with "engage again", which the halt refuses (m2 §12.14.6 D36).
    with _two_locks(shift_um=-66.0) as stand:
        with pytest.MonkeyPatch.context() as patch:
            microscope = stand.microscope
            if when == "before the first read":
                _after_the_first_lock(patch, stand, microscope.stop)
            elif when in ("between two reads", "before its switch-off"):
                # The halt is set before the stop switches PFS off: a lock read in between
                # still holds, and reads apart would end the engage in ``True`` (halted).
                early = when == "before its switch-off"

                def stopping(z_um: float) -> float:
                    microscope.stop()
                    return z_um + 5.0 if early else z_um

                _reads_under_the_lock(patch, stand, [lambda z: z, stopping])
                if early:
                    patch.setattr(_state(stand), "_first_lock_lost", lambda probe: "")
            else:
                autofocus = _state(stand)
                lost = autofocus._first_lock_lost

                def stopped_meanwhile(probe: Any) -> str:
                    microscope.stop()
                    return str(lost(probe))

                patch.setattr(autofocus, "_first_lock_lost", stopped_meanwhile)
            with (
                caplog.at_level(logging.WARNING, logger=LOGGER),
                pytest.raises(MicroscopeHaltedError),
            ):
                stand.af.engage()

        assert not [
            line for line in _lines(caplog, logging.WARNING) if "engage again" in line
        ]
        assert _state(stand)._seeds == {"10x": PROBE}
        assert stand.af.is_engaged() is False
        assert RETURN not in stand.core.log
        assert _write(8065.0) not in stand.core.log

        # The next press is a first lock again, from Z then: a new probe, 6274 from Z 4088.46.
        stand.microscope.resume()
        stand.core.log.clear()
        assert stand.af.engage() is True
        assert stand.core.log[0] == _write(6274.0)


def test_a_return_move_that_faults_leaves_it_off_and_the_probe_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        set_position = core.setPosition
        armed = [False]

        def faulting(label: str, value: float) -> None:
            if armed[0] and label == "ZDrive":
                raise RuntimeError("ZDrive: Unsupported device command (11)")
            set_position(label, value)

        monkeypatch.setattr(core, "setPosition", faulting)
        _after_the_first_lock(monkeypatch, stand, lambda: armed.__setitem__(0, True))
        with pytest.raises(HardwareError, match="Unsupported device command"):
            stand.af.engage()

        assert stand.af.is_engaged() is False
        assert _state(stand)._seeds == {"10x": PROBE}
        # The move that raised is stopped (FM-17), and nothing is relocked (FM-88).
        assert core.log == [_write(PROBE), ON, OFF, "stop('ZDrive')"]


def test_a_switch_off_between_the_locks_that_faults_is_raised_with_the_probe_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        enable = core.enableContinuousFocus
        armed = [False]

        def faulting(on: bool) -> None:
            if armed[0] and not on:
                raise RuntimeError("PFS: no answer")
            enable(on)

        monkeypatch.setattr(core, "enableContinuousFocus", faulting)
        _after_the_first_lock(monkeypatch, stand, lambda: armed.__setitem__(0, True))
        with pytest.raises(HardwareError) as faulted:
            stand.af.engage()

        # It is still on and locked: the error says it may move Z (FM-127, FM-155; D33).
        assert str(faulted.value) == (
            "autofocus PFS: it could not be switched off for the second lock (autofocus: "
            "enableContinuousFocus(False) failed (PFS: no answer); check the device: power, "
            "cable, another program holding it); it may still be on and move Z: stop() and "
            "check the stand, then resume()"
        )
        assert stand.af.is_engaged() is True
        assert _state(stand)._seeds == {"10x": PROBE}
        assert RETURN not in core.log
        assert _write(8065.0) not in core.log


def test_a_first_lock_that_does_not_come_takes_no_second_lock() -> None:
    with _two_locks(shift_um=-66.0) as stand:
        stand.core.autofocus_lockable = False
        assert stand.af.engage(timeout_s=LOCK_S) is False

        assert stand.af.is_engaged() is False
        assert _state(stand)._seeds == {"10x": PROBE}
        assert stand.core.log == [_write(PROBE), ON, OFF]


def test_an_objective_turned_under_the_first_lock_takes_no_second_lock_and_moves_no_z(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A turn at the stand once the first lock returned: Z must not go toward the sample
    # with the 40x in place, nor the 10x's seed be written over its offset.
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        _after_the_first_lock(monkeypatch, stand, lambda: core.setState("Nosepiece", 2))
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is False

        assert RETURN not in core.log
        assert _write(8065.0) not in core.log
        assert stand.af.is_engaged() is False
        assert _state(stand)._seeds == {"10x": PROBE}
        assert _lines(caplog, logging.WARNING) == [
            "autofocus PFS: the second lock is not taken: the objective in place is now "
            "'40x', not '10x'; switched off, and Z was not moved: engage again"
        ]


def test_a_lock_lost_under_the_first_lock_returns_false_and_switches_it_off(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Reads that spread because PFS lost the lock must not be told "the first lock holds".
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        _after_the_first_lock(
            monkeypatch, stand, lambda: setattr(core, "autofocus_lockable", False)
        )
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is False

        assert core.log == [_write(PROBE), ON, OFF]
        assert stand.af.is_engaged() is False
        assert _state(stand)._seeds == {"10x": PROBE}
        assert _lines(caplog, logging.WARNING) == [
            "autofocus PFS: the second lock is not taken: it no longer reads locked; "
            "switched off, and Z was not moved: engage again"
        ]


def test_a_second_write_the_device_ignores_is_refused_not_engaged_at_the_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The offset still reads the probe, which the first lock saw: engaged under D1's band, PFS
    # would drop Z 146 µm from the eye. Pending again, it is no longer seen, and is refused.
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        set_position = core.setPosition
        armed = [False]

        def ignoring(label: str, value: float) -> None:
            if not (armed[0] and label == "PFSOffset"):
                set_position(label, value)

        monkeypatch.setattr(core, "setPosition", ignoring)
        _after_the_first_lock(monkeypatch, stand, lambda: armed.__setitem__(0, True))
        with pytest.raises(SafetyRefusedError, match="has not been seen locked"):
            stand.af.engage()

        assert core.log.count(ON) == 1
        assert stand.z.position_um() == pytest.approx(EYE_Z_UM)
        assert stand.af.is_engaged() is False


def test_a_second_lock_that_does_not_come_returns_false_with_the_second_seed_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        set_position = core.setPosition

        def unlockable_from_the_second_seed(label: str, value: float) -> None:
            # No lock from the second seed on: the first one held, the second never comes.
            set_position(label, value)
            if label == "PFSOffset" and value == 8065.0:
                core.autofocus_lockable = False

        monkeypatch.setattr(core, "setPosition", unlockable_from_the_second_seed)
        assert stand.af.engage(timeout_s=LOCK_S) is False

        assert stand.af.is_engaged() is False
        assert _state(stand)._seeds == {"10x": 8065.0}
        assert core.log == [_write(PROBE), ON, OFF, RETURN, _write(8065.0), ON, OFF]


def test_a_second_seed_whose_plane_lies_above_the_eye_by_more_than_r_trips_and_names_the_constant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Once the first lock read the place, the plane moves 20 µm up: the second seed's lands
    # 9.94 µm over Z by eye, past R. The constant missed, not the law.
    with _two_locks(shift_um=-66.0) as stand:
        _after_the_first_lock(monkeypatch, stand, lambda: _plane(stand, -46.0))
        with pytest.raises(AutofocusExcursionError) as tripped:
            stand.af.engage()

        z_um = 3020.3 - 46.0 + 0.1575 * 8065
        assert str(tripped.value) == (
            f"autofocus PFS: Z went from 4234.60 µm to {z_um:.2f} µm while it engaged at "
            "the second seed, from this place's constant, more than [safety] "
            "first_lock_max_rise_um (5 µm) toward the sample; it was switched off. The "
            "second seed's plane is not below where Z started: this place's constant, read "
            "under the first lock (2954.30 µm), misses by more than [safety] "
            "first_lock_max_rise_um (5 µm) here. Engage again: the next first lock at this "
            f"objective goes from the floor (m2 §12.14 D24). {GUARDS}"
        )
        assert _state(stand)._seed_tripped == frozenset({"10x"})
        assert stand.af.is_engaged() is False


def test_a_second_lock_past_the_soft_limit_names_the_constant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Once the first lock read the place, the plane drops far under the lower Z limit (10 µm):
    # the constant is wrong there, and the law it corrected is not named (m2 §12.14.6 D38).
    with _two_locks(shift_um=-66.0) as stand:
        _after_the_first_lock(monkeypatch, stand, lambda: _plane(stand, -4300.0))
        with pytest.raises(AutofocusExcursionError) as tripped:
            stand.af.engage()

        z_um = 3020.3 - 4300.0 + 0.1575 * 8065
        assert str(tripped.value) == (
            f"autofocus PFS: Z went from 4234.60 µm to {z_um:.2f} µm while it engaged at "
            "the second seed, from this place's constant, outside the soft limits "
            "[10, 4350] µm; it was switched off. The second seed's plane lies past the Z "
            "soft limits, away from the sample: this place's constant, read under the first "
            "lock (2954.30 µm), is wrong here. Engage again: the next first lock at this "
            f"objective goes from the floor (m2 §12.14 D24). {GUARDS}"
        )
        assert _state(stand)._seed_tripped == frozenset({"10x"})
        assert stand.af.is_engaged() is False


def test_a_second_seed_whose_state_cannot_be_read_names_the_constant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 8065 was already read locked, so what the state reads decides the band (§12.11 D9): once
    # the second seed is written the state cannot be read, and the text names the constant the
    # seed was aimed from, not the law (m2 §12.14.6 D38).
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        autofocus = _state(stand)
        autofocus._seen = {"10x": frozenset({8065.0})}
        set_position = core.setPosition

        def unreadable() -> bool:
            raise RuntimeError("PFS did not answer")

        def unreadable_from_the_second_seed(label: str, value: float) -> None:
            set_position(label, value)
            if label == "PFSOffset" and value == 8065.0:
                # The fake's lock read calls the state's, which would fail first.
                monkeypatch.setattr(core, "isContinuousFocusLocked", lambda: False)
                monkeypatch.setattr(core, "isContinuousFocusEnabled", unreadable)

        monkeypatch.setattr(core, "setPosition", unreadable_from_the_second_seed)
        with pytest.raises(SafetyRefusedError) as refused:
            stand.af.engage()

        text = str(refused.value)
        assert text.startswith(
            "autofocus PFS: not engaged: its state could not be read ("
        )
        assert text.endswith(
            "); at the second seed, from this place's constant (8065 PFSOffset units), "
            "whether it is off decides how far Z may move toward the sample (m2 §12.11 D9), "
            "so it was not switched on"
        )
        assert "PFS did not answer" in text
        assert "offset law" not in text
        assert core.log.count(ON) == 1


def test_the_second_locks_band_is_anchored_at_the_eye_when_the_return_reads_high(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The return's end read and the check's Z read are 8 µm high (#1044): a band on that read
    # would bound Z at eye + 13 and let a plane at eye + 7 through. Anchored at Z by eye, R
    # bounds it at eye + 5, and it trips (m2 §12.14.4 D31).
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core

        def arm() -> None:
            core.make_landings_off("ZDrive", 8.0, reads=2)
            core.autofocus_target_um = lambda: EYE_Z_UM + 7.0

        _after_the_first_lock(monkeypatch, stand, arm)
        with pytest.raises(AutofocusExcursionError) as tripped:
            stand.af.engage()

        assert tripped.value.z_start_um == EYE_Z_UM
        assert tripped.value.z_um == pytest.approx(EYE_Z_UM + 7.0)
        assert _state(stand)._seed_tripped == frozenset({"10x"})


def test_a_second_seed_the_device_does_not_hold_is_not_labelled_a_seed(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The device clamps the second write to 8000 (FM-119): the lock would not go from the
    # seed, so it is not one, and the check refuses the unseen offset with nothing switched on.
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        set_position = core.setPosition
        armed = [False]

        def clamping(label: str, value: float) -> None:
            if armed[0] and label == "PFSOffset":
                value = min(value, 8000.0)
            set_position(label, value)

        monkeypatch.setattr(core, "setPosition", clamping)
        _after_the_first_lock(monkeypatch, stand, lambda: armed.__setitem__(0, True))
        with (
            caplog.at_level(logging.WARNING, logger=LOGGER),
            pytest.raises(SafetyRefusedError, match="has not been seen locked"),
        ):
            stand.af.engage()

        assert core.log.count(ON) == 1
        assert (
            "autofocus PFS: the second seed 8065 PFSOffset units for objective '10x' read "
            "back 8000; the second lock is not seeded"
        ) in _lines(caplog, logging.WARNING)
        assert stand.af.is_engaged() is False


# --- what takes no second lock -----------------------------------------------------------------


def test_dry_run_with_a_probe_law_sends_nothing_and_returns_true() -> None:
    with _two_locks(dry_run=True) as stand:
        assert stand.af.engage() is True

        assert stand.core.log == []
        assert stand.af.offset_native() == 0.0
        assert _state(stand)._seeds == {}


def test_a_first_lock_from_the_floor_takes_no_second_lock() -> None:
    # Z by eye above the law's range: the floor's first lock, one lock, no Z move (D30).
    with _at_the_floor(_probe_profile(), z_um=4300.0) as stand:
        assert stand.af.engage() is True

        assert stand.core.log == [ON]
        assert stand.z.position_um() == pytest.approx(3020.3)


# --- an "increasing" stand: both aims lie over Z by eye ----------------------------------------


def test_an_increasing_stand_takes_two_locks_over_the_eye_and_says_over(
    caplog: pytest.LogCaptureFixture,
) -> None:
    law = {
        **LAW,
        "intercept_um": 5000.0,
        "um_per_unit": -0.1575,
        "probe_below_um": 80.0,
    }
    profile = _seeded_profile(
        laws={"10x": law},
        z_away_from_sample="increasing",
        z_soft_limits_um=(10.0, 4500.0),
    )
    with _stand(profile, offset=0.0, z_um=EYE_Z_UM) as stand:
        core = stand.core
        # The plane 66 µm further from the sample than the law: the probe lands 146 µm over.
        core.autofocus_target_um = lambda: (
            5066.0 - 0.1575 * core.getPosition("PFSOffset")
        )
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        # The probe floor((4314.60 - 5000) / -0.1575) = 4351, then from the constant 5066.00,
        # floor((4244.60 - 5066) / -0.1575) = 5215: its plane 4244.64, 10.04 µm over.
        assert core.log == [_write(4351.0), ON, OFF, RETURN, _write(5215.0), ON]
        assert stand.z.position_um() == pytest.approx(5066.0 - 0.1575 * 5215)
        assert _info(caplog)[-2:] == [
            "autofocus PFS: a second lock from this place's constant (5066.00 µm): offset "
            "5215 PFSOffset units for Z 4244.60 µm, 10 µm over Z 4234.60 µm; Z may move "
            "away from the sample, and at most 5 µm toward it",
            "autofocus PFS: the second lock reads Z 4244.64 µm, 10.04 µm over Z 4234.60 µm",
        ]


def test_an_increasing_stands_second_band_is_anchored_at_the_eye_when_the_return_reads_low(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The mirror of the decreasing case: the return reads 8 µm low (toward the sample here), a
    # band on that read would let a plane at eye - 7 through; anchored at Z by eye, it trips.
    law = {
        **LAW,
        "intercept_um": 5000.0,
        "um_per_unit": -0.1575,
        "probe_below_um": 80.0,
    }
    profile = _seeded_profile(
        laws={"10x": law},
        z_away_from_sample="increasing",
        z_soft_limits_um=(10.0, 4500.0),
    )
    with _stand(profile, offset=0.0, z_um=EYE_Z_UM) as stand:
        core = stand.core
        core.autofocus_target_um = lambda: (
            5066.0 - 0.1575 * core.getPosition("PFSOffset")
        )

        def arm() -> None:
            core.make_landings_off("ZDrive", -8.0, reads=2)
            core.autofocus_target_um = lambda: EYE_Z_UM - 7.0

        _after_the_first_lock(monkeypatch, stand, arm)
        with pytest.raises(AutofocusExcursionError) as tripped:
            stand.af.engage()

        assert tripped.value.z_start_um == EYE_Z_UM
        assert tripped.value.z_um == pytest.approx(EYE_Z_UM - 7.0)


# --- D30: the three reads under the first lock ----------------------------------------------


def test_reads_that_agree_but_differ_give_their_median_as_the_place(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 4088.1575, 4088.5575 and 4088.6075: 0.45 µm apart, inside 0.5; the median 4088.5575, not
    # the first read nor the mean, gives the constant 2954.40 and the second seed 8064.
    with _two_locks(shift_um=-66.0) as stand:
        _reads_under_the_lock(
            monkeypatch,
            stand,
            [lambda z: z - 0.3, lambda z: z + 0.1, lambda z: z + 0.15],
        )
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        assert _info(caplog)[1] == (
            "autofocus PFS: the first lock reads Z 4088.56 µm at offset 7201 PFSOffset units "
            "(3 reads within 0.45 µm): here the law's constant is 2954.40 µm, not 3020.30 µm "
            "(-65.90 µm); off, and Z back to 4234.60 µm for the second lock"
        )
        assert _write(8064.0) in stand.core.log


def test_the_three_reads_are_taken_apart_by_the_read_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two pauses between three reads: a late read that lasts less than them is not read three
    # times over (#1044). The gap is the module's at call time.
    monkeypatch.setattr(mm, "_CONSTANT_READ_GAP_S", 0.123)
    real_sleep = mm.time.sleep
    slept: list[float] = []

    def recording(seconds: float) -> None:
        slept.append(seconds)
        real_sleep(seconds)

    monkeypatch.setattr(mm.time, "sleep", recording)
    with _two_locks(shift_um=-66.0) as stand:
        assert stand.af.engage() is True

    assert slept.count(0.123) == 2


def test_a_z_read_that_fails_under_the_second_lock_still_returns_true(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Once the second lock holds, its landing line is only information (D31): a read that fails
    # there is logged at DEBUG, and the lock is not called a failure.
    with _two_locks(shift_um=-66.0) as stand:
        core = stand.core
        real = core.getPosition
        failing = [False]

        def reading(label: str | None = None) -> float:
            if failing[0] and label in (None, "ZDrive"):
                raise RuntimeError("ZDrive: no answer")
            return real(label)

        monkeypatch.setattr(core, "getPosition", reading)
        _after_the_first_lock(
            monkeypatch, stand, lambda: failing.__setitem__(0, True), after=2
        )
        with caplog.at_level(logging.DEBUG, logger=LOGGER):
            assert stand.af.engage() is True

        assert [
            line
            for line in _lines(caplog, logging.DEBUG)
            if line.startswith(
                "autofocus PFS: Z could not be read under the second lock"
            )
        ]
        failing[0] = False
        assert stand.af.is_locked() is True
        assert stand.af.offset_native() == 8065.0
