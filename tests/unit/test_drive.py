"""The drive actions of ``smc.drive`` on ``FakeCore`` (m5 §6.1, #263).

Each action is one capability call, and its text is what the stand reads after
it, never what was asked (FM-155, FM-167): where a readback must disagree with
the request, a stub capability goes in through ``override``. Texts are asserted
whole (FM-45).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import cast

import pytest
from pymmcore_plus import CMMCorePlus, DeviceType
from test_mm_channels import fake_clock, ti2, ti2_core, ti2_profile

import smc.hardware.backends.mm as mm
from smc import drive
from smc.drive import DriveResult
from smc.hardware import Microscope
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Condenser,
    FocusReference,
    FocusStabilized,
    FocusStep,
    LightSource,
    Limits,
    ObjectiveOffset,
    ObjectiveTurret,
    PropertyInfo,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    AutofocusUnsupportedError,
    CapabilityMissingError,
    CoreError,
    DeviceTimeoutError,
    HardwareError,
    MicroscopeHaltedError,
    SafetyRefusedError,
)
from smc.hardware.microscope import MicroscopeState, autofocus_known, describe_autofocus
from smc.hardware.profile import CondenserSection, Profile
from smc.hardware.roles import Role
from smc.hardware.safety import ZFrame
from smc.plugins.objectives import TurnCeiling
from smc.testing import FakeCore, FakeDevice, FakeProperty

TWENTY_X = "Nikon 20X Plan Fluor ELWD"
TEN_X = "Nikon 10X S Fluor"
SHUTTER_LIGHT = "White Light Shutter"


def _open(*, dry_run: bool, light: str | None = None) -> Microscope:
    profile = Profile.demo()
    if light is not None:
        profile = profile.model_copy(deep=True)
        profile.roles.assign[Role.light_source] = light
    return Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like()), profile, dry_run=dry_run
    )


@pytest.fixture
def dry() -> Iterator[Microscope]:
    microscope = _open(dry_run=True)
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def shutter_light_dry() -> Iterator[Microscope]:
    microscope = _open(dry_run=True, light=SHUTTER_LIGHT)
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def shutter_light() -> Iterator[Microscope]:
    microscope = _open(dry_run=False, light=SHUTTER_LIGHT)
    try:
        yield microscope
    finally:
        microscope.close()


def _fake(microscope: Microscope) -> FakeCore:
    return cast("FakeCore", microscope.core)


# --- stubs whose readback differs from the request --------------------------------


class LandsElsewhere:
    """An XY stage whose every move lands at ``(-0.001, 99.996)``, whatever was asked."""

    landed = XY(-0.001, 99.996)

    def position_um(self) -> XY:
        return self.landed

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        return self.landed

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        return self.landed

    def wait(self, timeout_s: float | None = None) -> None:
        return None

    def is_busy(self) -> bool:
        return False

    def stop(self) -> None:
        return None

    def limits_um(self) -> tuple[Limits, Limits] | None:
        return None


class StubTurret:
    """A turret with the labels it is given, whose ``current`` is ``stays_at`` after any turn."""

    def __init__(self, labels: list[str], stays_at: str) -> None:
        self._labels = labels
        self._current = stays_at
        self.selected: list[tuple[str, bool]] = []

    def labels(self) -> list[str]:
        return list(self._labels)

    def current(self) -> str:
        return self._current

    def select(self, label: str, *, confirm: bool = False) -> str:
        self.selected.append((label, confirm))
        return label

    def pixel_size_um(self, label: str | None = None) -> float:
        return 0.0

    def offset(self, label: str) -> ObjectiveOffset:
        return ObjectiveOffset(label, None, None, None, "")


class NeverLocks:
    """An autofocus whose ``engage`` returns ``False``, as one that found no lock does."""

    def can_engage(self) -> bool:
        return True

    def is_engaged(self) -> bool:
        return False

    def is_locked(self) -> bool:
        return False

    def is_in_range(self) -> bool | None:
        return None

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        return False

    def disengage(self) -> None:
        return None

    def offset_native(self) -> float:
        return 0.0

    def set_offset_native(self, value: float) -> float:
        return value

    def offset_by_native(self, delta: float, *, force: bool = False) -> float:
        return delta

    def offset_unit(self) -> str:
        return ""

    def offset_limits_native(self) -> tuple[float, float] | None:
        return None

    def focus_by_um(self, dz_um: float, *, force: bool = False) -> FocusStep:
        raise NotImplementedError

    def learn_reference(self) -> FocusReference:
        raise AutofocusUnsupportedError("learn_reference() on the stub: engage()")

    def stabilize_now(self, reference: FocusReference | None = None) -> FocusStabilized:
        raise AutofocusUnsupportedError("stabilize_now() on the stub: engage()")


class StuckLight:
    """A light whose ``set_on`` returns what it was asked and whose ``is_on`` reads ``stuck``."""

    def __init__(self, stuck: bool) -> None:
        self._stuck = stuck

    def device(self) -> str:
        return "Stuck"

    def intensity_knob(self) -> PropertyInfo | None:
        return None

    def intensity_native(self) -> float | None:
        return None

    def set_intensity_native(self, value: float) -> float:
        return value

    def is_on(self) -> bool | None:
        return self._stuck

    def set_on(self, on: bool) -> bool:
        return on


# --- texts ----------------------------------------------------------------------------


def test_jog_xy_text_is_the_readback_with_minus_zero_as_zero(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.override(XYStage, LandsElsewhere())

    result = drive.jog_xy(fake_microscope, 100.0, 100.0)

    # Where the stage says it landed, not (100, 100); -0.001 shows as 0.00.
    assert result == DriveResult("XY (0.00, 100.00) µm")


def test_jog_z_text_is_the_position_the_drive_returns(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.require(ZStage).move_to_um(-7.5)

    assert drive.jog_z(fake_microscope, 2.5) == DriveResult("Z -5.00 µm")


def test_move_xy_and_move_z_say_what_the_jogs_say(
    fake_microscope: Microscope, dry: Microscope
) -> None:
    # The same landing, the same words: one helper builds the text of the four
    # moves, so the dry-run tail is written once (m5 §6.1).
    moved = drive.move_xy(fake_microscope, 10.0, -20.0)
    fake_microscope.require(XYStage).move_to_um(0.0, 0.0)
    assert moved == drive.jog_xy(fake_microscope, 10.0, -20.0)
    assert moved == DriveResult("XY (10.00, -20.00) µm")

    moved_z = drive.move_z(fake_microscope, 5.0)
    fake_microscope.require(ZStage).move_to_um(0.0)
    assert moved_z == drive.jog_z(fake_microscope, 5.0)
    assert moved_z == DriveResult("Z 5.00 µm")

    assert drive.move_xy(dry, 10.0, -20.0) == drive.jog_xy(dry, 10.0, -20.0)
    assert drive.move_z(dry, 5.0) == drive.jog_z(dry, 5.0)


def test_move_xy_text_is_the_position_the_stage_returns(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.override(XYStage, LandsElsewhere())

    # Where the stage says it landed, not where it was asked to go (FM-155).
    assert drive.move_xy(fake_microscope, 100.0, 100.0) == DriveResult(
        "XY (0.00, 100.00) µm"
    )


def test_move_xy_and_move_z_are_absolute_and_the_stand_goes_there(
    fake_microscope: Microscope,
) -> None:
    drive.move_xy(fake_microscope, 300.0, -400.0)
    drive.move_z(fake_microscope, 12.5)
    drive.move_xy(fake_microscope, 300.0, -400.0)

    state = fake_microscope.state()
    assert state.xy == XY(300.0, -400.0)
    assert state.z_um == 12.5


def test_the_formatters_show_minus_zero_as_zero() -> None:
    assert drive.um_text(-0.004) == "0.00"
    assert drive.um_text(-0.005) == "-0.01"
    assert drive.xy_text(XY(-0.0, 1.0)) == "XY (0.00, 1.00) µm"
    assert drive.z_text(-0.0) == "Z 0.00 µm"


_FRAME_ADVICE = (
    "Make one objective turn with nothing on the stage, then start smc again."
)


def test_z_frame_text_without_a_frame_is_z_text() -> None:
    assert drive.z_frame_text(12.344, None) == drive.z_text(12.344) == "Z 12.34 µm"


def test_z_frame_text_absolute_names_the_display() -> None:
    frame = ZFrame(True, 6251.949, "", _FRAME_ADVICE)
    assert drive.z_frame_text(6266.940, frame) == (
        "Z 6266.94 µm, absolute; the stand's display: 14.99 µm"
    )


def test_z_frame_text_in_doubt_says_moves_are_refused_and_the_advice() -> None:
    frame = ZFrame(False, 0.0, "Focus reports Frame = 'in doubt'", _FRAME_ADVICE)
    assert drive.z_frame_text(14.991, frame) == (
        "Z 14.99 µm, frame in doubt (Focus reports Frame = 'in doubt'); the stand's "
        f"display: 14.99 µm. Absolute Z moves are refused. {_FRAME_ADVICE}"
    )
    silent = ZFrame(False, 0.0, "Focus reports Frame = 'in doubt'", "")
    assert drive.z_frame_text(14.991, silent).endswith("Absolute Z moves are refused.")


def test_z_frame_text_without_an_origin_says_not_read() -> None:
    absolute = ZFrame(True, None, "", "")
    assert drive.z_frame_text(6266.94, absolute) == (
        "Z 6266.94 µm, absolute; the stand's display: not read"
    )
    # The cause that the turn's advice alone hid (m4 §15.4 D14).
    cause = "Focus: its frame could not be read: MTBError: no answer"
    in_doubt = ZFrame(False, None, cause, "")
    assert drive.z_frame_text(14.991, in_doubt) == (
        f"Z 14.99 µm, frame in doubt ({cause}); the stand's display: not read. "
        "Absolute Z moves are refused."
    )
    stack = (
        f"{cause} ---> System.Exception: inner\r\n   at Zeiss.Call()\r\n   at Main()"
    )
    with_stack = ZFrame(False, None, stack, "")
    assert drive.z_frame_text(14.991, with_stack) == drive.z_frame_text(
        14.991, in_doubt
    )


_DRY_RUN_CASES: list[tuple[str, Callable[[Microscope], DriveResult], str]] = [
    (
        "jog_xy",
        lambda m: drive.jog_xy(m, 10.0, -20.0),
        "[dry-run] would move to XY (10.00, -20.00) µm; the stage is at XY (0.00, 0.00) µm",
    ),
    (
        "jog_z",
        lambda m: drive.jog_z(m, 5.0),
        "[dry-run] would move to Z 5.00 µm; the drive is at Z 0.00 µm",
    ),
    (
        "move_xy",
        lambda m: drive.move_xy(m, 10.0, -20.0),
        "[dry-run] would move to XY (10.00, -20.00) µm; the stage is at XY (0.00, 0.00) µm",
    ),
    (
        "move_z",
        lambda m: drive.move_z(m, 5.0),
        "[dry-run] would move to Z 5.00 µm; the drive is at Z 0.00 µm",
    ),
    (
        "set_objective",
        lambda m: drive.set_objective(m, TWENTY_X, confirm=True),
        f"[dry-run] would turn to '{TWENTY_X}'; the turret is at '{TEN_X}'",
    ),
    (
        "engage_autofocus",
        drive.engage_autofocus,
        "[dry-run] would engage the autofocus; autofocus off",
    ),
]


@pytest.mark.parametrize(
    ("action", "expected"),
    [(case[1], case[2]) for case in _DRY_RUN_CASES],
    ids=[case[0] for case in _DRY_RUN_CASES],
)
def test_each_action_in_dry_run_says_what_it_would_do_and_the_stand_stays(
    dry: Microscope, action: Callable[[Microscope], DriveResult], expected: str
) -> None:
    _fake(dry).log.clear()

    result = action(dry)

    assert result == DriveResult(expected, reached=True)
    state = dry.state()
    assert state.xy == XY(0.0, 0.0)
    assert state.z_um == 0.0
    assert state.objective == TEN_X
    assert state.autofocus_engaged is False
    sent = [
        line
        for line in _fake(dry).log
        if line.startswith(
            (
                "setXYPosition",
                "setPosition",
                "setRelative",
                "setStateLabel",
                "enableContinuousFocus",
            )
        )
    ]
    assert sent == []


def test_switching_off_is_sent_in_dry_run_and_says_so(
    dry: Microscope, shutter_light_dry: Microscope
) -> None:
    # Dry run sends no "on", so the stand is put on through its core, as an operator
    # at the stand's own controls would have left it.
    _fake(dry).enableContinuousFocus(True)
    assert dry.require(Autofocus).is_engaged()
    _fake(shutter_light_dry).setShutterOpen(SHUTTER_LIGHT, True)
    assert shutter_light_dry.require(LightSource).is_on() is True

    autofocus = drive.disengage_autofocus(dry)
    light = drive.switch_light(shutter_light_dry, False)

    assert autofocus == DriveResult(
        "autofocus off (dry run: switching off is sent all the same)"
    )
    assert not dry.require(Autofocus).is_engaged()
    assert light == DriveResult(
        "light off (dry run: switching off is sent all the same)"
    )
    assert shutter_light_dry.require(LightSource).is_on() is False


def test_switching_the_light_on_in_dry_run_sends_nothing_and_says_what_it_reads(
    shutter_light_dry: Microscope,
) -> None:
    # FM-47: the demo's shutter may read open on an open; the state is set first.
    _fake(shutter_light_dry).setShutterOpen(SHUTTER_LIGHT, False)

    result = drive.switch_light(shutter_light_dry, True)

    assert result == DriveResult("[dry-run] would switch the light on; it is off")
    assert shutter_light_dry.require(LightSource).is_on() is False


def test_set_objective_without_confirm_is_refused_and_the_turret_stays(
    fake_microscope: Microscope,
) -> None:
    _fake(fake_microscope).log.clear()

    with pytest.raises(SafetyRefusedError) as refused:
        drive.set_objective(fake_microscope, TWENTY_X, confirm=False)

    assert refused.value.how_to_force == "pass confirm=True once the stage is clear"
    assert fake_microscope.require(ObjectiveTurret).current() == TEN_X
    assert not any(
        line.startswith("setStateLabel") for line in _fake(fake_microscope).log
    )


def test_set_objective_with_confirm_reads_back_the_current_label(
    fake_microscope: Microscope,
) -> None:
    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(f"objective '{TWENTY_X}'")
    assert fake_microscope.require(ObjectiveTurret).current() == TWENTY_X


def test_set_objective_with_an_unknown_label_raises_the_facades_value_error(
    fake_microscope: Microscope,
) -> None:
    with pytest.raises(ValueError, match="has no position 'Nikon 100X'"):
        drive.set_objective(fake_microscope, "Nikon 100X", confirm=True)
    assert fake_microscope.require(ObjectiveTurret).current() == TEN_X


def test_a_turret_that_stops_short_of_the_label_is_not_reached(
    fake_microscope: Microscope,
) -> None:
    turret = StubTurret([TEN_X, TWENTY_X], stays_at=TEN_X)
    fake_microscope.override(ObjectiveTurret, turret)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert turret.selected == [(TWENTY_X, True)]
    assert result == DriveResult(
        f"objective '{TEN_X}', although '{TWENTY_X}' was asked", reached=False
    )


# --- what the stand did to Z during a turn (m2 §8.11 D7, #330) --------------------


class MovesZ(StubTurret):
    """A turret that stops short of the label and whose turn moves Z, as the Ti2-E's does."""

    def __init__(self, labels: list[str], stays_at: str, core: FakeCore) -> None:
        super().__init__(labels, stays_at)
        self._core = core

    def select(self, label: str, *, confirm: bool = False) -> str:
        self._core.setPosition("Z", 570.22)
        return super().select(label, confirm=confirm)


