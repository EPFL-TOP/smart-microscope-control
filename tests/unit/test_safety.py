"""The safety guards: what the layer refuses, and what ``force`` can and cannot unlock."""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smc.hardware.errors import SafetyRefusedError
from smc.hardware.safety import DEFAULT_MAX_Z_JOG_UM, Safety, ZFrame

finite = st.floats(min_value=-1e6, max_value=1e6, allow_nan=False)


def test_jog_within_limit_passes() -> None:
    Safety(max_jog_um=100.0).check_jog_um(100.0, -100.0, force=False)


def test_jog_above_limit_is_refused_unless_forced() -> None:
    safety = Safety(max_jog_um=100.0)
    with pytest.raises(SafetyRefusedError) as info:
        safety.check_jog_um(0.0, -100.5, force=False)
    assert info.value.how_to_force == "pass force=True"
    safety.check_jog_um(0.0, -100.5, force=True)


@given(dx=finite, dy=finite, limit=st.floats(min_value=0.0, max_value=1e5))
def test_jog_guard_refuses_exactly_the_jogs_above_the_limit(
    dx: float, dy: float, limit: float
) -> None:
    safety = Safety(max_jog_um=limit)
    if max(abs(dx), abs(dy)) > limit:
        with pytest.raises(SafetyRefusedError):
            safety.check_jog_um(dx, dy, force=False)
    else:
        safety.check_jog_um(dx, dy, force=False)
    safety.check_jog_um(dx, dy, force=True)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_jog_is_refused_even_when_forced(bad: float) -> None:
    # nan compares false against the limit and would slip through a plain `>`.
    with pytest.raises(SafetyRefusedError) as info:
        Safety(max_jog_um=100.0).check_jog_um(bad, 0.0, force=True)
    assert info.value.how_to_force == ""


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_z_jog_at_the_limit_passes_and_above_is_refused_unless_forced(
    sign: float,
) -> None:
    safety = Safety(max_jog_um=5000.0, max_z_jog_um=100.0)
    safety.check_z_jog_um(sign * 100.0, force=False)  # the limit is inclusive
    with pytest.raises(SafetyRefusedError) as info:
        safety.check_z_jog_um(sign * 100.5, force=False)
    assert info.value.how_to_force == "pass force=True"
    safety.check_z_jog_um(sign * 100.5, force=True)


def test_z_jog_refusal_names_the_distance_and_the_limit() -> None:
    safety = Safety(max_jog_um=5000.0, max_z_jog_um=100.0)
    with pytest.raises(SafetyRefusedError) as info:
        safety.check_z_jog_um(150.0, force=False)
    assert info.value.reason == "Z jog 150.0 µm exceeds the Z jog limit of 100.0 µm"
    assert not safety.z_jog_assumed


def test_omitted_max_z_jog_um_assumes_100_um_and_says_so() -> None:
    safety = Safety(max_jog_um=5000.0)
    assert safety.z_jog_assumed is True
    assert safety.max_z_jog_um == DEFAULT_MAX_Z_JOG_UM == 100.0
    with pytest.raises(SafetyRefusedError) as info:
        safety.check_z_jog_um(150.0, force=False)
    assert info.value.reason.endswith(
        "(assumed: the profile sets no [safety] max_z_jog_um)"
    )
    # Naming the limit as assumed must not change what is refused or forceable.
    assert info.value.how_to_force == "pass force=True"
    safety.check_z_jog_um(100.0, force=False)
    safety.check_z_jog_um(150.0, force=True)


def test_a_given_max_z_jog_um_is_not_assumed() -> None:
    safety = Safety(max_jog_um=5000.0, max_z_jog_um=10.0)
    assert safety.z_jog_assumed is False
    assert safety.max_z_jog_um == 10.0


