"""``ObjectiveTurret`` on the Ti2-E's layout (m2 §8.3, #14).

The layout is ``test_mm_channels.ti2_core()``: ``Nosepiece`` at
``2-Plan Fluor 10x``, ``PFS`` in the AutoFocus slot. A turn under PFS
switches it off first and leaves it off (FM-88); a turn needs
``confirm=True`` (FM-14). Messages are compared whole (FM-45).
"""

from __future__ import annotations

import logging
import math
import pickle
import re
import weakref
from contextlib import contextmanager
from typing import TYPE_CHECKING, cast

import pytest
from test_mm_channels import (
    JOIN_S,
    REPO,
    Thread,
    fake_clock,
    lock_held_by_a_snap,
    ti2,
    ti2_core,
    ti2_profile,
    wait_for,
)

import smc.hardware.backends.mm as mm
from log_lines import records_of, said
from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret, XYStage, ZStage
from smc.hardware.errors import (
    DeviceTimeoutError,
    HardwareError,
    MicroscopeHaltedError,
    MotionInProgressError,
    MotionStoppedError,
    SafetyRefusedError,
    TurnZNotRestoredError,
)
from smc.hardware.profile import (
    CameraSection,
    CondenserSection,
    ObjectivesSection,
    Profile,
    RolesSection,
)
from smc.hardware.roles import Role
from smc.hardware.safety import POLL_INTERVAL_S
from smc.testing import FakeCore

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pymmcore_plus import CMMCorePlus

OFF = "enableContinuousFocus(False)"
TEN, FORTY = "2-Plan Fluor 10x", "3-Plan Apo LmbdD0.25 40x"
TURN_40 = f"setStateLabel('Nosepiece', {FORTY!r})"
REFUSED = (
    "turning the objective turret can drive an objective into a loaded plate "
    "(objective_turret 'Nosepiece') — pass confirm=True once the stage is clear"
)
LEFT_OFF = (
    "objective_turret: autofocus 'PFS' switched off before the turret turns; it is "
    "not engaged again (the new objective's offset is not known); engage() it once "
    "in focus"
)


def test_rotating_the_turret_needs_confirmation() -> None:
    for dry_run in (False, True):
        core = ti2_core()
        with ti2(core=core, dry_run=dry_run) as (_, microscope):
            turret = microscope.require(ObjectiveTurret)
            # The refusal comes first: it reads nothing, so a failing turret
            # still gets the refusal, not a fault.
            core.failing["Nosepiece"] = RuntimeError("must not be read")
            with pytest.raises(SafetyRefusedError) as refused:
                turret.select(FORTY)
            core.failing.clear()
            assert str(refused.value) == REFUSED
            assert (
                refused.value.how_to_force
                == "pass confirm=True once the stage is clear"
            )
            assert core.log == []
            assert turret.current() == TEN


def test_without_the_profile_key_no_confirmation_is_needed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    profile = ti2_profile(safety={"turret_requires_confirm": False})
    with ti2(profile) as (core, microscope):
        with caplog.at_level(logging.INFO):
            assert microscope.require(ObjectiveTurret).select(FORTY) == FORTY
        assert core.log == [TURN_40]
        assert (
            "objective_turret: no confirmation required ([safety] "
            "turret_requires_confirm = false)"
        ) in caplog.messages


def test_an_unknown_objective_is_refused_before_anything_is_sent() -> None:
    with ti2() as (core, microscope):
        message = (
            "objective_turret 'Nosepiece' has no position '60x'; its labels are: "
            "'1-Plan Fluor 4x', '2-Plan Fluor 10x', '3-Plan Apo LmbdD0.25 40x', "
            "'4-', '5-', '6-'"
        )
        with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
            microscope.require(ObjectiveTurret).select("60x", confirm=True)
        assert core.log == []


def test_labels_and_current_read_the_configurations_names() -> None:
    with ti2() as (_, microscope):
        turret = microscope.require(ObjectiveTurret)
        assert turret.labels() == [
            "1-Plan Fluor 4x",
            TEN,
            FORTY,
            "4-",
            "5-",
            "6-",
        ]
        assert turret.current() == TEN
        assert microscope.state().objective == TEN


def test_selecting_the_current_objective_sends_nothing_and_leaves_pfs_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2() as (core, microscope):
        core.enableContinuousFocus(True)
        core.log.clear()
        with caplog.at_level(logging.INFO):
            assert microscope.require(ObjectiveTurret).select(TEN, confirm=True) == TEN
        assert core.log == []
        assert core.isContinuousFocusEnabled() is True
        assert f"objective_turret: already at {TEN}" in caplog.messages


def test_turning_the_turret_switches_pfs_off_first_and_never_back_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2() as (core, microscope):
        core.enableContinuousFocus(True)
        core.log.clear()
        with caplog.at_level(logging.WARNING):
            assert microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == (
                FORTY
            )
        assert core.log == [OFF, TURN_40]
        assert core.isContinuousFocusEnabled() is False
        assert said(caplog, "smc.hardware") == [LEFT_OFF]


def test_turning_with_pfs_off_sends_the_turn_alone() -> None:
    with ti2() as (core, microscope):
        assert microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == FORTY
        assert core.log == [TURN_40]


def test_an_unreadable_autofocus_counts_as_engaged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # FM-19: read as off, a PFS that is on would follow the turn and drive Z.
    with ti2() as (core, microscope):
        core.enableContinuousFocus(True)
        core.log.clear()

        def unreadable() -> bool:
            raise RuntimeError("PFS: no answer")

        core.isContinuousFocusEnabled = unreadable  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.isContinuousFocusEnabled
        assert core.log == [OFF, TURN_40]
        assert said(caplog, "smc.hardware") == [
            "objective_turret: autofocus 'PFS': its state could not be read before the "
            "turret turns (autofocus: isContinuousFocusEnabled() failed (PFS: no "
            "answer); check the device: power, cable, another program holding it); "
            "counted as engaged, so it is switched off",
            LEFT_OFF,
        ]


def test_a_failed_switch_off_leaves_the_turret_where_it_is() -> None:
    with ti2() as (core, microscope):
        core.enableContinuousFocus(True)
        core.log.clear()

        def stuck(enable: bool) -> None:
            raise RuntimeError("PFS: stuck")

        core.enableContinuousFocus = stuck  # type: ignore[method-assign]
        with pytest.raises(HardwareError) as failed:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.enableContinuousFocus
        assert str(failed.value).startswith(
            f"objective_turret: not turned to {FORTY!r}: autofocus 'PFS' could not be "
            f"switched off first (autofocus: enableContinuousFocus(False) failed"
        )
        assert core.getStateLabel("Nosepiece") == TEN
        assert TURN_40 not in core.log


def test_a_turret_still_busy_at_the_deadline_stays_registered_until_resume() -> None:
    with ti2(ti2_profile(device_timeout_ms=100)) as (core, microscope):
        core.busy_devices.add("Nosepiece")
        turret = microscope.require(ObjectiveTurret)
        with pytest.raises(DeviceTimeoutError) as timed_out:
            turret.select(FORTY, confirm=True)
        assert str(timed_out.value).startswith(
            "objective_turret Nosepiece is still busy after 0.1 s; "
        )
        assert core.log == [TURN_40]  # no stop: a turret cannot be stopped
        assert microscope.state().moving == ("objective_turret Nosepiece",)
        with pytest.raises(MotionInProgressError):
            microscope.require(XYStage).move_to_um(1.0, 1.0)
        microscope.resume()
        assert microscope.state().moving == ()
        core.busy_devices.clear()


def test_another_action_is_refused_while_the_turret_turns() -> None:
    with ti2() as (core, microscope):
        core.busy_devices.add("Nosepiece")
        turret = microscope.require(ObjectiveTurret)
        turner = Thread(lambda: turret.select(FORTY, confirm=True))
        wait_for(
            lambda: microscope.state().moving == ("objective_turret Nosepiece",),
            "the turn",
        )
        with pytest.raises(MotionInProgressError):
            microscope.require(XYStage).move_to_um(1.0, 1.0)
        # Reads still run (FM-16).
        assert turret.current() == FORTY
        core.busy_devices.clear()
        turner.join()
        assert (turner.error, turner.result) == (None, FORTY)


def test_a_halt_while_the_turn_waits_for_the_lock_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-89: the compound records the halt when it is called; a halt while
    # it waits for the lock must not let the switch-off or the turn out.
    with ti2() as (core, microscope):
        turret = microscope.require(ObjectiveTurret)
        core.enableContinuousFocus(True)
        core.log.clear()
        with lock_held_by_a_snap(core, microscope, monkeypatch) as queued:
            turner = Thread(lambda: turret.select(FORTY, confirm=True))
            assert queued.wait(JOIN_S)
            microscope._executor.halt()
        turner.join()
        assert isinstance(turner.error, MicroscopeHaltedError)
        assert core.log == ["snapImage()"]
        assert core.getStateLabel("Nosepiece") == TEN
        assert core.isContinuousFocusEnabled() is True
        microscope.resume()


def test_dry_run_turns_nothing_and_switches_nothing_off() -> None:
    with ti2(dry_run=True) as (core, microscope):
        core.enableContinuousFocus(True)
        core.log.clear()
        calls = _count_positions(core)
        assert microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == FORTY
        del core.getPosition
        assert core.log == []
        assert core.isContinuousFocusEnabled() is True
        assert core.getStateLabel("Nosepiece") == TEN
        assert calls == []  # nothing turned, so Z is not read around it


def test_a_turret_that_does_not_follow_reports_where_it_is(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The readback, not the request: a tool that took the requested label
    # would scale its images with the wrong objective's pixel size. The label
    # is read again until the window ends (m2 §8.11 D3), shortened here.
    monkeypatch.setattr(mm, "FRESH_READ_WINDOW_S", 0.05)
    with ti2() as (core, microscope):

        def ignored(label: str, text: str) -> None:
            core.log.append(f"setStateLabel({label!r}, {text!r})")

        core.setStateLabel = ignored  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING):
            landed = microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setStateLabel
        assert landed == TEN
        assert core.log == [TURN_40]
        assert said(caplog, "smc.hardware") == [
            f"objective_turret 'Nosepiece': reads {TEN!r} after 0.05 s, although "
            f"{FORTY!r} was set; the read may predate the turn, or the turret did "
            f"not turn"
        ]


