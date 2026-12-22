"""``Condenser`` on the Ti2-E's layout (m2 §14.4, #628).

The layout is ``test_mm_channels.ti2_core()``: ``CondenserTurret`` at its first
position, ``1-OPEN``, with the seven labels session 0 read. Its turn takes no
confirmation (m2 §14.2 D4) but is an action: it takes the lock, is refused while
something moves and logs in dry run. Messages are compared whole (FM-45).
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, cast

import pytest
from pymmcore_plus import DeviceType
from test_mm_channels import (
    REPO,
    Thread,
    lock_held_by_a_snap,
    ti2,
    ti2_core,
    ti2_profile,
    wait_for,
)

import smc.hardware.backends.mm as mm
from log_lines import said
from smc.hardware import Microscope
from smc.hardware.capabilities import Condenser, ObjectiveTurret, XYStage
from smc.hardware.errors import (
    DeviceTimeoutError,
    HardwareError,
    MotionInProgressError,
)
from smc.hardware.profile import CondenserSection, Profile
from smc.hardware.roles import Role
from smc.testing import FakeCore, FakeDevice
from smc.testing.demo_condenser import DEMO_CONDENSER_LABEL, DEMO_CONDENSER_LABELS

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

TEN, FORTY = "2-Plan Fluor 10x", "3-Plan Apo LmbdD0.25 40x"
FORTY_DEMO = "Nikon 40X Plan Fluor ELWD"
LABELS = ["1-OPEN", "2-Ph1", "3-", "4-", "5-", "6-Shutter", "7-N2"]
TURN_N2 = "setStateLabel('CondenserTurret', '7-N2')"


def mapped_profile() -> Profile:
    """The layout's profile with the Ti2-E's map (session 6, #620 F13)."""
    return ti2_profile().model_copy(
        update={
            "condenser": CondenserSection(
                for_objective={TEN: "2-Ph1", FORTY: "7-N2"},
                measured="2026-11-24, session 6 (#620, F13)",
            )
        }
    )


def test_select_turns_the_condenser_without_a_confirmation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2() as (core, microscope):
        condenser = microscope.require(Condenser)
        assert condenser.labels() == LABELS
        assert condenser.current() == "1-OPEN"
        with caplog.at_level(logging.WARNING):
            assert condenser.select("7-N2") == "7-N2"
        assert core.log == [TURN_N2]
        assert condenser.current() == "7-N2"
        assert microscope.state().condenser == "7-N2"
        assert said(caplog, "smc.hardware") == []


def test_an_unknown_position_is_refused_before_anything_is_sent() -> None:
    with ti2() as (core, microscope):
        message = (
            "condenser 'CondenserTurret' has no position '8-DIC'; its labels are: "
            "'1-OPEN', '2-Ph1', '3-', '4-', '5-', '6-Shutter', '7-N2'"
        )
        with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
            microscope.require(Condenser).select("8-DIC")
        assert core.log == []


def test_selecting_the_current_position_sends_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2() as (core, microscope):
        with caplog.at_level(logging.INFO):
            assert microscope.require(Condenser).select("1-OPEN") == "1-OPEN"
        assert core.log == []
        assert said(caplog, "smc.hardware")[-1] == "condenser: already at 1-OPEN"


def test_dry_run_sets_nothing_and_returns_the_label(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with ti2(dry_run=True) as (core, microscope):
        condenser = microscope.require(Condenser)
        with caplog.at_level(logging.INFO):
            assert condenser.select("7-N2") == "7-N2"
        assert core.log == []
        assert condenser.current() == "1-OPEN"
        assert "[dry-run] condenser: select 7-N2" in caplog.messages


def test_the_label_is_read_again_until_it_is_the_label_asked_for(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # FM-188: whether getStateLabel reads the new label at the return of a
    # condenser turn is not measured on the Ti2-E (m2 §14.10).
    core = ti2_core()
    core.make_reads_stale("CondenserTurret", "Label", reads=3)
    with ti2(core=core) as (_, microscope):
        with caplog.at_level(logging.WARNING):
            assert microscope.require(Condenser).select("7-N2") == "7-N2"
        assert said(caplog, "smc.hardware") == []


def test_a_condenser_that_does_not_turn_reports_where_it_is(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The readback, not the request (FM-155): a caller says "although".
    monkeypatch.setattr(mm, "FRESH_READ_WINDOW_S", 0.05)
    with ti2() as (core, microscope):

        def ignored(label: str, text: str) -> None:
            core.log.append(f"setStateLabel({label!r}, {text!r})")

        core.setStateLabel = ignored  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING):
            landed = microscope.require(Condenser).select("7-N2")
        del core.setStateLabel
        assert landed == "1-OPEN"
        assert core.log == [TURN_N2]
        assert said(caplog, "smc.hardware") == [
            "condenser 'CondenserTurret': reads '1-OPEN' after 0.05 s, although "
            "'7-N2' was set; the read may predate the turn, or the condenser did not "
            "turn"
        ]


def test_a_condenser_fault_is_a_hardware_error_naming_the_role() -> None:
    # FM-79: MMCore's bare RuntimeError names neither the role nor the call.
    with ti2() as (core, microscope):
        condenser = microscope.require(Condenser)

        def jammed(label: str, text: str) -> None:
            raise RuntimeError("CondenserTurret: jammed")

        core.setStateLabel = jammed  # type: ignore[method-assign]
        with pytest.raises(HardwareError) as failed:
            condenser.select("7-N2")
        del core.setStateLabel
        assert str(failed.value) == (
            "condenser: setStateLabel('CondenserTurret', '7-N2') failed "
            "(CondenserTurret: jammed); check the device: power, cable, another "
            "program holding it"
        )
        core.failing["CondenserTurret"] = RuntimeError("no answer")
        with pytest.raises(HardwareError, match=r"^condenser: getStateLabel"):
            condenser.current()
        core.failing.clear()


def test_another_action_is_refused_while_the_condenser_turns() -> None:
    with ti2() as (core, microscope):
        core.busy_devices.add("CondenserTurret")
        condenser = microscope.require(Condenser)
        turner = Thread(lambda: condenser.select("7-N2"))
        wait_for(
            lambda: microscope.state().moving == ("condenser CondenserTurret",),
            "the condenser's turn",
        )
        with pytest.raises(MotionInProgressError):
            microscope.require(XYStage).move_to_um(1.0, 1.0)
        # Reads still run (FM-16).
        assert condenser.current() == "7-N2"
        core.busy_devices.clear()
        turner.join()
        assert (turner.error, turner.result) == (None, "7-N2")
        assert microscope.state().moving == ()


def test_a_condenser_still_busy_at_the_deadline_stays_registered_until_resume() -> None:
    # A State device cannot be stopped: the give-up sends no stop, and the
    # motion stays registered until it reads idle or resume() (m2 §14.4).
    with ti2(ti2_profile(device_timeout_ms=100)) as (core, microscope):
        core.busy_devices.add("CondenserTurret")
        with pytest.raises(DeviceTimeoutError) as timed_out:
            microscope.require(Condenser).select("7-N2")
        assert str(timed_out.value).startswith(
            "condenser CondenserTurret is still busy after 0.1 s; "
        )
        assert core.log == [TURN_N2]  # no stop: a condenser cannot be stopped
        assert microscope.state().moving == ("condenser CondenserTurret",)
        with pytest.raises(MotionInProgressError):
            microscope.require(XYStage).move_to_um(1.0, 1.0)
        microscope.resume()
        assert microscope.state().moving == ()
        core.busy_devices.clear()


def test_for_objective_reads_the_profile_and_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m2 §14.4: no lock, no core call; it answers while another action holds the
    # lock, after a stop and in a dry run.
    for dry_run in (False, True):
        with ti2(mapped_profile(), dry_run=dry_run) as (core, microscope):
            condenser = microscope.require(Condenser)
            core.failing["CondenserTurret"] = RuntimeError("must not be read")
            assert condenser.for_objective(TEN) == "2-Ph1"
            assert condenser.for_objective(FORTY) == "7-N2"
            assert condenser.for_objective("1-Plan Fluor 4x") is None
            core.failing.clear()
            with lock_held_by_a_snap(core, microscope, monkeypatch) as queued:
                asker = Thread(lambda c=condenser: c.for_objective(FORTY))
                asker.join()
                assert (asker.error, asker.result) == (None, "7-N2")
                assert not queued.is_set()
            microscope.stop()
            core.log.clear()
            assert condenser.for_objective(TEN) == "2-Ph1"
            assert core.log == []
            microscope.resume()
    with ti2() as (_, microscope):
        assert microscope.require(Condenser).for_objective(TEN) is None


def test_a_demo_sample_profile_over_a_fake_core_has_the_demo_condenser() -> None:
    # The page's tests open demo-sample over FakeCore: the demo condenser is
    # loaded there too, before the roles, so a turn follows as on the demo.
    profile = Profile.load(REPO / "profiles" / "demo-sample.toml")
    core = FakeCore.demo_like()
    microscope = Microscope.from_core(cast("CMMCorePlus", core), profile)
    try:
        assert microscope.roles.get(Role.condenser) == DEMO_CONDENSER_LABEL
        condenser = microscope.require(Condenser)
        assert condenser.labels() == list(DEMO_CONDENSER_LABELS)
        microscope.require(ObjectiveTurret).select(FORTY_DEMO, confirm=True)
        assert condenser.current() == "7-N2"
        # A second facade over the same core finds it loaded and leaves it.
        Microscope.from_core(cast("CMMCorePlus", core), profile)
        assert condenser.current() == "7-N2"
    finally:
        microscope.close()


def test_a_fake_core_loads_only_a_new_state_device() -> None:
    core = FakeCore.demo_like()
    with pytest.raises(ValueError, match="is not a State device"):
        core.load_state_device(FakeDevice("Lamp", DeviceType.Shutter))
    with pytest.raises(ValueError, match="'Objective' is reserved or used twice"):
        core.load_state_device(FakeDevice("Objective", DeviceType.State))
    core.load_state_device(FakeDevice("Turret", DeviceType.State, state_labels=("a",)))
    assert "Turret" in core.getLoadedDevices()
    assert core.getStateLabel("Turret") == "a"