@given(dz=finite, limit=st.floats(min_value=0.0, max_value=1e5))
def test_z_jog_guard_refuses_exactly_the_jogs_above_the_limit(
    dz: float, limit: float
) -> None:
    safety = Safety(max_jog_um=5000.0, max_z_jog_um=limit)
    if abs(dz) > limit:
        with pytest.raises(SafetyRefusedError):
            safety.check_z_jog_um(dz, force=False)
    else:
        safety.check_z_jog_um(dz, force=False)
    safety.check_z_jog_um(dz, force=True)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_z_jog_is_refused_even_forced(bad: float) -> None:
    # nan compares false against the limit and would slip through a plain `>`.
    with pytest.raises(SafetyRefusedError) as info:
        Safety(max_jog_um=5000.0, max_z_jog_um=100.0).check_z_jog_um(bad, force=True)
    assert info.value.reason == f"Z jog {bad} µm is not a finite distance"
    assert info.value.how_to_force == ""


def test_z_jog_limit_is_independent_of_the_xy_jog_limit() -> None:
    safety = Safety(max_jog_um=5000.0, max_z_jog_um=10.0)
    safety.check_jog_um(4000.0, 0.0, force=False)
    with pytest.raises(SafetyRefusedError):
        safety.check_z_jog_um(11.0, force=False)


def test_target_outside_soft_limits_is_refused_and_not_forceable() -> None:
    safety = Safety(
        max_jog_um=100.0,
        z_soft_limits_um=(0.0, 5000.0),
        xy_soft_limits_um=((-1000.0, 1000.0), (-500.0, 500.0)),
    )
    safety.check_xy_target_um(1000.0, -500.0)
    safety.check_z_target_um(5000.0)
    with pytest.raises(SafetyRefusedError) as xy:
        safety.check_xy_target_um(0.0, 500.1)
    assert xy.value.how_to_force == ""
    with pytest.raises(SafetyRefusedError) as z:
        safety.check_z_target_um(-0.1)
    assert z.value.how_to_force == ""


def test_no_limits_means_no_check() -> None:
    safety = Safety(max_jog_um=100.0)
    safety.check_xy_target_um(1e9, -1e9)
    safety.check_z_target_um(-1e9)


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_non_finite_target_is_refused_without_limits(bad: float) -> None:
    safety = Safety(max_jog_um=100.0)
    with pytest.raises(SafetyRefusedError):
        safety.check_xy_target_um(bad, 0.0)
    with pytest.raises(SafetyRefusedError):
        safety.check_z_target_um(bad)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_jog_um": math.nan},
        {"max_jog_um": -1.0},
        {"max_jog_um": 1.0, "max_z_jog_um": math.nan},
        {"max_jog_um": 1.0, "max_z_jog_um": math.inf},
        {"max_jog_um": 1.0, "max_z_jog_um": -1.0},
        {"max_jog_um": 1.0, "z_soft_limits_um": (10.0, 0.0)},
        {"max_jog_um": 1.0, "xy_soft_limits_um": ((0.0, 1.0), (0.0, math.inf))},
    ],
)
def test_invalid_configuration_is_rejected_at_construction(
    kwargs: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match="must be finite"):
        Safety(**kwargs)  # type: ignore[arg-type]


# -- the autofocus offset (m2 §3.8) -------------------------------------------