def test_set_objective_says_what_the_stand_did_to_z(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    # Session 2: the 4x turn moved Z from 561.52 to 570.22 µm.
    fake_core.setPosition("Z", 561.52)
    fake_core.move_z_on_turn(TWENTY_X, 8.70)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the stand moved Z from 561.52 to 570.22 µm (+8.70 µm)"
    )


def test_set_objective_with_a_z_change_below_the_noise_keeps_todays_text(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    # Z at rest reads 0.04 µm apart (session 2): no move to report.
    fake_core.setPosition("Z", 561.52)
    fake_core.move_z_on_turn(TWENTY_X, 0.04)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(f"objective '{TWENTY_X}'")


def test_a_turret_that_stops_short_still_says_what_z_did(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    fake_core.setPosition("Z", 561.52)
    fake_microscope.override(
        ObjectiveTurret, MovesZ([TEN_X, TWENTY_X], TEN_X, fake_core)
    )

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TEN_X}', although '{TWENTY_X}' was asked; the stand moved Z "
        f"from 561.52 to 570.22 µm (+8.70 µm)",
        reached=False,
    )


def test_set_objective_says_when_z_could_not_be_read(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    fake_core.failing["Z"] = RuntimeError("Z: no answer")

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)
    fake_core.failing.clear()

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; Z could not be read around the turn"
    )
    assert fake_microscope.require(ObjectiveTurret).current() == TWENTY_X


def test_set_objective_says_when_only_the_read_before_the_turn_failed(
    fake_microscope: Microscope, fake_core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One read failing is enough for the clause: the turn was sent and is not failed,
    # and the other read alone says nothing about what the stand did.
    fake_clock(monkeypatch)
    real = fake_core.getPosition
    calls: list[int] = []

    def fails_first(label: str | None = None) -> float:
        calls.append(0)
        if len(calls) == 1:  # the drive's own read, before the turn
            raise RuntimeError("Z: no answer")
        return real(label)

    fake_core.getPosition = fails_first  # type: ignore[method-assign]
    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)
    del fake_core.getPosition

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; Z could not be read around the turn"
    )


def test_set_objective_says_when_only_the_read_after_the_turn_failed(
    fake_microscope: Microscope, fake_core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_clock(monkeypatch)
    real = fake_core.getPosition

    def fails_once_turned(label: str | None = None) -> float:
        if fake_core.getStateLabel("Objective") == TWENTY_X:
            raise RuntimeError("Z: no answer")
        return real(label)

    fake_core.getPosition = fails_once_turned  # type: ignore[method-assign]
    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)
    del fake_core.getPosition

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; Z could not be read around the turn"
    )


def test_set_objective_in_dry_run_reads_no_z_and_keeps_todays_text(
    dry: Microscope,
) -> None:
    core = _fake(dry)
    reads: list[str] = []
    real = core.getPosition

    def counted(label: str | None = None) -> float:
        reads.append(str(label))
        return real(label)

    core.getPosition = counted  # type: ignore[method-assign]
    result = drive.set_objective(dry, TWENTY_X, confirm=True)
    del core.getPosition

    assert result == DriveResult(
        f"[dry-run] would turn to '{TWENTY_X}'; the turret is at '{TEN_X}'"
    )
    assert reads == []


def test_set_objective_without_a_focus_drive_says_nothing_about_z() -> None:
    core = FakeCore.demo_like()
    core.unloadDevice("Z")
    microscope = Microscope.from_core(cast("CMMCorePlus", core), Profile.demo())
    try:
        assert microscope.get(ZStage) is None

        result = drive.set_objective(microscope, TWENTY_X, confirm=True)

        assert result == DriveResult(f"objective '{TWENTY_X}'")
    finally:
        microscope.close()


# --- what the stand did to the autofocus offset during a turn (m2 §8.11 D8, #407) -----

NO_ANSWER = (
    "autofocus: getAutoFocusOffset() failed (PFS: no answer); check the device: "
    "power, cable, another program holding it"
)


@pytest.fixture
def pfs_units() -> Iterator[Microscope]:
    """The demo whose profile names its offset unit, as the Ti2-E's does."""
    profile = Profile.demo().model_copy(deep=True)
    profile.autofocus.offset_unit = "PFSOffset units"
    microscope = Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like()), profile
    )
    try:
        yield microscope
    finally:
        microscope.close()


class MovesZAndTheOffset(MovesZ):
    """A turret that stops short, and whose turn moves Z and the offset, as the Ti2-E's does."""

    def select(self, label: str, *, confirm: bool = False) -> str:
        self._core.setAutoFocusOffset(9370.0)
        return super().select(label, confirm=confirm)


def test_set_objective_says_when_the_stand_changed_the_autofocus_offset(
    pfs_units: Microscope,
) -> None:
    # Session 3: the turn to the 10x read the offset 9370 where it had read 0, and
    # session 2's turn moved Z by +8.70 µm: both are the stand's, and both are said.
    core = _fake(pfs_units)
    core.setPosition("Z", 561.52)
    core.move_z_on_turn(TWENTY_X, 8.70)
    core.set_offset_on_turn(TWENTY_X, 9370.0)

    result = drive.set_objective(pfs_units, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the stand moved Z from 561.52 to 570.22 µm "
        f"(+8.70 µm); the autofocus offset went from 0 to 9370 PFSOffset units"
    )


def test_set_objective_names_the_offset_when_z_did_not_move(
    pfs_units: Microscope,
) -> None:
    _fake(pfs_units).set_offset_on_turn(TWENTY_X, 9370.0)

    result = drive.set_objective(pfs_units, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the autofocus offset went from 0 to 9370 PFSOffset "
        f"units"
    )


def test_set_objective_names_the_offset_in_a_device_units_stand_when_the_profile_has_no_unit(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    fake_core.set_offset_on_turn(TWENTY_X, 12.5)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the autofocus offset went from 0 to 12.5 device units"
    )


def test_a_one_unit_change_of_the_offset_is_named(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    # The offset is in the device's own units and compared exactly: no tolerance
    # can be given without a measurement (m2 §8.11 D8).
    fake_core.set_offset_on_turn(TWENTY_X, 1.0)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the autofocus offset went from 0 to 1 device units"
    )


@pytest.mark.parametrize(
    ("before", "after", "said"),
    [
        # The turn back from the 40x to the 10x (session 3): a fall, from non-zero.
        (17794.0, 9370.0, "from 17794 to 9370"),
        (9370.0, 0.0, "from 9370 to 0"),  # a change that lands on 0
        (-5.0, -10.0, "from -5 to -10"),  # negative, and falling
        (5.0, -5.0, "from 5 to -5"),  # a sign flip is a change
        # Below one unit: the device's own units are compared exactly, and a
        # tolerance of half a unit or of nine tenths would hide this (m2 §8.11 D8).
        (8141.0, 8141.25, "from 8141 to 8141.25"),
    ],
    ids=["fall", "to-zero", "negative", "sign-flip", "sub-unit"],
)
def test_a_change_of_the_offset_is_named_in_either_direction_and_at_any_size(
    fake_microscope: Microscope,
    fake_core: FakeCore,
    before: float,
    after: float,
    said: str,
) -> None:
    fake_core.setAutoFocusOffset(before)
    fake_core.set_offset_on_turn(TWENTY_X, after)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the autofocus offset went {said} device units"
    )


