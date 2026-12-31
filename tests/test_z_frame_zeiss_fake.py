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

from log_lines import records_of
from recording_autofocus import RecordingAutofocus
from smc import drive
from smc.hardware import Microscope
from smc.hardware.backends.zeiss_mtb.api import MTBError
from smc.hardware.backends.zeiss_mtb.devices import Z_FRAME_ADVICE
from smc.hardware.capabilities import (
    Autofocus,
    Limits,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    AutofocusExcursionError,
    HardwareError,
    SafetyRefusedError,
)
from smc.hardware.profile import CondenserSection, SafetySection
from smc.hardware.safety import ZFrame
from smc.plugins import PluginRunError, run_plugin
from smc.plugins.cell_focus.loop import check_sweep_bounds
from smc.plugins.goto_point import (
    GotoPointParams,
    GotoPointPlugin,
    GotoPointResult,
)
from smc.plugins.objectives import TurnCeiling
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
    lines = [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.INFO
    ]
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
        with pytest.raises(SafetyRefusedError) as refused:
            m.require(ZStage).move_by_um(20.0)
        # The jog's own words: the absolute move's say that jogs stay allowed.
        text = str(refused.value)
        assert text.startswith("Z jog 20.0 µm refused: the frame of Z is in doubt")
        assert "GetMeasurementOrigin raised" in text
        assert "Z move to" not in text
        assert refused.value.how_to_force == ""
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


# -- what the guard did not reach (#1096, m4 §15.4) ------------------------------

#: The registration's focus, recorded in the absolute frame: far above 14.991 µm.
CEILING = TurnCeiling(z_um=6260.0, objective="Fluar 10x/0.50")
NOT_CHECKED = (
    "; not checked against the registration's focus under 'Fluar 10x/0.50': the frame "
    "of Z is in doubt (Focus reports Frame = 'in doubt')"
)


def test_a_ceiling_in_the_absolute_frame_is_not_compared_in_doubt(
    tmp_path: Path,
) -> None:
    # Compared, 14.991 reads "at or under" 6260 and the cap is skipped (FM-361).
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        done = drive.set_objective(m, FORTY_X, confirm=True, ceiling=CEILING)
        assert m.require(ObjectiveTurret).current() == FORTY_X  # the way out: it turns
    assert NOT_CHECKED in done.text
    assert "at or under" not in done.text
    assert done.reached is False
    assert _focus_moves(fake) == []

    dry = _powered_on()
    with open_zeiss_fake(dry, tmp_path, z_soft_limits_um=LIMITS, dry_run=True) as m:
        would = drive.set_objective(m, FORTY_X, confirm=True, ceiling=CEILING)
    assert would.text.startswith(f"[dry-run] would turn to {FORTY_X!r}{NOT_CHECKED}")
    assert "no higher than" not in would.text
    assert would.reached is False
    assert _focus_moves(dry) == []


def test_a_ceiling_in_an_absolute_frame_still_caps_the_turn(tmp_path: Path) -> None:
    fake = FakeMTB(focus_um=ABSOLUTE_Z_UM, focus_origin_um=ORIGIN_UM)
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS, dry_run=True) as m:
        would = drive.set_objective(m, FORTY_X, confirm=True, ceiling=CEILING)
    assert "no higher than 6260.00 µm (the registration's focus under" in would.text
    assert would.reached is True
    # A fake serves one login: the real turn is another process's.
    fake = FakeMTB(focus_um=ABSOLUTE_Z_UM, focus_origin_um=ORIGIN_UM)
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        done = drive.set_objective(m, FORTY_X, confirm=True, ceiling=CEILING)
    assert "then down to 6260.00 µm" in done.text
    assert done.reached is True
    assert _focus_moves(fake)[-1] == pytest.approx(6260.0)