def _offset_safety(**kwargs: object) -> Safety:
    return Safety(max_jog_um=5000.0, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_offset_jog_above_the_limit_is_refused_with_how_to_force(sign: float) -> None:
    safety = _offset_safety(max_autofocus_offset_jog=1.0, offset_unit="steps")
    safety.check_offset_jog_native(sign * 1.0, force=False)  # inclusive
    with pytest.raises(SafetyRefusedError) as info:
        safety.check_offset_jog_native(sign * 1.5, force=False)
    assert info.value.reason == (
        f"autofocus offset jog {sign * 1.5} steps exceeds the offset jog limit of "
        f"1.0 steps"
    )
    assert info.value.how_to_force == "pass force=True"
    safety.check_offset_jog_native(sign * 1.5, force=True)


def test_offset_jog_without_a_limit_needs_force_and_zero_passes() -> None:
    # The unit is the stand's own: no default limit can be assumed.
    safety = _offset_safety()
    assert safety.max_autofocus_offset_jog is None
    with pytest.raises(SafetyRefusedError) as info:
        safety.check_offset_jog_native(0.001, force=False)
    assert info.value.reason == (
        "autofocus offset jog 0.001 device units: the profile sets no [safety] "
        "max_autofocus_offset_jog, so every relative offset change needs force=True"
    )
    assert info.value.how_to_force == (
        "pass force=True, or set [safety] max_autofocus_offset_jog in the profile"
    )
    safety.check_offset_jog_native(0.0, force=False)
    safety.check_offset_jog_native(1e6, force=True)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("limit", [None, 1.0])
def test_offset_jog_non_finite_is_refused_even_forced(
    bad: float, limit: float | None
) -> None:
    safety = _offset_safety(max_autofocus_offset_jog=limit)
    with pytest.raises(SafetyRefusedError) as info:
        safety.check_offset_jog_native(bad, force=True)
    assert info.value.reason == (
        f"autofocus offset jog {bad} device units is not a finite distance"
    )
    assert info.value.how_to_force == ""


def test_offset_target_outside_soft_limits_is_refused_even_forced() -> None:
    # There is no force for a target: the limits are where the lens stops.
    safety = _offset_safety(autofocus_offset_soft_limits=(7000.0, 8000.0))
    assert safety.autofocus_offset_soft_limits == (7000.0, 8000.0)
    safety.check_offset_target_native(7000.0)
    safety.check_offset_target_native(8000.0)
    with pytest.raises(SafetyRefusedError) as info:
        safety.check_offset_target_native(8000.5)
    assert info.value.reason == (
        "autofocus offset target 8000.5 device units is outside the soft limits "
        "[7000.0, 8000.0] device units; change [safety] autofocus_offset_soft_limits "
        "in the profile if the limits are wrong"
    )
    assert info.value.how_to_force == ""
    with pytest.raises(SafetyRefusedError) as non_finite:
        _offset_safety().check_offset_target_native(math.nan)
    assert non_finite.value.reason == (
        "autofocus offset target nan device units is not a finite position"
    )
    assert non_finite.value.how_to_force == ""
    # No limits configured: no check.
    _offset_safety().check_offset_target_native(-1e9)


@pytest.mark.parametrize(
    ("unit", "shown"), [("PFS offset steps", "PFS offset steps"), ("", "device units")]
)
def test_offset_refusals_name_the_unit_or_device_units(unit: str, shown: str) -> None:
    safety = _offset_safety(
        max_autofocus_offset_jog=1.0,
        autofocus_offset_soft_limits=(0.0, 10.0),
        offset_unit=unit,
    )
    with pytest.raises(SafetyRefusedError) as jog:
        safety.check_offset_jog_native(2.0, force=False)
    assert jog.value.reason.endswith(f"limit of 1.0 {shown}")
    with pytest.raises(SafetyRefusedError) as target:
        safety.check_offset_target_native(11.0)
    assert f"target 11.0 {shown} is outside the soft limits [0.0, 10.0] {shown};" in (
        target.value.reason
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_autofocus_offset_jog": math.nan},
        {"max_autofocus_offset_jog": math.inf},
        {"max_autofocus_offset_jog": -1.0},
        {"autofocus_offset_soft_limits": (10.0, 0.0)},
        {"autofocus_offset_soft_limits": (0.0, math.inf)},
    ],
)
def test_invalid_offset_configuration_is_rejected_at_construction(
    kwargs: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match="must be finite"):
        _offset_safety(**kwargs)


@pytest.mark.parametrize("value", ["down", "Decreasing", True])
def test_safety_refuses_an_unknown_z_away_from_sample(value: object) -> None:
    # Code builds Safety without a profile (m2 §12.10.4): it validates the key
    # itself, or a typo would read as a direction.
    with pytest.raises(ValueError, match="z_away_from_sample must be") as refused:
        _offset_safety(z_away_from_sample=value)
    assert str(refused.value) == (
        f'z_away_from_sample must be "decreasing", "increasing" or None, got {value!r}'
    )
    for accepted in ("decreasing", "increasing", None):
        assert _offset_safety(z_away_from_sample=accepted).z_away_from_sample == (
            accepted
        )