def test_set_objective_with_an_unchanged_offset_keeps_todays_text(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    fake_core.setAutoFocusOffset(8141.0)
    fake_core.set_offset_on_turn(TWENTY_X, 8141.0)  # the value it already has

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(f"objective '{TWENTY_X}'")


def test_a_nan_offset_before_and_after_is_no_change(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    # nan != nan: an exact comparison alone would say the offset went from nan to nan.
    fake_core.setAutoFocusOffset(float("nan"))
    fake_core.set_offset_on_turn(TWENTY_X, float("nan"))

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(f"objective '{TWENTY_X}'")


def test_a_turret_that_stops_short_still_says_what_the_offset_did(
    fake_microscope: Microscope, fake_core: FakeCore
) -> None:
    fake_core.setPosition("Z", 561.52)
    fake_microscope.override(
        ObjectiveTurret, MovesZAndTheOffset([TEN_X, TWENTY_X], TEN_X, fake_core)
    )

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TEN_X}', although '{TWENTY_X}' was asked; the stand moved Z "
        f"from 561.52 to 570.22 µm (+8.70 µm); the autofocus offset went from 0 to "
        f"9370 device units",
        reached=False,
    )


def test_set_objective_reads_the_offset_just_before_the_turn_and_just_after_it(
    fake_microscope: Microscope, fake_core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The Z reads are recorded too: the second offset read is the last of the whole
    # call, after D7's second Z read, so that it is as late as it can be after the
    # turn returned (m2 §8.11 D8, FM-195). The turret reads Z of its own around the
    # turn, so only the drive's own reads, the first and the last, are pinned.
    fake_clock(monkeypatch)
    events: list[str] = []
    read, turn = fake_core.getAutoFocusOffset, fake_core.setStateLabel
    position = fake_core.getPosition

    def read_offset() -> float:
        events.append("offset")
        return read()

    def read_z(label: str | None = None) -> float:
        events.append("z")
        return position(label)

    def turn_to(label: str, text: str) -> None:
        events.append("turn")
        turn(label, text)

    monkeypatch.setattr(fake_core, "getAutoFocusOffset", read_offset)
    monkeypatch.setattr(fake_core, "getPosition", read_z)
    monkeypatch.setattr(fake_core, "setStateLabel", turn_to)

    drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert events.count("offset") == 2
    assert events[:2] == ["z", "offset"]  # Z first, then the offset, then the turn
    assert events[-2:] == ["z", "offset"]  # the offset after the last Z read
    assert 2 <= events.index("turn") < len(events) - 2


def test_set_objective_says_when_the_offset_could_not_be_read(
    fake_microscope: Microscope, fake_core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both reads fail, each with a fresh error: the text names the first cause (the
    # layer logs nothing for this read, so the cause goes here), and the turn is done.
    reads: list[int] = []

    def no_answer() -> float:
        reads.append(len(reads) + 1)
        raise RuntimeError(f"PFS: no answer {len(reads)}")

    monkeypatch.setattr(fake_core, "getAutoFocusOffset", no_answer)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert reads == [1, 2]
    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the autofocus offset could not be read around the "
        f"turn (autofocus: getAutoFocusOffset() failed (PFS: no answer 1); check the "
        f"device: power, cable, another program holding it)"
    )
    assert fake_microscope.require(ObjectiveTurret).current() == TWENTY_X


def test_set_objective_says_when_only_the_offset_read_before_the_turn_failed(
    fake_microscope: Microscope, fake_core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = fake_core.getAutoFocusOffset
    calls: list[int] = []

    def fails_first() -> float:
        calls.append(0)
        if len(calls) == 1:  # the drive's own read, before the turn
            raise RuntimeError("PFS: no answer")
        return real()

    monkeypatch.setattr(fake_core, "getAutoFocusOffset", fails_first)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the autofocus offset could not be read around the "
        f"turn ({NO_ANSWER})"
    )


def test_set_objective_says_when_only_the_offset_read_after_the_turn_failed(
    fake_microscope: Microscope, fake_core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = fake_core.getAutoFocusOffset

    def fails_once_turned() -> float:
        if fake_core.getStateLabel("Objective") == TWENTY_X:
            raise RuntimeError("PFS: no answer\nsecond line")  # one line in the text
        return real()

    monkeypatch.setattr(fake_core, "getAutoFocusOffset", fails_once_turned)

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the autofocus offset could not be read around the "
        f"turn (autofocus: getAutoFocusOffset() failed (PFS: no answer second line); "
        f"check the device: power, cable, another program holding it)"
    )
    assert "\n" not in result.text


class ReadsWithoutAMessage(NeverLocks):
    """An autofocus whose offset read fails with an error that says nothing."""

    def offset_native(self) -> float:
        raise HardwareError("")


def test_an_offset_read_that_fails_without_a_message_names_the_error_class(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.override(Autofocus, ReadsWithoutAMessage())

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the autofocus offset could not be read around the "
        f"turn (HardwareError)"
    )


def test_a_turret_that_stops_short_says_when_the_offset_could_not_be_read(
    fake_microscope: Microscope, fake_core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_answer() -> float:
        raise RuntimeError("PFS: no answer")

    monkeypatch.setattr(fake_core, "getAutoFocusOffset", no_answer)
    fake_microscope.override(ObjectiveTurret, StubTurret([TEN_X, TWENTY_X], TEN_X))

    result = drive.set_objective(fake_microscope, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"objective '{TEN_X}', although '{TWENTY_X}' was asked; the autofocus offset "
        f"could not be read around the turn ({NO_ANSWER})",
        reached=False,
    )


def test_set_objective_in_dry_run_reads_no_offset_and_keeps_todays_text(
    dry: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = _fake(dry)
    reads: list[str] = []
    real = core.getAutoFocusOffset

    def counted() -> float:
        reads.append("offset")
        return real()

    monkeypatch.setattr(core, "getAutoFocusOffset", counted)

    result = drive.set_objective(dry, TWENTY_X, confirm=True)

    assert result == DriveResult(
        f"[dry-run] would turn to '{TWENTY_X}'; the turret is at '{TEN_X}'"
    )
    assert reads == []


def test_set_objective_without_an_autofocus_says_nothing_about_the_offset() -> None:
    core = FakeCore.demo_like()
    core.unloadDevice("Autofocus")
    microscope = Microscope.from_core(cast("CMMCorePlus", core), Profile.demo())
    try:
        assert microscope.get(Autofocus) is None

        result = drive.set_objective(microscope, TWENTY_X, confirm=True)

        assert result == DriveResult(f"objective '{TWENTY_X}'")
    finally:
        microscope.close()


def test_an_engage_that_does_not_lock_is_not_reached(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.override(Autofocus, NeverLocks())

    result = drive.engage_autofocus(fake_microscope)

    assert result == DriveResult("autofocus did not lock; it is off", reached=False)


def test_an_engage_that_locks_says_so(fake_microscope: Microscope) -> None:
    result = drive.engage_autofocus(fake_microscope)

    assert result == DriveResult("autofocus locked")
    assert fake_microscope.require(Autofocus).is_locked()


class RecordsItsTimeout(NeverLocks):
    """An autofocus that keeps the ``timeout_s`` each ``engage`` was given."""

    def __init__(self) -> None:
        self.timeouts: list[float | None] = []
        self.first_locks: list[bool] = []

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        self.timeouts.append(timeout_s)
        self.first_locks.append(first_lock)
        return False


@pytest.mark.parametrize(
    ("asked", "passed"),
    [(False, [False]), (True, [True]), (None, [True])],
    ids=["relock-only", "first-lock", "default"],
)
def test_engage_autofocus_passes_first_lock_on(
    fake_microscope: Microscope, asked: bool | None, passed: list[bool]
) -> None:
    # m2 §12.15 D27: the recipe's map step asks for no first lock, and only the
    # layer knows what that refuses; the drive passes it as it is.
    autofocus = RecordsItsTimeout()
    fake_microscope.override(Autofocus, autofocus)

    if asked is None:
        drive.engage_autofocus(fake_microscope)
    else:
        drive.engage_autofocus(fake_microscope, first_lock=asked)

    assert autofocus.first_locks == passed


@pytest.mark.parametrize(
    ("asked", "passed"), [(60.0, [60.0]), (None, [None])], ids=["given", "default"]
)
def test_an_engage_passes_its_timeout_to_the_autofocus(
    fake_microscope: Microscope, asked: float | None, passed: list[float | None]
) -> None:
    autofocus = RecordsItsTimeout()
    fake_microscope.override(Autofocus, autofocus)

    if asked is None:
        drive.engage_autofocus(fake_microscope)
    else:
        drive.engage_autofocus(fake_microscope, timeout_s=asked)

    assert autofocus.timeouts == passed


def test_a_lock_logs_how_long_it_took(
    fake_microscope: Microscope, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="smc.drive"):
        result = drive.engage_autofocus(fake_microscope)

    assert result == DriveResult("autofocus locked")
    records = [r for r in caplog.records if r.name == "smc.drive"]
    assert len(records) == 1
    # INFO: a command without -v prints nothing of it, and the page has no -v.
    assert records[0].levelno == logging.INFO
    assert re.fullmatch(
        r"autofocus engage: locked and settled in \d+\.\d s", records[0].getMessage()
    )


class LocksAfterTwelveSeconds(NeverLocks):
    """An autofocus whose ``engage`` takes 12.34 s of the clock it is given, then locks."""

    def __init__(self, clock: list[float]) -> None:
        self._clock = clock

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        self._clock[0] += 12.34
        return True


def test_the_lock_time_is_what_the_engage_call_took(
    fake_microscope: Microscope,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The wait advances the clock, so the line measures the whole engage() call
    # only if the start is read before it and the end after it: a start read
    # after the call would log 0.0 s. Nothing else decides on it (FM-197).
    clock = [100.0]
    monkeypatch.setattr(drive, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    fake_microscope.override(Autofocus, LocksAfterTwelveSeconds(clock))

    with caplog.at_level(logging.INFO, logger="smc.drive"):
        result = drive.engage_autofocus(fake_microscope)

    assert result == DriveResult("autofocus locked")
    lines = [r.getMessage() for r in caplog.records if r.name == "smc.drive"]
    assert lines == ["autofocus engage: locked and settled in 12.3 s"]


def test_a_dry_run_engage_logs_no_lock_time(
    dry: Microscope, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="smc.drive"):
        drive.engage_autofocus(dry)

    assert [r for r in caplog.records if r.name == "smc.drive"] == []


def test_an_engage_that_did_not_lock_logs_no_lock_time(
    fake_microscope: Microscope, caplog: pytest.LogCaptureFixture
) -> None:
    fake_microscope.override(Autofocus, NeverLocks())

    with caplog.at_level(logging.INFO, logger="smc.drive"):
        drive.engage_autofocus(fake_microscope)

    assert [r for r in caplog.records if r.name == "smc.drive"] == []


class OneShot(NeverLocks):
    """An autofocus that holds focus one shot at a time (DF2): ``engage`` is only recorded."""

    def __init__(self, *, can_engage: bool) -> None:
        self._can_engage = can_engage
        self.calls: list[str] = []

    def can_engage(self) -> bool:
        return self._can_engage

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        self.calls.append("engage")
        if not self._can_engage:
            raise AutofocusUnsupportedError("engage() on the stub: one shot at a time")
        return True


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
@pytest.mark.parametrize(
    "timeout_s", [None, 60.0, 0.0, float("nan")], ids=["default", "ok", "zero", "nan"]
)
def test_engage_on_a_one_shot_autofocus_is_refused_before_anything_is_sent(
    dry_run: bool, timeout_s: float | None
) -> None:
    # m4 §11.9 D3: the refusal comes before ``timeout_s`` is looked at, and a dry
    # run makes it too: ``can_engage()`` is a constant of the autofocus.
    autofocus = OneShot(can_engage=False)
    microscope = _open(dry_run=dry_run)
    try:
        microscope.override(Autofocus, autofocus)
        with pytest.raises(AutofocusUnsupportedError) as refused:
            drive.engage_autofocus(microscope, timeout_s=timeout_s)
    finally:
        microscope.close()

    assert autofocus.calls == []
    assert str(refused.value) == drive.ENGAGE_ONE_SHOT


def test_the_texts_of_a_one_shot_autofocus_say_what_to_use_instead() -> None:
    # Pinned by their words, not by their length, except the 200 characters of the
    # CLI's text, which the recipe's timeline would cut (FM-205).
    assert drive.ONE_SHOT_AUTOFOCUS == (
        "the autofocus holds focus one shot at a time, so there is nothing to switch on"
    )
    assert drive.ENGAGE_ONE_SHOT.startswith(drive.ONE_SHOT_AUTOFOCUS)
    for words in ("nothing was sent", "no command for its one shot", "smc z move"):
        assert words in drive.ENGAGE_ONE_SHOT
    assert len(drive.ENGAGE_ONE_SHOT) <= 200


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
def test_engage_on_an_autofocus_that_can_engage_still_engages(dry_run: bool) -> None:
    # The control of the refusal above: only ``can_engage() is False`` is refused.
    autofocus = OneShot(can_engage=True)
    microscope = _open(dry_run=dry_run)
    try:
        microscope.override(Autofocus, autofocus)
        drive.engage_autofocus(microscope)
    finally:
        microscope.close()

    assert autofocus.calls == ["engage"]


class InRange(NeverLocks):
    """An autofocus whose reference reads in range, or not, as it is told."""

    def __init__(self, answer: bool) -> None:
        self._answer = answer

    def is_in_range(self) -> bool | None:
        return self._answer


@pytest.mark.parametrize(
    ("answer", "text"), [(True, "in range: yes"), (False, "in range: no")]
)
def test_read_in_range_says_yes_or_no_when_the_stand_answers(
    fake_microscope: Microscope, answer: bool, text: str
) -> None:
    fake_microscope.override(Autofocus, InRange(answer))

    assert drive.read_in_range(fake_microscope) == text


def test_read_in_range_is_empty_when_the_stand_does_not_say(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.override(Autofocus, NeverLocks())

    assert drive.read_in_range(fake_microscope) == ""


class InRangeFails(NeverLocks):
    """An autofocus whose in-range read fails with the error it is given."""

    def __init__(self, error: HardwareError) -> None:
        self._error = error

    def is_in_range(self) -> bool | None:
        raise self._error


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            HardwareError("autofocus 'PFS':\ncannot read"),
            "in range: ? (HardwareError: autofocus 'PFS': cannot read)",
        ),
        # The class is the real one's, not the base's, and a message of any
        # whitespace (a driver's CRLF, tabs, runs of spaces) ends on one line.
        (
            DeviceTimeoutError("Error in device 'PFS':\r\n\tProperty  not found"),
            "in range: ? (DeviceTimeoutError: Error in device 'PFS': Property not found)",
        ),
        (
            CoreError("getProperty failed"),
            "in range: ? (CoreError: getProperty failed)",
        ),
    ],
    ids=["two-lines", "timeout-crlf-tab", "core"],
)
def test_read_in_range_that_fails_names_its_cause_on_one_line(
    fake_microscope: Microscope, error: HardwareError, text: str
) -> None:
    fake_microscope.override(Autofocus, InRangeFails(error))

    assert drive.read_in_range(fake_microscope) == text


def test_read_in_range_on_a_stand_without_an_autofocus_raises_and_does_not_ask() -> (
    None
):
    # A missing capability is no failed read: it must not become a `?`.
    core = FakeCore.demo_like()
    core.unloadDevice("Autofocus")
    microscope = Microscope.from_core(cast("CMMCorePlus", core), Profile.demo())
    try:
        with pytest.raises(CapabilityMissingError):
            drive.read_in_range(microscope)
    finally:
        microscope.close()


class InRangeFailsWithoutAMessage(NeverLocks):
    """An autofocus whose in-range read fails with an error that has no message."""

    def is_in_range(self) -> bool | None:
        raise HardwareError("")


def test_read_in_range_that_fails_without_a_message_names_the_error_class_only(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.override(Autofocus, InRangeFailsWithoutAMessage())

    assert drive.read_in_range(fake_microscope) == "in range: ? (HardwareError)"


class InRangeBug(NeverLocks):
    """An autofocus whose in-range read breaks with something that is no hardware error."""

    def is_in_range(self) -> bool | None:
        raise KeyError("a bug")


def test_read_in_range_does_not_hide_a_bug(fake_microscope: Microscope) -> None:
    fake_microscope.override(Autofocus, InRangeBug())

    with pytest.raises(KeyError):
        drive.read_in_range(fake_microscope)


def test_a_disengage_reads_the_autofocus_after_it(fake_microscope: Microscope) -> None:
    fake_microscope.require(Autofocus).engage()

    assert drive.disengage_autofocus(fake_microscope) == DriveResult("autofocus off")
    assert not fake_microscope.require(Autofocus).is_engaged()


@pytest.mark.parametrize(
    ("on", "stuck", "expected"),
    [
        (True, False, "light off, although on was sent"),
        (False, True, "light on, although off was sent"),
    ],
)
def test_a_light_whose_readback_disagrees_is_not_reached(
    fake_microscope: Microscope, on: bool, stuck: bool, expected: str
) -> None:
    fake_microscope.override(LightSource, StuckLight(stuck))

    result = drive.switch_light(fake_microscope, on)

    assert result == DriveResult(expected, reached=False)


def test_a_shutter_typed_light_switches_and_reads_back(
    shutter_light: Microscope,
) -> None:
    _fake(shutter_light).setShutterOpen(SHUTTER_LIGHT, False)

    assert drive.switch_light(shutter_light, True) == DriveResult("light on")
    assert shutter_light.require(LightSource).is_on() is True
    assert drive.switch_light(shutter_light, False) == DriveResult("light off")
    assert shutter_light.require(LightSource).is_on() is False


def test_an_empty_turret_label_reads_as_two_quotes(
    fake_microscope: Microscope,
) -> None:
    # FM-125: an empty position is a label too, and must be visible as one.
    fake_microscope.override(ObjectiveTurret, StubTurret(["", TEN_X], stays_at=""))

    result = drive.set_objective(fake_microscope, "", confirm=True)

    assert result == DriveResult("objective ''")


def test_drive_reaches_the_stand_only_through_the_facade() -> None:
    # The module's imports: smc.hardware and the standard library, nothing of the UI or
    # the CLI, and no Micro-Manager.
    import ast
    from pathlib import Path

    source = Path(drive.__file__).read_text(encoding="utf-8")
    imported = {
        node.module
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module
    } | {
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert imported == {
        "__future__",
        "collections.abc",
        "dataclasses",
        "logging",
        "math",
        "time",
        "typing",
        "smc.hardware.capabilities",
        "smc.hardware.errors",
        "smc.hardware.microscope",
        # The landing tolerance a Z move's text compares with (m2 §16 D5): a
        # constant of the pure layer, which imports no Micro-Manager code.
        "smc.hardware.safety",
        # The five facts a recipe's needs read (m5 §35 D3): ``recipe_stand_side`` builds
        # them for the tool and the CLI, from the profile and the facade. ``smc.recipes.needs``
        # is a pure module (words and a rule, no device and no Micro-Manager code).
        "smc.recipes.needs",
        # Under TYPE_CHECKING only: the type of the profile ``recipe_stand_side`` reads.
        "smc.hardware.profile",
        # Under TYPE_CHECKING only: the type of the ceiling a turn is given
        # (m2 §15.7); the drive reaches nothing of a plugin at run time.
        "smc.plugins.objectives",
    }
    type_checking_only = {
        node.module
        for block in ast.parse(source).body
        if isinstance(block, ast.If)
        and isinstance(block.test, ast.Name)
        and block.test.id == "TYPE_CHECKING"
        for node in block.body
        if isinstance(node, ast.ImportFrom)
    }
    assert {"smc.plugins.objectives", "smc.hardware.profile"} <= type_checking_only
    assert "smc.recipes.needs" not in type_checking_only


class StaysEngaged(NeverLocks):
    """An autofocus that reads engaged and locked whatever ``disengage`` sent."""

    def is_engaged(self) -> bool:
        return True

    def is_locked(self) -> bool:
        return True


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
def test_a_disengage_that_leaves_the_autofocus_on_is_not_reached(
    dry_run: bool,
) -> None:
    # Switching off is sent in dry run too, so what the stand reads after it is a
    # readback in both modes.
    microscope = _open(dry_run=dry_run)
    try:
        microscope.override(Autofocus, StaysEngaged())
        result = drive.disengage_autofocus(microscope)
    finally:
        microscope.close()
    suffix = " (dry run: switching off is sent all the same)" if dry_run else ""
    assert result == DriveResult(f"autofocus locked{suffix}", reached=False)


class EngagesButLeavesItOn(StaysEngaged):
    """``engage`` returns ``False``, as with no lock, yet the autofocus still reads locked."""


def test_an_engage_that_returns_false_says_what_the_stand_reads(
    fake_microscope: Microscope,
) -> None:
    # FM-155: "it is off" is what the contract promises for False, not a readback.
    fake_microscope.override(Autofocus, EngagesButLeavesItOn())

    result = drive.engage_autofocus(fake_microscope)

    assert result == DriveResult(
        "autofocus did not lock; autofocus locked", reached=False
    )


class ReadsFail(NeverLocks):
    """An autofocus whose state cannot be read."""

    def is_engaged(self) -> bool:
        raise HardwareError("autofocus 'PFS': cannot read")

    def is_locked(self) -> bool:
        raise HardwareError("autofocus 'PFS': cannot read")


def test_an_autofocus_that_cannot_be_read_says_why(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.override(Autofocus, ReadsFail())

    result = drive.disengage_autofocus(fake_microscope)

    # The cause once, although both reads failed with it.
    assert result == DriveResult(
        "autofocus ? (autofocus: HardwareError: autofocus 'PFS': cannot read)",
        reached=False,
    )
    reading = drive.read_autofocus(fake_microscope)
    assert reading == drive.AutofocusReading(result.text, None, False)


def test_an_engage_that_did_not_lock_on_an_autofocus_that_cannot_be_read_does_not_say_off(
    fake_microscope: Microscope,
) -> None:
    # FM-155: an unreadable autofocus that did not lock may still be searching and
    # driving Z; "it is off" is only for a state that read as off.
    fake_microscope.override(Autofocus, ReadsFail())

    result = drive.engage_autofocus(fake_microscope)

    assert result == DriveResult(
        "autofocus did not lock; "
        "autofocus ? (autofocus: HardwareError: autofocus 'PFS': cannot read)",
        reached=False,
    )


class ReadsFailOverTwoLines(NeverLocks):
    """An autofocus whose driver's message spans two lines, as a vendor's can."""

    def is_engaged(self) -> bool:
        raise HardwareError("line one\nline two")

    def is_locked(self) -> bool:
        raise HardwareError("line one\nline two")


def test_an_autofocus_cause_reaches_the_text_on_one_line(
    fake_microscope: Microscope,
) -> None:
    fake_microscope.override(Autofocus, ReadsFailOverTwoLines())

    reading = drive.read_autofocus(fake_microscope)

    # A one-line outcome (the page's strip, a command's last line) must not
    # carry a driver's line break (FM-98).
    assert reading.text == "autofocus ? (autofocus: HardwareError: line one line two)"
    assert "\n" not in reading.text


@pytest.mark.parametrize(
    ("engaged", "locked", "words", "known"),
    [
        (None, None, "autofocus ?", False),
        (None, False, "autofocus ?", False),
        (None, True, "autofocus ?", False),
        (False, None, "autofocus off", True),
        (False, False, "autofocus off", True),
        (False, True, "autofocus off", True),
        (True, None, "autofocus ?", False),
        (True, False, "autofocus on, not locked", True),
        (True, True, "autofocus locked", True),
    ],
)
def test_autofocus_known_is_false_exactly_when_describe_says_unknown(
    engaged: bool | None, locked: bool | None, words: str, known: bool
) -> None:
    state = MicroscopeState(autofocus_engaged=engaged, autofocus_locked=locked)

    assert describe_autofocus(state) == words
    assert autofocus_known(state) is known
    # The two are one rule: a decision reads the field, the words follow it.
    assert known == (words != "autofocus ?")


def test_disengage_is_reached_from_the_state_and_not_from_the_words(
    fake_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-155: rewording describe_autofocus must not flip a ``reached``.
    monkeypatch.setattr(drive, "describe_autofocus", lambda state: "autofocus gone")

    result = drive.disengage_autofocus(fake_microscope)

    assert result == DriveResult("autofocus gone")


def test_engage_that_did_not_lock_says_it_is_off_from_the_state(
    fake_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_microscope.override(Autofocus, NeverLocks())
    monkeypatch.setattr(drive, "describe_autofocus", lambda state: "autofocus gone")

    result = drive.engage_autofocus(fake_microscope)

    assert result == DriveResult("autofocus did not lock; it is off", reached=False)


def test_read_autofocus_reads_the_state_once(
    fake_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[None] = []
    real = fake_microscope.state

    def counted() -> MicroscopeState:
        reads.append(None)
        return real()

    monkeypatch.setattr(fake_microscope, "state", counted)

    reading = drive.read_autofocus(fake_microscope)

    assert reading == drive.AutofocusReading("autofocus off", False, True)
    assert len(reads) == 1


# --- the autofocus offset, and its floor (m2 §12.10.6) ------------------------------


def _with_offset_limits(*, dry_run: bool = False, at: float = 8141.0) -> Microscope:
    """The demo with the offset's soft limits [5000, 12000] in PFSOffset units, at ``at``."""
    profile = Profile.demo().model_copy(deep=True)
    profile.safety.autofocus_offset_soft_limits = (5000.0, 12000.0)
    profile.autofocus.offset_unit = "PFSOffset units"
    core = FakeCore.demo_like()
    core.setAutoFocusOffset(at)
    microscope = Microscope.from_core(
        cast("CMMCorePlus", core), profile, dry_run=dry_run
    )
    core.log.clear()
    return microscope


class RoundsDown(NeverLocks):
    """An offset device that lands one unit below what it was asked."""

    def set_offset_native(self, value: float) -> float:
        return value - 1.0

    def offset_unit(self) -> str:
        return "PFSOffset units"


def test_read_autofocus_offset_names_the_floor() -> None:
    microscope = _with_offset_limits()
    try:
        result = drive.read_autofocus_offset(microscope)
    finally:
        microscope.close()

    assert result == DriveResult(
        "offset 8141 PFSOffset units, soft limits [5000, 12000]"
    )


def test_read_autofocus_offset_without_soft_limits_says_no_first_lock(
    fake_microscope: Microscope,
) -> None:
    assert drive.read_autofocus_offset(fake_microscope) == DriveResult(
        "offset 0 device units, no soft limits in the profile (no floor: no first lock)"
    )


# --- the question asks before the layer refuses (m2 §12.15.5 D40, #1090) --------------


def _held_at(
    offset: float,
    *,
    declared: bool = True,
    limits: tuple[float, float] | None = (5000.0, 12000.0),
) -> Microscope:
    """The demo locked at ``offset``, as an operator's lock at the stand, and the log cleared."""
    profile = Profile.demo().model_copy(deep=True)
    profile.safety.autofocus_offset_soft_limits = limits
    profile.autofocus.engage_drives_z_to_offset = declared
    core = FakeCore.demo_like()
    core.setAutoFocusOffset(offset)
    microscope = Microscope.from_core(cast("CMMCorePlus", core), profile)
    core.enableContinuousFocus(True)
    core.log.clear()
    return microscope


@pytest.mark.parametrize(
    ("offset", "at_floor"),
    [(4999.0, True), (5000.0, True), (5001.0, False)],
    ids=["below", "at", "above"],
)
def test_offset_at_its_floor_is_true_exactly_where_a_relock_is_refused_there(
    offset: float, at_floor: bool
) -> None:
    # One rule, held in two places: the recipe's question and the layer's refusal at the map.
    microscope = _held_at(offset)
    try:
        assert microscope.require(Autofocus).is_locked() is True
        assert drive.offset_at_its_floor(microscope) is at_floor
        assert _fake(microscope).log == []

        refused = ""
        try:
            relocked = microscope.require(Autofocus).engage(first_lock=False)
        except SafetyRefusedError as exc:
            relocked, refused = False, str(exc)
        assert ("at the offset's floor" in refused) is at_floor
        assert relocked is not at_floor
    finally:
        microscope.close()


def test_offset_at_its_floor_is_false_where_no_floor_is_declared() -> None:
    # Off a declared stand, or with no soft limits, no engage is refused for its offset's floor.
    for microscope in (
        _held_at(4999.0, declared=False),
        _held_at(4999.0, limits=None),
    ):
        try:
            assert drive.offset_at_its_floor(microscope) is False
            assert _fake(microscope).log == []
        finally:
            microscope.close()

    profile = Profile.demo().model_copy(deep=True)
    profile.safety.autofocus_offset_soft_limits = (5000.0, 12000.0)
    profile.autofocus.engage_drives_z_to_offset = True
    core = FakeCore.demo_like()
    core.unloadDevice("Autofocus")
    microscope = Microscope.from_core(cast("CMMCorePlus", core), profile)
    core.log.clear()
    try:
        assert microscope.get(Autofocus) is None
        assert drive.offset_at_its_floor(microscope) is False
        assert core.log == []
    finally:
        microscope.close()


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_offset_at_its_floor_raises_on_an_offset_that_is_no_number(
    value: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-104: no read is not an offset above the floor, whose lock the map could repeat.
    microscope = _held_at(5001.0)
    try:
        autofocus = microscope.require(Autofocus)
        monkeypatch.setattr(autofocus, "offset_native", lambda: value)
        with pytest.raises(HardwareError, match="which is no number"):
            drive.offset_at_its_floor(microscope)
    finally:
        microscope.close()


# --- an offset outside the soft limits says so (m2 §12.10.6, #407) --------------------

ABOVE_AND_WHAT_IT_MEANS = (
    ": above them; smc would not set an offset there, and here it engages only at an "
    "offset it has read locked with this objective (m2 §12.2 D1), and the stand's own "
    "button would drive Z to the plane this offset names (m2 §12.1)"
)


def _offset_read_at(
    value: float,
    limits: tuple[float, float] = (0.0, 20000.0),
    *,
    declared: bool = False,
) -> DriveResult:
    """``read_autofocus_offset`` of a demo stand whose offset is ``value`` within ``limits``."""
    profile = Profile.demo().model_copy(deep=True)
    profile.safety.autofocus_offset_soft_limits = limits
    profile.autofocus.offset_unit = "PFSOffset units"
    profile.autofocus.engage_drives_z_to_offset = declared
    core = FakeCore.demo_like()
    core.setAutoFocusOffset(value)
    microscope = Microscope.from_core(cast("CMMCorePlus", core), profile)
    try:
        return drive.read_autofocus_offset(microscope)
    finally:
        microscope.close()


def test_read_autofocus_offset_above_the_limits_on_a_declared_stand_says_what_that_means() -> (
    None
):
    # Session 3 read 24370 within [0, 20000] and nothing said it lay outside what smc
    # may set. One unit past the bound, so that no tolerance hides it.
    result = _offset_read_at(20001.0, declared=True)

    assert result == DriveResult(
        f"offset 20001 PFSOffset units, soft limits [0, 20000]{ABOVE_AND_WHAT_IT_MEANS}"
    )


def test_read_autofocus_offset_above_the_limits_on_an_undeclared_stand_says_only_that_smc_would_not_set_it() -> (
    None
):
    result = _offset_read_at(20001.0)

    assert result == DriveResult(
        "offset 20001 PFSOffset units, soft limits [0, 20000]: above them; smc would "
        "not set an offset there"
    )


@pytest.mark.parametrize("declared", [False, True], ids=["undeclared", "declared"])
def test_read_autofocus_offset_below_the_limits_says_so(declared: bool) -> None:
    # What a value below the floor means on the stand is #364's first item, open: the
    # text claims only what is certain, on a declared stand as on any other.
    result = _offset_read_at(-1.0, declared=declared)

    assert result == DriveResult(
        "offset -1 PFSOffset units, soft limits [0, 20000]: below them; smc would not "
        "set an offset there"
    )


@pytest.mark.parametrize("declared", [False, True], ids=["undeclared", "declared"])
@pytest.mark.parametrize("at", [5000.0, 12000.0], ids=["floor", "ceiling"])
def test_read_autofocus_offset_at_each_bound_is_inside(
    at: float, declared: bool
) -> None:
    # The bounds are inside: a `<` for a `<=` would flag the floor itself, which is
    # what `--floor` sets.
    result = _offset_read_at(at, (5000.0, 12000.0), declared=declared)

    assert result == DriveResult(
        f"offset {at:g} PFSOffset units, soft limits [5000, 12000]"
    )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_read_autofocus_offset_that_is_not_finite_gets_no_clause(value: float) -> None:
    # It lies on no side of the limits.
    result = _offset_read_at(value, declared=True)

    assert result == DriveResult(
        f"offset {value:g} PFSOffset units, soft limits [0, 20000]"
    )


def test_set_autofocus_offset_to_the_floor_sends_the_lower_bound() -> None:
    microscope = _with_offset_limits()
    try:
        result = drive.set_autofocus_offset(microscope, None)
        sent = list(_fake(microscope).log)
    finally:
        microscope.close()

    assert result == DriveResult("offset 5000 PFSOffset units")
    assert sent == ["setAutoFocusOffset(5000.0)"]


def test_set_autofocus_offset_floor_without_soft_limits_sends_nothing_and_is_not_reached(
    fake_microscope: Microscope,
) -> None:
    _fake(fake_microscope).log.clear()

    result = drive.set_autofocus_offset(fake_microscope, None)

    assert result == DriveResult(
        "no floor: [safety] autofocus_offset_soft_limits is not set (m2 §12.10)",
        reached=False,
    )
    assert _fake(fake_microscope).log == []


def test_set_autofocus_offset_to_a_value_says_the_readback(
    fake_microscope: Microscope,
) -> None:
    assert drive.set_autofocus_offset(fake_microscope, 12.5) == DriveResult(
        "offset 12.5 device units"
    )
    assert fake_microscope.require(Autofocus).offset_native() == 12.5


def test_set_autofocus_offset_whose_readback_differs_is_not_reached(
    fake_microscope: Microscope,
) -> None:
    # The Ti2-E holds whole units: 7927.5 honestly reads 7927 (FM-155).
    fake_microscope.override(Autofocus, RoundsDown())

    result = drive.set_autofocus_offset(fake_microscope, 7928.0)

    assert result == DriveResult(
        "offset 7927 PFSOffset units, although 7928 was asked", reached=False
    )


class LandsAt(NeverLocks):
    """An offset device whose floor is 7927.5 and which lands at ``landed`` whatever is asked."""

    def __init__(self, landed: float) -> None:
        self.landed = landed

    def set_offset_native(self, value: float) -> float:
        return self.landed

    def offset_unit(self) -> str:
        return "PFSOffset units"

    def offset_limits_native(self) -> tuple[float, float] | None:
        return (7927.5, 20000.0)


def _offset_set(declared: bool, landed: float, value: float | None) -> DriveResult:
    """``set_autofocus_offset`` of a demo stand whose offset device lands at ``landed``, floor 7927.5.

    ``declared`` is ``[autofocus] engage_drives_z_to_offset``, which the drive
    reads at the call (m2 §12.12 D16); ``value`` ``None`` is ``--floor``.
    """
    profile = Profile.demo().model_copy(deep=True)
    profile.autofocus.engage_drives_z_to_offset = declared
    core = FakeCore.demo_like()
    microscope = Microscope.from_core(cast("CMMCorePlus", core), profile)
    try:
        microscope.override(Autofocus, LandsAt(landed))
        return drive.set_autofocus_offset(microscope, value)
    finally:
        microscope.close()


def _floor_set(declared: bool, landed: float) -> DriveResult:
    """``smc autofocus offset --floor`` of a stand whose device lands at ``landed``."""
    return _offset_set(declared, landed, None)


def test_set_autofocus_offset_floor_read_back_above_the_floor_on_a_declared_stand_names_both_causes() -> (
    None
):
    # A device that rounds up lands above the floor, where engage() takes no first
    # lock and refuses with "set the offset to its floor": the circle of #349's item 7.
    # A readback far above the floor may as well be a write the device ignored, which
    # one readback cannot tell (m2 §12.12 D16, amended by #487).
    result = _floor_set(declared=True, landed=7928.0)

    assert result == DriveResult(
        "offset 7928 PFSOffset units, although 7927.5 was asked: above the floor, "
        "where engage() takes no first lock; either this device does not hold the "
        "floor as written (set the floor, [safety] autofocus_offset_soft_limits, to a "
        "value it holds) or it did not take the write (read the offset again and "
        "check the stand) (m2 §12.12 D16)",
        reached=False,
    )


def test_set_autofocus_offset_floor_read_back_below_the_floor_on_a_declared_stand_names_both_causes() -> (
    None
):
    # The Ti2-E truncates: a floor of 7927.5 reads 7927, a first lock from there that
    # drops past the Z soft limit says "set the offset to its floor" (D14), and the
    # floor lands at 7927 again. The text says so before any engage (FM-173's sibling:
    # an advice that changes nothing).
    result = _floor_set(declared=True, landed=7927.0)

    assert result == DriveResult(
        "offset 7927 PFSOffset units, although 7927.5 was asked: below the floor, so "
        "setting the floor again may change nothing; either this device does not hold "
        "the floor as written (set the floor, [safety] autofocus_offset_soft_limits, "
        "to a value it holds) or it did not take the write (read the offset again and "
        "check the stand) (m2 §12.12 D16)",
        reached=False,
    )


@pytest.mark.parametrize(
    ("landed", "text"),
    [
        (7928.0, "offset 7928 PFSOffset units, although 7927.5 was asked"),
        (7927.0, "offset 7927 PFSOffset units, although 7927.5 was asked"),
    ],
    ids=["above", "below"],
)
def test_set_autofocus_offset_floor_read_back_off_the_floor_on_an_undeclared_stand_says_only_the_readback(
    landed: float, text: str
) -> None:
    # engage() takes no first lock at any offset there, so the floor has no such role
    # and neither side names it (m2 §12.12 D16, amended by #487).
    result = _floor_set(declared=False, landed=landed)

    assert result == DriveResult(text, reached=False)


def test_set_autofocus_offset_floor_read_back_at_the_floor_on_a_declared_stand_says_only_the_offset() -> (
    None
):
    result = _floor_set(declared=True, landed=7927.5)

    assert result == DriveResult("offset 7927.5 PFSOffset units")


@pytest.mark.parametrize("landed", [float("nan"), float("inf"), float("-inf")])
def test_set_autofocus_offset_floor_read_back_not_finite_gets_no_clause(
    landed: float,
) -> None:
    # A readback that is not finite lies on no side of the floor: NaN compares false
    # with everything, so a bare above-else-below would call it "below" and infinity
    # "above" (as in read_autofocus_offset, m2 §12.10.6).
    result = _floor_set(declared=True, landed=landed)

    assert result == DriveResult(
        f"offset {landed:g} PFSOffset units, although 7927.5 was asked", reached=False
    )


def test_set_autofocus_offset_to_a_value_read_back_higher_says_nothing_of_the_floor() -> (
    None
):
    # `--to` names a value, not the floor: the clause is for the floor alone, even
    # where the readback lies above it. The stand is declared, so that this is not
    # the undeclared stand's silence by luck.
    result = _offset_set(declared=True, landed=7928.0, value=7927.5)

    assert result == DriveResult(
        "offset 7928 PFSOffset units, although 7927.5 was asked", reached=False
    )


def test_set_autofocus_offset_in_dry_run_says_where_it_is() -> None:
    microscope = _with_offset_limits(dry_run=True)
    try:
        result = drive.set_autofocus_offset(microscope, None)
        sent = list(_fake(microscope).log)
        here = microscope.require(Autofocus).offset_native()
    finally:
        microscope.close()

    assert result == DriveResult(
        "[dry-run] would set the offset to 5000 PFSOffset units; it is at 8141 "
        "PFSOffset units"
    )
    assert [line for line in sent if line.startswith("setAutoFocusOffset")] == []
    assert here == 8141.0


# --- the condenser that follows the objective (m2 §14.8, #628) --------------------

FORTY_X = "Nikon 40X Plan Fluor ELWD"
CONDENSER_LABELS = ("1-OPEN", "2-Ph1", "3-", "4-", "5-", "6-Shutter", "7-N2")
CONDENSER_MAP = {TEN_X: "2-Ph1", FORTY_X: "7-N2"}


def _condensed(*, dry_run: bool = False, mapped: bool = True) -> Microscope:
    """The demo-like stand with a State device ``Condenser`` at ``1-OPEN``."""
    device = FakeDevice(
        "Condenser",
        DeviceType.State,
        properties={
            "State": FakeProperty("0"),
            "Label": FakeProperty("1-OPEN", allowed=CONDENSER_LABELS),
        },
        state_labels=CONDENSER_LABELS,
    )
    profile = Profile.demo()
    if mapped:
        profile = profile.model_copy(
            update={
                "condenser": CondenserSection(
                    for_objective=dict(CONDENSER_MAP), measured="test"
                )
            }
        )
    return Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like(extra_devices=(device,))),
        profile,
        dry_run=dry_run,
    )


class StuckCondenser:
    """A condenser that reads ``at`` whatever it is asked: one that did not turn."""

    def __init__(self, at: str = "1-OPEN") -> None:
        self.at = at
        self.selected: list[str] = []

    def labels(self) -> list[str]:
        return list(CONDENSER_LABELS)

    def current(self) -> str:
        return self.at

    def select(self, label: str) -> str:
        self.selected.append(label)
        return self.at

    def for_objective(self, objective: str) -> str | None:
        return CONDENSER_MAP.get(objective)


def test_set_condenser_says_where_it_is() -> None:
    microscope = _condensed()
    try:
        result = drive.set_condenser(microscope, "2-Ph1")
        here = microscope.require(Condenser).current()
    finally:
        microscope.close()

    # The profile's position for the 10x is the one set: no clause.
    assert result == DriveResult("condenser '2-Ph1'")
    assert here == "2-Ph1"


def test_set_condenser_says_although_when_it_reads_another_position() -> None:
    microscope = _condensed()
    stuck = StuckCondenser()
    microscope.override(Condenser, stuck)
    try:
        result = drive.set_condenser(microscope, "7-N2")
    finally:
        microscope.close()

    assert stuck.selected == ["7-N2"]
    assert result == DriveResult(
        "condenser '1-OPEN', although '7-N2' was asked; the profile's position for "
        f"objective '{TEN_X}' is '2-Ph1'",
        reached=False,
    )


def test_set_condenser_in_dry_run_says_what_it_would_set() -> None:
    microscope = _condensed(dry_run=True)
    try:
        _fake(microscope).log.clear()
        result = drive.set_condenser(microscope, "2-Ph1")
        sent = list(_fake(microscope).log)
        here = microscope.require(Condenser).current()
    finally:
        microscope.close()

    assert result == DriveResult(
        "[dry-run] would set the condenser to '2-Ph1'; it is at '1-OPEN'"
    )
    assert sent == []
    assert here == "1-OPEN"


def test_set_condenser_names_the_objectives_position_when_it_differs() -> None:
    microscope = _condensed()
    try:
        differs = drive.set_condenser(microscope, "7-N2")
        # An objective that cannot be read drops the clause: the set was made.
        _fake(microscope).failing["Objective"] = RuntimeError("no answer")
        unread = drive.set_condenser(microscope, "6-Shutter")
        _fake(microscope).failing.clear()
    finally:
        microscope.close()

    assert differs == DriveResult(
        f"condenser '7-N2'; the profile's position for objective '{TEN_X}' is '2-Ph1'"
    )
    assert unread == DriveResult("condenser '6-Shutter'")


def test_set_condenser_on_a_stand_without_one_names_the_role(
    fake_microscope: Microscope,
) -> None:
    with pytest.raises(CapabilityMissingError, match="condenser"):
        drive.set_condenser(fake_microscope, "2-Ph1")


def test_set_objective_says_where_the_condenser_is() -> None:
    microscope = _condensed()
    try:
        forty = drive.set_objective(microscope, FORTY_X, confirm=True)
        twenty = drive.set_objective(microscope, TWENTY_X, confirm=True)
    finally:
        microscope.close()

    assert forty == DriveResult(f"objective '{FORTY_X}'; the condenser is at '7-N2'")
    assert twenty == DriveResult(
        f"objective '{TWENTY_X}'; the condenser is at '7-N2' (the profile names no "
        "position for this objective)"
    )


def test_set_objective_says_when_the_condenser_could_not_be_read() -> None:
    microscope = _condensed()
    try:
        drive.set_objective(microscope, FORTY_X, confirm=True)
        # The 20x has no position in the map: the turn reads nothing of the
        # condenser, and the text's own read is the one that fails.
        _fake(microscope).failing["Condenser"] = RuntimeError("no answer")
        result = drive.set_objective(microscope, TWENTY_X, confirm=True)
        _fake(microscope).failing.clear()
    finally:
        microscope.close()

    assert result == DriveResult(
        f"objective '{TWENTY_X}'; the condenser could not be read (condenser: "
        "getStateLabel('Condenser') failed (no answer); check the device: power, "
        "cable, another program holding it)"
    )


def test_set_objective_is_not_reached_when_the_condenser_did_not_follow() -> None:
    microscope = _condensed()
    stuck = StuckCondenser()
    microscope.override(Condenser, stuck)
    try:
        result = drive.set_objective(microscope, FORTY_X, confirm=True)
        here = microscope.require(ObjectiveTurret).current()
    finally:
        microscope.close()

    assert stuck.selected == ["7-N2"]
    assert here == FORTY_X
    assert result == DriveResult(
        f"objective '{FORTY_X}'; the condenser reads '1-OPEN', although '7-N2' "
        "follows this objective",
        reached=False,
    )


def test_set_objective_in_dry_run_says_the_condenser_it_would_set() -> None:
    microscope = _condensed(dry_run=True)
    try:
        _fake(microscope).log.clear()
        forty = drive.set_objective(microscope, FORTY_X, confirm=True)
        twenty = drive.set_objective(microscope, TWENTY_X, confirm=True)
        sent = list(_fake(microscope).log)
    finally:
        microscope.close()

    assert forty == DriveResult(
        f"[dry-run] would turn to '{FORTY_X}' and set the condenser to '7-N2'; the "
        f"turret is at '{TEN_X}', the condenser at '1-OPEN'"
    )
    # The condenser's words only when a position is named.
    assert twenty == DriveResult(
        f"[dry-run] would turn to '{TWENTY_X}'; the turret is at '{TEN_X}'"
    )
    assert [line for line in sent if line.startswith("setStateLabel")] == []


def test_set_objective_without_a_condenser_map_says_nothing_of_it() -> None:
    for dry_run in (False, True):
        microscope = _condensed(dry_run=dry_run, mapped=False)
        try:
            result = drive.set_objective(microscope, FORTY_X, confirm=True)
        finally:
            microscope.close()
        expected = (
            f"[dry-run] would turn to '{FORTY_X}'; the turret is at '{TEN_X}'"
            if dry_run
            else f"objective '{FORTY_X}'"
        )
        assert result == DriveResult(expected)


# --- Z lowered for a turn, and the registration's focus as a ceiling (m2 §15.7) ----

TI2_TEN, TI2_FORTY = "2-Plan Fluor 10x", "3-Plan Apo LmbdD0.25 40x"
#: The registration's focus under the 10x at C5, session 7 (m3 §29).
CEILING = TurnCeiling(4195.02, TI2_TEN)
UNDER_THE_10X = f"the registration's focus under {TI2_TEN!r}"


def _ti2_turning(**safety: object) -> Profile:
    """The Ti2-E layout's profile with its height, ``safety`` over it."""
    keys: dict[str, object] = {
        "z_away_from_sample": "decreasing",
        "turret_turn_z_um": 3700.0,
        "z_soft_limits_um": [10.0, 4350.0],
    }
    keys.update(safety)
    return ti2_profile(
        safety={k: v for k, v in keys.items() if v is not None},
        device_timeout_ms=2000,
    )


def _set_z(z_um: float) -> str:
    return f"setPosition('ZDrive', {z_um!r})"


def _ti2_at(z_um: float, delta_um: float = -47.5) -> FakeCore:
    core = ti2_core()
    core.setPosition("ZDrive", z_um)
    core.move_z_on_turn(TI2_FORTY, delta_um)
    return core


def _lowered_text(z_before: str, z_after: str, step: str) -> str:
    return (
        f"objective {TI2_FORTY!r}; Z went down to 3700.00 µm for the turn and came "
        f"back by the stand's own step: from {z_before} to {z_after} µm ({step} µm)"
    )


def test_set_objective_says_z_went_down_for_the_turn_and_came_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock(monkeypatch)
    with ti2(_ti2_turning(), core=_ti2_at(4195.0)) as (core, microscope):
        result = drive.set_objective(microscope, TI2_FORTY, confirm=True)
        assert result == DriveResult(_lowered_text("4195.00", "4147.50", "-47.50"))
        assert core.getPosition("ZDrive") == pytest.approx(4147.5)


def test_set_objective_caps_the_40x_at_the_registrations_focus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Z at 4297.5, the stand's step -47.5 µm: 4250.0 after the turn, above the
    # 10x's focus, where scan would refuse the plane (m3 §29.6): one move down.
    fake_clock(monkeypatch)
    with ti2(_ti2_turning(), core=_ti2_at(4297.5)) as (core, microscope):
        result = drive.set_objective(
            microscope, TI2_FORTY, confirm=True, ceiling=CEILING
        )
        assert result == DriveResult(
            _lowered_text("4297.50", "4250.00", "-47.50")
            + f"; then down to 4195.02 µm, {UNDER_THE_10X}: the profile's "
            f"[focus_plane] puts the glass plane under {TI2_FORTY!r} under it"
        )
        assert core.log[-1] == f"setPosition('ZDrive', {4195.02!r})"
        assert core.getPosition("ZDrive") == pytest.approx(4195.02)


def test_set_objective_at_or_under_the_ceiling_moves_nothing_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock(monkeypatch)
    with ti2(_ti2_turning(), core=_ti2_at(4195.0)) as (core, microscope):
        result = drive.set_objective(
            microscope, TI2_FORTY, confirm=True, ceiling=CEILING
        )
        assert result == DriveResult(
            _lowered_text("4195.00", "4147.50", "-47.50")
            + f"; at or under {UNDER_THE_10X} (4195.02 µm)"
        )
        assert core.log[-1] == f"setPosition('ZDrive', {4147.5!r})"


def test_set_objective_does_not_cap_where_z_does_not_fall_away_from_the_sample(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _ti2_turning(z_away_from_sample="increasing", turret_turn_z_um=None)
    fake_clock(monkeypatch)
    with ti2(profile, core=_ti2_at(4297.5)) as (core, microscope):
        result = drive.set_objective(
            microscope, TI2_FORTY, confirm=True, ceiling=CEILING
        )
        assert result == DriveResult(
            f"objective {TI2_FORTY!r}; the stand moved Z from 4297.50 to 4250.00 µm "
            "(-47.50 µm); not checked against the registration's focus: [safety] "
            'z_away_from_sample is not "decreasing"'
        )
        assert core.log == [f"setStateLabel('Nosepiece', {TI2_FORTY!r})"]


def test_set_objective_does_not_cap_a_z_it_cannot_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock(monkeypatch)
    with ti2(_ti2_turning(turret_turn_z_um=None), core=_ti2_at(4297.5)) as (
        core,
        microscope,
    ):
        real = core.getPosition

        def blind_after_the_turn(label: str | None = None) -> float:
            if label == "ZDrive" and core.getStateLabel("Nosepiece") == TI2_FORTY:
                raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.getPosition = blind_after_the_turn  # type: ignore[method-assign]
        result = drive.set_objective(
            microscope, TI2_FORTY, confirm=True, ceiling=CEILING
        )
        del core.getPosition
        assert result == DriveResult(
            f"objective {TI2_FORTY!r}; Z could not be read around the turn; not "
            f"checked against {UNDER_THE_10X}: Z could not be read"
        )
        assert core.log == [f"setStateLabel('Nosepiece', {TI2_FORTY!r})"]


def test_a_ceiling_move_that_fails_is_not_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A ceiling under the soft limits: the facade refuses the move, as any other.
    fake_clock(monkeypatch)
    low = TurnCeiling(5.0, TI2_TEN)
    with ti2(_ti2_turning(turret_turn_z_um=None), core=_ti2_at(4195.0)) as (
        core,
        microscope,
    ):
        with pytest.raises(SafetyRefusedError) as refused:
            microscope.require(ZStage).move_to_um(5.0)
        result = drive.set_objective(microscope, TI2_FORTY, confirm=True, ceiling=low)
        assert result == DriveResult(
            f"objective {TI2_FORTY!r}; the stand moved Z from 4195.00 to 4147.50 µm "
            f"(-47.50 µm); not lowered to {UNDER_THE_10X} (5.00 µm): {refused.value}",
            reached=False,
        )
        assert core.getPosition("ZDrive") == pytest.approx(4147.5)


def test_set_objective_makes_z_not_brought_back_a_result_not_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock(monkeypatch)
    with ti2(_ti2_turning(), core=_ti2_at(4195.0, -600.0)) as (_, microscope):
        result = drive.set_objective(
            microscope, TI2_FORTY, confirm=True, ceiling=CEILING
        )
        assert result == DriveResult(
            f"turned to {TI2_FORTY!r}; Z was lowered to 3700.00 µm for the turn and "
            "not brought back (the stand moved Z by -600.00 µm on the turn, more than "
            "an objective's step (500 µm)): Z reads 3100.00 µm, away from the sample; "
            "focus up from there",
            reached=False,
        )


def test_set_objective_to_the_objective_in_place_neither_lowers_nor_caps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock(monkeypatch)
    with ti2(_ti2_turning(), core=_ti2_at(4297.5)) as (core, microscope):
        result = drive.set_objective(microscope, TI2_TEN, confirm=True, ceiling=CEILING)
        assert result == DriveResult(f"objective {TI2_TEN!r}")
        assert core.log == []


def test_set_objective_in_dry_run_says_the_lowering_and_the_ceiling() -> None:
    # m2 §15.7's example, on the Ti2-E layout with its condenser map.
    core = _ti2_at(4195.0)
    core.setStateLabel("CondenserTurret", "2-Ph1")
    profile = _ti2_turning().model_copy(
        update={
            "condenser": CondenserSection(
                for_objective={TI2_TEN: "2-Ph1", TI2_FORTY: "7-N2"},
                measured="2026-11-24, session 6 (#620, F13)",
            )
        }
    )
    with ti2(profile, core=core, dry_run=True) as (_, microscope):
        result = drive.set_objective(
            microscope, TI2_FORTY, confirm=True, ceiling=CEILING
        )
        assert result == DriveResult(
            "[dry-run] would lower Z from 4195.00 to 3700.00 µm, turn to "
            "'3-Plan Apo LmbdD0.25 40x' and bring Z back by the stand's own step, no "
            "higher than 4195.02 µm (the registration's focus under '2-Plan Fluor "
            "10x') and set the condenser to '7-N2'; the turret is at '2-Plan Fluor "
            "10x', the condenser at '2-Ph1'"
        )
        assert core.log == []
        assert core.getPosition("ZDrive") == 4195.0


def test_set_objective_in_dry_run_from_under_the_height_says_the_turn_alone() -> None:
    with ti2(_ti2_turning(), core=_ti2_at(3000.0), dry_run=True) as (_, microscope):
        result = drive.set_objective(microscope, TI2_FORTY, confirm=True)
        assert result == DriveResult(
            f"[dry-run] would turn to {TI2_FORTY!r}; the turret is at {TI2_TEN!r}"
        )


def test_a_z_that_reads_no_number_after_the_turn_is_not_capped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-104: NaN <= ceiling is false, and the move to the ceiling could be a rise
    # from a Z nobody knows (adversarial review of #776).
    fake_clock(monkeypatch)
    with ti2(_ti2_turning(turret_turn_z_um=None), core=_ti2_at(4000.0)) as (
        core,
        microscope,
    ):
        real = core.getPosition

        def blind_after_the_turn(label: str | None = None) -> float:
            if label == "ZDrive" and core.getStateLabel("Nosepiece") == TI2_FORTY:
                return float("nan")
            return real(label)

        core.getPosition = blind_after_the_turn  # type: ignore[method-assign]
        result = drive.set_objective(
            microscope, TI2_FORTY, confirm=True, ceiling=CEILING
        )
        del core.getPosition
        assert result == DriveResult(
            f"objective {TI2_FORTY!r}; Z could not be read around the turn; not "
            f"checked against {UNDER_THE_10X}: Z could not be read"
        )
        assert core.log == [f"setStateLabel('Nosepiece', {TI2_FORTY!r})"]


def test_set_objective_says_z_was_not_brought_back_when_the_turret_reads_another_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-155: "came back" would contradict the layer, which left Z low; and the
    # ceiling is for the label asked, so it is not applied.
    monkeypatch.setattr(mm, "FRESH_READ_WINDOW_S", 0.05)
    with ti2(_ti2_turning(), core=_ti2_at(4195.0)) as (core, microscope):
        real = core.setStateLabel

        def nosepiece_ignored(label: str, text: str) -> None:
            if label == "Nosepiece":
                core.log.append(f"setStateLabel({label!r}, {text!r})")
                return
            real(label, text)

        core.setStateLabel = nosepiece_ignored  # type: ignore[method-assign]
        result = drive.set_objective(
            microscope, TI2_FORTY, confirm=True, ceiling=CEILING
        )
        del core.setStateLabel
        assert result == DriveResult(
            f"objective {TI2_TEN!r}, although {TI2_FORTY!r} was asked; Z went down "
            "to 3700.00 µm for the turn and was not brought back: it reads 3700.00 µm",
            reached=False,
        )


def test_set_objective_says_when_z_could_not_be_read_after_a_lowered_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock(monkeypatch)
    with ti2(_ti2_turning(), core=_ti2_at(4195.0)) as (core, microscope):
        real = core.getPosition
        reads: list[str] = []

        def blind_at_the_drives_read(label: str | None = None) -> float:
            # The layer's own reads pass (the move back's readback included); the
            # drive's read after the turn, the next one, fails.
            if label == "ZDrive" and core.log[-1:] == [_set_z(4147.5)]:
                reads.append(str(label))
                if len(reads) > 1:
                    raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.getPosition = blind_at_the_drives_read  # type: ignore[method-assign]
        result = drive.set_objective(microscope, TI2_FORTY, confirm=True)
        del core.getPosition
        assert result == DriveResult(
            f"objective {TI2_FORTY!r}; Z could not be read around the turn"
        )


def test_a_halt_during_the_ceiling_move_passes_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-64: a halt is the caller's to see as a halt, never a "not lowered" text.
    fake_clock(monkeypatch)
    profile = _ti2_turning(
        turret_turn_z_um=None, stop_refused_by=["focus"], max_z_segment_um=100.0
    )
    with ti2(profile, core=_ti2_at(4297.5)) as (core, microscope):
        real = core.setPosition

        def halting(label: str, z_um: float) -> None:
            real(label, z_um)
            microscope._executor.halt()

        core.setPosition = halting  # type: ignore[method-assign]
        with pytest.raises(MicroscopeHaltedError):
            drive.set_objective(
                microscope,
                TI2_FORTY,
                confirm=True,
                ceiling=TurnCeiling(3995.0, TI2_TEN),
            )
        del core.setPosition
        microscope.resume()


def test_z_not_brought_back_still_names_the_autofocus_offset_the_stand_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The operator is told to focus up; the offset PFS now holds is the 40x's.
    fake_clock(monkeypatch)
    core = _ti2_at(4195.0, -600.0)
    core.set_offset_on_turn(TI2_FORTY, 17794.0, device="PFSOffset")
    with ti2(_ti2_turning(), core=core) as (_, microscope):
        result = drive.set_objective(microscope, TI2_FORTY, confirm=True)
        assert result.reached is False
        assert result.text.startswith(f"turned to {TI2_FORTY!r}; Z was lowered")
        assert "; the autofocus offset went from " in result.text


# --- a Z move's end read off its target says so in the text (m2 §16 D5, #838) ------

OFF_TAIL = ": read Z again before relying on it (m2 §16)"


def test_move_z_says_when_its_end_read_is_off_the_target() -> None:
    # Session 8: `z move 4100` printed `Z 4107.28 µm` and nothing else, three times.
    core = ti2_core()
    core.make_landings_off("ZDrive", 7.28, reads=None)
    with ti2(core=core) as (_, microscope):
        assert drive.move_z(microscope, 4100.0) == DriveResult(
            "Z 4107.28 µm, 7.28 µm from the 4100.00 µm asked" + OFF_TAIL
        )


def test_jog_z_says_when_its_end_read_is_off_the_target() -> None:
    # The target is the drive's read before the jog plus the jog: 4090 + 10.
    core = ti2_core()
    core.setPosition("ZDrive", 4090.0)
    core.make_landings_off("ZDrive", -8.06, reads=None)
    with ti2(core=core) as (_, microscope):
        # The set above owed no off read: the registration came after it.
        assert microscope.require(ZStage).position_um() == 4090.0
        assert drive.jog_z(microscope, 10.0) == DriveResult(
            "Z 4091.94 µm, 8.06 µm from the 4100.00 µm asked" + OFF_TAIL
        )


def test_jog_z_with_a_first_read_that_failed_has_no_landing_clause() -> None:
    # No target to compare with: unknown beats guessed, and the jog goes on.
    core = ti2_core()
    core.setPosition("ZDrive", 4090.0)
    core.make_landings_off("ZDrive", -8.06, reads=None)
    with ti2(core=core) as (_, microscope):
        real = core.getPosition
        failed: list[bool] = []

        def fails_once(label: str | None = None) -> float:
            if not failed:
                failed.append(True)
                raise RuntimeError("ZDrive: no answer")
            return real(label)

        core.getPosition = fails_once  # type: ignore[method-assign]
        try:
            result = drive.jog_z(microscope, 10.0)
        finally:
            del core.getPosition
        assert result == DriveResult("Z 4091.94 µm")


def test_jog_z_with_a_first_read_that_is_no_number_has_no_landing_clause() -> None:
    # A nan taken as the jog's start made its target nan, and the text said
    # "nan µm from the nan µm asked" for a jog whose end read was fine (m2 §16.7
    # D15, FM-104). As for a first read that failed: no target, no clause.
    core = ti2_core()
    core.setPosition("ZDrive", 4090.0)
    core.make_landings_off("ZDrive", -8.06, reads=None)
    with ti2(core=core) as (_, microscope):
        real = core.getPosition
        asked: list[bool] = []

        def no_number_once(label: str | None = None) -> float:
            if not asked:
                asked.append(True)
                return float("nan")
            return real(label)

        core.getPosition = no_number_once  # type: ignore[method-assign]
        try:
            result = drive.jog_z(microscope, 10.0)
        finally:
            del core.getPosition
        assert result == DriveResult("Z 4091.94 µm")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_read_z_reads_a_z_that_is_no_number_as_no_read(value: float) -> None:
    zstage = cast("ZStage", SimpleNamespace(position_um=lambda: value))
    assert drive._read_z(zstage) is None
    assert (
        drive._read_z(cast("ZStage", SimpleNamespace(position_um=lambda: 4090.5)))
        == 4090.5
    )


@pytest.mark.parametrize("offset_um", [0.0, 0.5, 1.0, -1.0])
def test_move_z_on_target_has_no_landing_clause(offset_um: float) -> None:
    # Within the 1 µm tolerance, the edge included, the text is what it always was.
    core = ti2_core()
    core.make_landings_off("ZDrive", offset_um, reads=None)
    with ti2(core=core) as (_, microscope):
        text = drive.move_z(microscope, 100.0).text
        assert "asked" not in text
        assert text == f"Z {100.0 + offset_um:.2f} µm"


@pytest.mark.parametrize("offset_um", [1.5, -1.5, 3.0, -4.9])
def test_move_z_off_by_more_than_1_um_says_so_whatever_the_distance(
    offset_um: float,
) -> None:
    # The 1 µm bound is the layer's tolerance (§11.12 D3), not "about the 8 µm of
    # session 8": a read 1.5 to 5 µm off is as much off as one 8 µm off.
    core = ti2_core()
    core.make_landings_off("ZDrive", offset_um, reads=None)
    with ti2(core=core) as (_, microscope):
        assert drive.move_z(microscope, 100.0) == DriveResult(
            f"Z {100.0 + offset_um:.2f} µm, {abs(offset_um):.2f} µm from the 100.00 "
            "µm asked" + OFF_TAIL
        )


class LandsHigh:
    """A focus drive whose every move returns 108 µm, and which reads 0 µm at rest."""

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        return 108.0

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        return 108.0

    def position_um(self) -> float:
        return 0.0

    def wait(self, timeout_s: float | None = None) -> None:
        return None

    def is_busy(self) -> bool:
        return False

    def stop(self) -> None:
        return None

    def limits_um(self) -> None:
        return None


def test_a_dry_run_move_z_has_no_landing_clause() -> None:
    core = ti2_core()
    core.make_landings_off("ZDrive", 8.0, reads=None)
    with ti2(core=core, dry_run=True) as (_, microscope):
        moved = drive.move_z(microscope, 100.0)
        jogged = drive.jog_z(microscope, 5.0)
        assert moved == DriveResult(
            "[dry-run] would move to Z 100.00 µm; the drive is at Z 0.00 µm"
        )
        assert jogged == DriveResult(
            "[dry-run] would move to Z 5.00 µm; the drive is at Z 0.00 µm"
        )
        # Even a drive that answers with a read off the target in a dry run (an
        # override): nothing moved, so nothing is compared.
        microscope.override(ZStage, LandsHigh())
        assert drive.move_z(microscope, 100.0) == DriveResult(
            "[dry-run] would move to Z 108.00 µm; the drive is at Z 0.00 µm"
        )


def test_a_z_end_read_that_is_no_number_counts_as_off() -> None:
    # nan compares false against every bound (FM-104): never "on target".
    text = drive._landed_text(float("nan"), 100.0, dry_run=False)
    assert text == "Z nan µm, nan µm from the 100.00 µm asked" + OFF_TAIL
