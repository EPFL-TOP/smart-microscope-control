"""A first lock seeded from the offset law, on the Ti2-E's fake (m2 §12.14, #925).

Unless a test says otherwise: declared, the offset's soft limits (0, 20000) (the floor 0),
``z_away_from_sample = "decreasing"``, E 50 µm, R 5 µm, Z soft limits (10, 4350), and a law
for the fake's ``10x`` (Nosepiece position 1): intercept 3020.3 µm, 0.1575 µm per unit, measured
over Z 3018.8 to 4239.8 µm, the seed 10 µm under Z by eye. Z by eye is session 9's 4234.60 µm,
PFS is off at the floor, and PFS once locked drives Z to ``3020.3 + shift + 0.1575 x offset``:
the law, as session 8 measured it (the floor's lock lands at 3020.3), moved by ``shift`` where a
test puts the plane elsewhere on the plate. Messages are compared whole (FM-45).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any, cast

import pytest
from test_engage_guard import LOCK_TIMEOUT_S, _stand
from test_mm_autofocus import LOCK_S, OFF, ON, Stand, _profile

from smc.hardware.errors import (
    AutofocusExcursionError,
    AutofocusLostError,
    HardwareError,
    SafetyRefusedError,
)
from smc.hardware.profile import Profile

EYE_Z_UM = 4234.60
INTERCEPT_UM = 3020.3
SLOPE_UM = 0.1575
SEED = 7646.0  # floor((4234.60 - 10 - 3020.3) / 0.1575)
SEED_PLANE_UM = INTERCEPT_UM + SLOPE_UM * SEED  # 4224.545
LAW = {
    "intercept_um": INTERCEPT_UM,
    "um_per_unit": SLOPE_UM,
    "z_range_um": (3018.8, 4239.8),
    "below_um": 10.0,
    "measured": "session 8 (#839)",
}
SEEDED = (
    "autofocus PFS: a first lock seeded from the offset law of '10x' (session 8 "
    "(#839)): offset {offset} PFSOffset units for Z {target} µm, 10 µm under Z {eye} µm; "
    "Z may move away from the sample, and at most 5 µm toward it"
)
NOT_SEEDED = (
    "autofocus PFS: the first lock is not seeded from the offset law of '10x': {why}; "
    "it goes from the floor (0 PFSOffset units), and Z drops to the floor's plane"
)
FLOOR_LINE = (
    "autofocus PFS: a first lock from the offset's floor (0 PFSOffset units, m2 "
    "§12.10): Z may move away from the sample, and at most 5 µm toward it"
)
TRIPPED = (
    "a seeded first lock at this objective tripped its guard since the stand was opened"
)
LOGGER = "smc.hardware.backends.mm"


def _write(offset: float) -> str:
    return f"setPosition('PFSOffset', {offset!r})"


def _seeded_profile(
    *, laws: dict[str, dict[str, Any]] | None = None, **safety: Any
) -> Profile:
    return _profile(
        autofocus={
            "settle_s": 0.05,
            "settle_tolerance_um": 0.5,
            "engage_drives_z_to_offset": True,
            "lock_timeout_s": LOCK_TIMEOUT_S,
            "offset_unit": "PFSOffset units",
            "offset_law": {"10x": LAW} if laws is None else laws,
        },
        safety={
            "z_soft_limits_um": (10.0, 4350.0),
            "max_engage_excursion_um": 50.0,
            "first_lock_max_rise_um": 5.0,
            "autofocus_offset_soft_limits": (0.0, 20000.0),
            "z_away_from_sample": "decreasing",
            **safety,
        },
    )


def _plane_follows_the_law(stand: Stand, *, shift_um: float = 0.0) -> None:
    """PFS, once locked, drives Z to the plane the law names for the offset now set."""
    core = stand.core
    core.autofocus_target_um = lambda: (
        INTERCEPT_UM + shift_um + SLOPE_UM * core.getPosition("PFSOffset")
    )


@contextmanager
def _at_the_floor(
    profile: Profile | None = None,
    *,
    z_um: float = EYE_Z_UM,
    shift_um: float = 0.0,
    dry_run: bool = False,
) -> Iterator[Stand]:
    """The stand focused by eye at ``z_um``, PFS off, the offset at the floor."""
    with _stand(
        profile or _seeded_profile(), offset=0.0, z_um=z_um, dry_run=dry_run
    ) as stand:
        _plane_follows_the_law(stand, shift_um=shift_um)
        yield stand


def _lines(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    """The autofocus's own lines at ``level``: the Executor logs its steps beside them."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno == level
    ]