@pytest.mark.parametrize("value", [0.0, -1.0, math.inf, math.nan])
def test_safety_refuses_a_first_lock_rise_that_is_not_positive_and_finite(
    value: float,
) -> None:
    # Code builds Safety without a profile (m2 §12.11 D8): it checks R itself.
    with pytest.raises(ValueError, match="first_lock_max_rise_um") as refused:
        _offset_safety(first_lock_max_rise_um=value)
    assert str(refused.value) == (
        f"first_lock_max_rise_um must be finite and > 0, got {value!r}"
    )
    assert _offset_safety().first_lock_max_rise_um is None
    accepted = _offset_safety(first_lock_max_rise_um=5)
    assert accepted.first_lock_max_rise_um == 5.0
    assert type(accepted.first_lock_max_rise_um) is float


def test_safety_refuses_a_first_lock_rise_above_the_excursion() -> None:
    with pytest.raises(ValueError, match="first_lock_max_rise_um") as refused:
        _offset_safety(max_engage_excursion_um=50.0, first_lock_max_rise_um=50.5)
    assert str(refused.value) == (
        "first_lock_max_rise_um (50.5 µm) must not be above max_engage_excursion_um "
        "(50 µm): a first lock bounded more loosely than an engage at a seen offset "
        "(m2 §12.11 D8)"
    )
    equal = _offset_safety(max_engage_excursion_um=50.0, first_lock_max_rise_um=50.0)
    assert equal.first_lock_max_rise_um == 50.0
    # Without E, R alone is accepted: a first lock needs E anyway.
    assert _offset_safety(first_lock_max_rise_um=80.0).first_lock_max_rise_um == 80.0


# -- the frame of Z (#968, m4 §15) ----------------------------------------------

#: Limits written in the Zeiss's absolute frame, and its display's zero there.
LIMITS = (6000.0, 6500.0)
ORIGIN_UM = 6251.949
ADVICE = "Make one objective turn with nothing on the stage, then start smc again."
IN_DOUBT = ZFrame(False, 0.0, "Focus reports Frame = 'in doubt'", ADVICE)
ABSOLUTE = ZFrame(True, ORIGIN_UM, "", ADVICE)


class _Source:
    """A frame source that counts its reads."""

    def __init__(self, frame: ZFrame | BaseException | None) -> None:
        self.frame = frame
        self.reads = 0

    def __call__(self) -> ZFrame | None:
        self.reads += 1
        if isinstance(self.frame, BaseException):
            raise self.frame
        return self.frame


def _framed(
    frame: ZFrame | BaseException | None,
    *,
    limits: tuple[float, float] | None = LIMITS,
) -> tuple[Safety, _Source]:
    source = _Source(frame)
    return (
        Safety(
            max_jog_um=100.0,
            max_z_jog_um=100.0,
            z_soft_limits_um=limits,
            z_frame=source,
        ),
        source,
    )


def test_z_soft_limits_are_the_declared_ones_when_no_frame_is_declared() -> None:
    safety, _ = _framed(None)
    assert safety.z_soft_limits_um == LIMITS
    unsourced = Safety(max_jog_um=100.0, z_soft_limits_um=LIMITS)
    assert unsourced.z_soft_limits_um == LIMITS
    assert unsourced.read_z_frame() is None


def test_z_soft_limits_are_none_while_the_frame_is_in_doubt() -> None:
    safety, _ = _framed(IN_DOUBT)
    assert safety.z_soft_limits_um is None
    assert safety.declared_z_soft_limits_um == LIMITS
    # A Z of the power-on frame is not compared with the absolute limits.
    safety.check_z_target_um(34.991)


def test_z_soft_limits_are_the_declared_ones_in_an_absolute_frame() -> None:
    safety, _ = _framed(ABSOLUTE)
    assert safety.z_soft_limits_um == LIMITS
    with pytest.raises(SafetyRefusedError, match="outside the soft limits"):
        safety.check_z_target_um(34.991)


def test_no_frame_is_read_when_no_z_soft_limit_is_declared() -> None:
    safety, source = _framed(IN_DOUBT, limits=None)
    assert safety.z_soft_limits_um is None
    safety.check_z_target_um(34.991)
    assert source.reads == 0