@pytest.mark.parametrize("in_doubt", [True, False], ids=["in doubt", "absolute"])
def test_a_turn_with_an_unread_z_is_reached_only_in_a_frame_that_can_be_compared(
    tmp_path: Path, in_doubt: bool
) -> None:
    # Z not read and not compared: in doubt nothing says the turn reached, in an
    # absolute frame the check that matters runs later (m4 §15.4 D13, m2 §15.10).
    fake = (
        _powered_on()
        if in_doubt
        else FakeMTB(focus_um=ABSOLUTE_Z_UM, focus_origin_um=ORIGIN_UM)
    )
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        read = m.core.getPosition

        def blind(*args: str) -> float:
            if args == ("Focus",) and m.core.getStateLabel("Objective") == FORTY_X:
                raise RuntimeError("the focus read no Z")
            return read(*args)

        # Not monkeypatch.setattr: its undo leaves a bound method on the core (FM-92).
        m.core.getPosition = blind  # type: ignore[method-assign]
        try:
            done = drive.set_objective(m, FORTY_X, confirm=True, ceiling=CEILING)
        finally:
            del m.core.getPosition
    clause = (
        NOT_CHECKED
        if in_doubt
        else "; not checked against the registration's focus under 'Fluar 10x/0.50': "
        "Z could not be read"
    )
    assert done == drive.DriveResult(
        f"objective {FORTY_X!r}; Z could not be read around the turn{clause}",
        reached=not in_doubt,
    )
    assert _focus_moves(fake) == []


def test_a_dry_turn_in_doubt_says_the_condenser_before_the_cause(
    tmp_path: Path,
) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS, dry_run=True) as m:
        condenser = CondenserSection(
            for_objective={FORTY_X: "PH2"}, measured="test only"
        )
        profile = m.profile.model_copy(update={"condenser": condenser})
        mapped = Microscope.from_core(m.core, profile, dry_run=True)
        would = drive.set_objective(mapped, FORTY_X, confirm=True, ceiling=CEILING)
    assert would == drive.DriveResult(
        f"[dry-run] would turn to {FORTY_X!r} and set the condenser to 'PH2'"
        f"{NOT_CHECKED}; the turret is at 'Fluar 10x/0.50', the condenser at 'none (1)'",
        reached=False,
    )
    assert _focus_moves(fake) == []


def _refused_turn(m: Microscope) -> str:
    turret = m.require(ObjectiveTurret)
    before = turret.current()
    with pytest.raises(HardwareError) as refused:
        turret.select(FORTY_X, confirm=True)
    assert turret.current() == before
    return str(refused.value)


def test_a_dry_turn_with_a_turn_height_is_refused_in_doubt_like_the_real_one(
    tmp_path: Path,
) -> None:
    texts = []
    for dry_run in (False, True):
        fake = _powered_on()
        with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
            safety = _with_turn_height(m, 6100.0).profile.safety
            profile = m.profile.model_copy(update={"safety": safety})
            lowering = Microscope.from_core(m.core, profile, dry_run=dry_run)
            assert lowering.dry_run is dry_run
            texts.append(_refused_turn(lowering))
        assert _focus_moves(fake) == []
    real, dry = texts
    assert "the frame of Z is in doubt" in real
    assert real == dry


def test_a_turn_refused_in_doubt_leaves_the_autofocus_as_it_was(tmp_path: Path) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        lowering = _with_turn_height(m, 6100.0)
        af = RecordingAutofocus(engaged=True)
        lowering.override(Autofocus, af)
        text = _refused_turn(lowering)
        assert "disengage" not in af.calls
        assert af.engaged is True
    assert text.endswith("nothing turned")


@pytest.mark.parametrize("height_um", [6100.0, 6300.0], ids=["above", "below"])
def test_a_frame_lost_between_the_turns_two_checks_still_refuses_the_lowering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, height_um: float
) -> None:
    # "below": Z reads already under the height, so no Z move meets the layer's gate and
    # only the turn's second check stands between a frame nobody knows and the turret.
    fake = FakeMTB(focus_um=ABSOLUTE_Z_UM, focus_origin_um=ORIGIN_UM)
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        lowering = _with_turn_height(m, height_um)
        # Frames are counted, not property gets: one read of the frame is several.
        source = lowering._safety._z_frame
        assert source is not None
        frames: list[ZFrame | None] = []

        def one_then_fails() -> ZFrame | None:
            frames.append(source())
            fake.axes["MTBFocus"].origin_fails = True
            return frames[-1]

        monkeypatch.setattr(lowering._safety, "_z_frame", one_then_fails)
        text = _refused_turn(lowering)
    assert frames[0] is not None
    assert frames[0].absolute is True
    assert "GetMeasurementOrigin raised" in text
    assert "a height in the absolute frame" in text  # the turn's words, not the gate's
    assert "nothing turned" in text
    assert _focus_moves(fake) == []