def _state(stand: Stand) -> Any:
    """The ``MMAutofocus`` behind the facade, for its private records."""
    return cast("Any", stand.af)


def test_a_first_lock_at_the_floor_is_seeded_and_lands_about_10_um_under_the_eyes_z(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _at_the_floor() as stand:
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.af.offset_native() == SEED
        assert stand.z.position_um() == pytest.approx(4224.545)
        assert 9.0 < EYE_Z_UM - stand.z.position_um() < 11.0
        assert stand.core.log == [_write(SEED), ON]
        assert SEEDED.format(offset="7646", target="4224.60", eye="4234.60") in (
            caplog.messages
        )
        assert FLOOR_LINE not in caplog.messages


def test_a_floor_lock_without_a_law_drops_to_the_floor_plane_as_today(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _at_the_floor(_seeded_profile(laws={})) as stand:
        with caplog.at_level(logging.DEBUG, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.z.position_um() == pytest.approx(INTERCEPT_UM)
        assert stand.core.log == [ON]
        assert FLOOR_LINE in caplog.messages
        assert not [line for line in caplog.messages if "seeded" in line]


def test_an_objective_without_a_law_keeps_the_floor(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _at_the_floor() as stand:
        stand.core.setState("Nosepiece", 2)  # the 40x, which has no law
        stand.core.log.clear()
        with caplog.at_level(logging.DEBUG, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.z.position_um() == pytest.approx(INTERCEPT_UM)
        assert stand.core.log == [ON]
        assert not [line for line in caplog.messages if "seeded" in line]


def test_a_z_outside_the_laws_range_takes_the_floor_and_warns_why(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Inside the Z soft limits, above the range: a glass dish at the 10x (#208) reads 4261-4269.
    with _at_the_floor(z_um=4300.0) as stand:
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.z.position_um() == pytest.approx(INTERCEPT_UM)
        assert stand.core.log == [ON]
        why = "Z 4300.00 µm lies outside the law's measured range [3018.8, 4239.8] µm"
        warning = NOT_SEEDED.format(why=why)
        assert [r.levelname for r in caplog.records if r.message == warning] == [
            "WARNING"
        ]
        # The WARNING comes before the floor's own line.
        assert caplog.messages.index(warning) < caplog.messages.index(FLOOR_LINE)


def test_a_seed_above_the_upper_soft_limit_takes_the_floor_and_warns_why(
    caplog: pytest.LogCaptureFixture,
) -> None:
    profile = _seeded_profile(autofocus_offset_soft_limits=(0.0, 7000.0))
    with _at_the_floor(profile) as stand:
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.z.position_um() == pytest.approx(INTERCEPT_UM)
        assert stand.core.log == [ON]
        why = (
            "the law gives offset 7646 for Z 4224.60 µm, above the offset's soft "
            "limits (7000)"
        )
        assert _lines(caplog, logging.WARNING) == [NOT_SEEDED.format(why=why)]


def test_the_seed_counts_as_seen_only_once_locked() -> None:
    with _at_the_floor() as stand:
        stand.core.autofocus_lockable = False
        assert stand.af.engage(timeout_s=LOCK_S) is False
        assert stand.core.log == [_write(SEED), ON, OFF]
        state = _state(stand)
        assert SEED not in state._seen.get("10x", frozenset())
        assert state._seeds == {"10x": SEED}

        stand.core.autofocus_lockable = True
        stand.core.log.clear()
        assert stand.af.engage() is True

        # The pending seed again, the same Z: nothing to write.
        assert stand.core.log == [ON]
        assert SEED in state._seen["10x"]
        assert "10x" not in state._seeds


def test_a_seeded_lock_that_does_not_come_is_retried_from_the_pending_seed() -> None:
    with _at_the_floor() as stand:
        stand.core.autofocus_lockable = False
        assert stand.af.engage(timeout_s=LOCK_S) is False

        # The operator refocuses by eye with PFS off; the offset is still the pending seed.
        stand.core.setPosition("ZDrive", 4236.60)
        stand.core.autofocus_lockable = True
        stand.core.log.clear()
        assert stand.af.engage() is True

        # floor((4236.60 - 10 - 3020.3) / 0.1575) = 7659, written over the pending seed: no
        # console, no floor.
        assert stand.core.log == [_write(7659.0), ON]
        assert stand.z.position_um() == pytest.approx(INTERCEPT_UM + SLOPE_UM * 7659)


def _trip(stand: Stand) -> AutofocusExcursionError:
    with pytest.raises(AutofocusExcursionError) as jumped:
        stand.af.engage()
    return jumped.value


def test_a_seed_whose_plane_lies_above_the_eyes_z_by_more_than_r_trips_and_names_the_law() -> (
    None
):
    # Here the plane lies 20 µm above the law: the seed's lands 9.9 µm above Z by eye, past R.
    with _at_the_floor(shift_um=20.0) as stand:
        error = _trip(stand)

        z_um = INTERCEPT_UM + 20.0 + SLOPE_UM * SEED
        assert str(error) == (
            f"autofocus PFS: Z went from 4234.60 µm to {z_um:.2f} µm while it engaged "
            "at the offset law's seed, more than [safety] first_lock_max_rise_um (5 µm) "
            "toward the sample; it was switched off. The seed's plane is not below where "
            "Z started: the offset law of '10x' misses by more than [safety] "
            "first_lock_max_rise_um (5 µm) here. Engage again: the next first lock at "
            "this objective goes from the floor (m2 §12.14 D24). The guard reads Z every "
            "10 ms: it stops PFS once a jump is read, it does not prevent one"
        )
        assert (error.z_start_um, error.z_um) == (EYE_Z_UM, z_um)
        assert stand.af.is_engaged() is False
        assert SEED not in _state(stand)._seen.get("10x", frozenset())
        assert _state(stand)._seed_tripped == frozenset({"10x"})


def test_after_a_seeds_trip_the_next_engage_writes_the_floor_and_locks_from_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _at_the_floor(shift_um=20.0) as stand:
        _trip(stand)
        stand.core.log.clear()
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.core.log == [_write(0.0), ON]
        assert stand.z.position_um() == pytest.approx(INTERCEPT_UM + 20.0)
        assert _lines(caplog, logging.WARNING) == [NOT_SEEDED.format(why=TRIPPED)]


def test_a_seed_that_drops_past_the_z_soft_limit_trips_and_says_the_law_is_wrong_here() -> (
    None
):
    # Here the plane lies 250 µm below the law: past the Z soft limit 4000, away from the sample.
    profile = _seeded_profile(z_soft_limits_um=(4000.0, 4350.0))
    with _at_the_floor(profile, shift_um=-250.0) as stand:
        error = _trip(stand)

        z_um = INTERCEPT_UM - 250.0 + SLOPE_UM * SEED
        assert str(error) == (
            f"autofocus PFS: Z went from 4234.60 µm to {z_um:.2f} µm while it engaged "
            "at the offset law's seed, outside the soft limits [4000, 4350] µm; it was "
            "switched off. The seed's plane lies past the Z soft limits, away from the "
            "sample: the offset law of '10x' is wrong here. Engage again: the next first "
            "lock at this objective goes from the floor (m2 §12.14 D24). The guard reads "
            "Z every 10 ms: it stops PFS once a jump is read, it does not prevent one"
        )
        assert _state(stand)._seed_tripped == frozenset({"10x"})


def test_a_seed_seen_locked_is_engaged_again_as_a_seen_offset(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _at_the_floor() as stand:
        assert stand.af.engage() is True
        stand.af.disengage()
        stand.core.log.clear()
        caplog.clear()

        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        assert stand.core.log == [ON]
        assert not [line for line in caplog.messages if "first lock" in line]


def test_a_seen_seed_keeps_d1s_symmetric_band() -> None:
    # At a seen offset the band bounds Z by E on both sides: a drop of 60 µm trips it, where a
    # first lock's band, open away from the sample, would have let it through.
    with _at_the_floor() as stand:
        assert stand.af.engage() is True
        stand.af.disengage()
        _plane_follows_the_law(stand, shift_um=-60.0)

        with pytest.raises(AutofocusExcursionError, match="beyond where it started"):
            stand.af.engage()


def test_the_stands_offset_restored_by_a_turn_is_refused_as_today() -> None:
    with _stand(_seeded_profile(), offset=9370.0, z_um=EYE_Z_UM) as stand:
        _plane_follows_the_law(stand)
        with pytest.raises(SafetyRefusedError, match="has not been seen locked"):
            stand.af.engage()
        assert stand.core.log == []


def test_the_relock_never_seeds() -> None:
    with _at_the_floor() as stand:
        stand.engage_directly(lockable=False)  # searching: no lock read, none seen
        with pytest.raises(AutofocusLostError, match="has not been seen locked"):
            stand.z.move_to_um(4260.0)
        assert stand.core.log == [OFF, "setPosition('ZDrive', 4260.0)"]


def test_dry_run_seeded_first_lock_sends_nothing_and_returns_true() -> None:
    with _at_the_floor(dry_run=True) as stand:
        assert stand.af.engage() is True

        assert stand.core.log == []
        assert stand.af.offset_native() == 0.0
        assert _state(stand)._seeds == {}


def test_a_seed_write_that_fails_switches_nothing_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _at_the_floor() as stand:
        set_position = stand.core.setPosition

        def failing(label: str, value: float) -> None:
            if label == "PFSOffset":
                raise RuntimeError("Unsupported device command (11)")
            set_position(label, value)

        monkeypatch.setattr(stand.core, "setPosition", failing)
        with pytest.raises(HardwareError, match="Unsupported device command"):
            stand.af.engage()

        assert stand.af.is_engaged() is False
        assert ON not in stand.core.log
        assert _state(stand)._seeds == {}


def test_a_contradicting_factor_refuses_before_the_seed_is_written() -> None:
    # The profile refuses this pair at load (D20); code that builds it bypasses that, and the
    # layer still refuses before anything is written (m2 §12.12 D12).
    profile = _seeded_profile()
    bypassed = profile.model_copy(
        update={
            "autofocus": profile.autofocus.model_copy(
                update={"offset_per_um": {"10x": -5.9}}
            )
        }
    )
    with _at_the_floor(bypassed) as stand:
        with pytest.raises(SafetyRefusedError, match=r"m2 §12\.12 D12"):
            stand.af.engage()
        assert stand.core.log == []
        assert _state(stand)._seeds == {}


def test_a_state_read_that_fails_writes_no_seed_and_the_check_refuses_as_today(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Unknown counts as on (FM-19): on, the offset may not be written (m2 §12.10 D6), so the
    # seed step writes nothing and the engage check refuses, switched off first, as without a law.
    with _at_the_floor() as stand:
        autofocus = _state(stand)

        def fails() -> bool:
            raise RuntimeError("no answer")

        monkeypatch.setattr(autofocus, "_read_engaged", fails)
        with pytest.raises(SafetyRefusedError, match="it was on and searching"):
            autofocus.engage()

        assert stand.core.log == [OFF]
        assert autofocus._seeds == {}


def test_z_outside_the_soft_limits_is_refused_with_no_seed_written() -> None:
    # Z by eye inside the law's range but outside the Z soft limits: the engage check refuses,
    # and the seed's write never comes before that refusal.
    profile = _seeded_profile(z_soft_limits_um=(10.0, 4200.0))
    with _at_the_floor(profile) as stand:
        with pytest.raises(SafetyRefusedError, match="outside the soft limits"):
            stand.af.engage()
        assert stand.core.log == []
        assert _state(stand)._seeds == {}


# --- an "increasing" stand: the seed lies above Z by eye (D20, D21, D15) ----------------

INCREASING_LAW = {**LAW, "intercept_um": 5000.0, "um_per_unit": -SLOPE_UM}


def _increasing_stand() -> AbstractContextManager[Stand]:
    """The stand at the floor, Z by eye at 4234.60, on an "increasing" stand with its law."""
    profile = _seeded_profile(
        laws={"10x": INCREASING_LAW}, z_away_from_sample="increasing"
    )
    return _stand(profile, offset=0.0, z_um=EYE_Z_UM)


def test_an_increasing_stand_seeds_above_the_eyes_z_and_says_over(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _increasing_stand() as stand:
        core = stand.core
        core.autofocus_target_um = lambda: (
            5000.0 - SLOPE_UM * core.getPosition("PFSOffset")
        )
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        # floor((4244.60 - 5000) / -0.1575) = 4796: its plane 4244.63, above Z by eye.
        assert stand.core.log == [_write(4796.0), ON]
        assert stand.z.position_um() == pytest.approx(5000.0 - SLOPE_UM * 4796)
        assert stand.z.position_um() > EYE_Z_UM
        assert (
            "autofocus PFS: a first lock seeded from the offset law of '10x' (session 8 "
            "(#839)): offset 4796 PFSOffset units for Z 4244.60 µm, 10 µm over Z 4234.60 "
            "µm; Z may move away from the sample, and at most 5 µm toward it"
        ) in caplog.messages


def test_an_increasing_stands_seed_whose_plane_lies_below_trips_and_says_not_above() -> (
    None
):
    with _increasing_stand() as stand:
        core = stand.core
        # The plane 20 µm under the law: 4224.63, more than R below Z by eye.
        core.autofocus_target_um = lambda: (
            4980.0 - SLOPE_UM * core.getPosition("PFSOffset")
        )
        error = _trip(stand)

        assert "The seed's plane is not above where Z started" in str(error)
        assert _state(stand)._seed_tripped == frozenset({"10x"})


# --- what a seed needs: every gate of the first lock (plan step 4.1) -------------------


@pytest.mark.parametrize(
    "safety",
    [{"z_soft_limits_um": None}, {"max_engage_excursion_um": None}],
    ids=["no-z-soft-limits", "no-excursion"],
)
def test_a_law_on_a_stand_that_lacks_a_first_lock_condition_writes_no_seed(
    safety: dict[str, Any],
) -> None:
    with _at_the_floor(_seeded_profile(**safety)) as stand:
        with pytest.raises(SafetyRefusedError, match="A first lock from below"):
            stand.af.engage()
        assert stand.core.log == []
        assert _state(stand)._seeds == {}


def test_a_law_on_an_undeclared_stand_writes_no_seed() -> None:
    profile = _seeded_profile()
    undeclared = profile.model_copy(
        update={
            "autofocus": profile.autofocus.model_copy(
                update={"engage_drives_z_to_offset": False}
            )
        }
    )
    with _at_the_floor(undeclared) as stand:
        stand.core.autofocus_target_um = None  # Z stays where it is
        assert stand.af.engage() is True
        assert stand.core.log == [ON]
        assert _state(stand)._seeds == {}


def test_a_z_read_that_fails_under_a_seeded_lock_does_not_mark_the_law(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A failed read says nothing of the law: the next press seeds again (D24 marks a trip).
    with _at_the_floor() as stand:
        core = stand.core
        read = core.getPosition
        failing = [True]

        def unreadable_once_on(label: str | None = None) -> float:
            if failing[0] and label == "ZDrive" and core.isContinuousFocusEnabled():
                raise RuntimeError("ZDrive: no answer")
            return read(label)

        monkeypatch.setattr(core, "getPosition", unreadable_once_on)
        with pytest.raises(
            HardwareError, match="while it engaged at the offset law's seed"
        ):
            stand.af.engage()
        assert _state(stand)._seed_tripped == frozenset()

        failing[0] = False
        core.setPosition("ZDrive", EYE_Z_UM)
        core.log.clear()
        assert stand.af.engage() is True
        assert core.log == [ON]  # the pending seed, seeded again: nothing to write
        assert stand.af.offset_native() == SEED


# --- one record per objective (FM-70) ------------------------------------------------


def test_a_trip_at_each_of_two_objectives_marks_both() -> None:
    profile = _seeded_profile(laws={"10x": LAW, "40x": LAW})
    with _at_the_floor(profile, shift_um=20.0) as stand:
        _trip(stand)
        core = stand.core
        core.setState("Nosepiece", 2)  # the 40x
        core.setPosition("PFSOffset", 0.0)
        core.setPosition("ZDrive", EYE_Z_UM)
        _trip(stand)

        assert _state(stand)._seed_tripped == frozenset({"10x", "40x"})


def test_a_lock_read_at_another_offset_keeps_the_pending_seed() -> None:
    with _at_the_floor() as stand:
        stand.core.autofocus_lockable = False
        assert stand.af.engage(timeout_s=LOCK_S) is False
        stand.core.setPosition("PFSOffset", 7000.0)  # PFS off
        stand.engage_directly()
        assert stand.af.is_locked() is True

        state = _state(stand)
        assert 7000.0 in state._seen["10x"]
        assert state._seeds == {"10x": SEED}


# --- the adversarial review's defensive fixes ---------------------------------------


def test_a_state_read_that_fails_at_a_written_seed_says_it_was_not_switched_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Well 1 locks at the seed (seen); at well 2, with the floor written, the seed is written
    # again and the check's own state read fails: the refusal says the seed was written.
    with _at_the_floor() as stand:
        assert stand.af.engage() is True
        stand.af.disengage()
        stand.core.setPosition("PFSOffset", 0.0)
        stand.core.setPosition("ZDrive", EYE_Z_UM)
        stand.core.log.clear()
        autofocus = _state(stand)
        real = autofocus._read_engaged
        reads: list[str] = []

        def fails_at_the_check() -> bool:
            # The seed step's read, the write's own (D6), then the check's.
            reads.append("engaged")
            if len(reads) == 3:
                raise RuntimeError("no answer")
            return bool(real())

        monkeypatch.setattr(autofocus, "_read_engaged", fails_at_the_check)
        with pytest.raises(SafetyRefusedError) as refused:
            autofocus.engage()

        assert str(refused.value) == (
            "autofocus PFS: not engaged: its state could not be read (no answer); at "
            "the offset law's seed (7646 PFSOffset units), whether it is off decides how "
            "far Z may move toward the sample (m2 §12.11 D9), so it was not switched on"
        )
        assert stand.core.log == [_write(SEED)]


def test_a_seed_the_device_does_not_hold_is_not_labelled_a_seed(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _at_the_floor() as stand:
        core = stand.core
        set_position = core.setPosition

        def ignores_the_offset(label: str, value: float) -> None:
            if label != "PFSOffset":
                set_position(label, value)

        monkeypatch.setattr(core, "setPosition", ignores_the_offset)
        with caplog.at_level(logging.INFO, logger=LOGGER):
            assert stand.af.engage() is True

        # The offset still reads the floor: the floor's own first lock, named as such.
        assert stand.z.position_um() == pytest.approx(INTERCEPT_UM)
        assert (
            "autofocus PFS: the offset law's seed 7646 PFSOffset units for objective "
            "'10x' read back 0; the first lock is not seeded"
        ) in _lines(caplog, logging.WARNING)
        assert FLOOR_LINE in caplog.messages
        assert not [line for line in caplog.messages if "a first lock seeded" in line]
        assert _state(stand)._seeds == {}


def test_a_seed_whose_plane_lies_past_a_z_soft_limit_is_not_written(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Z by eye 4234.60 inside the limits, the seed's plane 4224.60 below the lower one (FM-90).
    profile = _seeded_profile(z_soft_limits_um=(4228.0, 4350.0))
    with _at_the_floor(profile) as stand:
        with (
            caplog.at_level(logging.WARNING, logger=LOGGER),
            pytest.raises(AutofocusExcursionError),
        ):
            stand.af.engage()

        assert _write(SEED) not in stand.core.log
        why = (
            "the law puts the seed's plane at Z 4224.60 µm, outside the Z soft limits "
            "[4228, 4350] µm"
        )
        assert NOT_SEEDED.format(why=why) in _lines(caplog, logging.WARNING)