def test_an_absolute_z_target_is_refused_in_doubt_and_cannot_be_forced() -> None:
    safety, _ = _framed(IN_DOUBT)
    with pytest.raises(SafetyRefusedError) as refused:
        safety.check_z_absolute_target_um(6250.0)  # inside the limits: only the frame
    assert refused.value.how_to_force == ""
    assert str(refused.value) == (
        "Z move to 6250.0 µm refused: the frame of Z is in doubt (Focus reports "
        f"Frame = 'in doubt'). {ADVICE} Jogs (smc z jog) stay allowed within "
        "[safety] max_z_jog_um."
    )
    # Without limits too: the stand has none today, and the refusal is its guard.
    unlimited, _ = _framed(IN_DOUBT, limits=None)
    with pytest.raises(SafetyRefusedError, match="Jogs \\(smc z jog\\) stay allowed"):
        unlimited.check_z_absolute_target_um(6250.0)


def test_an_absolute_z_refusal_without_advice_leaves_no_double_space() -> None:
    safety, _ = _framed(ZFrame(False, None, "Focus reports Frame = 'x'", ""))
    with pytest.raises(SafetyRefusedError) as refused:
        safety.check_z_absolute_target_um(6250.0)
    assert "Frame = 'x'). Jogs (smc z jog)" in str(refused.value)


def test_an_absolute_z_target_in_an_absolute_frame_meets_the_soft_limits() -> None:
    safety, source = _framed(ABSOLUTE)
    safety.check_z_absolute_target_um(6250.0)
    assert source.reads == 1  # read once: the refusal and the limits agree
    with pytest.raises(SafetyRefusedError) as refused:
        safety.check_z_absolute_target_um(6600.0)
    assert str(refused.value) == (
        "Z target 6600.0 µm is outside the soft limits [6000.0, 6500.0] µm; change "
        "[safety] in the profile if the limits are wrong"
    )
    # A stand that declares no frame keeps today's behaviour.
    undeclared, _ = _framed(None)
    undeclared.check_z_absolute_target_um(6250.0)
    with pytest.raises(SafetyRefusedError, match="outside the soft limits"):
        undeclared.check_z_absolute_target_um(6600.0)


def test_a_z_jog_within_the_limit_reads_no_frame() -> None:
    safety, source = _framed(IN_DOUBT)
    safety.check_z_jog_um(60.0, force=False)
    safety.check_z_jog_um(-100.0, force=True)
    assert source.reads == 0


@pytest.mark.parametrize("limits", [LIMITS, None], ids=["limits", "no-limits"])
@pytest.mark.parametrize("force", [False, True])
def test_a_forced_z_jog_beyond_the_limit_is_refused_in_doubt(
    force: bool, limits: tuple[float, float] | None
) -> None:
    # Without limits too: the Zeiss profile declares none today (adversarial review).
    safety, _ = _framed(IN_DOUBT, limits=limits)
    with pytest.raises(SafetyRefusedError) as refused:
        safety.check_z_jog_um(150.0, force=force)
    assert refused.value.how_to_force == ""
    assert str(refused.value) == (
        "Z jog 150.0 µm exceeds the Z jog limit of 100.0 µm, and it cannot be forced "
        "while the frame of Z is in doubt (Focus reports Frame = 'in doubt'): no soft "
        "limit bounds it."
    )


def test_a_forced_z_jog_beyond_the_limit_passes_in_an_absolute_frame() -> None:
    safety, _ = _framed(ABSOLUTE)
    safety.check_z_jog_um(150.0, force=True)
    with pytest.raises(SafetyRefusedError) as refused:
        safety.check_z_jog_um(150.0, force=False)
    assert refused.value.how_to_force == "pass force=True"


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize(
    "frame", [ABSOLUTE, IN_DOUBT, None], ids=["abs", "doubt", "none"]
)
@pytest.mark.parametrize("limits", [LIMITS, None], ids=["limits", "no-limits"])
def test_a_non_finite_absolute_z_target_is_refused_before_the_frame(
    bad: float, frame: ZFrame | None, limits: tuple[float, float] | None
) -> None:
    safety, source = _framed(frame, limits=limits)
    with pytest.raises(SafetyRefusedError, match="is not a finite position"):
        safety.check_z_absolute_target_um(bad)
    assert source.reads == 0