def test_a_sweep_in_doubt_names_the_frame_and_not_the_profile(tmp_path: Path) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        with pytest.raises(PluginRunError) as refused:
            check_sweep_bounds(
                "scan", "cell_focus", m, m.require(ZStage), "range_um", 20.0, 2.0
            )
        text = str(refused.value)
    assert "cell_focus moves Z: the [safety] z_soft_limits_um are not in force" in text
    assert "Focus reports Frame = 'in doubt'" in text
    assert Z_FRAME_ADVICE in text
    assert "the profile must set" not in text


def _goto(m: Microscope, tmp_path: Path, z_um: float) -> GotoPointResult:
    record = run_plugin(
        GotoPointPlugin(),
        m,
        GotoPointParams(x_um=1200.0, y_um=-800.0, z_um=z_um),
        tmp_path / "run.json",
    )
    return GotoPointResult.model_validate(record.result)


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry"])
@pytest.mark.parametrize("off_um", [20.0, 0.6, -0.6])
def test_goto_point_in_doubt_is_refused_before_anything_moves(
    tmp_path: Path, off_um: float, dry_run: bool
) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS, dry_run=dry_run) as m:
        af = RecordingAutofocus(engaged=True)
        m.override(Autofocus, af)
        before = m.require(XYStage).position_um()
        with pytest.raises(SafetyRefusedError) as refused:
            _goto(m, tmp_path, POWER_ON_Z_UM + off_um)
        assert m.require(XYStage).position_um() == before
        assert "disengage" not in af.calls
    assert str(refused.value).startswith("Z move to ")
    assert Z_FRAME_ADVICE in str(refused.value)
    assert _focus_moves(fake) == []


def test_goto_point_in_doubt_whose_z_reads_no_number_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # NaN compares false against every bound (FM-104): it is near no Z.
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        before = m.require(XYStage).position_um()
        monkeypatch.setattr(m.require(ZStage), "position_um", lambda: float("nan"))
        with pytest.raises(SafetyRefusedError, match="the frame of Z is in doubt"):
            _goto(m, tmp_path, POWER_ON_Z_UM)
        assert m.require(XYStage).position_um() == before


@pytest.mark.parametrize(
    ("off_um", "asked"), [(0.0, "14.99"), (0.4, "15.39"), (-0.4, "14.59")]
)
def test_goto_point_in_doubt_at_the_z_the_drive_reads_moves_xy_and_sends_no_z(
    tmp_path: Path, off_um: float, asked: str
) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS) as m:
        af = RecordingAutofocus(engaged=True)
        m.override(Autofocus, af)
        result = _goto(m, tmp_path, POWER_ON_Z_UM + off_um)
        here = m.require(XYStage).position_um()
        assert (here.x_um, here.y_um) == pytest.approx((1200.0, -800.0), abs=0.5)
        assert af.engaged is False  # XY moves, so no lock crosses a wall (FM-223)
    assert result.z_um is None
    assert result.target_um[2] == pytest.approx(POWER_ON_Z_UM + off_um)
    assert result.assumed[0].startswith("the autofocus was switched off")
    assert result.assumed[1:] == (
        f"Z was not moved: it already reads 14.99 µm, the {asked} µm asked, and the "
        "frame of Z is in doubt, so an absolute Z move is refused",
    )
    assert _focus_moves(fake) == []


def test_goto_point_in_doubt_in_dry_run_says_the_z_line_then_the_dry_run_line(
    tmp_path: Path,
) -> None:
    fake = _powered_on()
    with open_zeiss_fake(fake, tmp_path, z_soft_limits_um=LIMITS, dry_run=True) as m:
        result = _goto(m, tmp_path, POWER_ON_Z_UM)
    assert result.z_um is None
    assert result.assumed[0].startswith("Z was not moved: it already reads 14.99 µm")
    assert result.assumed[1:] == (
        "dry run: the stage did not move; x_um and y_um are the target",
    )
