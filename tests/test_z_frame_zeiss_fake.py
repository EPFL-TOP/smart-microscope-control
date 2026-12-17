"""The frame of the Zeiss's Z through the layer, on ``UniMMCore`` over ``FakeMTB`` (#968, m4 §15).

Each test opens the ``zeiss-observer7`` profile over a fake whose focus origin
reads 0.0 (the stand after a power-on, before its first objective turn), with
soft limits written in the absolute frame, as the profile will hold them. The
values are the stand's own and far from every default (FM-289): Z 14.991 µm in
the power-on frame, origin 6251.949 µm, so 6266.940 µm once absolute.
"Nothing sent" is read on the fake's record of the focus's moves.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from smc import drive
from smc.hardware import Microscope
from smc.hardware.backends.zeiss_mtb.api import MTBError
from smc.hardware.backends.zeiss_mtb.devices import Z_FRAME_ADVICE
from smc.hardware.capabilities import Autofocus, Limits, ObjectiveTurret, ZStage
from smc.hardware.errors import (
    AutofocusExcursionError,
    HardwareError,
    SafetyRefusedError,
)
from smc.hardware.profile import SafetySection
from smc.testing.fake_mtb import FakeMTB
from smc.testing.fixtures import open_zeiss_fake

LIMITS = (6000.0, 6500.0)
ORIGIN_UM = 6251.949
POWER_ON_Z_UM = 14.991
ABSOLUTE_Z_UM = 6266.940
FORTY_X = "Plan-Apochromat 40x/0.95"


def _powered_on() -> FakeMTB:
    """The stand after a power-on: origin 0.0, and the origin its first turn brings."""
    return FakeMTB(
        focus_um=POWER_ON_Z_UM, focus_origin_um=0.0, first_turn_origin_um=ORIGIN_UM
    )


def _focus_moves(fake: FakeMTB) -> list[float]:
    return fake.axes["MTBFocus"].moves


def test_an_absolute_z_move_in_doubt_is_refused_and_nothing_is_sent(
    tmp_path: Path,
) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        z = m.require(ZStage)
        with pytest.raises(SafetyRefusedError) as refused:
            z.move_to_um(6250.0)  # inside the limits: only the frame refuses it
        assert refused.value.how_to_force == ""
        text = str(refused.value)
        assert text.startswith(
            "Z move to 6250.0 µm refused: the frame of Z is in doubt"
        )
        assert "Focus reports Frame = 'in doubt'" in text
        assert Z_FRAME_ADVICE in text
        assert z.position_um() == pytest.approx(POWER_ON_Z_UM, abs=1e-9)
    assert _focus_moves(fake) == []


def test_a_dry_run_absolute_z_move_in_doubt_is_refused_too(tmp_path: Path) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS, dry_run=True) as m:
        assert m.dry_run is True
        with pytest.raises(SafetyRefusedError, match="the frame of Z is in doubt"):
            m.require(ZStage).move_to_um(6250.0)
    assert _focus_moves(fake) == []


def test_a_z_jog_in_doubt_moves_past_limits_of_the_absolute_frame_and_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fake = _powered_on()
    with (
        open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m,
        caplog.at_level(logging.INFO),
    ):
        landed = m.require(ZStage).move_by_um(20.0)
    assert landed == pytest.approx(POWER_ON_Z_UM + 20.0, abs=1e-6)  # far from LIMITS
    assert _focus_moves(fake) == [pytest.approx(POWER_ON_Z_UM + 20.0)]
    lines = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert any(
        "z: move_by 20.0 µm to 34.99 µm; the frame of Z is in doubt: the soft limits "
        "are not compared" in line
        for line in lines
    ), lines


def test_a_z_jog_in_doubt_without_limits_says_nothing_of_them(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path) as m, caplog.at_level(logging.INFO):
        m.require(ZStage).move_by_um(20.0)
    assert not any("soft limits" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("limits", [LIMITS, None], ids=["limits", "as-profiled"])
def test_a_forced_long_z_jog_in_doubt_is_refused_and_nothing_is_sent(
    tmp_path: Path, limits: tuple[float, float] | None
) -> None:
    # "as-profiled": the Zeiss profile declares no Z soft limits today.
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=limits) as m:
        with pytest.raises(SafetyRefusedError, match="cannot be forced") as refused:
            m.require(ZStage).move_by_um(150.0, force=True)
        assert refused.value.how_to_force == ""
    assert _focus_moves(fake) == []


def test_a_frame_the_focus_cannot_read_refuses_with_the_mtb_cause_and_the_advice(
    tmp_path: Path,
) -> None:
    fake = FakeMTB(focus_um=ABSOLUTE_Z_UM, focus_origin_um=ORIGIN_UM)
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        fake.axes["MTBFocus"].origin_fails = True
        frame = m.z_frame()
        assert frame is not None
        assert frame.absolute is False
        assert frame.cause.startswith("Focus: its frame could not be read: MTBError:")
        assert "GetMeasurementOrigin raised" in frame.cause
        assert frame.advice == Z_FRAME_ADVICE
        assert m.require(ZStage).limits_um() is None
        with pytest.raises(SafetyRefusedError) as refused:
            m.require(ZStage).move_to_um(6260.0)
        assert "GetMeasurementOrigin raised" in str(refused.value)
        assert Z_FRAME_ADVICE in str(refused.value)
    assert _focus_moves(fake) == []


def test_a_jog_whose_frame_fails_between_its_two_reads_is_not_sent_unjudged(
    tmp_path: Path,
) -> None:
    # The line was built from an absolute frame: the limits must judge the jog,
    # so a read that fails inside the action refuses it (FM-155).
    fake = FakeMTB(focus_um=ABSOLUTE_Z_UM, focus_origin_um=ORIGIN_UM)
    focus = fake.axes["MTBFocus"]
    reads: list[int] = []

    def origin_then_fails() -> float:
        reads.append(1)
        if len(reads) > 2:  # one frame read is two property gets
            raise MTBError("MTBFocus: GetMeasurementOrigin raised (test)")
        return ORIGIN_UM

    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        focus.measurement_origin_um = origin_then_fails  # type: ignore[method-assign]
        with pytest.raises(SafetyRefusedError, match="GetMeasurementOrigin raised"):
            m.require(ZStage).move_by_um(20.0)
    assert _focus_moves(fake) == []


def _with_turn_height(m: Microscope, height_um: float) -> Microscope:
    """Another facade over ``m``'s core whose profile lowers Z to ``height_um`` at a turn."""
    safety = SafetySection.model_validate(
        {**m.profile.safety.model_dump(), "turret_turn_z_um": height_um}
    )
    return Microscope.from_core(m.core, m.profile.model_copy(update={"safety": safety}))