def test_a_frame_source_that_raises_is_in_doubt_with_its_cause() -> None:
    safety, _ = _framed(RuntimeError("the CAN bus did not answer"))
    frame = safety.read_z_frame()
    assert frame is not None
    assert not frame.absolute
    assert frame.origin_um is None
    assert "RuntimeError: the CAN bus did not answer" in frame.cause
    assert safety.z_soft_limits_um is None
    with pytest.raises(SafetyRefusedError, match="the CAN bus did not answer"):
        safety.check_z_absolute_target_um(6250.0)


def test_z_limits_lacking_says_the_profile_only_when_none_is_declared() -> None:
    undeclared, source = _framed(IN_DOUBT, limits=None)
    assert undeclared.z_limits_lacking() == (
        "the profile must set [safety] z_soft_limits_um"
    )
    assert source.reads == 0


def test_z_limits_lacking_in_doubt_names_the_frame_and_the_advice() -> None:
    safety, _ = _framed(IN_DOUBT)
    text = (
        "the [safety] z_soft_limits_um are not in force while the frame of Z is in "
        "doubt (Focus reports Frame = 'in doubt')."
    )
    assert safety.z_limits_lacking() == f"{text} {ADVICE}"
    silent, _ = _framed(ZFrame(False, None, "Focus reports Frame = 'in doubt'", ""))
    assert silent.z_limits_lacking() == text


def test_z_limits_lacking_on_a_stand_with_no_frame_blames_no_frame_read() -> None:
    # The drive the caller asked has no limits and no frame was ever read (FM-155).
    safety, _ = _framed(None)
    assert safety.z_limits_lacking() == "the profile must set [safety] z_soft_limits_um"


def test_z_limits_lacking_with_limits_in_force_says_to_run_it_again() -> None:
    safety, _ = _framed(ABSOLUTE)
    assert safety.z_limits_lacking() == (
        "the frame of Z could not be read a moment ago, so the [safety] "
        "z_soft_limits_um were not in force: run it again"
    )


def test_a_jogs_target_in_doubt_is_refused_in_the_jogs_words() -> None:
    safety, source = _framed(IN_DOUBT)
    with pytest.raises(SafetyRefusedError) as refused:
        safety.check_z_jog_target_um(6250.0, 20.0)  # inside: only the frame refuses
    assert refused.value.how_to_force == ""
    assert source.reads == 1
    text = (
        "Z jog 20.0 µm refused: the frame of Z is in doubt (Focus reports Frame = "
        "'in doubt'), so the soft limits cannot judge where it would end; nothing was "
        "sent."
    )
    assert str(refused.value) == f"{text} {ADVICE}"
    silent, _ = _framed(ZFrame(False, None, "Focus reports Frame = 'in doubt'", ""))
    with pytest.raises(SafetyRefusedError) as refused:
        silent.check_z_jog_target_um(6250.0, 20.0)
    assert str(refused.value) == text


@pytest.mark.parametrize("frame", [ABSOLUTE, None], ids=["absolute", "none"])
def test_a_jogs_target_in_an_absolute_frame_meets_the_soft_limits(
    frame: ZFrame | None,
) -> None:
    safety, _ = _framed(frame)
    safety.check_z_jog_target_um(6250.0, 20.0)
    with pytest.raises(SafetyRefusedError, match="is outside the soft limits"):
        safety.check_z_jog_target_um(6510.0, 20.0)


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_a_jogs_target_that_is_not_finite_is_refused_before_the_frame(
    bad: float,
) -> None:
    safety, source = _framed(IN_DOUBT)
    with pytest.raises(SafetyRefusedError, match="is not a finite position"):
        safety.check_z_jog_target_um(bad, 20.0)
    assert source.reads == 0