def test_the_turns_label_is_read_again_until_it_is_the_label_asked_for(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # m2 §8.11 D3: whether getStateLabel reads the new label at the return of
    # a turn is not verified; a label that lags must not come back as the result.
    core = ti2_core()
    core.make_reads_stale("Nosepiece", "Label", reads=3)
    with ti2(core=core) as (_, microscope):
        with caplog.at_level(logging.INFO):
            assert (
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == FORTY
            )
        assert [m for m in caplog.messages if "FM-188" in m] == [
            f"objective_turret 'Nosepiece': read {TEN!r} right after the turn, then "
            f"{FORTY!r}: a read right after a set may be the previous value (FM-188)"
        ]
        assert [
            r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING
        ] == []


def test_a_label_that_is_fresh_at_once_is_read_once_and_logs_nothing_about_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The turn sleeps for Z's settle (D2), so what a label read fresh at once
    # costs is counted in reads: the check that the turret is not there yet, and
    # the readback.
    with ti2() as (core, microscope):
        reads: list[str] = []
        real = core.getStateLabel

        def counted(label: str) -> str:
            reads.append(label)
            return real(label)

        core.getStateLabel = counted  # type: ignore[method-assign]
        with caplog.at_level(logging.INFO):
            assert (
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == FORTY
            )
        del core.getStateLabel
        assert reads == ["Nosepiece", "Nosepiece"]
        assert [m for m in caplog.messages if "FM-188" in m] == []


def test_a_turret_fault_is_a_hardware_error_naming_the_role() -> None:
    # FM-79: MMCore's bare RuntimeError names neither the role nor the call.
    with ti2() as (core, microscope):
        turret = microscope.require(ObjectiveTurret)

        def jammed(label: str, text: str) -> None:
            raise RuntimeError("Nosepiece: jammed")

        core.setStateLabel = jammed  # type: ignore[method-assign]
        with pytest.raises(HardwareError) as failed:
            turret.select(FORTY, confirm=True)
        del core.setStateLabel
        assert str(failed.value) == (
            f"objective_turret: setStateLabel('Nosepiece', {FORTY!r}) failed "
            f"(Nosepiece: jammed); check the device: power, cable, another program "
            f"holding it"
        )
        core.failing["Nosepiece"] = RuntimeError("Nosepiece: no answer")
        with pytest.raises(HardwareError, match=r"^objective_turret: getStateLabel"):
            turret.current()
        core.failing.clear()


def test_pixel_size_comes_from_the_profile_per_objective() -> None:
    profile = ti2_profile().model_copy(
        update={"camera": CameraSection(pixel_size_um={TEN: 0.65, FORTY: 0.1625})}
    )
    with ti2(profile) as (_, microscope):
        turret = microscope.require(ObjectiveTurret)
        assert turret.pixel_size_um() == 0.65  # the current objective
        assert turret.pixel_size_um(FORTY) == 0.1625
        assert turret.pixel_size_um("1-Plan Fluor 4x") == 0.0  # unknown, not guessed
    with ti2() as (_, microscope):
        assert microscope.require(ObjectiveTurret).pixel_size_um() == 0.0


def _profile_with_offsets() -> Profile:
    # The 10x is the reference; the 4x was measured, the 40x was not (m2 §13.3).
    return ti2_profile().model_copy(
        update={
            "objectives": ObjectivesSection.model_validate(
                {
                    "reference": TEN,
                    "offsets": {
                        "1-Plan Fluor 4x": {
                            "xy_offset_um": [12.5, -4.0],
                            "z_offset_um": -8.7,
                            "measured": "2026-11-12, session 3 (#400)",
                        }
                    },
                }
            )
        }
    )


def test_offset_comes_from_the_profile_and_sends_nothing() -> None:
    for dry_run in (False, True):
        with ti2(_profile_with_offsets(), dry_run=dry_run) as (core, microscope):
            turret = microscope.require(ObjectiveTurret)
            four = turret.offset("1-Plan Fluor 4x")
            assert (four.objective, four.reference) == ("1-Plan Fluor 4x", TEN)
            assert (four.xy_um, four.z_um) == ((12.5, -4.0), -8.7)
            assert four.measured == "2026-11-12, session 3 (#400)"
            ten = turret.offset(TEN)
            assert (ten.xy_um, ten.z_um) == ((0.0, 0.0), 0.0)
            forty = turret.offset(FORTY)  # on the turret, not measured
            assert (forty.xy_um, forty.z_um, forty.measured) == (None, None, "")
            assert core.log == []


def test_offset_without_a_reference_in_the_profile_is_unknown_for_every_label() -> None:
    with ti2() as (_, microscope):
        turret = microscope.require(ObjectiveTurret)
        for label in turret.labels():
            offset = turret.offset(label)
            assert (offset.reference, offset.xy_um, offset.z_um) == (None, None, None)


def test_offset_answers_while_another_action_holds_the_lock_and_after_a_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m2 §13.4: the offset is not an action: no lock, and no refusal after a stop.
    # A snap holds the lock, so an action would queue behind it (a read does not:
    # `Executor.read` is the bare call, so the test cannot tell a read from none).
    with ti2(_profile_with_offsets()) as (core, microscope):
        turret = microscope.require(ObjectiveTurret)
        with lock_held_by_a_snap(core, microscope, monkeypatch) as queued:
            asker = Thread(lambda: turret.offset("1-Plan Fluor 4x"))
            asker.join()
            assert asker.error is None
            assert getattr(asker.result, "xy_um", None) == (12.5, -4.0)
            assert not queued.is_set()
        microscope.stop()
        core.log.clear()
        assert turret.offset("1-Plan Fluor 4x").xy_um == (12.5, -4.0)
        assert core.log == []
        microscope.resume()


def test_a_turret_outliving_its_microscope_refuses_the_turn_and_sends_nothing(
    no_cyclic_gc: None,
) -> None:
    # FM-92: the autofocus is looked up through the facade; a facade that is
    # gone must not read as "no autofocus" and turn under PFS.
    core = ti2_core()
    microscope = Microscope.from_core(cast("CMMCorePlus", core), ti2_profile())
    turret = microscope.require(ObjectiveTurret)
    core.enableContinuousFocus(True)
    core.log.clear()
    alive = weakref.ref(microscope)
    del microscope
    assert alive() is None
    with pytest.raises(
        HardwareError, match=r"^ObjectiveTurret belongs to a Microscope"
    ):
        turret.select(FORTY, confirm=True)
    assert core.log == []


# --- Z around a turn (m2 §8.11 D2, #330) ------------------------------------------

FOUR = "1-Plan Fluor 4x"
#: A profile whose core timeout bounds the settle: a settle that never ends does
#: not wait for the default 60 s, in a test or in a mutant of it.
BOUNDED = ti2_profile(device_timeout_ms=2000)


def _core_at(z_um: float, delta_um: float, *, escape: bool = True) -> FakeCore:
    """The Ti2-E layout at ``z_um`` whose turn to the 4x moves Z (session 2, m2 §8.9).

    With ``escape``, Z reads 500.0 for the first three reads after the turn, as
    the call returned while the stand was still moving it.
    """
    core = ti2_core()
    core.setPosition("ZDrive", z_um)
    if escape:
        core.move_z_on_turn(FOUR, delta_um, escape_um=500.0, escape_reads=3)
    else:
        core.move_z_on_turn(FOUR, delta_um)
    return core


def _turned(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [m for m in caplog.messages if m.startswith("objective_turret: turned to")]


def _z_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Every line the turn wrote about Z, whatever it said."""
    return [
        m
        for m in caplog.messages
        if m.startswith("objective_turret: turned to") or "Z " in m
    ]


def _count_positions(core: FakeCore) -> list[str]:
    """Count the ``getPosition`` calls from now on; the caller ``del``s the hook (FM-92)."""
    calls: list[str] = []
    real = core.getPosition

    def counted(label: str | None = None) -> float:
        calls.append(str(label))
        return real(label)

    core.getPosition = counted  # type: ignore[method-assign]
    return calls


def test_a_turn_reads_z_before_and_once_still_after_and_logs_what_the_stand_did(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Session 2: Z read 561.52 µm before, 500.0 µm when the call returned, and
    # settled at 570.22 µm. A report that read Z once at the return would say 500.00.
    # The clock is the test's: the escape lasts three reads whatever the real one does.
    clock = fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70)
    with ti2(BOUNDED, core=core) as (_, microscope):
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        assert landed == FOUR
        # Z is read every poll interval until it has been still for the window: a
        # settle that did not sleep would read as fast as it can, holding the lock.
        assert clock.sleeps
        assert set(clock.sleeps) == {POLL_INTERVAL_S}
        assert _z_lines(caplog) == [
            "objective_turret: turned to '1-Plan Fluor 4x'; the stand moved Z from "
            "561.52 µm to 570.22 µm (+8.70 µm)"
        ]
        assert [
            r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING
        ] == []
        # No Z move of the layer's: the turn is all it sent.
        assert core.log == [f"setStateLabel('Nosepiece', {FOUR!r})"]


def test_a_turn_that_leaves_z_within_the_noise_says_z_is_as_before(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Z at rest reads 0.04 µm apart (session 2): that is no move.
    fake_clock(monkeypatch)
    core = _core_at(561.52, 0.04, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        assert _z_lines(caplog) == [
            "objective_turret: turned to '1-Plan Fluor 4x'; Z is 561.52 µm, as before"
        ]


def test_the_settle_reads_its_constants_at_the_call(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Both are set after the import, as a test or one day a profile does. Z wobbles
    # by 1 µm between two reads after the turn: still, to a tolerance of 10 µm, but
    # not to the default 0.5 µm, which would never let the settle end (the INFO
    # line, whose own threshold is the same constant, is the other place it is read).
    monkeypatch.setattr(mm, "TURN_Z_STILL_UM", 10.0)
    monkeypatch.setattr(mm, "TURN_Z_SETTLE_S", 0.05)
    clock = fake_clock(monkeypatch)
    core = _core_at(561.52, 0.0, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        reads: list[int] = []

        def wobbling(label: str | None = None) -> float:
            reads.append(0)
            return (
                561.52 + (len(reads) % 2 == 0) * 1.0
            )  # the first read is the 'before'

        core.getPosition = wobbling  # type: ignore[method-assign]
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        assert _z_lines(caplog) == [
            "objective_turret: turned to '1-Plan Fluor 4x'; Z is 561.52 µm, as before"
        ]
        # The window of 0.05 s, not the default 0.1 s: five or six polls, not ten.
        assert 5 <= len(clock.sleeps) <= 6


def test_a_settle_of_zero_seconds_reports_the_first_read_after_the_turn(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The window is read at the call, and 0 s is no wait: the escape position the
    # stand reports at the return of the turn is then what the line says.
    monkeypatch.setattr(mm, "TURN_Z_SETTLE_S", 0.0)
    clock = fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70)
    with ti2(BOUNDED, core=core) as (_, microscope):
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        assert _z_lines(caplog) == [
            "objective_turret: turned to '1-Plan Fluor 4x'; the stand moved Z from "
            "561.52 µm to 500.00 µm (-61.52 µm)"
        ]
        assert clock.sleeps == []


def test_a_z_that_never_settles_is_reported_and_the_turn_still_returns_its_label(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70, escape=False)
    with ti2(ti2_profile(device_timeout_ms=100), core=core) as (_, microscope):
        reads: list[int] = []

        def drifting(label: str | None = None) -> float:
            reads.append(0)
            return 561.52 + 5.0 * len(reads)

        core.getPosition = drifting  # type: ignore[method-assign]
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        assert landed == FOUR
        lines = _z_lines(caplog)
        assert len(lines) == 1
        assert re.fullmatch(
            r"objective_turret: Z was still changing 0\.1 s after the turn "
            r"\(\d+\.\d\d µm at the last read\); the stand may still be moving it",
            lines[0],
        )
        assert [r.levelname for r in caplog.records if "Z was" in r.getMessage()] == [
            "WARNING"
        ]


def test_a_z_that_drifts_slowly_is_not_still(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Each read lies 0.2 µm from the one before, within the 0.5 µm tolerance, but
    # the stretch is anchored at its first read: ten reads (0.1 s) drift by 2 µm.
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70, escape=False)
    with ti2(ti2_profile(device_timeout_ms=300), core=core) as (_, microscope):
        reads: list[int] = []

        def drifting(label: str | None = None) -> float:
            reads.append(0)
            return 561.52 + 0.2 * len(reads)

        core.getPosition = drifting  # type: ignore[method-assign]
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        lines = _z_lines(caplog)
        assert len(lines) == 1
        assert re.fullmatch(
            r"objective_turret: Z was still changing 0\.3 s after the turn "
            r"\(\d+\.\d\d µm at the last read\); the stand may still be moving it",
            lines[0],
        )


def test_a_halt_during_the_settle_stops_the_wait_and_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        real = core.getPosition
        calls: list[int] = []

        def stopping(label: str | None = None) -> float:
            calls.append(0)
            if len(calls) == 2:  # the first read of the settle
                microscope.stop()
            return real(label)

        core.getPosition = stopping  # type: ignore[method-assign]
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        assert landed == FOUR
        assert _z_lines(caplog) == [
            "objective_turret: Z was not waited for: the stand was halted"
        ]
        assert len(calls) == 2  # the settle read no further
        microscope.resume()


def test_a_z_read_that_fails_does_not_fail_the_turn(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70)
    with ti2(BOUNDED, core=core) as (_, microscope):
        core.failing["ZDrive"] = RuntimeError("ZDrive: no answer")
        with pytest.raises(HardwareError) as unreadable:
            microscope.require(ZStage).position_um()
        cause = str(unreadable.value)
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        core.failing.clear()
        assert landed == FOUR  # it was sent: a read that informs a report fails nothing
        assert core.getStateLabel("Nosepiece") == FOUR
        assert _z_lines(caplog) == [
            f"objective_turret: Z could not be read around the turn ({cause}); the "
            f"stand moves Z during a turn (m2 §8.9)"
        ]
        assert [r.levelname for r in caplog.records if "Z could" in r.getMessage()] == [
            "WARNING"
        ]


def test_a_z_read_that_fails_after_the_turn_says_so_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        real = core.getPosition
        calls: list[int] = []

        def breaking(label: str | None = None) -> float:
            calls.append(0)
            if len(calls) == 3:  # the second read of the settle
                raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.getPosition = breaking  # type: ignore[method-assign]
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        assert landed == FOUR
        lines = _z_lines(caplog)
        assert len(lines) == 1
        assert lines[0].startswith(
            "objective_turret: Z could not be read around the turn ("
        )
        assert lines[0].endswith("); the stand moves Z during a turn (m2 §8.9)")


def test_a_z_read_that_fails_only_before_the_turn_still_waits_for_z_and_says_so_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The wait is for the next action, which must not start while the stand moves Z:
    # it comes whether or not Z could be read before the turn. Only the line about
    # what the stand did is lost, and a read that worked is not warned about again.
    clock = fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70)
    with ti2(BOUNDED, core=core) as (_, microscope):
        real = core.getPosition
        calls: list[int] = []

        def failing_once(label: str | None = None) -> float:
            calls.append(0)
            if len(calls) == 1:  # the read before the turn
                raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.getPosition = failing_once  # type: ignore[method-assign]
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        assert landed == FOUR
        assert _z_lines(caplog) == [
            "objective_turret: Z could not be read around the turn (focus: "
            "getPosition('ZDrive') failed (ZDrive: no answer); check the device: "
            "power, cable, another program holding it); the stand moves Z during a "
            "turn (m2 §8.9)"
        ]
        # The settle read past the escape position: Z is where the stand left it.
        assert core.getPosition("ZDrive") == pytest.approx(570.22)
        assert clock.sleeps


def test_a_turn_the_turret_did_not_follow_says_nothing_of_having_turned(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The label stays stale for the whole window: the WARNING of the re-read says
    # the turret may not have turned, and "turned to" would contradict it (FM-155).
    # Z is still waited for: the stand may have moved it all the same.
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70, escape=False)
    core.make_reads_stale("Nosepiece", "Label", reads=100_000)
    with ti2(BOUNDED, core=core) as (_, microscope):
        calls = _count_positions(core)
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        assert landed == TEN
        assert _turned(caplog) == []
        assert [r.levelname for r in caplog.records if "reads" in r.getMessage()] == [
            "WARNING"
        ]
        assert len(calls) > 1  # the read before, and the settle's reads


def test_z_is_read_after_the_switch_off_not_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D2: the switch-off comes first, so that what it does to Z (FM-12) is not
    # blamed on the stand's turn in the line that says what the stand did.
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70)
    with ti2(BOUNDED, core=core) as (_, microscope):
        core.enableContinuousFocus(True)
        engaged: list[bool] = []
        real = core.getPosition

        def watching(label: str | None = None) -> float:
            engaged.append(core.isContinuousFocusEnabled())
            return real(label)

        core.getPosition = watching  # type: ignore[method-assign]
        microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        assert engaged
        assert not any(engaged)  # every read, the first included, saw PFS off


def test_a_drive_that_reads_minus_zero_shows_zero() -> None:
    # A drive at the origin may read -0.0; the line shows 0.00, as drive.um_text does.
    assert mm._um(-0.001) == "0.00"
    assert mm._um(-0.004) == "0.00"
    assert mm._um(-0.006) == "-0.01"
    assert mm._um(561.5249) == "561.52"


def test_a_stand_with_no_focus_drive_turns_and_says_nothing_about_z(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with ti2(BOUNDED) as (core, microscope):
        turret = microscope.require(ObjectiveTurret)
        real = microscope._lookup

        def lookup(capability: type) -> object | None:
            return None if capability is ZStage else real(capability)

        monkeypatch.setattr(microscope, "_lookup", lookup)
        calls = _count_positions(core)
        with caplog.at_level(logging.INFO):
            assert turret.select(FORTY, confirm=True) == FORTY
        del core.getPosition
        assert calls == []
        assert _z_lines(caplog) == []


def test_a_turn_that_raises_logs_nothing_about_z_and_settles_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = _core_at(561.52, 8.70)
    with ti2(ti2_profile(device_timeout_ms=100), core=core) as (_, microscope):
        core.busy_devices.add("Nosepiece")
        calls = _count_positions(core)
        with caplog.at_level(logging.INFO), pytest.raises(DeviceTimeoutError):
            microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        del core.getPosition
        assert len(calls) == 1  # the read before the turn; no settle after it
        assert _z_lines(caplog) == []
        microscope.resume()
        core.busy_devices.clear()


def test_a_zstage_lookup_that_raises_comes_before_the_switch_off() -> None:
    # D2: both lookups come before the switch-off, so a facade that is gone raises
    # with PFS still on and nothing sent. The autofocus's own lookup cannot show
    # the order (it raises first when the facade is gone), so this one raises for
    # the focus drive only.
    with ti2() as (core, microscope):
        turret = microscope.require(ObjectiveTurret)
        core.enableContinuousFocus(True)
        core.log.clear()
        real = microscope._lookup

        def lookup(capability: type) -> object | None:
            if capability is ZStage:
                raise HardwareError("ZStage: the focus drive cannot be looked up")
            return real(capability)

        microscope._lookup = lookup  # type: ignore[method-assign]
        with pytest.raises(
            HardwareError, match=r"^ZStage: the focus drive cannot be looked up$"
        ):
            turret.select(FORTY, confirm=True)
        del microscope._lookup
        assert core.log == []
        assert core.isContinuousFocusEnabled() is True
        assert core.getStateLabel("Nosepiece") == TEN


# --- the condenser follows the objective (m2 §14.5, #628) -------------------------

TURN_N2 = "setStateLabel('CondenserTurret', '7-N2')"
TURN_PH1 = "setStateLabel('CondenserTurret', '2-Ph1')"


def _mapped(for_objective: dict[str, str] | None = None) -> Profile:
    """The layout's profile with a condenser map; default: the Ti2-E's (session 6)."""
    return ti2_profile().model_copy(
        update={
            "condenser": CondenserSection(
                for_objective=(
                    {TEN: "2-Ph1", FORTY: "7-N2"}
                    if for_objective is None
                    else for_objective
                ),
                measured="2026-11-24, session 6 (#620, F13)",
            )
        }
    )


def _count_condenser_reads(core: FakeCore) -> list[str]:
    """Count the condenser's label reads from now on; the caller ``del``s the hook."""
    reads: list[str] = []
    real = core.getStateLabel

    def counted(label: str) -> str:
        if label == "CondenserTurret":
            reads.append(label)
        return real(label)

    core.getStateLabel = counted  # type: ignore[method-assign]
    return reads


def test_a_turn_sets_the_condenser_the_profile_names_after_z_is_still(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2(_mapped()) as (core, microscope):
        core.enableContinuousFocus(True)
        core.log.clear()
        with caplog.at_level(logging.INFO):
            assert microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == (
                FORTY
            )
        # The autofocus off, the turn, then the condenser: never before the turn.
        assert core.log == [OFF, TURN_40, TURN_N2]
        assert core.getStateLabel("CondenserTurret") == "7-N2"
        z_line = caplog.messages.index(
            f"objective_turret: turned to {FORTY!r}; Z is 0.00 µm, as before"
        )
        assert caplog.messages.index("condenser: select 7-N2") > z_line
        # One compound: nothing else could come between the turn and the condenser.
        assert microscope.state().condenser == "7-N2"
        assert microscope.require(ObjectiveTurret).select(TEN, confirm=True) == TEN
        assert core.log[-2:] == [
            "setStateLabel('Nosepiece', '2-Plan Fluor 10x')",
            TURN_PH1,
        ]


def test_a_turn_to_the_objective_in_place_still_sets_its_condenser(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D7: the call asks for "the 10x", and its condenser is part of it.
    with ti2(_mapped()) as (core, microscope):
        with caplog.at_level(logging.INFO):
            assert microscope.require(ObjectiveTurret).select(TEN, confirm=True) == TEN
        assert core.log == [TURN_PH1]
        already = caplog.messages.index(f"objective_turret: already at {TEN}")
        assert caplog.messages.index("condenser: select 2-Ph1") > already
        core.log.clear()
        # And a second time, the condenser's own select sends nothing either.
        microscope.require(ObjectiveTurret).select(TEN, confirm=True)
        assert core.log == []


def test_a_position_the_condenser_lacks_refuses_the_turn_before_anything_is_sent() -> (
    None
):
    # D5: a typo in the profile must not leave the 40x under the wrong module.
    with ti2(_mapped({TEN: "2-Ph1", FORTY: "8-DIC"})) as (core, microscope):
        core.enableContinuousFocus(True)
        core.log.clear()
        message = (
            f"the profile's [condenser] for_objective gives {FORTY!r} the position "
            "'8-DIC', which condenser 'CondenserTurret' does not have; its labels "
            "are: '1-OPEN', '2-Ph1', '3-', '4-', '5-', '6-Shutter', '7-N2'"
        )
        with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == []
        assert core.isContinuousFocusEnabled() is True
        assert core.getStateLabel("Nosepiece") == TEN
        # The 10x's own position is there: a turn to it goes on.
        assert microscope.require(ObjectiveTurret).select(TEN, confirm=True) == TEN


def test_an_objective_the_map_does_not_name_leaves_the_condenser_and_says_so(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2(_mapped()) as (core, microscope):
        with caplog.at_level(logging.INFO):
            assert (
                microscope.require(ObjectiveTurret).select(FOUR, confirm=True) == FOUR
            )
        assert core.log == [f"setStateLabel('Nosepiece', {FOUR!r})"]
        assert core.getStateLabel("CondenserTurret") == "1-OPEN"
        assert said(caplog, "smc.hardware")[-1] == (
            "condenser: the profile's [condenser] for_objective names no position for "
            f"{FOUR!r}; it stays where it is"
        )


def test_without_a_condenser_map_a_turn_sends_and_logs_what_it_did_before(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D8: the layout has a condenser; a profile with no map reads nothing more
    # from it, sends nothing more and logs nothing more.
    with ti2() as (core, microscope):
        turret = microscope.require(ObjectiveTurret)
        reads = _count_condenser_reads(core)
        with caplog.at_level(logging.DEBUG):
            assert turret.select(FORTY, confirm=True) == FORTY
            assert turret.select(FORTY, confirm=True) == FORTY
        del core.getStateLabel
        assert core.log == [TURN_40]
        assert reads == []
        assert [m for m in caplog.messages if "condenser" in m] == []


def test_a_turret_that_does_not_reach_its_label_leaves_the_condenser(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # D6: the condenser follows the objective read back, never the label asked.
    monkeypatch.setattr(mm, "FRESH_READ_WINDOW_S", 0.05)
    with ti2(_mapped()) as (core, microscope):
        real = core.setStateLabel

        def nosepiece_ignored(label: str, text: str) -> None:
            if label == "Nosepiece":
                core.log.append(f"setStateLabel({label!r}, {text!r})")
                return
            real(label, text)

        core.setStateLabel = nosepiece_ignored  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING):
            landed = microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setStateLabel
        assert landed == TEN
        assert core.log == [TURN_40]
        assert core.getStateLabel("CondenserTurret") == "1-OPEN"
        assert said(caplog, "smc.hardware")[-1] == (
            f"condenser: not set: the objective reads {TEN!r}, not {FORTY!r}"
        )


def test_a_condenser_fault_after_the_turn_says_the_objective_turned_and_raises(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2(_mapped()) as (core, microscope):
        real = core.setStateLabel

        def condenser_jammed(label: str, text: str) -> None:
            if label == "CondenserTurret":
                raise RuntimeError("CondenserTurret: jammed")
            real(label, text)

        core.setStateLabel = condenser_jammed  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING), pytest.raises(HardwareError) as failed:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setStateLabel
        cause = (
            "condenser: setStateLabel('CondenserTurret', '7-N2') failed "
            "(CondenserTurret: jammed); check the device: power, cable, another "
            "program holding it"
        )
        # The exception reaches the caller unchanged, after the line.
        assert str(failed.value) == cause
        assert core.getStateLabel("Nosepiece") == FORTY
        assert said(caplog, "smc.hardware") == [
            # The executor's own line for a motion that raised.
            "condenser CondenserTurret: gave up after HardwareError; it cannot be "
            "stopped from smc",
            f"objective_turret: turned to {FORTY!r}; the condenser did not follow to "
            f"'7-N2' ({cause})",
        ]
        # FM-98: the line keeps the text; a record holding the exception would
        # hold its traceback, and the core with it.
        assert not [
            arg
            for record in records_of(caplog, "smc")
            for arg in (record.args if isinstance(record.args, tuple) else ())
            if isinstance(arg, BaseException)
        ]


def test_dry_run_turns_neither_the_objective_nor_the_condenser(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2(_mapped(), dry_run=True) as (core, microscope):
        with caplog.at_level(logging.INFO):
            assert microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == (
                FORTY
            )
        assert core.log == []
        assert core.getStateLabel("Nosepiece") == TEN
        assert core.getStateLabel("CondenserTurret") == "1-OPEN"
        dry = [m for m in caplog.messages if m.startswith("[dry-run]")]
        assert dry == [
            f"[dry-run] objective_turret: select {FORTY}",
            "[dry-run] condenser: select 7-N2",
        ]


def test_a_condenser_map_with_no_condenser_warns_once_when_the_facade_is_built(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D8: the demo has no condenser; the turn goes on without it.
    profile = Profile.demo().model_copy(
        update={
            "condenser": CondenserSection(
                for_objective={"Nikon 40X Plan Fluor ELWD": "7-N2"}, measured="test"
            )
        }
    )
    core = FakeCore.demo_like()
    with caplog.at_level(logging.WARNING):
        microscope = Microscope.from_core(cast("CMMCorePlus", core), profile)
    try:
        assert said(caplog, "smc.hardware") == [
            "profile 'demo' maps objectives to condenser positions ([condenser] "
            "for_objective), but no device fills the condenser role: the condenser "
            "will not follow the objective; name it in [roles.assign] condenser"
        ]
        caplog.clear()
        core.log.clear()
        with caplog.at_level(logging.WARNING):
            microscope.require(ObjectiveTurret).select(
                "Nikon 40X Plan Fluor ELWD", confirm=True
            )
        assert said(caplog, "smc.hardware") == []
        assert core.log == ["setStateLabel('Objective', 'Nikon 40X Plan Fluor ELWD')"]
        assert microscope.state().condenser is None
    finally:
        microscope.close()
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        Microscope.from_core(
            cast("CMMCorePlus", FakeCore.demo_like()), Profile.demo()
        ).close()
    assert said(caplog, "smc.hardware") == []


def test_state_reads_the_condenser_and_lists_a_failed_read() -> None:
    with ti2() as (core, microscope):
        assert microscope.state().condenser == "1-OPEN"
        core.failing["CondenserTurret"] = RuntimeError("no answer")
        state = microscope.state()
        core.failing.clear()
        assert state.condenser is None
        assert [e for e in state.errors if e.startswith("condenser: ")] == [
            "condenser: HardwareError: condenser: getStateLabel('CondenserTurret') "
            "failed (no answer); check the device: power, cable, another program "
            "holding it"
        ]
        assert state.objective == TEN


def test_a_turn_that_fails_never_sets_the_condenser() -> None:
    # FM-88: the condenser follows a turn that returned; under the old
    # objective after a fault, a halt or a timeout, it must not turn.
    with ti2(_mapped()) as (core, microscope):
        turret = microscope.require(ObjectiveTurret)
        core.failing["Nosepiece"] = RuntimeError("Nosepiece: jammed")
        with pytest.raises(HardwareError):
            turret.select(FORTY, confirm=True)
        core.failing.clear()
        assert not [line for line in core.log if "CondenserTurret" in line]
        assert core.getStateLabel("CondenserTurret") == "1-OPEN"
    with ti2(_mapped()) as (core, microscope):
        turret = microscope.require(ObjectiveTurret)
        microscope.stop()
        with pytest.raises(MicroscopeHaltedError):
            turret.select(FORTY, confirm=True)
        assert not [line for line in core.log if "CondenserTurret" in line]
        microscope.resume()
    profile = _mapped().model_copy(
        update={"micromanager": ti2_profile(device_timeout_ms=100).micromanager}
    )
    with ti2(profile) as (core, microscope):
        core.busy_devices.add("Nosepiece")
        with pytest.raises(DeviceTimeoutError):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == [TURN_40]
        assert core.getStateLabel("CondenserTurret") == "1-OPEN"
        microscope.resume()
        core.busy_devices.clear()


def test_a_condenser_that_times_out_after_the_turn_reaches_the_caller(
    caplog: pytest.LogCaptureFixture,
) -> None:
    profile = _mapped().model_copy(
        update={"micromanager": ti2_profile(device_timeout_ms=100).micromanager}
    )
    with ti2(profile) as (core, microscope):
        core.busy_devices.add("CondenserTurret")
        with caplog.at_level(logging.WARNING), pytest.raises(DeviceTimeoutError):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == [TURN_40, TURN_N2]
        assert core.getStateLabel("Nosepiece") == FORTY
        assert said(caplog, "smc.hardware")[-1].startswith(
            f"objective_turret: turned to {FORTY!r}; the condenser did not follow to "
            "'7-N2' (condenser CondenserTurret is still busy after 0.1 s; "
        )
        assert microscope.state().moving == ("condenser CondenserTurret",)
        microscope.resume()
        core.busy_devices.clear()


def test_a_condenser_that_cannot_be_read_refuses_the_turn_and_says_so() -> None:
    with ti2(_mapped()) as (core, microscope):
        core.failing["CondenserTurret"] = RuntimeError("no answer")
        with pytest.raises(HardwareError) as failed:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        core.failing.clear()
        assert str(failed.value) == (
            f"objective_turret: not turned to {FORTY!r}: the condenser's positions "
            "could not be read (condenser: getStateLabels('CondenserTurret') failed "
            "(no answer); check the device: power, cable, another program holding "
            "it); nothing was sent"
        )
        assert core.log == []
        assert core.getStateLabel("Nosepiece") == TEN


def test_the_shipped_ti2_map_follows_the_10x_and_the_40x() -> None:
    # The profile's own map over the Ti2-E's layout, so a typo in a label of
    # nikon-ti2.toml refuses the turn here (D5), not at the stand.
    shipped = Profile.load(REPO / "profiles" / "nikon-ti2.toml")
    profile = ti2_profile().model_copy(update={"condenser": shipped.condenser})
    with ti2(profile) as (core, microscope):
        turret = microscope.require(ObjectiveTurret)
        assert turret.select(FORTY, confirm=True) == FORTY
        assert core.getStateLabel("CondenserTurret") == "7-N2"
        assert turret.select(TEN, confirm=True) == TEN
        assert core.getStateLabel("CondenserTurret") == "2-Ph1"
        assert turret.select(FOUR, confirm=True) == FOUR  # not named: left
        assert core.getStateLabel("CondenserTurret") == "2-Ph1"


def test_a_facade_dropped_after_a_condenser_follow_frees_its_core(
    no_cyclic_gc: None,
) -> None:
    # FM-92: the follow, its nested compound and its failure line hold no
    # reference that keeps the facade or the core alive, done or failed.
    profile = _mapped().model_copy(
        update={"micromanager": ti2_profile(device_timeout_ms=100).micromanager}
    )
    for condenser_stuck in (False, True):
        core = ti2_core()
        if condenser_stuck:
            core.busy_devices.add("CondenserTurret")
        microscope = Microscope.from_core(cast("CMMCorePlus", core), profile)
        try:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        except DeviceTimeoutError:
            assert condenser_stuck
        alive = (weakref.ref(microscope), weakref.ref(core))
        del microscope, core
        assert [ref() is None for ref in alive] == [True, True]


# --- Z lowered for a turn, and brought back by the stand's step (m2 §15, #776) ----

LOWER = f"setPosition('ZDrive', {3700.0!r})"
#: The Ti2-E's own keys (nikon-ti2.toml): Z falls away from the sample, 3700 µm
#: is the height, inside the soft limits.
TURN_Z = {
    "z_away_from_sample": "decreasing",
    "turret_turn_z_um": 3700.0,
    "z_soft_limits_um": [10.0, 4350.0],
}


def _lowering(**safety: object) -> Profile:
    """The layout's profile with the Ti2-E's height, bounded settle, ``safety`` over it."""
    return ti2_profile(safety={**TURN_Z, **safety}, device_timeout_ms=2000)


def _from(z_um: float, label: str = FORTY, delta_um: float = -47.5) -> FakeCore:
    """The layout at ``z_um`` whose turn to ``label`` moves Z by ``delta_um`` (session 7)."""
    core = ti2_core()
    core.setPosition("ZDrive", z_um)
    core.move_z_on_turn(label, delta_um)
    return core


def _set_z(z_um: float) -> str:
    return f"setPosition('ZDrive', {z_um!r})"


def test_a_turn_lowers_z_then_turns_then_brings_z_back_by_the_stands_step(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The issue's FakeCore test: Z down, then the turret, then Z to the Z before
    # plus the stand's own step (-47.5 µm from the 10x to the 40x, session 7).
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert landed == FORTY
        assert core.log == [LOWER, TURN_40, _set_z(4147.5)]
        assert core.getPosition("ZDrive") == pytest.approx(4147.5)
        assert [r.getMessage() for r in caplog.records if r.name == mm.__name__] == [
            "objective_turret: Z lowered from 4195.00 to 3700.00 µm before the turn "
            "([safety] turret_turn_z_um)",
            f"objective_turret: turned to {FORTY!r}; the stand moved Z from 3700.00 µm "
            "to 3652.50 µm (-47.50 µm)",
            # This profile has no [safety.turn_z_step_um] (m2 §16 D7).
            f"objective_turret: no band in [safety.turn_z_step_um] for {TEN!r} -> "
            f"{FORTY!r}: the step read, -47.50 µm, is used as read",
            "objective_turret: Z brought back to 4147.50 µm: 4195.00 µm before the turn "
            "plus the stand's own step of -47.50 µm",
        ]
        assert [
            r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING
        ] == []


def test_a_turn_in_segments_turns_between_the_last_segment_down_and_the_first_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Ti2-E refuses its Z stop, so both moves are cut into segments of 100 µm
    # (m2 §15.1, measured on this layout): the turn comes after the last one down.
    fake_clock(monkeypatch)
    profile = _lowering(stop_refused_by=["focus"], max_z_segment_um=100.0)
    with ti2(profile, core=_from(4195.0)) as (core, microscope):
        assert microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == FORTY
        assert core.log == [
            *(_set_z(z) for z in (4096.0, 3997.0, 3898.0, 3799.0, 3700.0)),
            TURN_40,
            *(_set_z(z) for z in (3751.5, 3850.5, 3949.5, 4048.5, 4147.5)),
        ]


@pytest.mark.parametrize("z_um", [3000.0, 3700.0], ids=["under", "at"])
def test_a_turn_from_at_or_under_the_height_does_not_move_z(
    z_um: float, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # D2: a turn never moves Z toward the sample before the turret swings, and the
    # move back runs only after a lowering: this is the turn of before.
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(z_um)) as (core, microscope):
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == [TURN_40]
        assert core.getPosition("ZDrive") == pytest.approx(z_um - 47.5)
        assert [m for m in caplog.messages if "lowered" in m or "brought" in m] == []


def test_an_increasing_stand_lowers_z_by_raising_its_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # On a stand whose Z grows away from the sample, "nearer the sample" is under
    # the height: the profile's direction decides, not the sign of a number.
    fake_clock(monkeypatch)
    profile = _lowering(z_away_from_sample="increasing")
    with ti2(profile, core=_from(3000.0, delta_um=5.0)) as (core, microscope):
        microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == [LOWER, TURN_40, _set_z(3005.0)]


def test_z_is_not_brought_back_when_the_turret_reads_another_label(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(mm, "FRESH_READ_WINDOW_S", 0.05)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.setStateLabel

        def nosepiece_ignored(label: str, text: str) -> None:
            if label == "Nosepiece":
                core.log.append(f"setStateLabel({label!r}, {text!r})")
                return
            real(label, text)

        core.setStateLabel = nosepiece_ignored  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING):
            landed = microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setStateLabel
        assert landed == TEN
        assert core.log == [LOWER, TURN_40]
        assert said(caplog, "smc.hardware")[-1] == (
            f"objective_turret: Z is left at 3700.00 µm, where the turn left it: the "
            f"objective reads {TEN!r}, not {FORTY!r}"
        )


def _not_restored(reason: str, where: str) -> str:
    return (
        f"objective_turret: turned to {FORTY!r}; Z was lowered to 3700.00 µm for the "
        f"turn and not brought back ({reason}): {where}, away from the sample; focus "
        f"up from there"
    )


def test_z_unread_after_the_turn_leaves_z_low_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition

        def blind_after_the_turn(label: str | None = None) -> float:
            if core.getStateLabel("Nosepiece") == FORTY:
                raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.getPosition = blind_after_the_turn  # type: ignore[method-assign]
        with pytest.raises(TurnZNotRestoredError) as kept_low:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.getPosition
        assert str(kept_low.value) == _not_restored(
            "Z could not be read once still after the turn", "Z could not be read"
        )
        assert (kept_low.value.objective, kept_low.value.z_um) == (FORTY, None)
        assert core.log == [LOWER, TURN_40]
        assert core.getPosition("ZDrive") == pytest.approx(3652.5)


def test_a_step_over_500_um_is_not_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    # D3's bound: a step larger than an objective's is a read of the stand's escape
    # or another fault (FM-195), not a step to apply toward the sample.
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0, delta_um=-600.0)) as (core, microscope):
        with pytest.raises(TurnZNotRestoredError) as kept_low:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert str(kept_low.value) == _not_restored(
            "the stand moved Z by -600.00 µm on the turn, more than an objective's "
            "step (500 µm)",
            "Z reads 3100.00 µm",
        )
        assert (kept_low.value.objective, kept_low.value.z_um) == (FORTY, 3100.0)
        assert core.log == [LOWER, TURN_40]


def test_a_step_of_exactly_500_um_is_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    # The bound is the profile's own for an objective's offset (MAX_Z_OFFSET_UM),
    # inclusive as it is there.
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0, delta_um=-500.0)) as (core, microscope):
        microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == [LOWER, TURN_40, _set_z(3695.0)]


def test_a_refused_move_back_leaves_z_low(monkeypatch: pytest.MonkeyPatch) -> None:
    # The target 4180 + 47.5 lies over the top of the soft limits: the facade
    # refuses it, as it would any move, and Z is left where the turn left it.
    fake_clock(monkeypatch)
    profile = _lowering(z_soft_limits_um=[10.0, 4200.0])
    core = _from(4180.0, label=FOUR, delta_um=47.5)
    with ti2(profile, core=core) as (_, microscope):
        with pytest.raises(SafetyRefusedError) as refused:
            microscope.require(ZStage).move_to_um(4227.5)
        with pytest.raises(TurnZNotRestoredError) as kept_low:
            microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        assert str(kept_low.value) == (
            f"objective_turret: turned to {FOUR!r}; Z was lowered to 3700.00 µm for the "
            f"turn and not brought back (the move to 4227.50 µm failed: "
            f"{refused.value}): Z reads 3747.50 µm, away from the sample; focus up "
            f"from there"
        )
        assert (kept_low.value.objective, kept_low.value.z_um) == (FOUR, 3747.5)
        assert core.log == [LOWER, f"setStateLabel('Nosepiece', {FOUR!r})"]
        assert kept_low.value.__context__ is None  # raised outside the handler
        assert kept_low.value.__cause__ is None


def test_an_unread_z_with_a_height_set_refuses_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D6: whether Z lies above the height is not known, and a move "down" to it
    # could be a rise.
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        core.failing["ZDrive"] = RuntimeError("ZDrive: no answer")
        with pytest.raises(HardwareError) as refused:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        core.failing.clear()
        assert str(refused.value) == (
            f"objective_turret: not turned to {FORTY!r}: Z could not be read before "
            "the turn, and the profile's [safety] turret_turn_z_um lowers it to "
            "3700.00 µm first; nothing turned"
        )
        assert core.log == []
        assert core.getStateLabel("Nosepiece") == TEN


def test_a_z_that_reads_no_number_refuses_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A NaN compares false both ways: read as "at the height", it would turn at
    # whatever Z the stand stands at.
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        core.getPosition = lambda label=None: float("nan")  # type: ignore[method-assign]
        with pytest.raises(HardwareError, match=r"Z could not be read before the turn"):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.getPosition
        assert core.log == []


def test_a_failed_lowering_turns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.setPosition

        def jammed(*args: object) -> None:
            raise RuntimeError("ZDrive: jammed")

        core.setPosition = jammed  # type: ignore[method-assign]
        with pytest.raises(HardwareError) as failed:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setPosition
        assert core.setPosition == real
        message = str(failed.value)
        assert message.startswith(
            f"objective_turret: not turned to {FORTY!r}: Z could not be lowered to "
            "3700.00 µm first (focus: setPosition('ZDrive', 3700.0) failed (ZDrive: "
            "jammed)"
        )
        assert message.endswith("; nothing turned")
        assert type(failed.value) is HardwareError
        assert failed.value.__context__ is None  # raised outside the handler (FM-98)
        assert core.getStateLabel("Nosepiece") == TEN
        assert TURN_40 not in core.log


def test_a_halt_during_the_lowering_passes_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-64: the halt is the caller's to see as a halt, not as "could not be
    # lowered"; the turret does not turn.
    fake_clock(monkeypatch)
    profile = _lowering(stop_refused_by=["focus"], max_z_segment_um=100.0)
    with ti2(profile, core=_from(4195.0)) as (core, microscope):
        real = core.setPosition

        def halting(label: str, z_um: float) -> None:
            real(label, z_um)
            microscope._executor.halt()

        core.setPosition = halting  # type: ignore[method-assign]
        with pytest.raises(MicroscopeHaltedError):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setPosition
        assert core.getStateLabel("Nosepiece") == TEN
        assert TURN_40 not in core.log
        microscope.resume()


def test_dry_run_logs_the_lowering_and_sends_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2(_lowering(), core=_from(4195.0), dry_run=True) as (core, microscope):
        calls = _count_positions(core)
        with caplog.at_level(logging.INFO):
            assert microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == (
                FORTY
            )
        del core.getPosition
        assert core.log == []
        assert calls == []  # nothing turns, so Z is not read around it
        assert [m for m in caplog.messages if m.startswith("[dry-run]")] == [
            "[dry-run] objective_turret: would lower Z to 3700.00 µm before the turn "
            "where it lies nearer the sample, and bring it back by the stand's own "
            "step after it",
            f"[dry-run] objective_turret: select {FORTY}",
        ]


def _lowering_mapped() -> Profile:
    return _lowering().model_copy(update={"condenser": _mapped().condenser})


def test_z_goes_back_after_the_condenser_follows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock(monkeypatch)
    with ti2(_lowering_mapped(), core=_from(4195.0)) as (core, microscope):
        microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == [LOWER, TURN_40, TURN_N2, _set_z(4147.5)]


def test_a_condenser_that_raises_leaves_z_low(monkeypatch: pytest.MonkeyPatch) -> None:
    # D4: a restore never runs after a failure (FM-88).
    fake_clock(monkeypatch)
    with ti2(_lowering_mapped(), core=_from(4195.0)) as (core, microscope):
        real = core.setStateLabel

        def condenser_jammed(label: str, text: str) -> None:
            if label == "CondenserTurret":
                raise RuntimeError("CondenserTurret: jammed")
            real(label, text)

        core.setStateLabel = condenser_jammed  # type: ignore[method-assign]
        with pytest.raises(HardwareError, match=r"^condenser: setStateLabel"):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setStateLabel
        assert core.log == [LOWER, TURN_40]
        assert core.getPosition("ZDrive") == pytest.approx(3652.5)


def test_turn_z_not_restored_error_pickles_with_its_attributes() -> None:
    # A worker process hands the error back by pickle; its keywords must survive.
    error = TurnZNotRestoredError("text", objective=FORTY, z_um=3652.5)
    copy = pickle.loads(pickle.dumps(error))
    assert (str(copy), copy.objective, copy.z_um) == ("text", FORTY, 3652.5)


def _left_low(cause: str) -> str:
    return (
        "objective_turret: Z was lowered to 3700.00 µm for the turn and is left low, "
        f"away from the sample ({cause}); focus up from there"
    )


def test_a_turn_that_fails_after_the_lowering_leaves_z_low_and_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # FM-88: no restore after a failure; the WARNING is where the operator learns
    # that Z is 500 µm under the sample (adversarial review of #776).
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):

        def jammed(label: str, text: str) -> None:
            raise RuntimeError("Nosepiece: jammed")

        core.setStateLabel = jammed  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING), pytest.raises(HardwareError) as failed:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setStateLabel
        assert [m for m in core.log if m.startswith("setPosition")] == [LOWER]
        assert core.getPosition("ZDrive") == pytest.approx(3700.0)
        assert said(caplog, "smc.hardware")[-1] == _left_low(str(failed.value))


def test_a_step_over_500_um_toward_the_sample_is_not_restored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The side of D3's bound that matters: from 3750 µm the target 4350 µm lies
    # inside the soft limits, so only the bound refuses a step of +600 µm.
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(3750.0, delta_um=600.0)) as (core, microscope):
        with pytest.raises(TurnZNotRestoredError) as kept_low:
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert str(kept_low.value) == _not_restored(
            "the stand moved Z by +600.00 µm on the turn, more than an objective's "
            "step (500 µm)",
            "Z reads 4300.00 µm",
        )
        assert core.log == [LOWER, TURN_40]


def _stopping_z(
    core: FakeCore, microscope: Microscope, *, after_the_turn: bool
) -> None:
    """Make the first Z segment sent (before or after the turn) press the Z stop."""
    real = core.setPosition
    pressed: list[bool] = []

    def stopping(label: str, z_um: float) -> None:
        real(label, z_um)
        if not pressed and (TURN_40 in core.log) == after_the_turn:
            pressed.append(True)
            microscope.require(ZStage).stop()

    core.setPosition = stopping  # type: ignore[method-assign]


@pytest.mark.parametrize("after_the_turn", [False, True], ids=["lowering", "back"])
def test_a_z_stop_during_the_lowering_or_the_move_back_passes_unchanged(
    after_the_turn: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-64: a plugin that ends its loop on MotionStoppedError must see one, not
    # "could not be lowered" nor TurnZNotRestoredError.
    fake_clock(monkeypatch)
    profile = _lowering(stop_refused_by=["focus"], max_z_segment_um=100.0)
    with ti2(profile, core=_from(4195.0)) as (core, microscope):
        _stopping_z(core, microscope, after_the_turn=after_the_turn)
        with pytest.raises(MotionStoppedError):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.setPosition
        assert (TURN_40 in core.log) is after_the_turn


def test_a_halt_during_the_settle_after_a_lowering_passes_as_a_halt(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The settle gives up on a halt and reads nothing more: that is a halt
    # (FM-64), not "Z could not be read" (adversarial review of #776).
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        pressed: list[bool] = []

        def halting(label: str | None = None) -> float:
            if not pressed and core.getStateLabel("Nosepiece") == FORTY:
                pressed.append(True)
                microscope.stop()
            return real(label)

        core.getPosition = halting  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING), pytest.raises(MicroscopeHaltedError):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        del core.getPosition
        assert [m for m in core.log if m.startswith("setPosition")] == [LOWER]
        assert said(caplog, "smc.hardware")[-1].startswith(
            "objective_turret: Z was lowered to 3700.00 µm for the turn and is left low"
        )
        microscope.resume()


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
def test_a_height_on_a_stand_with_no_focus_drive_turns_and_says_the_guard_cannot_run(
    dry_run: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with ti2(_lowering(), core=_from(4195.0), dry_run=dry_run) as (core, microscope):
        real = microscope._lookup

        def lookup(capability: type) -> object | None:
            return None if capability is ZStage else real(capability)

        monkeypatch.setattr(microscope, "_lookup", lookup)
        with caplog.at_level(logging.INFO):
            assert (
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True) == FORTY
            )
        assert core.log == ([] if dry_run else [TURN_40])
        assert (
            "objective_turret: the profile's [safety] turret_turn_z_um is set, but the "
            "stand has no focus drive: Z is not lowered for the turn"
        ) in caplog.messages
        assert [m for m in caplog.messages if "would lower" in m] == []


# --- a turn's step from settled reads, and checked against its band (m2 §16, #838) ---

#: The Ti2-E's own band for the 10x to the 40x, over 30 measured turns (m2 §16.1).
BAND_10_40 = {TEN: {FORTY: [-47.6, -47.3]}}
OFF_UM = 8.0  # session 8: 7.28 to 8.06 µm


def _banded(bands: dict[str, dict[str, list[float]]] | None = None) -> Profile:
    return _lowering(turn_z_step_um=BAND_10_40 if bands is None else bands)


def _mm_lines(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == mm.__name__ and r.levelno == level
    ]


def test_the_turns_lowered_z_is_read_once_still(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The lowering's own end read lay 8 µm high, and so did the next two reads: the
    # step is taken from the Z that stood still, never from the move's read, which
    # would have put it at -55.5 µm and Z 8 µm nearer the sample (F5).
    fake_clock(monkeypatch)
    core = _from(4195.0)
    core.make_landings_off("ZDrive", OFF_UM, reads=3)
    with ti2(_lowering(), core=core) as (_, microscope):
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert landed == FORTY
        assert core.log == [LOWER, TURN_40, _set_z(4147.5)]
        assert [m for m in _mm_lines(caplog, logging.INFO) if "stand moved" in m] == [
            f"objective_turret: turned to {FORTY!r}; the stand moved Z from 3700.00 µm "
            "to 3652.50 µm (-47.50 µm)"
        ]
        # The move's own end read is the layer's WARNING, as for any Z move: twice,
        # the lowering and the move back, each with both numbers.
        offs = [
            m for m in caplog.messages if "µm at its end, 8 µm from its target" in m
        ]
        assert len(offs) == 2
        assert offs[0].startswith("`z: move_to 3700.0 µm`: z ZDrive read 3708.0 µm at")


#: The line a turn that lowered Z and ended early says (m2 §15.2 D4, FM-88).
LEFT_LOW = (
    "objective_turret: Z was lowered to 3700.00 µm for the turn and is left low, away "
    "from the sample ({}); focus up from there"
)


def test_a_lowered_z_that_cannot_be_read_once_still_refuses_the_turn_with_nothing_turned(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        lowered = [False]
        real_set = core.setPosition

        def set_position(label: str, z_um: float) -> None:
            real_set(label, z_um)
            lowered[0] = True

        reads_after = [0]

        def blind_after_the_lowering(label: str | None = None) -> float:
            # The move's own end read answers; the settle's reads do not.
            if lowered[0]:
                reads_after[0] += 1
                if reads_after[0] > 1:
                    raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.setPosition = set_position  # type: ignore[method-assign]
        core.getPosition = blind_after_the_lowering  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.WARNING), pytest.raises(HardwareError) as no:
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.setPosition, core.getPosition
        assert str(no.value) == (
            f"objective_turret: not turned to {FORTY!r}: Z, lowered to 3700.00 µm, "
            f"could not be read once still; nothing turned"
        )
        assert core.log == [LOWER]  # the nosepiece was never sent
        # The settle's WARNING has the cause, and names what it followed; then the
        # line that says Z was left low, which a refusal before the turn leaves (FM-88).
        warning, left_low = _mm_lines(caplog, logging.WARNING)
        assert warning.startswith(
            "objective_turret: Z could not be read after the lowering ("
        )
        assert "ZDrive: no answer" in warning
        assert left_low == LEFT_LOW.format("Z could not be read once still")


def test_a_lowered_z_that_never_stills_refuses_the_turn_with_nothing_turned(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        reads: list[int] = []
        real_set = core.setPosition
        lowered = [False]

        def set_position(label: str, z_um: float) -> None:
            real_set(label, z_um)
            lowered[0] = True

        def drifting(label: str | None = None) -> float:
            if not lowered[0]:
                return 4195.0
            reads.append(0)
            return 3700.0 + 5.0 * len(reads)

        core.setPosition = set_position  # type: ignore[method-assign]
        core.getPosition = drifting  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.WARNING), pytest.raises(HardwareError) as no:
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.setPosition, core.getPosition
        # The settle's own reason, not "could not be read once still" (m2 §16.7 D11).
        assert str(no.value) == (
            f"objective_turret: not turned to {FORTY!r}: Z, lowered to 3700.00 µm, "
            f"was still changing at the 2 s bound; nothing turned"
        )
        assert core.log == [LOWER]
        warning, left_low = _mm_lines(caplog, logging.WARNING)
        assert re.fullmatch(
            r"objective_turret: Z was still changing 2 s after the lowering \(\d+\.\d\d "
            r"µm at the last read\); the stand may still be moving it",
            warning,
        )
        assert left_low == LEFT_LOW.format("Z was still changing at the 2 s bound")


def test_a_halt_while_the_lowered_z_settles_passes_as_a_halt_and_nothing_turned(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        real_set = core.setPosition
        lowered = [False]
        pressed: list[bool] = []

        def set_position(label: str, z_um: float) -> None:
            real_set(label, z_um)
            lowered[0] = True

        def halting(label: str | None = None) -> float:
            if lowered[0] and not pressed:
                pressed.append(True)
                microscope.stop()
            return real(label)

        core.setPosition = set_position  # type: ignore[method-assign]
        core.getPosition = halting  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.WARNING), pytest.raises(MicroscopeHaltedError):
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.setPosition, core.getPosition
            microscope.resume()
        assert core.log[:1] == [LOWER]
        assert TURN_40 not in core.log
        # Z is low and the autofocus is off: the halt says where Z was left (FM-88).
        assert LEFT_LOW.format("the stand was halted") in _mm_lines(
            caplog, logging.WARNING
        )


#: The WARNING with which a settle gives up on a halt, and the reason it returns.
SETTLE_HALTED = "objective_turret: Z was not waited for: the stand was halted"


@contextmanager
def _resumed_on_the_settles_halt(microscope: Microscope) -> Iterator[list[bool]]:
    """A ``resume()`` made by a handler of the settle's WARNING, as a lab's log handler may.

    The halt flag is clear again by the time the turn reads it; the settle's own
    reason is what remains of the halt (m2 §16.8, #908 item 4). Yields what the
    handler did, so that a test knows the scenario was reached.
    """
    resumed: list[bool] = []

    class Resume(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.getMessage() == SETTLE_HALTED:
                microscope.resume()
                resumed.append(True)

    handler = Resume()
    logger = logging.getLogger(mm.__name__)
    logger.addHandler(handler)
    try:
        yield resumed
    finally:
        logger.removeHandler(handler)


def test_a_resume_after_a_halt_in_the_lowerings_settle_still_ends_the_turn_as_halted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The halt was read from the flag: a ``resume()`` between the settle and the check
    # turned it into ``HardwareError: ... was not waited for: the stand was halted;
    # nothing turned`` (measured on main, 2026-12-09), which a tool may catch and carry
    # on after, through the emergency stop (FM-64).
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        real_set = core.setPosition
        lowered = [False]
        pressed: list[bool] = []

        def set_position(label: str, z_um: float) -> None:
            real_set(label, z_um)
            lowered[0] = True

        def halting(label: str | None = None) -> float:
            if lowered[0] and not pressed:
                pressed.append(True)
                microscope.stop()
            return real(label)

        core.setPosition = set_position  # type: ignore[method-assign]
        core.getPosition = halting  # type: ignore[method-assign]
        try:
            with (
                caplog.at_level(logging.WARNING),
                _resumed_on_the_settles_halt(microscope) as resumed,
                pytest.raises(MicroscopeHaltedError),
            ):
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.setPosition, core.getPosition
        assert resumed == [True]
        assert TURN_40 not in core.log
        assert LEFT_LOW.format("the stand was halted") in _mm_lines(
            caplog, logging.WARNING
        )


def test_a_resume_after_a_halt_in_the_settle_after_the_turn_still_ends_the_move_back_as_halted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The same for the settle after the turn: ``TurnZNotRestoredError (Z was not waited
    # for: the stand was halted after the turn)`` on main, where the halt is the
    # caller's to see.
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        pressed: list[bool] = []

        def halting(label: str | None = None) -> float:
            if not pressed and core.getStateLabel("Nosepiece") == FORTY:
                pressed.append(True)
                microscope.stop()
            return real(label)

        core.getPosition = halting  # type: ignore[method-assign]
        try:
            with (
                caplog.at_level(logging.WARNING),
                _resumed_on_the_settles_halt(microscope) as resumed,
                pytest.raises(MicroscopeHaltedError),
            ):
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.getPosition
        assert resumed == [True]
        # The turn went, Z was not brought back: the move back is where it ended.
        assert TURN_40 in core.log
        assert [m for m in core.log if m.startswith("setPosition")] == [LOWER]


def test_a_halt_pressed_in_the_lowerings_first_settle_read_that_then_fails_still_ends_as_halted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # A drive that hangs while STOP is pressed and then fails: the settle ends for that
    # failure at its first read, before its loop looks at the halt, so its reason is
    # ``could not be read once still`` and the halt lives in the flag alone. Read from the
    # settle's reason only, it was a ``HardwareError`` a tool may catch and carry on after
    # (FM-64; the review of #908 measured it, main raised the halt).
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        real_set = core.setPosition
        lowered = [False]
        reads_after_the_lowering: list[int] = []

        def set_position(label: str, z_um: float) -> None:
            real_set(label, z_um)
            lowered[0] = True

        def hanging_then_failing(label: str | None = None) -> float:
            if lowered[0]:
                reads_after_the_lowering.append(1)
                if len(reads_after_the_lowering) == 2:  # the settle's first read
                    microscope.stop()
                    raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.setPosition = set_position  # type: ignore[method-assign]
        core.getPosition = hanging_then_failing  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.WARNING), pytest.raises(MicroscopeHaltedError):
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.setPosition, core.getPosition
            microscope.resume()
        assert TURN_40 not in core.log
        assert LEFT_LOW.format("the stand was halted") in _mm_lines(
            caplog, logging.WARNING
        )


def test_a_halt_pressed_in_the_first_settle_read_after_the_turn_that_then_fails_still_ends_as_halted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The same after the turn: ``TurnZNotRestoredError`` (``Z could not be read once
    # still after the turn``) when only the settle's reason is read, where the halt is the
    # caller's to see.
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        pressed: list[bool] = []

        def hanging_then_failing(label: str | None = None) -> float:
            if not pressed and core.getStateLabel("Nosepiece") == FORTY:
                pressed.append(True)
                microscope.stop()
                raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.getPosition = hanging_then_failing  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.WARNING), pytest.raises(MicroscopeHaltedError):
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.getPosition
            microscope.resume()
        assert TURN_40 in core.log
        assert [m for m in core.log if m.startswith("setPosition")] == [LOWER]


def test_a_lowered_z_that_reads_no_number_refuses_the_turn_with_nothing_turned(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # A NaN counted as still in the settle (|nan - anchor| > 0.5 is False), so the
    # settle returned it as a read; a step measured from it could not be checked
    # against its band, and the turret would have been sent (FM-104). Now the
    # settle ends at it, and says so (m2 §16.7 D10, D11).
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        real_set = core.setPosition
        lowered = [False]

        def set_position(label: str, z_um: float) -> None:
            real_set(label, z_um)
            lowered[0] = True

        def no_number_after_the_lowering(label: str | None = None) -> float:
            return math.nan if lowered[0] else real(label)

        core.setPosition = set_position  # type: ignore[method-assign]
        core.getPosition = no_number_after_the_lowering  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.WARNING), pytest.raises(HardwareError) as no:
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.setPosition, core.getPosition
        assert str(no.value) == (
            f"objective_turret: not turned to {FORTY!r}: Z, lowered to 3700.00 µm, "
            f"read no number; nothing turned"
        )
        assert core.log == [LOWER]  # the nosepiece was never sent
        assert _mm_lines(caplog, logging.WARNING)[-2:] == [
            "objective_turret: Z read no number (nan µm) after the lowering",
            LEFT_LOW.format("Z read no number"),
        ]


#: The three refusals of the lowering, each whole as it ends for a turn that switched no
#: autofocus off (m2 §15.10 D11). The turn's FakeCore stand is ``_from(4195.0)``.
_NOT_TURNED = f"objective_turret: not turned to {FORTY!r}: "
_REFUSALS = {
    "Z unread before the turn": (
        _NOT_TURNED + "Z could not be read before the turn, and the profile's [safety] "
        "turret_turn_z_um lowers it to 3700.00 µm first; nothing turned"
    ),
    "the lowering failed": (
        _NOT_TURNED + "Z could not be lowered to 3700.00 µm first (focus: "
        "setPosition('ZDrive', 3700.0) failed (ZDrive: jammed); check the device: "
        "power, cable, another program holding it); nothing turned"
    ),
    "the settle gave up": (
        _NOT_TURNED + "Z, lowered to 3700.00 µm, was still changing at the 2 s bound; "
        "nothing turned"
    ),
}
#: What an engaged autofocus, switched off for the turn, adds to the end of each.
_STAYS_OFF = ", and the autofocus, switched off for the turn, stays off"


def _the_lowering_is_refused(
    which: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    engaged: bool,
    unreadable: bool = False,
) -> str:
    """Turn to the 40x on ``_from(4195.0)`` with the autofocus ``engaged`` or not, break the lowering the way ``which`` says, and give the refusal's text.

    ``unreadable`` makes the autofocus's state answer nothing once, the read that
    precedes the turn: it is counted as engaged and switched off all the same (FM-19).
    """
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        if engaged:
            core.enableContinuousFocus(True)
        core.log.clear()
        real_enabled = core.isContinuousFocusEnabled
        unanswered = [False]

        def no_answer_once() -> bool:
            if not unanswered[0]:
                unanswered[0] = True
                raise RuntimeError("PFS: no answer")
            return real_enabled()

        if unreadable:
            core.isContinuousFocusEnabled = no_answer_once  # type: ignore[method-assign]
        lowered = [False]
        real_set = core.setPosition
        drifting_reads: list[int] = []

        def jammed(*args: object) -> None:
            raise RuntimeError("ZDrive: jammed")

        def set_position(label: str, z_um: float) -> None:
            real_set(label, z_um)
            lowered[0] = True

        def drifting(label: str | None = None) -> float:
            if not lowered[0]:
                return 4195.0
            drifting_reads.append(0)
            return 3700.0 + 5.0 * len(drifting_reads)

        if which == "Z unread before the turn":
            core.failing["ZDrive"] = RuntimeError("ZDrive: no answer")
        elif which == "the lowering failed":
            core.setPosition = jammed  # type: ignore[method-assign]
        else:
            core.setPosition = set_position  # type: ignore[method-assign]
            core.getPosition = drifting  # type: ignore[method-assign]
        try:
            with pytest.raises(HardwareError) as refused:
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            core.failing.clear()
            for name in ("setPosition", "getPosition", "isContinuousFocusEnabled"):
                core.__dict__.pop(name, None)
        # The turret did not turn, and the lock is gone for good where it was held.
        assert TURN_40 not in core.log
        assert core.getStateLabel("Nosepiece") == TEN
        assert core.isContinuousFocusEnabled() is False
        assert (OFF in core.log) is engaged
        assert unanswered[0] is unreadable
        return str(refused.value)


@pytest.mark.parametrize("which", list(_REFUSALS))
def test_a_refusal_of_the_lowering_says_the_autofocus_stays_off_when_the_turn_switched_it_off(
    which: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # "Nothing turned" is true of the turret; the operator whose lock was held would
    # read it as "nothing changed" (m2 §15.10 D11). Each text is whole (FM-45).
    assert (
        _the_lowering_is_refused(which, monkeypatch, engaged=True)
        == _REFUSALS[which] + _STAYS_OFF
    )


@pytest.mark.parametrize("which", list(_REFUSALS))
def test_a_refusal_of_the_lowering_says_the_autofocus_stays_off_when_its_state_was_unreadable(
    which: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An autofocus counted as engaged because its state could not be read is switched
    # off, and the lock it may have held is as gone as when it was read engaged.
    assert (
        _the_lowering_is_refused(which, monkeypatch, engaged=True, unreadable=True)
        == _REFUSALS[which] + _STAYS_OFF
    )


@pytest.mark.parametrize("which", list(_REFUSALS))
def test_a_refusal_of_the_lowering_keeps_its_text_when_no_autofocus_was_engaged(
    which: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nothing was switched off, so there is nothing to say stays off: the old text.
    assert (
        _the_lowering_is_refused(which, monkeypatch, engaged=False) == _REFUSALS[which]
    )


def test_a_ctrl_c_while_the_lowered_z_settles_says_z_is_left_low(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The settle after the lowering is new with m2 §16 D6: Z is already low, the
    # autofocus is off, and nothing before said where Z was left (FM-88).
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        real_set = core.setPosition
        lowered = [False]
        reads_after = [0]

        def set_position(label: str, z_um: float) -> None:
            real_set(label, z_um)
            lowered[0] = True

        def interrupted_in_the_settle(label: str | None = None) -> float:
            if lowered[0]:
                reads_after[0] += 1
                if reads_after[0] > 1:  # the move's own end read answers
                    raise KeyboardInterrupt
            return real(label)

        core.setPosition = set_position  # type: ignore[method-assign]
        core.getPosition = interrupted_in_the_settle  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.WARNING), pytest.raises(KeyboardInterrupt):
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.setPosition, core.getPosition
        assert core.log == [LOWER]  # the nosepiece was never sent
        assert _mm_lines(caplog, logging.WARNING) == [
            LEFT_LOW.format("KeyboardInterrupt")
        ]


def test_a_step_read_short_brings_z_back_by_the_bands_far_edge_and_warns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The stand's step was -47.5 µm and read -39.5: the objective would come back
    # 8 µm nearer the sample than the stand put it (F5). The band's far edge wins.
    fake_clock(monkeypatch)
    with ti2(_banded(), core=_from(4195.0, delta_um=-39.5)) as (core, microscope):
        with caplog.at_level(logging.INFO):
            landed = microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert landed == FORTY
        assert core.log == [LOWER, TURN_40, _set_z(4195.0 - 47.6)]
        assert _mm_lines(caplog, logging.WARNING) == [
            f"objective_turret: the stand's step on the turn from {TEN!r} to {FORTY!r} "
            "read -39.50 µm (Z 3700.00 µm lowered, 3660.50 µm once still), more than "
            "1 µm outside its band [-47.6, -47.3] µm ([safety.turn_z_step_um]): Z is "
            "brought back by -47.60 µm, the farther from the sample (m2 §16); focus "
            "from there"
        ]
        assert (
            "objective_turret: Z brought back to 4147.40 µm: 4195.00 µm before the turn "
            "plus -47.60 µm, not the -39.50 µm read (m2 §16)"
        ) in _mm_lines(caplog, logging.INFO)
        assert not any("no band" in m for m in _mm_lines(caplog, logging.INFO))


def test_a_step_outside_its_band_on_the_far_side_is_used_as_read_and_warns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Farther from the sample than the band: the step read is kept, never undone.
    fake_clock(monkeypatch)
    with ti2(_banded(), core=_from(4195.0, delta_um=-48.7)) as (core, microscope):
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        (brought_back,) = (
            m for m in core.log if m.startswith("setPosition") and m != LOWER
        )
        assert brought_back == _set_z(4195.0 + (3651.3 - 3700.0))
        (warning,) = _mm_lines(caplog, logging.WARNING)
        assert warning.startswith(
            f"objective_turret: the stand's step on the turn from {TEN!r} to {FORTY!r} "
            "read -48.70 µm (Z 3700.00 µm lowered, 3651.30 µm once still), more than "
            "1 µm outside its band [-47.6, -47.3] µm ([safety.turn_z_step_um]): Z is "
            "brought back by -48.70 µm, the farther from the sample"
        )
        # The step used is the step read: the usual line, not "not the ... read".
        assert (
            "objective_turret: Z brought back to 4146.30 µm: 4195.00 µm before the turn "
            "plus the stand's own step of -48.70 µm"
        ) in _mm_lines(caplog, logging.INFO)


def test_a_step_inside_its_band_is_used_as_read_and_says_nothing_more(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    with ti2(_banded(), core=_from(4195.0, delta_um=-47.4)) as (core, microscope):
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == [LOWER, TURN_40, _set_z(4195.0 - 47.4)]
        assert [
            r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING
        ] == []
        assert _mm_lines(caplog, logging.INFO)[-1] == (
            "objective_turret: Z brought back to 4147.60 µm: 4195.00 µm before the turn "
            "plus the stand's own step of -47.40 µm"
        )
        assert not any("band" in m for m in _mm_lines(caplog, logging.INFO))


def test_a_pair_with_no_band_uses_the_step_read_and_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # 10x to 4x has no band here, as 4x to 40x has none on the Ti2-E: nothing was read.
    fake_clock(monkeypatch)
    with ti2(_banded(), core=_from(4195.0, FOUR, delta_um=0.74)) as (core, microscope):
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        assert core.log == [
            LOWER,
            f"setStateLabel('Nosepiece', {FOUR!r})",
            _set_z(4195.0 + 0.74),
        ]
        assert [
            r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING
        ] == []
        assert (
            f"objective_turret: no band in [safety.turn_z_step_um] for {TEN!r} -> "
            f"{FOUR!r}: the step read, +0.74 µm, is used as read"
        ) in _mm_lines(caplog, logging.INFO)


def test_the_band_reaches_the_turret_from_the_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A band whose far edge is none of the other tests': the table the facade was
    # built with decides the step, and only it.
    fake_clock(monkeypatch)
    wide = {TEN: {FORTY: [-60.0, -55.0]}}
    with ti2(_banded(wide), core=_from(4195.0, delta_um=-47.5)) as (core, microscope):
        microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        assert core.log == [LOWER, TURN_40, _set_z(4135.0)]


def test_the_band_is_keyed_by_the_objective_the_turn_started_from(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The same step read, short, from the 40x to the 10x has no band in a table that
    # holds only the 10x to the 40x: the key is the label read before the turn.
    fake_clock(monkeypatch)
    core = _from(4195.0, TEN, delta_um=39.3)
    core.setStateLabel("Nosepiece", FORTY)
    core.log.clear()
    with ti2(_banded(), core=core) as (_, microscope):
        with caplog.at_level(logging.INFO):
            microscope.require(ObjectiveTurret).select(TEN, confirm=True)
        assert (
            f"objective_turret: no band in [safety.turn_z_step_um] for {FORTY!r} -> "
            f"{TEN!r}: the step read, +39.30 µm, is used as read"
        ) in _mm_lines(caplog, logging.INFO)


def test_a_step_that_is_no_number_is_not_restored_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # nan compares false against the 500 µm bound (FM-104): the settle after the turn
    # ends at it (m2 §16.7 D10), so the step is never measured from it, and the
    # refusal says the settle's reason (D11).
    fake_clock(monkeypatch)
    with ti2(_banded(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition

        def not_a_number_after_the_turn(label: str | None = None) -> float:
            if core.getStateLabel("Nosepiece") == FORTY:
                return float("nan")
            return real(label)

        core.getPosition = not_a_number_after_the_turn  # type: ignore[method-assign]
        try:
            with pytest.raises(TurnZNotRestoredError) as kept_low:
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.getPosition
        assert str(kept_low.value) == _not_restored(
            "Z read no number after the turn", "Z could not be read"
        )
        assert (kept_low.value.objective, kept_low.value.z_um) == (FORTY, None)
        assert core.log == [LOWER, TURN_40]


# --- the settle ends at a read that is no number (m2 §16.7 D10, D11, #877) ---------


#: Every read that is no number (FM-104): a check of NaN alone leaves the infinities,
#: which anchor a stretch whose later distances are NaN too.
NO_NUMBERS = [(math.nan, "nan"), (math.inf, "inf"), (-math.inf, "-inf")]


@pytest.mark.parametrize(("no_number", "shown"), NO_NUMBERS)
def test_a_turn_whose_first_read_after_it_is_no_number_does_not_settle_on_it(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_number: float,
    shown: str,
) -> None:
    # A NaN anchored the stretch, so every later read counted as still: Z, moving
    # 10 µm a read after the nan, "settled" on 110.0 after 12 reads (measured on
    # main, 2026-12-09), and the turn reported the stand's step from it.
    clock = fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        reads: list[int] = []

        def nan_then_moving(label: str | None = None) -> float:
            reads.append(0)
            if len(reads) == 1:  # the read before the turn
                return 561.52
            if len(reads) == 2:  # the first read of the settle
                return no_number
            return 561.52 + 10.0 * (len(reads) - 2)

        core.getPosition = nan_then_moving  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.INFO):
                landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        finally:
            del core.getPosition
        assert (
            landed == FOUR
        )  # the turn was sent: a read that informs a report fails nothing
        assert _z_lines(caplog) == [
            f"objective_turret: Z read no number ({shown} µm) around the turn"
        ]
        assert [
            r.levelname for r in caplog.records if "no number" in r.getMessage()
        ] == ["WARNING"]
        assert len(reads) == 2  # the settle read no further
        assert clock.sleeps == []


@pytest.mark.parametrize(("no_number", "shown"), NO_NUMBERS)
def test_a_read_that_is_no_number_inside_the_settle_ends_it(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_number: float,
    shown: str,
) -> None:
    # 570.0, nan, 570.0, ...: a nan inside a stretch counted as still too, and the
    # settle went on to report 570.0; a check of the first read only would pass the
    # test above and let this one through.
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        reads: list[int] = []

        def nan_in_the_middle(label: str | None = None) -> float:
            reads.append(0)
            if len(reads) == 1:  # the read before the turn
                return 561.52
            return no_number if len(reads) == 3 else 570.0

        core.getPosition = nan_in_the_middle  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.INFO):
                microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        finally:
            del core.getPosition
        assert _z_lines(caplog) == [
            f"objective_turret: Z read no number ({shown} µm) around the turn"
        ]
        assert len(reads) == 3  # the settle read no further


def test_a_nan_in_the_settle_is_not_said_when_the_read_before_the_turn_said_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The read before the turn failed and said so: the settle still ends at a read
    # that is no number, but says nothing again (``say_unreadable``, as for a read
    # that fails).
    fake_clock(monkeypatch)
    core = _core_at(561.52, 8.70, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        reads: list[int] = []

        def failing_then_nan(label: str | None = None) -> float:
            reads.append(0)
            if len(reads) == 1:
                raise RuntimeError("ZDrive: no answer")
            return math.nan

        core.getPosition = failing_then_nan  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.INFO):
                microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        finally:
            del core.getPosition
        assert len(reads) == 2  # the settle ended at its first read
        assert [m for m in caplog.messages if "no number" in m] == []
        assert len(_z_lines(caplog)) == 1  # the one failed read's WARNING


@pytest.mark.parametrize(("no_number", "shown"), NO_NUMBERS)
def test_a_z_that_reads_no_number_before_a_turn_is_warned_and_never_said_as_before(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_number: float,
    shown: str,
) -> None:
    # The read before the turn was a NaN, which is a number to ``float`` and compares
    # false against everything: ``abs(z_after - nan) > 0.5`` is false, so the report
    # said ``Z is nan µm, as before`` (measured on main, 2026-12-09), a line that says
    # nothing true of what the stand did (FM-104). An infinity is as little a Z. The
    # turn went on, and it is now said as the settle says its own reads (m2 §16.7 D10).
    fake_clock(monkeypatch)
    core = _core_at(561.52, 0.04, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        real = core.getPosition
        reads: list[int] = []

        def no_number_first(label: str | None = None) -> float:
            reads.append(0)
            return no_number if len(reads) == 1 else real(label)

        core.getPosition = no_number_first  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.INFO):
                landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        finally:
            del core.getPosition
        assert landed == FOUR
        assert _z_lines(caplog) == [
            f"objective_turret: Z read no number ({shown} µm) around the turn"
        ]
        assert [
            r.levelname for r in caplog.records if "no number" in r.getMessage()
        ] == ["WARNING"]
        assert not [m for m in caplog.messages if "as before" in m]
        assert not [m for m in caplog.messages if "the stand moved Z" in m]


def test_a_z_that_reads_no_number_before_and_after_a_turn_is_said_for_each_read(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Only a read that failed before the turn is not said again after it (the settle's
    # ``say_unreadable``): a NaN before the turn is not a failed read, so a settle whose
    # own read is no number says so as well, once for each read.
    fake_clock(monkeypatch)
    core = _core_at(561.52, 0.04, escape=False)
    with ti2(BOUNDED, core=core) as (_, microscope):
        core.getPosition = lambda label=None: math.nan  # type: ignore[method-assign]
        try:
            with caplog.at_level(logging.INFO):
                landed = microscope.require(ObjectiveTurret).select(FOUR, confirm=True)
        finally:
            del core.getPosition
        assert landed == FOUR
        assert (
            _z_lines(caplog)
            == ["objective_turret: Z read no number (nan µm) around the turn"] * 2
        )


def test_a_z_that_never_stills_after_a_lowered_turn_is_not_restored_and_says_the_bound(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_clock(monkeypatch)
    with ti2(_lowering(), core=_from(4195.0)) as (core, microscope):
        real = core.getPosition
        reads: list[int] = []

        def drifting_after_the_turn(label: str | None = None) -> float:
            if core.getStateLabel("Nosepiece") == FORTY:
                reads.append(0)
                return 3652.5 + 5.0 * len(reads)
            return real(label)

        core.getPosition = drifting_after_the_turn  # type: ignore[method-assign]
        try:
            with (
                caplog.at_level(logging.WARNING),
                pytest.raises(TurnZNotRestoredError) as kept_low,
            ):
                microscope.require(ObjectiveTurret).select(FORTY, confirm=True)
        finally:
            del core.getPosition
        assert str(kept_low.value) == _not_restored(
            "Z was still changing at the 2 s bound after the turn",
            "Z could not be read",
        )
        assert (kept_low.value.objective, kept_low.value.z_um) == (FORTY, None)
        assert core.log == [LOWER, TURN_40]
        assert re.fullmatch(
            r"objective_turret: Z was still changing 2 s after the turn \(\d+\.\d\d "
            r"µm at the last read\); the stand may still be moving it",
            _mm_lines(caplog, logging.WARNING)[-1],
        )


def test_a_turret_built_without_turn_z_step_brings_z_back_by_the_step_read(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The default of ``turn_z_step`` (a pair with no band, as read) has no other
    # test: a turret built directly, as a script or a test double may, brings Z
    # back by the step the stand applied (m2 §16 D7, item 6 of #877).
    fake_clock(monkeypatch)
    profile = _lowering()
    with ti2(profile, core=_from(4195.0)) as (core, microscope):
        turret = mm.MMObjectiveTurret(
            core,
            "Nosepiece",
            microscope._executor,
            requires_confirm=False,
            pixel_sizes_um={},
            offset_of=profile.objectives.offset,
            turn_z_um=3700.0,
            turn_z_for=profile.safety.turn_z_for,
            z_stage=lambda: microscope.require(ZStage),
        )
        with caplog.at_level(logging.INFO):
            assert turret.select(FORTY) == FORTY
        assert core.log == [LOWER, TURN_40, _set_z(4147.5)]
        assert (
            f"objective_turret: no band in [safety.turn_z_step_um] for {TEN!r} -> "
            f"{FORTY!r}: the step read, -47.50 µm, is used as read"
        ) in _mm_lines(caplog, logging.INFO)


# --- the band labels are compared with the turret's when the facade is built --------
# (m2 §16.7 D14, #877)

#: The labels the Ti2-E's turret reads, measured on the stand (session 0).
TURRET_LABELS = (
    "'1-Plan Fluor 4x', '2-Plan Fluor 10x', '3-Plan Apo LmbdD0.25 40x', '4-', "
    "'5-', '6-'"
)


def _facade_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno >= logging.WARNING
    ]


def test_band_labels_the_turret_lacks_are_warned_once_when_the_facade_is_built(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A misspelt objective is a pair with no band, an INFO line at each turn and the
    # guard off without a word (measured on main, 2026-12-09: no line at open).
    # Table order: the from-label, then the labels it turns to, each once: here the
    # missing from-label comes before the missing to-label of the same entry, and
    # is named again as a to-label of the next one.
    bands = {
        "2-Plan Fluor 10X": {"5-Nothing": [47.0, 47.35], FORTY: [-47.6, -47.3]},
        FORTY: {"2-Plan Fluor 10X": [47.0, 47.35]},
    }
    with caplog.at_level(logging.WARNING), ti2(_lowering(turn_z_step_um=bands)):
        pass
    assert _facade_warnings(caplog) == [
        "profile 'ti2e-fake': [safety.turn_z_step_um] names '2-Plan Fluor 10X', "
        "'5-Nothing', which objective turret 'Nosepiece' does not have: a turn from "
        "or to it is never checked against a band; its labels are: " + TURRET_LABELS
    ]


def test_the_shipped_ti2_bands_name_only_the_turrets_labels(
    caplog: pytest.LogCaptureFixture,
) -> None:
    shipped = Profile.load(REPO / "profiles" / "nikon-ti2.toml").safety
    assert shipped.turn_z_step_um  # the four pairs: the check has something to read
    profile = ti2_profile().model_copy(update={"safety": shipped})
    with caplog.at_level(logging.WARNING), ti2(profile):
        pass
    assert [m for m in _facade_warnings(caplog) if "turn_z_step_um" in m] == []


@pytest.mark.parametrize(
    ("profile", "expected"),
    [(_lowering(), []), (_banded(), ["Nosepiece"])],
    ids=["no-bands", "bands"],
)
def test_the_turrets_labels_are_read_at_open_only_for_a_profile_with_bands(
    profile: Profile, expected: list[str]
) -> None:
    # Nothing to compare without bands: the labels are not read for nothing. With
    # them, once, at open and never at a turn (a closed core is not reused: a second
    # facade over it would find no devices).
    core = ti2_core()
    reads: list[str] = []
    real = core.getStateLabels

    def counted(label: str) -> tuple[str, ...]:
        reads.append(label)
        return tuple(real(label))

    core.getStateLabels = counted  # type: ignore[method-assign]
    try:
        with ti2(profile, core=core):
            assert reads == expected
    finally:
        del core.getStateLabels


class _UnprintableError(Exception):
    """An exception whose text cannot be had: a lab's own error class may raise from ``__str__``."""

    def __str__(self) -> str:
        raise RuntimeError("no text")


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (RuntimeError("Nosepiece: no answer"), "Nosepiece: no answer"),
        (RuntimeError(), "RuntimeError"),  # no text: the type names it (FM-98)
        (_UnprintableError(), "_UnprintableError"),  # the text raises: the type too
    ],
    ids=["with-text", "empty-text", "text-raises"],
)
def test_band_labels_that_cannot_be_read_are_warned_and_the_facade_opens(
    caplog: pytest.LogCaptureFixture, error: Exception, cause: str
) -> None:
    core = ti2_core()
    real = core.getStateLabels
    calls: list[str] = []

    def unreadable_once(label: str) -> tuple[str, ...]:
        calls.append(label)
        if len(calls) == 1:
            raise error
        return tuple(real(label))

    core.getStateLabels = unreadable_once  # type: ignore[method-assign]
    try:
        with (
            caplog.at_level(logging.WARNING),
            ti2(_banded(), core=core) as (_, microscope),
        ):
            assert _facade_warnings(caplog) == [
                "profile 'ti2e-fake': the labels of [safety.turn_z_step_um] were "
                "not checked: objective turret 'Nosepiece''s labels could not be "
                f"read ({cause})"
            ]
            # A failure is a finding: the facade is usable.
            assert microscope.require(ObjectiveTurret).labels()[0] == FOUR
    finally:
        del core.getStateLabels


def test_a_stand_with_no_objective_turret_reads_no_labels_and_warns_of_none() -> None:
    # Bands and no turret: nothing to compare with, and no call of ``getStateLabels``
    # with no device (the role is excluded here, as a profile may).
    profile = _banded().model_copy(
        update={"roles": RolesSection(exclude={Role.objective_turret: ["Nosepiece"]})}
    )
    core = ti2_core()
    reads: list[str] = []
    real = core.getStateLabels

    def counted(label: str) -> tuple[str, ...]:
        reads.append(label)
        return tuple(real(label))

    core.getStateLabels = counted  # type: ignore[method-assign]
    try:
        with ti2(profile, core=core) as (_, microscope):
            assert not microscope.has(ObjectiveTurret)
            assert reads == []
    finally:
        del core.getStateLabels