def test_a_turn_with_a_turn_height_is_refused_in_doubt(tmp_path: Path) -> None:
    # The height is written in the absolute frame; Z 14.991 of the power-on frame
    # would read as "already below it" and skip the lowering (adversarial review).
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        lowering = _with_turn_height(m, 6100.0)
        turret = lowering.require(ObjectiveTurret)
        before = turret.current()
        with pytest.raises(HardwareError) as refused:
            turret.select(FORTY_X, confirm=True)
        text = str(refused.value)
        assert "the frame of Z is in doubt" in text
        assert "turret_turn_z_um lowers Z to 6100" in text
        assert "touch screen" in text
        assert "nothing turned" in text
        assert turret.current() == before
        # Once absolute (read live), the same turn lowers Z to the height first.
        fake.axes["MTBFocus"].origin_um = ORIGIN_UM
        fake.axes["MTBFocus"].set_position_um(ABSOLUTE_Z_UM)
        assert turret.select(FORTY_X, confirm=True) == FORTY_X
    # Cut in segments of [safety] max_z_segment_um: down to the height, then back.
    assert _focus_moves(fake)[1] == pytest.approx(6100.0)
    assert _focus_moves(fake)[-1] == pytest.approx(ABSOLUTE_Z_UM)


def test_limits_um_is_none_in_doubt_and_the_profiles_once_absolute(
    tmp_path: Path,
) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        z = m.require(ZStage)
        assert z.limits_um() is None
        fake.axes["MTBFocus"].origin_um = ORIGIN_UM  # read live, never cached
        assert z.limits_um() == Limits(*LIMITS)


def test_a_stabilize_in_doubt_is_not_judged_against_the_absolute_limits(
    tmp_path: Path,
) -> None:
    # DF2 moves Z through another device (FM-90): its judge reads the property.
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        af, z = m.require(Autofocus), m.require(ZStage)
        af.learn_reference()
        z.move_by_um(-5.0)
        try:
            done = af.stabilize_now()
        except AutofocusExcursionError as exc:  # pragma: no cover - the failure
            pytest.fail(f"a stabilize in doubt was judged against the limits: {exc}")
        assert done.z_um == pytest.approx(POWER_ON_Z_UM, abs=0.1)


def test_an_objective_turn_in_doubt_is_not_refused(tmp_path: Path) -> None:
    # The turn is the way out of the doubt: it sends no Z on this stand.
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        assert m.require(ObjectiveTurret).select(FORTY_X, confirm=True) == FORTY_X
    assert _focus_moves(fake) == []


def test_the_process_that_turns_keeps_refusing_and_the_next_one_moves(
    tmp_path: Path,
) -> None:
    """The reproduction of #968 (acceptance 2)."""
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        m.require(ObjectiveTurret).select(FORTY_X, confirm=True)
        with pytest.raises(SafetyRefusedError, match="the frame of Z is in doubt"):
            m.require(ZStage).move_to_um(6250.0)
        frame = m.z_frame()
        assert frame is not None
        assert frame.absolute is False
    nxt = fake.next_process()
    with open_zeiss_fake(nxt, tmp_path, z_soft_limits_um=LIMITS) as m:
        z = m.require(ZStage)
        assert z.position_um() == pytest.approx(ABSOLUTE_Z_UM, abs=1e-9)
        frame = m.z_frame()
        assert frame is not None
        assert frame.absolute is True
        assert frame.origin_um == ORIGIN_UM
        assert z.move_to_um(6260.0) == pytest.approx(6260.0, abs=0.1)
        with pytest.raises(SafetyRefusedError, match="outside the soft limits"):
            z.move_to_um(6600.0)
    assert _focus_moves(nxt) == [pytest.approx(6260.0)]


def test_z_frame_reads_the_display_as_z_minus_the_origin(tmp_path: Path) -> None:
    fake = FakeMTB(focus_um=ABSOLUTE_Z_UM, focus_origin_um=ORIGIN_UM)
    with open_zeiss_fake(fake, tmp_path) as m:
        z_um = m.require(ZStage).position_um()
        frame = m.z_frame()
    assert frame is not None
    assert frame.origin_um is not None
    assert z_um - frame.origin_um == pytest.approx(POWER_ON_Z_UM, abs=1e-9)
    assert drive.z_frame_text(z_um, frame) == (
        "Z 6266.94 µm, absolute; the stand's display: 14.99 µm"
    )


def test_a_stand_without_a_frame_property_reads_none(
    demo_microscope: Microscope,
) -> None:
    # Every stand but the Zeiss: its Z is taken as absolute, as before.
    assert demo_microscope.z_frame() is None
