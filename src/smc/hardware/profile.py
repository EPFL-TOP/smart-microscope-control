"""Microscope profiles: one TOML file per instrument (design: docs/design/m1-hardware-layer.md §5).

A profile is the only place where "this stand is special" may be written
(ADR-0003): the Micro-Manager configuration, role overrides, safety limits,
per-objective pixel sizes and quirks. Every section forbids unknown keys, so
a typo in a safety limit is an error at load time instead of a limit that
silently does not apply. ``quirks`` is the one free-form table.
"""

from __future__ import annotations

import logging
import math
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import useq
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from smc.hardware.capabilities import ObjectiveOffset
from smc.hardware.errors import ProfileError
from smc.hardware.roles import Role
from smc.hardware.safety import MIN_SEGMENT_CAP_UM
from smc.hardware.safety import segment_cap_below_floor as _segment_cap_below_floor
from smc.hardware.safety import segment_without_refusal as _segment_without_refusal
from smc.hardware.safety import z_landing_wait_refusal as _z_landing_wait_refusal

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised on the 3.10 CI job
    import tomli as tomllib

__all__ = [
    "FAKE_MTB_FOCUS_RANGE_UM",
    "MAX_DEPTH_OF_FIELD_UM",
    "MAX_HOLDER_CENTRE_UM",
    "MAX_SAMPLE_CELLS",
    "MAX_WELL_PLANE_UM",
    "MAX_XY_OFFSET_UM",
    "MAX_Z_OFFSET_UM",
    "ROLES_WITH_A_STOP",
    "TURN_Z_STEP_TOLERANCE_UM",
    "AutofocusSection",
    "CameraSection",
    "ChannelsSection",
    "CondenserSection",
    "FakeMtbSection",
    "FocusPlaneSection",
    "HolderSection",
    "KeptSection",
    "LightSourceSection",
    "MicroManagerSection",
    "MicroscopeSection",
    "ObjectiveOffsetEntry",
    "ObjectivesSection",
    "OffsetLaw",
    "Profile",
    "RecipeSection",
    "RolesSection",
    "RoughSection",
    "SafetySection",
    "SampleSection",
    "StageDirection",
    "SuggestSection",
    "TurnZStep",
    "ZeissSection",
    "axes_mirrored",
    "check_pairs",
    "list_profiles",
    "profile_text",
    "search_paths",
]

log = logging.getLogger("smc.hardware.profile")

PROFILES_ENV = "SMC_PROFILES"
DEMO_NAME = "demo"
#: MMCore's ``setTimeoutMs`` takes a C ``long``, 32-bit on Windows: a larger
#: timeout passes on Linux and macOS and overflows on the stand's PC. As a lock
#: timeout (``/ 1000``) it also stays under Windows' ``threading.TIMEOUT_MAX``.
_MAX_DEVICE_TIMEOUT_MS = 2**31 - 1
#: The longest lock wait a profile may set: the wait holds the microscope
#: lock, so every other action waits behind it (m2 §3.2). The same bound as
#: ``smc.hardware.backends.mm.MAX_LOCK_TIMEOUT_S``, which this pure module
#: cannot import.
_MAX_LOCK_TIMEOUT_S = 600.0
#: The lock wait when ``[autofocus] lock_timeout_s`` is unset, which bounds
#: ``settle_s`` too (m2 §12.3). The same value as
#: ``smc.hardware.backends.mm.DEFAULT_LOCK_TIMEOUT_S``; a test pins that.
_DEFAULT_LOCK_TIMEOUT_S = 5.0
#: The longest settle window a profile may set (m2 §12.3).
_MAX_SETTLE_S = 60.0
#: The most cells a ``[sample]`` may scatter over its plate (``cells_per_well``
#: times the wells): every frame renders the ones in view, about 50 ms at the
#: bound. ``smc.testing.sample_stand`` imports it, because this pure module
#: cannot import ``smc.testing`` (m1 §8, "The demo-sample stand").
MAX_SAMPLE_CELLS = 50_000
#: How far from the stage origin a ``[sample]`` may put well A1, in µm. A stage
#: travels centimetres, and the bound keeps a typo (1e30) out of the renderer.
_MAX_SAMPLE_POSITION_UM = 1e6
_MAX_CELLS_PER_WELL = 500
_MAX_CELL_RADIUS_UM = 50.0
#: The most embryos a ``[sample]`` draws in one well, and their largest radius in µm (timelapse
#: §4.4 D50): an embryo is a few hundred µm across, a larger disc would cover a 24-well's
#: field of view and no longer be an object in a well.
_MAX_EMBRYOS_PER_WELL = 10
_MAX_EMBRYO_RADIUS_UM = 1000.0
#: The most counts a ``[sample]`` cell may add to (or take from) the background at its centre:
#: a camera frame is 16 bits, so a value beyond this is a unit mistake, not a sample (m5 §34 D14).
#: ``smc.testing.sample_stand.CELL_INTENSITY`` is the default (a test pins that the two agree).
_MAX_CELL_INTENSITY = 30_000.0
#: The bounds of a ``[replay]`` (m1 §8): a match wider than a frame's pitch would
#: serve one frame for a neighbour's field, a Z tolerance beyond a millimetre
#: serves a blurred frame as sharp, and a Z origin beyond a metre is a typo.
_MAX_REPLAY_MATCH_UM = 100.0
_MAX_REPLAY_Z_TOLERANCE_UM = 1000.0
_MAX_REPLAY_Z_ORIGIN_UM = 1e6
#: The largest pixel size a ``[[replay.surveys]]`` may declare, in µm per pixel: a
#: camera of a microscope never gets near it, so a larger value is a unit mistake.
_MAX_SURVEY_PIXEL_SIZE_UM = 100.0
#: The fake MTB's focus travel in µm (``FakeMTB``'s ``MTBFocus`` axis, m4 §1.1): a
#: ``[fake_mtb] focus_um`` outside it is a unit mistake, not a start. This pure
#: module cannot import ``smc.testing``, so a test pins that the two agree.
FAKE_MTB_FOCUS_RANGE_UM = (-14_000.0, 14_000.0)
#: The smallest spot the synthetic sample's renderer accepts (``smc.testing.synthetic``
#: ``_MIN_RADIUS_UM``, which a test pins): below it the exponent underflows, and a
#: radius this module let through would fail at open, with no key named.
_MIN_CELL_RADIUS_UM = 1e-6
#: An offset between objectives beyond these is a unit or a sign mistake, not a
#: measurement (FM-121): parcentric objectives differ by tens of µm. Chosen
#: guards, not measurements (m2 §13.3).
MAX_XY_OFFSET_UM = 1000.0
MAX_Z_OFFSET_UM = 500.0
#: How far a ``[sample] well_plane_um`` may put a well's cells from Z 0, in µm (m5 §30.13
#: D66): two wells of one plate differed by up to 31 µm at the Ti2-E, and a value past this is
#: a unit mistake, not a plate. Chosen, not measured.
MAX_WELL_PLANE_UM = 200.0
#: How fast a ``[sample] drift_um_per_s`` may move the sample on each axis, in µm per second
#: (timelapse §2.5 D10). Chosen: a demo's drift, never a measurement.
MAX_SAMPLE_DRIFT_UM_PER_S = 100.0
#: How deep an objective's field may be in ``[sample] depth_of_field_um``, in µm (m1 §8 D9):
#: a 4x's is a few hundred µm, and a value past this is a unit mistake, not an objective.
#: Chosen, not measured.
MAX_DEPTH_OF_FIELD_UM = 1000.0
#: How far outside its band a turn's Z step may lie before it is checked
#: (m2 §16 D7). Chosen: the band is the spread of steps read on turns that were
#: not missed (0.3 µm for the 10x to the 40x), and the end read's own tolerance
#: is ``SEGMENT_END_TOLERANCE_UM``; the misses of session 8 were 7.3-8.1 µm.
TURN_Z_STEP_TOLERANCE_UM = 1.0
#: How far from the stage origin a plate holder's centre may lie, in µm. A stage is
#: not longer than this (the Ti2-E travels ±29 000 µm), so a larger value is a unit
#: mistake (mm for µm), not a measurement (m5 §15 D2).
MAX_HOLDER_CENTRE_UM = 150_000.0

#: A direction of the stage, as ``XYStage.position_um()`` counts it: the way the
#: stage moves towards a side of the stand (m5 §16 D1).
StageDirection = Literal["+X", "-X", "+Y", "-Y"]

#: Each direction as a unit vector of the stage's own axes.
_DIRECTION_VECTOR: dict[str, tuple[int, int]] = {
    "+X": (1, 0),
    "-X": (-1, 0),
    "+Y": (0, 1),
    "-Y": (0, -1),
}


def axes_mirrored(
    back: StageDirection | None, right: StageDirection | None
) -> bool | None:
    """Whether the stage's axes are mirrored seen from above against useq's layout.

    ``useq`` lays a plate with its columns toward +X and its rows toward -Y, a
    right-handed frame seen from above. A stage whose ``right`` and ``back`` make a
    left-handed pair (the Zeiss Observer 7: back -Y, right +X, #1037) cannot be turned
    into it by any rotation, so its rows run toward +Y once A1 is at the back left.
    The sign of the cross product ``right x back`` tells the two apart; ``None``
    says that the stand does not say, which a fit must then label as assumed
    (m3 §35 D1, D5).
    """
    if back is None or right is None:
        return None
    rx, ry = _DIRECTION_VECTOR[right]
    bx, by = _DIRECTION_VECTOR[back]
    return rx * by - ry * bx < 0


def _no_boolean(name: str, value: Any) -> Any:
    """Refuse a TOML boolean where a number is expected; anything else passes on.

    pydantic's lax mode reads ``true`` as ``1.0``, so ``lock_timeout_s =
    true`` would load as a one-second wait (#106 fixes the M1 keys; the new
    ones do not add to it). ``bool`` is a subclass of ``int``, hence the
    explicit check, while an integer (``100``) stays a number.
    """
    if isinstance(value, bool):
        raise ValueError(
            f"{name} must be a number, not a boolean (got {str(value).lower()})"
        )
    return value


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MicroscopeSection(_Section):
    """What the instrument is; ``name`` is how it is reported everywhere."""

    name: str
    vendor: str = ""
    description: str = ""


class MicroManagerSection(_Section):
    """How to bring the stand up in Micro-Manager.

    ``config`` empty means the demo configuration shipped with the adapters;
    a relative path resolves against the profile file, so a profile and its
    ``.cfg`` can move together. ``adapter_search_paths`` resolve the same way
    and are searched before pymmcore-plus's own directory (#77).
    """

    config: str = ""
    # A plate traverse exceeds MMCore's 5 s default.
    device_timeout_ms: int = 60_000
    adapter_search_paths: list[str] = Field(default_factory=list)

    @field_validator("adapter_search_paths")
    @classmethod
    def _search_paths_not_empty(cls, value: list[str]) -> list[str]:
        # Path("") is ".": an empty entry would silently mean "the profile's
        # own folder" and put whatever DLLs lie next to the file on the path.
        if any(not entry.strip() for entry in value):
            raise ValueError(
                'adapter_search_paths entries must not be empty; remove the "" entry'
            )
        return value

    @field_validator("device_timeout_ms")
    @classmethod
    def _timeout_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError(
                f"device_timeout_ms must be a positive number, got {value}"
            )
        if value > _MAX_DEVICE_TIMEOUT_MS:
            raise ValueError(
                f"device_timeout_ms must be at most {_MAX_DEVICE_TIMEOUT_MS} ms "
                f"(about 24.8 days, the largest timeout MMCore accepts on "
                f"Windows), got {value}"
            )
        return value


class ZeissSection(_Section):
    r"""What a Zeiss stand's PC runs, that the code cannot know (m4 §5, #873).

    ``mtb_api_dll`` is the ``MTBApi.dll`` of the MTB installed there; empty
    means the code's default, MTB 2.12's ``MTBApi\MTBApi.dll``. MTB 3.14 has
    no ``MTBApi\`` folder, and a PC keeps its MTB for years, so the stand's
    profile names the file and a later MTB changes one line, not the code. It
    resolves like every other path key and is not looked for here: the
    profile is read on machines with no MTB, and ``connect`` says at open
    which key to fix.

    ``mtb_runtime_config`` is the ``runtimeconfig.json`` of the .NET runtime
    that MTB needs (#878); empty means .NET Framework, which pythonnet loads
    by default and which MTB 2.12 runs on. MTB 3.14 is a .NET 8 stack (its
    zrpc connection logs through ``Microsoft.Extensions.Logging``, which asks
    for ``System.IAsyncDisposable``, a type .NET Framework does not have), so
    its stand names the ``MTBService.runtimeconfig.json`` that ships next to
    ``MTBApi.dll``: it follows the MTB install, where a file of our own would
    drift from it. Resolved and never checked, like ``mtb_api_dll``.
    """

    mtb_api_dll: str = ""
    mtb_runtime_config: str = ""

    @field_validator("mtb_api_dll")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        # "  " would resolve to a file named by spaces next to the profile.
        if value and not value.strip():
            raise ValueError(
                'mtb_api_dll must name MTBApi.dll; leave it out, or set "" for '
                "the default"
            )
        return value

    @field_validator("mtb_runtime_config")
    @classmethod
    def _runtime_config_not_blank(cls, value: str) -> str:
        # Same trap as mtb_api_dll, and a worse one: a blank that read as
        # "no key" would load .NET Framework where the operator named a file.
        if value and not value.strip():
            raise ValueError(
                "mtb_runtime_config must name MTB's runtimeconfig.json; leave it "
                'out, or set "" for .NET Framework'
            )
        return value


class RolesSection(_Section):
    """Overrides for role resolution; anything not listed is resolved by heuristics."""

    assign: dict[Role, str] = Field(default_factory=dict)
    exclude: dict[Role, list[str]] = Field(default_factory=dict)


def _check_ordered(limits: tuple[float, float], axis: str) -> None:
    low, high = limits
    # nan comparisons are always False, so "not low < high" already rejects a nan
    # bound — but inf does not ("-1000 < inf" is True), and either way the message
    # below would blame ordering instead of the real problem.
    if not math.isfinite(low) or not math.isfinite(high):
        raise ValueError(f"{axis} limits must be finite numbers, got [{low}, {high}]")
    if not low < high:
        raise ValueError(
            f"{axis} limits must be [low, high] with low < high, got "
            f"[{low}, {high}]; write the lower bound first and make the range non-empty"
        )


#: The roles whose device the layer stops, so the ones ``[safety]
#: stop_refused_by`` may name (m2 §11.3).
ROLES_WITH_A_STOP: tuple[Role, ...] = (Role.xy_stage, Role.focus, Role.autofocus_offset)

#: The ``[safety]`` keys that cut a move into segments, and the role each needs in
#: ``stop_refused_by`` (m2 §11.12.3).
_SEGMENT_KEYS: tuple[tuple[str, Role], ...] = (
    ("max_segment_um", Role.xy_stage),
    ("max_z_segment_um", Role.focus),
)


@dataclass(frozen=True)
class TurnZStep:
    """What a turn brings Z back by, and how that compares with the stand's steps (m2 §16 D7)."""

    used_um: float  # the step Z is brought back by
    band_um: tuple[float, float] | None  # None: no band for the pair
    outside: bool  # beyond the band by more than TURN_Z_STEP_TOLERANCE_UM


class SafetySection(_Section):
    """Limits the facade enforces; ``None`` means no soft limit on that axis.

    ``max_z_jog_um`` is the exception: ``None`` means *not set*, and
    ``Safety`` then assumes ``DEFAULT_MAX_Z_JOG_UM`` and says so. The profile
    keeps ``None`` so that an omitted key stays visible.
    """

    max_jog_um: float = 5000.0
    max_z_jog_um: float | None = None
    z_soft_limits_um: tuple[float, float] | None = None
    xy_soft_limits_um: tuple[tuple[float, float], tuple[float, float]] | None = None
    turret_requires_confirm: bool = True
    #: Z the focus drive is lowered to before the objective turret turns, when Z
    #: lies nearer the sample than it; None: Z is not moved for a turn (m2 §15).
    turret_turn_z_um: float | None = None
    #: In ``[autofocus] offset_unit``. ``None``: every relative offset change
    #: needs ``force=True``, since no default exists for a stand's own unit.
    max_autofocus_offset_jog: float | None = None
    #: In ``[autofocus] offset_unit``; not forceable.
    autofocus_offset_soft_limits: tuple[float, float] | None = None
    #: The roles whose device refuses ``stop()``, measured at a stand (m2 §11).
    #: The stop is still sent; the declaration changes what the layer says.
    stop_refused_by: tuple[Role, ...] = ()
    #: How far Z may move while the autofocus engages, beyond where it started
    #: or held its lock, or a one-shot stabilize moves it (m4 §11.6); ``None``:
    #: only ``z_soft_limits_um`` bound it (m2 §12).
    max_engage_excursion_um: float | None = None
    #: Which way Z moves away from the sample, seen at the stand, never guessed
    #: (#98); ``None``: unknown, and no first lock from below runs (m2 §12.10).
    z_away_from_sample: Literal["decreasing", "increasing"] | None = None
    #: How far Z may move toward the sample during a first lock from the floor;
    #: None: max_engage_excursion_um (m2 §12.11 D8)
    first_lock_max_rise_um: float | None = None
    #: Cut an XY move into segments of at most this, so that a stop, a halt or a
    #: Ctrl-C leaves the rest unsent on a stand that refuses its stop; only with
    #: ``xy_stage`` in ``stop_refused_by``; ``None``: sent whole (m2 §11.12 D1).
    max_segment_um: float | None = None
    #: The same for a Z move; only with ``focus`` in ``stop_refused_by``.
    max_z_segment_um: float | None = None
    #: How long a Z move's end read is read again when it lies beyond 1 µm of its
    #: target; ``None``: read once, and say so when it is off (m2 §16 D2). Unset
    #: on the Ti2-E until session 9 measures how late its reads arrive.
    z_landing_wait_s: float | None = None
    #: The steps a turn from one objective to another was read to make, in µm:
    #: ``{from_label: {to_label: (low, high)}}`` (m2 §16 D7). A turn whose step
    #: lies more than ``TURN_Z_STEP_TOLERANCE_UM`` outside its band brings Z back
    #: by the step farther from the sample. Needs ``z_away_from_sample``.
    turn_z_step_um: dict[str, dict[str, tuple[float, float]]] = {}

    @field_validator("z_landing_wait_s", mode="before")
    @classmethod
    def _landing_wait_not_boolean(cls, value: Any) -> Any:
        # pydantic's lax mode would read `true` as a wait of one second (#106).
        return _no_boolean("z_landing_wait_s", value)

    @field_validator("z_landing_wait_s")
    @classmethod
    def _landing_wait_in_range(cls, value: float | None) -> float | None:
        # The wait holds the microscope lock: an infinite one is not "no wait".
        if value is not None:
            refusal = _z_landing_wait_refusal(value)
            if refusal is not None:
                raise ValueError(refusal)
        return value

    @field_validator("turn_z_step_um", mode="before")
    @classmethod
    def _turn_steps_not_boolean(cls, value: Any) -> Any:
        # pydantic's lax mode would read `true` as a step of 1 µm (#106).
        if isinstance(value, dict):
            for from_label, targets in value.items():
                if not isinstance(targets, dict):
                    continue
                for to_label, band in targets.items():
                    if isinstance(band, (list, tuple)):
                        for number in band:
                            _no_boolean(
                                f"each number of turn_z_step_um[{from_label!r}]"
                                f"[{to_label!r}]",
                                number,
                            )
        return value

    @field_validator("turn_z_step_um")
    @classmethod
    def _turn_steps_are_bands(
        cls, value: dict[str, dict[str, tuple[float, float]]]
    ) -> dict[str, dict[str, tuple[float, float]]]:
        for from_label, targets in value.items():
            if not from_label.strip():
                raise ValueError(
                    "turn_z_step_um names an objective with an empty label"
                )
            for to_label, (low, high) in targets.items():
                pair = f"turn_z_step_um[{from_label!r}][{to_label!r}]"
                if not to_label.strip():
                    raise ValueError(
                        f"turn_z_step_um[{from_label!r}] names an objective with an "
                        f"empty label"
                    )
                if to_label == from_label:
                    raise ValueError(
                        f"{pair}: a turn from an objective to itself moves nothing; "
                        f"name another objective"
                    )
                if not (math.isfinite(low) and math.isfinite(high)) or low > high:
                    raise ValueError(
                        f"{pair} must be two finite numbers [low, high] of µm with "
                        f"low <= high, got [{low}, {high}]"
                    )
                if abs(low) > MAX_Z_OFFSET_UM or abs(high) > MAX_Z_OFFSET_UM:
                    raise ValueError(
                        f"{pair} is [{low:g}, {high:g}] µm: an objective's step is "
                        f"within ±{MAX_Z_OFFSET_UM:g} µm, so this is a unit or a sign "
                        f"mistake"
                    )
        return value

    @model_validator(mode="after")
    def _turn_steps_need_a_direction(self) -> SafetySection:
        # Which of a band's edges is farther from the sample is seen at the
        # stand, never guessed (#98, m2 §16 D7).
        if self.turn_z_step_um and self.z_away_from_sample is None:
            raise ValueError(
                "turn_z_step_um needs [safety] z_away_from_sample: which edge of a "
                "band is farther from the sample is seen at the stand, never "
                "guessed (#98)"
            )
        # After the direction, which a stand with neither is told first. A band
        # checks the step of a turn that lowered Z (m2 §16.7 D16), and with no
        # height no turn lowers it: the table would be accepted and never used.
        if self.turn_z_step_um and self.turret_turn_z_um is None:
            raise ValueError(
                "turn_z_step_um needs [safety] turret_turn_z_um: a band checks the "
                "step of a turn that lowered Z, and with no height no turn lowers it"
            )
        return self

    def turn_z_step(self, from_label: str, to_label: str, step_um: float) -> TurnZStep:
        """The step a turn from ``from_label`` to ``to_label`` brings Z back by (m2 §16 D7).

        The one place that decides it: the turret asks and never recomputes. With
        no band for the pair, the step read is used (``band_um`` is ``None``).
        Within ``TURN_Z_STEP_TOLERANCE_UM`` of the band, or inside it, the step
        read is used. Beyond that the step used is the one farther from the
        sample of the step read and the band's edge farther from it, so that a
        step read wrong in either direction never brings the new objective nearer
        the sample than the stand has shown it to go (``outside`` is true).

        Raises:
            ValueError: ``step_um`` is not a finite number (FM-104): a NaN
                compares false both ways and would read as inside the band.
        """
        if not math.isfinite(step_um):
            raise ValueError(
                f"the step {step_um} on a turn from {from_label!r} to {to_label!r} "
                f"is not a finite number"
            )
        band = self.turn_z_step_um.get(from_label, {}).get(to_label)
        if band is None:
            return TurnZStep(step_um, None, False)
        low, high = band
        if low - TURN_Z_STEP_TOLERANCE_UM <= step_um <= high + TURN_Z_STEP_TOLERANCE_UM:
            return TurnZStep(step_um, band, False)
        if self.z_away_from_sample == "decreasing":
            return TurnZStep(min(step_um, low), band, True)
        if self.z_away_from_sample == "increasing":
            return TurnZStep(max(step_um, high), band, True)
        raise ValueError(
            "turn_z_step_um needs [safety] z_away_from_sample: no edge of a band is "
            "known to be farther from the sample"
        )

    @field_validator("max_segment_um", "max_z_segment_um", mode="before")
    @classmethod
    def _segment_not_boolean(cls, value: Any, info: ValidationInfo) -> Any:
        # pydantic's lax mode would read `true` as a 1 µm segment (#106).
        return _no_boolean(str(info.field_name), value)

    @field_validator("max_segment_um", "max_z_segment_um")
    @classmethod
    def _segment_positive_finite(
        cls, value: float | None, info: ValidationInfo
    ) -> float | None:
        # As for the jog limits: an infinite segment is not "no segment".
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError(
                f"{info.field_name} must be a positive, finite number of µm, got "
                f"{value}"
            )
        # Under the floor, the landing check could not fire (m2 §11.12.8 D7).
        if value is not None and value < MIN_SEGMENT_CAP_UM:
            raise ValueError(_segment_cap_below_floor(str(info.field_name), value))
        return value

    @model_validator(mode="after")
    def _segments_only_on_a_declared_refusal(self) -> SafetySection:
        # A stand whose stop works ends a move at once: segments there only cost
        # time, so the key without the declaration is a mistake (m2 §11.12 D1).
        for key, role in _SEGMENT_KEYS:
            if getattr(self, key) is not None and role not in self.stop_refused_by:
                raise ValueError(_segment_without_refusal(key, role.value))
        return self

    @field_validator("stop_refused_by", mode="before")
    @classmethod
    def _stop_refused_by_roles_with_a_stop(cls, value: Any) -> Any:
        # Before the enum: "camera" is a role, but not one with a stop, and a
        # misspelt role is told the three roles that can be named, not all ten.
        if not isinstance(value, (list, tuple)):
            return value
        names = [getattr(entry, "value", entry) for entry in value]
        allowed = ", ".join(role.value for role in ROLES_WITH_A_STOP)
        for name in names:
            # A string first: a nested array is unhashable, and the TypeError
            # of a set lookup would escape pydantic, unnamed.
            if not isinstance(name, str) or name not in {
                role.value for role in ROLES_WITH_A_STOP
            }:
                raise ValueError(
                    f"{name!r} is not a role with a stop; stop_refused_by lists "
                    f"roles among {allowed}"
                )
        for name in names:
            if names.count(name) > 1:
                raise ValueError(f"stop_refused_by names {name!r} twice; name it once")
        return value

    @field_validator("max_autofocus_offset_jog", mode="before")
    @classmethod
    def _offset_jog_not_boolean(cls, value: Any) -> Any:
        return _no_boolean("max_autofocus_offset_jog", value)

    @field_validator("max_autofocus_offset_jog")
    @classmethod
    def _offset_jog_positive_finite(cls, value: float | None) -> float | None:
        # As for the jog limits in µm: an infinite limit is not "no guard".
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError(
                f"max_autofocus_offset_jog must be a positive, finite number in "
                f"[autofocus] offset_unit, got {value}"
            )
        return value

    @field_validator("autofocus_offset_soft_limits", mode="before")
    @classmethod
    def _offset_limits_not_boolean(cls, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            for bound in value:
                _no_boolean("each bound of autofocus_offset_soft_limits", bound)
        return value

    @field_validator("autofocus_offset_soft_limits")
    @classmethod
    def _offset_limits_ordered(
        cls, value: tuple[float, float] | None
    ) -> tuple[float, float] | None:
        if value is not None:
            _check_ordered(value, "autofocus offset")
        return value

    @field_validator("max_engage_excursion_um", mode="before")
    @classmethod
    def _engage_excursion_not_boolean(cls, value: Any) -> Any:
        return _no_boolean("max_engage_excursion_um", value)

    @field_validator("max_engage_excursion_um")
    @classmethod
    def _engage_excursion_positive_finite(cls, value: float | None) -> float | None:
        # As for the jog limits: an infinite band is not "no band".
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError(
                f"max_engage_excursion_um must be a positive, finite number of µm, "
                f"got {value}"
            )
        return value

    @field_validator("first_lock_max_rise_um", mode="before")
    @classmethod
    def _first_lock_rise_not_boolean(cls, value: Any) -> Any:
        return _no_boolean("first_lock_max_rise_um", value)

    @field_validator("first_lock_max_rise_um")
    @classmethod
    def _first_lock_rise_positive_finite(cls, value: float | None) -> float | None:
        # As for E: an infinite bound is not "no bound".
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError(
                f"first_lock_max_rise_um must be a positive, finite number of µm, "
                f"got {value}"
            )
        return value

    @model_validator(mode="after")
    def _first_lock_rise_not_above_the_excursion(self) -> SafetySection:
        # A first lock asks for a drop, so any rise is its premise failing
        # (m2 §12.11 D8): a bound looser than a seen offset's is a mistake.
        rise, excursion = self.first_lock_max_rise_um, self.max_engage_excursion_um
        if rise is not None and excursion is not None and rise > excursion:
            raise ValueError(
                f"first_lock_max_rise_um ({rise:g} µm) must not be above "
                f"max_engage_excursion_um ({excursion:g} µm): a first lock bounded "
                f"more loosely than an engage at a seen offset (m2 §12.11 D8)"
            )
        return self

    @field_validator("turret_turn_z_um", mode="before")
    @classmethod
    def _turn_z_not_boolean(cls, value: Any) -> Any:
        # pydantic's lax mode would read `true` as a height of 1 µm (#106).
        return _no_boolean("turret_turn_z_um", value)

    @field_validator("turret_turn_z_um")
    @classmethod
    def _turn_z_finite(cls, value: float | None) -> float | None:
        # An infinite height would lower Z to no place a drive can reach.
        if value is not None and not math.isfinite(value):
            raise ValueError(
                f"turret_turn_z_um must be a finite number of µm, got {value}"
            )
        return value

    @model_validator(mode="after")
    def _turn_z_reachable_and_sided(self) -> SafetySection:
        # A height outside the soft limits would refuse every lowering at the
        # stand, and one with no known side could be a rise toward the sample
        # (m2 §15.3).
        height = self.turret_turn_z_um
        if height is None:
            return self
        limits = self.z_soft_limits_um
        if limits is not None and not limits[0] <= height <= limits[1]:
            raise ValueError(
                f"turret_turn_z_um {height:g} lies outside z_soft_limits_um "
                f"[{limits[0]:g}, {limits[1]:g}]: a turn could not lower Z to it"
            )
        if self.z_away_from_sample is None:
            raise ValueError(
                "turret_turn_z_um needs [safety] z_away_from_sample: which side of "
                "the height is nearer the sample is seen at the stand, never "
                "guessed (#98)"
            )
        return self

    def turn_z_for(self, z_um: float) -> float | None:
        """The height a turn from ``z_um`` lowers Z to, or ``None`` when it moves no Z.

        The one place that says whether a turn lowers Z (m2 §15.3): the layer's
        turn and the drive's text both ask it, so the two never disagree. Z is
        lowered only when it lies nearer the sample than the height, so a turn
        never moves Z toward the sample before the turret swings (D2).

        Raises:
            ValueError: ``z_um`` is not a finite number (FM-104): a NaN compares
                false both ways and would read as "at the height".
        """
        if not math.isfinite(z_um):
            raise ValueError(
                f"Z {z_um} is not a finite number: whether a turn lowers it is unknown"
            )
        height = self.turret_turn_z_um
        if height is None:
            return None
        if self.z_away_from_sample == "decreasing":
            return height if z_um > height else None
        if self.z_away_from_sample == "increasing":
            return height if z_um < height else None
        return None

    @field_validator("max_jog_um")
    @classmethod
    def _max_jog_positive_finite(cls, value: float) -> float:
        # An infinite jog limit is refused, not read as "no jog limit" — turning
        # the jog guard off is not a profile setting.
        if not math.isfinite(value) or value <= 0:
            raise ValueError(
                f"max_jog_um must be a positive, finite number of µm, got {value}"
            )
        return value

    @field_validator("max_z_jog_um")
    @classmethod
    def _max_z_jog_positive_finite(cls, value: float | None) -> float | None:
        # As for max_jog_um: an infinite limit is not "no guard".
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError(
                f"max_z_jog_um must be a positive, finite number of µm, got {value}"
            )
        return value

    @field_validator("z_soft_limits_um")
    @classmethod
    def _z_ordered(
        cls, value: tuple[float, float] | None
    ) -> tuple[float, float] | None:
        # A reversed pair would make every move look out of range, or none.
        if value is not None:
            _check_ordered(value, "Z")
        return value

    @field_validator("xy_soft_limits_um")
    @classmethod
    def _xy_ordered(
        cls, value: tuple[tuple[float, float], tuple[float, float]] | None
    ) -> tuple[tuple[float, float], tuple[float, float]] | None:
        if value is not None:
            _check_ordered(value[0], "X")
            _check_ordered(value[1], "Y")
        return value


class CameraSection(_Section):
    """Per-objective pixel sizes at binning 1 and a magnification factor of 1.0.

    A missing objective is unknown (0.0). The factor is the core's
    (``getMagnificationFactor()``), which the layer divides by (m2 §8.10).
    """

    pixel_size_um: dict[str, float] = Field(default_factory=dict)

    @field_validator("pixel_size_um")
    @classmethod
    def _positive_finite(cls, value: dict[str, float]) -> dict[str, float]:
        for objective, size in value.items():
            if not math.isfinite(size) or size <= 0:
                raise ValueError(
                    f"pixel size for objective {objective!r} must be a positive "
                    f"number of µm, got {size}"
                )
        return value


class OffsetLaw(_Section):
    """Where an objective's autofocus locks, as a line of its offset, measured (m2 §12.14 D20).

    Under lock the plane lies at Z = ``intercept_um + um_per_unit * offset``.
    The layer seeds a first lock with the offset whose plane lies
    ``below_um`` under the Z the operator focused by eye (D21), so that the
    lock lands near the cells instead of at the floor's plane, 1200 µm lower
    at the Ti2-E's 10x (#912). The law holds only over the Z it was measured
    on (``z_range_um``), and only where it was measured: ``measured`` says
    where, for the line that names it. ``below_um`` has no default: a number
    in code would be the constant #925 forbids.

    ``probe_below_um``, when set, makes that first lock two (m2 §12.14.4 D28):
    the law's constant moved by -66 to +57 µm from plate to plate (#1047), so
    the first lock is aimed this far under Z by eye, where any of those plates
    still lands away from the sample, and Z read under it gives this place's
    constant; a second lock, from that constant, is then aimed ``below_um``
    under. Unset: one seeded lock, as before.
    """

    intercept_um: float
    um_per_unit: float
    z_range_um: tuple[float, float]
    below_um: float
    measured: str
    probe_below_um: float | None = None

    @field_validator(
        "intercept_um", "um_per_unit", "below_um", "probe_below_um", mode="before"
    )
    @classmethod
    def _numbers_not_boolean(cls, value: Any, info: ValidationInfo) -> Any:
        return _no_boolean(str(info.field_name), value)

    @field_validator("z_range_um", mode="before")
    @classmethod
    def _range_not_boolean(cls, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            for bound in value:
                _no_boolean("each bound of z_range_um", bound)
        return value

    @field_validator("intercept_um", "um_per_unit", "below_um")
    @classmethod
    def _numbers_finite(cls, value: float, info: ValidationInfo) -> float:
        # nan or inf would reach the offset device as a seed.
        if not math.isfinite(value):
            raise ValueError(f"{info.field_name} must be a finite number, got {value}")
        return value

    @field_validator("um_per_unit")
    @classmethod
    def _slope_not_zero(cls, value: float) -> float:
        # A flat law names no offset for any Z: the seed would divide by zero.
        if value == 0:
            raise ValueError(
                "um_per_unit must not be 0: it is the µm of Z per unit of offset "
                "under lock, measured"
            )
        return value

    @field_validator("z_range_um")
    @classmethod
    def _range_ordered(cls, value: tuple[float, float]) -> tuple[float, float]:
        _check_ordered(value, "z_range_um")
        return value

    @field_validator("below_um")
    @classmethod
    def _below_positive(cls, value: float) -> float:
        # 0 seeds at the eye's Z itself, and a miss of the law upward trips R
        # (m2 §12.14, Not chosen); below 0 puts the seed toward the sample.
        if value <= 0:
            raise ValueError(
                f"below_um must be above 0 µm: how far under the Z by eye the seed's "
                f"plane lies; got {value}"
            )
        return value

    @field_validator("measured")
    @classmethod
    def _measured_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError(
                "measured must say where and when the law was measured (a session, "
                "an issue); it is blank"
            )
        return value

    @field_validator("probe_below_um")
    @classmethod
    def _probe_finite(cls, value: float | None) -> float | None:
        # nan or inf would reach the offset device as the first of two seeds.
        if value is not None and not math.isfinite(value):
            raise ValueError(f"probe_below_um must be a finite number, got {value}")
        return value

    @model_validator(mode="after")
    def _probe_below_the_second_aim(self) -> OffsetLaw:
        # At or above below_um, the second lock would be a step toward the sample
        # from the first, or none (m2 §12.14.4 D28).
        probe = self.probe_below_um
        if probe is not None and probe <= self.below_um:
            raise ValueError(
                f"probe_below_um must be above below_um ({self.below_um:g} µm): the "
                f"first of two locks is aimed further from the sample than the "
                f"second; got {probe:g}"
            )
        return self


class AutofocusSection(_Section):
    """What the stand's continuous autofocus is, as far as it was measured (m2 §3.9).

    Everything defaults to *unknown*: the offset's unit (``""``, shown as
    "device units"), the lock time (``None``: 5 s, assumed and labelled), the
    µm factor per objective (none: ``focus_by_um`` refuses while locked) and
    the in-range property (none: ``is_in_range()`` is ``None``). The values
    come from a session at the stand, never from a guess.
    """

    #: What the offset's numbers are ("PFS offset steps"); "" = unknown.
    offset_unit: str = ""
    #: How long ``engage()`` and the Z interlock wait for a lock; ``None``: 5 s, assumed.
    lock_timeout_s: float | None = None
    #: Objective label -> offset change per µm of focus, measured with the
    #: autofocus locked; sign included.
    offset_per_um: dict[str, float] = Field(default_factory=dict)
    #: Objective label -> where it locks as a line of its offset: a first lock
    #: at that objective is seeded from it (m2 §12.14); none: from the floor.
    offset_law: dict[str, OffsetLaw] = Field(default_factory=dict)
    #: A property of the autofocus device that says whether its reference is
    #: in range; "" = the stand does not say.
    in_range_property: str = ""
    #: The values of that property that mean "in range"; any other is out of range.
    in_range_values: list[str] = Field(default_factory=list)
    #: Engaging drives Z to the plane the stored offset names (measured on the
    #: Ti2-E): the layer then engages only at an offset it has seen locked (m2 §12).
    engage_drives_z_to_offset: bool = False
    #: After the first locked read, ``engage()`` waits until Z has been still
    #: this long; 0: the lock is taken as read (m2 §12.2 D3).
    settle_s: float = 0.0
    #: How far apart the Z reads of that window may lie.
    settle_tolerance_um: float = 0.5

    @field_validator("lock_timeout_s", mode="before")
    @classmethod
    def _lock_timeout_not_boolean(cls, value: Any) -> Any:
        return _no_boolean("lock_timeout_s", value)

    @field_validator("lock_timeout_s")
    @classmethod
    def _lock_timeout_bounded(cls, value: float | None) -> float | None:
        # The wait holds the microscope lock: nan would never end, inf neither.
        if value is not None and not (
            math.isfinite(value) and 0 < value <= _MAX_LOCK_TIMEOUT_S
        ):
            raise ValueError(
                f"lock_timeout_s must be a finite number of seconds in (0, "
                f"{_MAX_LOCK_TIMEOUT_S:g}], got {value}"
            )
        return value

    @field_validator("offset_per_um", mode="before")
    @classmethod
    def _factors_not_boolean(cls, value: Any) -> Any:
        if isinstance(value, dict):
            for objective, factor in value.items():
                _no_boolean(f"offset_per_um for objective {objective!r}", factor)
        return value

    @field_validator("offset_per_um")
    @classmethod
    def _factors_finite_non_zero(cls, value: dict[str, float]) -> dict[str, float]:
        for objective, factor in value.items():
            # A zero factor would turn every focus_by_um into no move at all,
            # reported as done; nan or inf would reach the offset device.
            if not math.isfinite(factor) or factor == 0:
                raise ValueError(
                    f"offset_per_um for objective {objective!r} must be a finite, "
                    f"non-zero number (the offset change per µm of focus, measured "
                    f"with the autofocus locked), got {factor}"
                )
        return value

    @field_validator("settle_s", "settle_tolerance_um", mode="before")
    @classmethod
    def _settle_not_boolean(cls, value: Any, info: ValidationInfo) -> Any:
        return _no_boolean(str(info.field_name), value)

    @field_validator("settle_s")
    @classmethod
    def _settle_bounded(cls, value: float) -> float:
        # The window holds the microscope lock, as the lock wait does.
        if not (math.isfinite(value) and 0 <= value <= _MAX_SETTLE_S):
            raise ValueError(
                f"settle_s must be a finite number of seconds in [0, "
                f"{_MAX_SETTLE_S:g}], got {value}"
            )
        return value

    @field_validator("settle_tolerance_um")
    @classmethod
    def _settle_tolerance_positive_finite(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0:
            raise ValueError(
                f"settle_tolerance_um must be a positive, finite number of µm, "
                f"got {value}"
            )
        return value

    @model_validator(mode="after")
    def _settle_below_the_lock_timeout(self) -> AutofocusSection:
        # One deadline bounds the lock and the settling (m2 §12.2 D3): a window
        # as long as the wait could never end inside it.
        limit = (
            _DEFAULT_LOCK_TIMEOUT_S
            if self.lock_timeout_s is None
            else self.lock_timeout_s
        )
        if self.settle_s >= limit:
            unset = ", unset: assumed" if self.lock_timeout_s is None else ""
            raise ValueError(
                f"settle_s must be below lock_timeout_s ({limit:g} s{unset}), which "
                f"bounds the lock and the settling together; got {self.settle_s:g}"
            )
        return self

    @model_validator(mode="after")
    def _in_range_together(self) -> AutofocusSection:
        # One without the other cannot say "in range": a property with no
        # values would read every value as out of range, and the reverse
        # names nothing to read.
        has_property = bool(self.in_range_property.strip())
        if self.in_range_property and not has_property:
            raise ValueError(
                "in_range_property must name a property of the autofocus device, "
                f"or be empty; got {self.in_range_property!r}"
            )
        if has_property != bool(self.in_range_values):
            raise ValueError(
                "in_range_property and in_range_values go together: set both (the "
                "property and the values of it that mean in range), or neither"
            )
        if any(not entry.strip() for entry in self.in_range_values):
            raise ValueError(
                'in_range_values must not contain an empty value; remove the "" entry'
            )
        return self


class LightSourceSection(_Section):
    """How bright the ``light_source`` device is set (m2 §8.4)."""

    #: The light source's property that sets how bright; "" = found by hints.
    intensity_property: str = ""


class ChannelsSection(_Section):
    """Which config group holds the channels, and what a capture leaves out (m2 §8.5)."""

    #: The config group whose presets are channels; "" = chosen by its name.
    group: str = ""
    #: Device labels that ``capture()`` never records.
    exclude: list[str] = Field(default_factory=list)

    @field_validator("group")
    @classmethod
    def _group_fits_a_cfg_line(cls, value: str) -> str:
        # Written into the .cfg as a field of a comma-separated line (FM-81).
        if value and (
            "," in value
            or value != value.strip()
            or not all(" " <= c <= "~" for c in value)
        ):
            raise ValueError(
                f"group {value!r} cannot be written to a configuration file: use "
                "printable ASCII with no comma and no leading or trailing space"
            )
        return value

    @field_validator("exclude")
    @classmethod
    def _exclude_not_empty(cls, value: list[str]) -> list[str]:
        if any(not entry.strip() for entry in value):
            raise ValueError(
                'exclude entries must name a device label; remove the "" entry'
            )
        return value


class ObjectiveOffsetEntry(_Section):
    """One objective's offset from the reference objective, as a session measured it (m2 §13.3).

    Each value defaults to *not measured* (``None``), never zero, and a value
    carries the date and session it came from: an offset nobody can trace is a
    guess, and the stage will move by it (m3 §18).
    """

    #: Stage XY under this objective minus under the reference, the same feature
    #: centred in the frame, as ``XYStage.position_um()`` reads them.
    xy_offset_um: tuple[float, float] | None = None
    #: Focused Z under this objective minus under the reference, after the stand's
    #: own correction of a turn. Stored and shown; the layer applies none (m2 §13.2).
    z_offset_um: float | None = None
    #: When and in which session: "2026-11-12, session 3 (#NNN)".
    measured: str = ""

    @field_validator("xy_offset_um", mode="before")
    @classmethod
    def _xy_is_two_numbers(cls, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            if len(value) != 2:
                raise ValueError(
                    "xy_offset_um must be exactly two numbers, [x, y] in µm; got "
                    f"{len(value)}: {list(value)}"
                )
            for number in value:
                # pydantic reads `true` as 1.0 µm, a plausible offset (FM-104).
                _no_boolean("each number of xy_offset_um", number)
        return value

    @field_validator("z_offset_um", mode="before")
    @classmethod
    def _z_not_boolean(cls, value: Any) -> Any:
        return _no_boolean("z_offset_um", value)

    @field_validator("xy_offset_um")
    @classmethod
    def _xy_finite_and_bounded(
        cls, value: tuple[float, float] | None
    ) -> tuple[float, float] | None:
        if value is not None and not all(
            math.isfinite(number) and abs(number) <= MAX_XY_OFFSET_UM
            for number in value
        ):
            raise ValueError(
                f"xy_offset_um must be two finite numbers of µm, each within "
                f"±{MAX_XY_OFFSET_UM:g}: objectives differ by tens of µm, and a "
                f"larger value is a unit or sign mistake; got {list(value)}"
            )
        return value

    @field_validator("z_offset_um")
    @classmethod
    def _z_finite_and_bounded(cls, value: float | None) -> float | None:
        if value is not None and not (
            math.isfinite(value) and abs(value) <= MAX_Z_OFFSET_UM
        ):
            raise ValueError(
                f"z_offset_um must be a finite number of µm within "
                f"±{MAX_Z_OFFSET_UM:g}: objectives differ by tens of µm, and a "
                f"larger value is a unit or sign mistake; got {value}"
            )
        return value

    @model_validator(mode="after")
    def _a_value_needs_its_provenance(self) -> ObjectiveOffsetEntry:
        if (
            self.xy_offset_um is not None or self.z_offset_um is not None
        ) and not self.measured.strip():
            raise ValueError(
                "an entry that sets xy_offset_um or z_offset_um needs measured = "
                '"<date>, session N (#issue)": an offset with no date and session '
                "is a guess"
            )
        return self


class ObjectivesSection(_Section):
    """The offsets between the turret's objectives, from one reference (m2 §13).

    A plate registered with one objective is scanned with another; the same
    feature is not centred at the same stage position under both. Everything
    is *unknown* until a session at the stand has measured it: no reference,
    no offsets, and the layer then moves unshifted and says so (m3 §18).
    Measured with the magnifier lever at 1.0x (FM-103): the offsets are keyed
    by objective alone.
    """

    #: The objective every offset is measured from, by its turret label; "" = none.
    reference: str = ""
    #: Objective label -> its offset. The reference has no entry: its offset is
    #: zero by definition.
    offsets: dict[str, ObjectiveOffsetEntry] = Field(default_factory=dict)

    @field_validator("offsets")
    @classmethod
    def _offsets_are_from_a_named_reference(
        cls, value: dict[str, ObjectiveOffsetEntry], info: ValidationInfo
    ) -> dict[str, ObjectiveOffsetEntry]:
        for label in value:
            if not label.strip():
                raise ValueError(
                    "an offsets entry must name a turret label: give "
                    '[objectives.offsets."<label>"], not an empty one'
                )
        if not value:
            return value
        # A `reference` that failed is absent: its own error stands alone.
        reference = info.data.get("reference")
        if reference is None:
            return value
        if not reference.strip():
            raise ValueError(
                "offsets needs [objectives] reference: the objective every offset "
                "is measured from, by its turret label"
            )
        if reference in value:
            raise ValueError(
                f"offsets has an entry for the reference objective {reference!r}: its "
                "offset is (0, 0) by definition, and an entry would be a second, "
                "contradicting statement; remove it"
            )
        return value

    def offset(self, label: str) -> ObjectiveOffset:
        """``label``'s offset from the reference: the reference's own, an entry's, or unknown.

        It reads the profile and nothing else, and never raises: an unknown
        label, the empty position's ``""`` and every label of a profile with
        no reference give ``None`` values, never zero (m2 §13.3).
        """
        reference = self.reference if self.reference.strip() else None
        if reference is not None and label == reference:
            return ObjectiveOffset(
                objective=label,
                reference=reference,
                xy_um=(0.0, 0.0),
                z_um=0.0,
                measured="",
            )
        entry = self.offsets.get(label)
        if reference is None or entry is None:
            return ObjectiveOffset(
                objective=label, reference=reference, xy_um=None, z_um=None, measured=""
            )
        return ObjectiveOffset(
            objective=label,
            reference=reference,
            xy_um=entry.xy_offset_um,
            z_um=entry.z_offset_um,
            measured=entry.measured,
        )


class CondenserSection(_Section):
    """Which condenser position follows each objective (m2 §14.6).

    The Ti2-E's condenser module is turned by hand at every objective change
    (Ph1 for the 10x, N2 for the 40x, session 6): a turn of the objective sets
    the position named here, so no caller can forget it. Keyed by the turret's
    labels, as ``[camera] pixel_size_um`` is. The labels are not checked
    against the stand here, since a profile cannot know it: the turn checks
    them before it sends anything, and ``smc condenser list`` names the strays.
    """

    #: Objective label -> condenser label. Empty: the condenser never follows.
    for_objective: dict[str, str] = Field(default_factory=dict)
    #: When, in which session and who read it: "2026-11-24, session 6 (#620)".
    measured: str = ""

    @field_validator("for_objective")
    @classmethod
    def _no_blank_label(cls, value: dict[str, str]) -> dict[str, str]:
        for objective, position in value.items():
            if not objective.strip():
                raise ValueError(
                    "for_objective must name an objective by its turret label: "
                    'give { "<objective>" = "<position>" }, not an empty one'
                )
            if not position.strip():
                raise ValueError(
                    f"for_objective[{objective!r}] must name a condenser position "
                    "by its label, not an empty one; remove the entry to leave the "
                    "condenser where it is at that objective"
                )
        return value

    @model_validator(mode="after")
    def _a_map_needs_its_provenance(self) -> CondenserSection:
        if self.for_objective and not self.measured.strip():
            raise ValueError(
                'for_objective needs measured = "<date>, session N (#issue): who '
                'read it": a position nobody read at the stand is a guess'
            )
        return self


class FocusPlaneSection(_Section):
    """Under which objective's focus an objective's glass plane lies (m3 §29, #731).

    At the Ti2-E the operator focused the 40x by eye on a plane 47 µm above the
    cells on the glass, and the scan, its route and its NIS list were all taken
    there. Every 40x plane of cells or beads seen at that stand lay *under* the
    10x's focus, by 23 to 130 µm; the one wrong plane lay above it. Only the sign
    held at every visit, so it is all the layer is told: a scan at a key's
    objective refuses a start above the Z ``plate-walls`` ran at under the value's
    (FM-207: the difference itself is a measurement per visit, never a constant).
    Keyed by the turret's labels as ``[condenser]`` is, and the labels are not
    checked against the stand here, since a profile cannot know it: a label that
    names no objective is never matched, and ``scan`` says so in a line.
    """

    #: Objective label -> the label of the objective under whose focus its glass
    #: plane lies: a lower Z, as ZStage.position_um() reads it. Empty: no
    #: objective is checked (m3 §29).
    glass_under_focus_of: dict[str, str] = Field(default_factory=dict)
    #: When and in which sessions: "2026-12-01, session 7 (#737, F16) ...".
    measured: str = ""

    @field_validator("glass_under_focus_of")
    @classmethod
    def _no_blank_or_self_relation(cls, value: dict[str, str]) -> dict[str, str]:
        for objective, reference in value.items():
            if not objective.strip():
                raise ValueError(
                    "glass_under_focus_of must name an objective by its turret label: "
                    'give { "<objective>" = "<its reference objective>" }, not an '
                    "empty one"
                )
            if not reference.strip():
                raise ValueError(
                    f"glass_under_focus_of[{objective!r}] must name the objective "
                    "under whose focus its glass plane lies, not an empty one; "
                    f"remove the entry to leave {objective!r} unchecked"
                )
            if objective == reference:
                raise ValueError(
                    f"glass_under_focus_of[{objective!r}] names {objective!r} "
                    "itself: an objective's glass plane is checked against another "
                    "objective's focus"
                )
        return value

    @model_validator(mode="after")
    def _a_relation_needs_its_provenance(self) -> FocusPlaneSection:
        if self.glass_under_focus_of and not self.measured.strip():
            raise ValueError(
                'glass_under_focus_of needs measured = "<date>, session N (#issue)": '
                "a relation nobody saw at the stand is a guess"
            )
        return self


class HolderSection(_Section):
    """Where this stand's plate holder puts a plate: one point, an estimate (m5 §15 D2).

    A plate seated in its holder hardly moves, so the stage's XY already says roughly
    where one is on the plate before any registration. The point is the centre of a
    plate's *grid of wells*: an SBS plate's grid is centred on its footprint, so the one
    point serves every SBS plate the holder takes, and a plate turned 180° lands on
    itself. It is **never a registration**: it is read by the map to draw an estimate
    and labelled so, and it fills no slot. Only a deliberate drive acts on it:
    ``goto-well`` with a ``plate`` parameter goes to a well's centre where it puts that
    plate, and its record says so (m3 §5.5). Unset, the map says that the stand does
    not say where its plate lies, and a drive needs a registered plate.
    """

    #: Stage XY, in µm, of the centre of a plate's grid of wells, as
    #: ``XYStage.position_um()`` reads it.
    #: Read nowhere but in this module: what may be used of it is ``fixed_centre_um``.
    plate_centre_xy_um: tuple[float, float] | None = None
    #: When and in which session, as an objective's offset says it (m2 §13.3).
    measured: str = ""
    #: Whether XY counts from where the stage stands at each power-on (the Zeiss, session 3,
    #: #1038), so that a position written in a file is wrong after the next one, with nothing
    #: that says so (timelapse §4.5 D56). The operator then shows smc one well, once a plate.
    xy_restarts_at_power_on: bool = False
    #: The stage direction towards the back of the stand, and towards the operator's
    #: right, seen by the operator at the front (m5 §16 D1). The page's words read
    #: them ("A1 at the back left"), and the pair also places the wells (m3 §35): a
    #: plate's orientation is in stage terms, and when the two make a left-handed
    #: pair the stage's axes are mirrored seen from above, so the plate's rows run
    #: toward +Y (``stage_mirrored``). Neither direction is derived from the other.
    #: Both or neither, on different axes.
    back: StageDirection | None = None
    right: StageDirection | None = None
    #: Where ``back`` and ``right`` come from: a session, or an inference said as one.
    directions_measured: str = ""

    @property
    def stage_mirrored(self) -> bool | None:
        """Whether this stand's plate rows run toward +Y; ``None`` when it does not say.

        Derived from ``back`` and ``right`` (``axes_mirrored``), never written to a
        profile: a key of its own could contradict the two directions it follows
        from (m3 §35 D1).
        """
        return axes_mirrored(self.back, self.right)

    @property
    def fixed_centre_um(self) -> tuple[float, float] | None:
        """The centre written that may be used: ``None`` where XY restarts at each power-on.

        A profile that holds both keys loads: the position was right when it was written, and
        ``smc doctor`` says that it is not used (timelapse §4.5 D56).
        """
        return None if self.xy_restarts_at_power_on else self.plate_centre_xy_um

    @property
    def unused_centre_line(self) -> str:
        """What ``smc doctor`` says of a centre written on a stand whose XY restarts, or ``""``."""
        if self.plate_centre_xy_um is None or not self.xy_restarts_at_power_on:
            return ""
        return (
            "[holder] plate_centre_xy_um is not used: this stand's XY restarts at each "
            "power-on"
        )

    @field_validator("plate_centre_xy_um", mode="before")
    @classmethod
    def _centre_is_two_numbers(cls, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            if len(value) != 2:
                raise ValueError(
                    "plate_centre_xy_um must be exactly two numbers, [x, y] in µm; "
                    f"got {len(value)}: {list(value)}"
                )
            for number in value:
                # pydantic reads `true` as 1.0 µm, a plausible position (FM-104).
                _no_boolean("each number of plate_centre_xy_um", number)
        return value

    @field_validator("plate_centre_xy_um")
    @classmethod
    def _centre_finite_and_bounded(
        cls, value: tuple[float, float] | None
    ) -> tuple[float, float] | None:
        if value is not None and not all(
            math.isfinite(number) and abs(number) <= MAX_HOLDER_CENTRE_UM
            for number in value
        ):
            raise ValueError(
                f"plate_centre_xy_um must be two finite numbers of µm, each within "
                f"±{MAX_HOLDER_CENTRE_UM:g}: a stage is not longer, and a larger "
                f"value is a unit mistake; got {list(value)}"
            )
        return value

    @model_validator(mode="after")
    def _a_value_needs_its_provenance(self) -> HolderSection:
        if self.plate_centre_xy_um is not None and not self.measured.strip():
            raise ValueError(
                "plate_centre_xy_um needs measured = "
                '"<date>, session N (#issue): how it was measured": a plate '
                "position with no date and session is a guess"
            )
        return self

    @model_validator(mode="after")
    def _directions_are_a_pair_with_their_provenance(self) -> HolderSection:
        # One direction alone names two corners' words on one axis and guesses the
        # other: the page would say "A1 at the back" of a plate whose left it does
        # not know. A pair on one axis names no corner at all.
        if (self.back is None) != (self.right is None):
            raise ValueError(
                "back and right go together: set both stage directions, or neither "
                f"(got back = {self.back!r}, right = {self.right!r})"
            )
        if self.back is None or self.right is None:
            return self
        if self.back[1] == self.right[1]:
            raise ValueError(
                "back and right must be on different axes, one X and one Y; got "
                f"back = {self.back!r}, right = {self.right!r}"
            )
        if not self.directions_measured.strip():
            raise ValueError(
                "back and right need directions_measured = "
                '"<date>, session N (#issue): how it was seen": a side of the stand '
                "with no date and session is a guess"
            )
        return self


class SampleSection(_Section):
    """The synthetic plate a demo stand's camera images (m1 §8, "The demo-sample stand").

    Present only on ``profiles/demo-sample.toml``: ``Microscope.from_core``
    then replaces the demo camera's pixels with a rendering of this plate at
    the stage's position, so the plate tools can be tried without a
    microscope. Every key has a default, so ``[sample]`` alone is a 96-well
    plate centred on the stage origin with 40 cells per well on average.
    ``a1_center_xy_um`` is ``None`` for that centring, which depends on the
    plate and is worked out where the plate is built.
    """

    #: A ``useq`` plate name ending in ``-well``.
    plate: str = "96-well"
    #: Stage position of well A1's centre; ``None``: the plate centred on the origin.
    a1_center_xy_um: tuple[float, float] | None = None
    #: The plate's rotation about A1, as ``PlateSample`` takes it.
    rotation_deg: float = 0.0
    camera_rotation_deg: float = 0.0
    mirrored: bool = False
    #: The mean over the plate's columns: the first holds half of it, the last one and a half times.
    cells_per_well: int = 40
    doublet_fraction: float = 0.3
    cell_radius_um: float = 5.0
    #: Counts a cell adds to the background at its centre, at the reference exposure;
    #: negative draws it dark, as the 10x survey's detector reads cells (m5 §34 D14). Left
    #: out of the table, the renderer takes ``sample_stand.CELL_INTENSITY``, which a test
    #: may set.
    cell_intensity: float = 3000.0
    #: Dark discs the size of an embryo, this many in each well, drawn from their own random
    #: stream so that the cells do not move (timelapse §4.4 D50); 0: none, as before.
    embryos_per_well: int = 0
    embryo_radius_um: float = 350.0
    #: Counts an embryo adds at its centre: dark on the well's 3000, like ``cell_intensity``'s
    #: negative values.
    embryo_intensity: float = -2500.0
    seed: int = 0
    #: Turret label -> ``[x, y]`` µm: under that objective the camera images the
    #: sample as if the stage stood at its position minus this, so a feature is
    #: centred at its position plus this (the offsets of m2 §13.2, from an
    #: objective whose shift is zero). Empty: no objective is offset, and the
    #: camera reads no turret (m3 §20.8).
    objective_shift_um: dict[str, tuple[float, float]] = Field(default_factory=dict)
    #: The labels of a demo condenser to load, in position order (m2 §14.7);
    #: empty: none. Loaded before the roles are resolved, so it fills the
    #: condenser role.
    condenser: tuple[str, ...] = ()
    #: Well -> the Z of its cells, µm (m5 §30.13 D66): the camera renders a well's cells
    #: sharp at that Z, as two wells of one plate lie at different planes under one autofocus
    #: offset. A well not named is at 0. Empty: one flat plane at z = 0, as before.
    well_plane_um: dict[str, float] = Field(default_factory=dict)
    #: The demo's autofocus follows its offset as PFS follows the plate's bottom (m5 §30.13
    #: D67): locked, Z is ``offset / [autofocus] offset_per_um[<objective>]``. Needs a factor.
    lock_follows_offset: bool = False
    #: The sample drifts at ``[vx, vy]`` µm per second (timelapse §2.5 D10): at each frame
    #: an object of the plate is imaged at its position plus ``v * t``, ``t`` the camera's
    #: clock, as an embryo creeps on the stage between two time points. ``[0, 0]``: no drift.
    drift_um_per_s: tuple[float, float] = (0.0, 0.0)
    #: Turret label -> the Z distance from the well's plane, in µm, at which a frame under
    #: that objective is blurred by two pixels (m1 §8 D9): each finite, above 0 and at most
    #: ``MAX_DEPTH_OF_FIELD_UM``. An objective with no entry keeps the 10 µm per pixel of
    #: blur every frame had. Empty: the camera reads no turret for it. Never in
    #: ``demo-sample.toml``: ``demo-sample-rough``'s catalogue sets it (#1070).
    depth_of_field_um: dict[str, float] = Field(default_factory=dict)

    @field_validator(
        "a1_center_xy_um",
        "rotation_deg",
        "camera_rotation_deg",
        "cells_per_well",
        "doublet_fraction",
        "cell_radius_um",
        "cell_intensity",
        "embryos_per_well",
        "embryo_radius_um",
        "embryo_intensity",
        "seed",
        "drift_um_per_s",
        mode="before",
    )
    @classmethod
    def _not_boolean(cls, value: Any, info: ValidationInfo) -> Any:
        # pydantic reads `true` as 1 or 1.0, so `cells_per_well = true` would
        # load as one cell per well.
        name = str(info.field_name)
        if isinstance(value, (list, tuple)):
            for bound in value:
                _no_boolean(f"each number of {name}", bound)
            return value
        return _no_boolean(name, value)

    @field_validator("plate")
    @classmethod
    def _plate_is_a_well_plate(cls, value: str) -> str:
        # A coverslip is a registered plate too, and has no wells to scatter
        # cells over: the name must say it is a well plate before useq is asked.
        if not value.endswith("-well"):
            raise ValueError(
                f"plate must name a well plate that ends in '-well' (such as "
                f"'96-well' or '384-well'), got {value!r}"
            )
        try:
            useq.WellPlate.from_str(value)
        except ValueError as exc:
            raise ValueError(
                f"plate {value!r} is not a plate useq knows ({exc}); name one of "
                "its well plates, such as '96-well' or '384-well'"
            ) from exc
        return value

    @field_validator("a1_center_xy_um")
    @classmethod
    def _a1_finite_and_near(
        cls, value: tuple[float, float] | None
    ) -> tuple[float, float] | None:
        if value is not None and not all(
            math.isfinite(v) and abs(v) <= _MAX_SAMPLE_POSITION_UM for v in value
        ):
            raise ValueError(
                f"a1_center_xy_um must be two finite numbers within "
                f"[-{_MAX_SAMPLE_POSITION_UM:g}, {_MAX_SAMPLE_POSITION_UM:g}] µm "
                f"(a stage position), got {list(value)}"
            )
        return value

    @field_validator("rotation_deg")
    @classmethod
    def _rotation_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and -45.0 <= value <= 45.0):
            raise ValueError(
                f"rotation_deg must be a finite number of degrees in [-45, 45], "
                f"got {value}"
            )
        return value

    @field_validator("camera_rotation_deg")
    @classmethod
    def _camera_rotation_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and -180.0 <= value <= 180.0):
            raise ValueError(
                f"camera_rotation_deg must be a finite number of degrees in "
                f"[-180, 180], got {value}"
            )
        return value

    @field_validator("cells_per_well")
    @classmethod
    def _cells_fit_the_plate(cls, value: int, info: ValidationInfo) -> int:
        if not 0 <= value <= _MAX_CELLS_PER_WELL:
            raise ValueError(
                f"cells_per_well must be a whole number in [0, "
                f"{_MAX_CELLS_PER_WELL}], got {value}"
            )
        # Fields validate in order: a plate that failed is absent, and its own
        # error then stands alone.
        plate = info.data.get("plate")
        if plate is not None:
            wells = useq.WellPlate.from_str(plate)
            total = value * wells.rows * wells.columns
            if total > MAX_SAMPLE_CELLS:
                allowed = MAX_SAMPLE_CELLS // (wells.rows * wells.columns)
                raise ValueError(
                    f"cells_per_well {value} on a {plate} plate "
                    f"({wells.rows * wells.columns} wells) scatters {total} cells, "
                    f"above the {MAX_SAMPLE_CELLS} a frame can render quickly; "
                    f"use at most {allowed}, or a plate with fewer wells"
                )
        return value

    @field_validator("doublet_fraction")
    @classmethod
    def _doublet_fraction_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and 0.0 <= value <= 1.0):
            raise ValueError(
                f"doublet_fraction must be a fraction in [0, 1], got {value}"
            )
        return value

    @field_validator("cell_radius_um")
    @classmethod
    def _cell_radius_bounded(cls, value: float) -> float:
        if not (
            math.isfinite(value) and _MIN_CELL_RADIUS_UM <= value <= _MAX_CELL_RADIUS_UM
        ):
            raise ValueError(
                f"cell_radius_um must be a finite number of µm in "
                f"[{_MIN_CELL_RADIUS_UM:g}, {_MAX_CELL_RADIUS_UM:g}], got {value}"
            )
        return value

    @field_validator("cell_intensity")
    @classmethod
    def _cell_intensity_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and abs(value) <= _MAX_CELL_INTENSITY):
            raise ValueError(
                f"cell_intensity must be a finite number of counts with an absolute "
                f"value of at most {_MAX_CELL_INTENSITY:g}, got {value}"
            )
        return value

    @field_validator("embryos_per_well")
    @classmethod
    def _embryos_bounded(cls, value: int) -> int:
        if not 0 <= value <= _MAX_EMBRYOS_PER_WELL:
            raise ValueError(
                f"embryos_per_well must be a whole number in [0, "
                f"{_MAX_EMBRYOS_PER_WELL}], got {value}"
            )
        return value

    @field_validator("embryo_radius_um")
    @classmethod
    def _embryo_radius_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and 0.0 < value <= _MAX_EMBRYO_RADIUS_UM):
            raise ValueError(
                f"embryo_radius_um must be a finite number of µm above 0 and at most "
                f"{_MAX_EMBRYO_RADIUS_UM:g}, got {value}"
            )
        return value

    @field_validator("embryo_intensity")
    @classmethod
    def _embryo_intensity_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and abs(value) <= _MAX_CELL_INTENSITY):
            raise ValueError(
                f"embryo_intensity must be a finite number of counts with an absolute "
                f"value of at most {_MAX_CELL_INTENSITY:g}, got {value}"
            )
        return value

    @field_validator("seed")
    @classmethod
    def _seed_not_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError(
                f"seed must be zero or a positive whole number, got {value}"
            )
        return value

    @field_validator("objective_shift_um", mode="before")
    @classmethod
    def _shifts_are_two_numbers(cls, value: Any) -> Any:
        # Anything that is not a table is left to pydantic, which names the type.
        if not isinstance(value, dict):
            return value
        for label, shift in value.items():
            what = f"objective_shift_um[{label!r}]"
            if isinstance(shift, (list, tuple)):
                if len(shift) != 2:
                    raise ValueError(
                        f"{what} must be exactly two numbers, [x, y] in µm; got "
                        f"{len(shift)}: {list(shift)}"
                    )
                for number in shift:
                    # pydantic reads `true` as 1.0 µm, a plausible shift (FM-104).
                    _no_boolean(f"each number of {what}", number)
        return value

    @field_validator("objective_shift_um")
    @classmethod
    def _shifts_are_finite_and_bounded(
        cls, value: dict[str, tuple[float, float]]
    ) -> dict[str, tuple[float, float]]:
        # A label that is not on the turret is not checked: the profile cannot
        # know the turret's labels, and such an entry has no effect.
        for label, shift in value.items():
            if not label.strip():
                raise ValueError(
                    "objective_shift_um must name a turret label: give "
                    '{ "<label>" = [x, y] }, not an empty one'
                )
            if not all(
                math.isfinite(number) and abs(number) <= MAX_XY_OFFSET_UM
                for number in shift
            ):
                raise ValueError(
                    f"objective_shift_um[{label!r}] must be two finite numbers of "
                    f"µm, each within ±{MAX_XY_OFFSET_UM:g} (the bound of the "
                    f"profile's offsets); got {list(shift)}"
                )
        return value

    @field_validator("condenser")
    @classmethod
    def _condenser_labels_are_distinct(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        # Micro-Manager defines a state label once: a second "2-Ph1" would make
        # two positions answer to one name, and a blank one a position no
        # profile can name.
        seen: set[str] = set()
        for label in value:
            if not label.strip():
                raise ValueError(
                    "condenser must list the demo condenser's labels, none of them "
                    f"empty; got {list(value)}"
                )
            if label in seen:
                raise ValueError(
                    f"condenser lists {label!r} twice: each position needs a label "
                    "of its own"
                )
            seen.add(label)
        return value

    @field_validator("well_plane_um", mode="before")
    @classmethod
    def _planes_are_numbers(cls, value: Any) -> Any:
        # Anything that is not a table is left to pydantic, which names the type. pydantic
        # reads `true` as 1.0 µm, a plausible plane (FM-104), and a text as a number.
        if not isinstance(value, dict):
            return value
        for well, plane in value.items():
            what = f"well_plane_um[{well!r}]"
            _no_boolean(what, plane)
            if not isinstance(plane, (int, float)):
                raise ValueError(
                    f"{what} must be a number of µm, the Z of the well's cells; got "
                    f"{plane!r}"
                )
        return value

    @field_validator("well_plane_um")
    @classmethod
    def _planes_are_wells_of_the_plate(
        cls, value: dict[str, float], info: ValidationInfo
    ) -> dict[str, float]:
        # The keys as a person types them (`b3`, `B03`), each a well of the sample's plate:
        # a well the plate lacks would never be rendered, and the key would read as applied.
        # A plate that failed is absent, and then its own error stands alone.
        from smc.plugins.slots import normalise_well

        plate = info.data.get("plate")
        names: set[str] = set()
        if plate is not None:
            plan = useq.WellPlatePlan(plate=plate, a1_center_xy=(0.0, 0.0))
            names = {str(name) for row in plan.all_well_names for name in row}
        planes: dict[str, float] = {}
        for well, plane in value.items():
            name = normalise_well(well)
            if plate is not None and name not in names:
                raise ValueError(
                    f"well_plane_um names {well!r}, which is not a well of the {plate} "
                    "plate: name wells such as B3"
                )
            if name in planes:
                raise ValueError(f"well_plane_um names {name} twice")
            if not (math.isfinite(plane) and abs(plane) <= MAX_WELL_PLANE_UM):
                raise ValueError(
                    f"well_plane_um[{well!r}] must be a finite number of µm within "
                    f"±{MAX_WELL_PLANE_UM:g}, got {plane}"
                )
            planes[name] = float(plane)
        return planes

    @field_validator("depth_of_field_um", mode="before")
    @classmethod
    def _depths_are_numbers(cls, value: Any) -> Any:
        # Anything that is not a table is left to pydantic, which names the type. pydantic
        # reads `true` as 1.0 µm, a plausible depth (FM-104), and a text as a number.
        if not isinstance(value, dict):
            return value
        for label, depth in value.items():
            what = f"depth_of_field_um[{label!r}]"
            _no_boolean(what, depth)
            if not isinstance(depth, (int, float)):
                raise ValueError(
                    f"{what} must be a number of µm, the Z distance at which a frame "
                    f"is blurred by two pixels; got {depth!r}"
                )
        return value

    @field_validator("depth_of_field_um")
    @classmethod
    def _depths_are_finite_and_bounded(
        cls, value: dict[str, float]
    ) -> dict[str, float]:
        # A label that is not on the turret is not checked: the profile cannot know
        # the turret's labels, and such an entry has no effect (as objective_shift_um).
        for label, depth in value.items():
            if not label.strip():
                raise ValueError(
                    "depth_of_field_um must name a turret label: give "
                    '{ "<label>" = <µm> }, not an empty one'
                )
            if not (math.isfinite(depth) and 0.0 < depth <= MAX_DEPTH_OF_FIELD_UM):
                raise ValueError(
                    f"depth_of_field_um[{label!r}] must be a finite number of µm "
                    f"above 0 and at most {MAX_DEPTH_OF_FIELD_UM:g}, got {depth}"
                )
        return {label: float(depth) for label, depth in value.items()}

    @field_validator("drift_um_per_s")
    @classmethod
    def _drift_bounded(cls, value: tuple[float, float]) -> tuple[float, float]:
        if not all(
            math.isfinite(v) and abs(v) <= MAX_SAMPLE_DRIFT_UM_PER_S for v in value
        ):
            raise ValueError(
                f"drift_um_per_s must be two finite numbers of µm per second, each "
                f"within ±{MAX_SAMPLE_DRIFT_UM_PER_S:g}; got {list(value)}"
            )
        return value


class FakeMtbSection(_Section):
    """The Zeiss's Python devices over ``FakeMTB``: the stand a profile's ``.cfg`` loads (m1 §8, "The Zeiss-like demo stand", #867).

    Present only on ``profiles/demo-zeiss.toml``: ``Microscope.open`` then
    serves the ``.cfg``'s ``#py`` devices (``MTBFocus``, ``MTBDefiniteFocus``,
    ``MTBColibri``...) with a ``FakeMTB`` instead of Zeiss's MTB, so that a tool
    meets a one-shot autofocus and a light source chosen by wavelength with no
    Zeiss software. The code does not reach MTB for it, so it is refused
    beside a profile that names a stand's MTB (see ``Profile.fake_mtb``).
    """

    #: Where the fake's focus axis starts, in µm; ``FakeMTB``'s own start by
    #: default (m4 §9.1). ``demo-zeiss`` sets 0, the plane of its sample.
    focus_um: float = 1000.0

    @field_validator("focus_um", mode="before")
    @classmethod
    def _focus_not_boolean(cls, value: Any) -> Any:
        # pydantic reads `true` as 1.0, a plausible start (#106, FM-104).
        return _no_boolean("focus_um", value)

    @field_validator("focus_um")
    @classmethod
    def _focus_within_the_fakes_travel(cls, value: float) -> float:
        low, high = FAKE_MTB_FOCUS_RANGE_UM
        if not (math.isfinite(value) and low <= value <= high):
            raise ValueError(
                f"focus_um must be a finite number of µm within the fake's focus "
                f"travel [{low:g}, {high:g}], got {value}"
            )
        return value


class ReplaySurveySection(_Section):
    """A survey a replay stand serves frames from: a probe's folder of frames and its ``index.json`` (m1 §8, "A survey as a source of frames", #865).

    A survey is not a run document: its frames carry a position and a file and no
    camera, so the camera is written here, as the profile's own numbers, with
    ``measured`` saying when and how they were got (as ``[holder] measured`` does).
    ``camera_rotation_deg`` and ``mirrored`` follow ``camera-calibration``'s
    convention (m3 §3.1): ``M = pixel_size_um * R(rotation) * diag(-1 if mirrored
    else 1, -1)``. The numbers are estimates until a stand's own calibration
    replaces them, and the replay says so.
    """

    #: The probe's ``index.json``, as typed: a relative one follows the profile
    #: file (``Profile.replay_surveys``). A file, never a folder.
    index: str
    #: The label of the survey's frames, as ``B4``: normalised as a person types a
    #: well, never blank.
    well: str
    #: In ``(0, 100]`` µm per pixel. A survey's frames carry no camera, so this
    #: is the profile's; the replay serves it as the camera's.
    pixel_size_um: float
    #: In ``[-180, 180]``: ``camera-calibration``'s ``rotation_deg``.
    camera_rotation_deg: float = 0.0
    mirrored: bool = False
    #: Required, on one line: when and how the three numbers above were got, an
    #: estimate said to be one.
    measured: str

    @field_validator("pixel_size_um", "camera_rotation_deg", mode="before")
    @classmethod
    def _not_boolean(cls, value: Any, info: ValidationInfo) -> Any:
        # pydantic reads `true` as 1.0: `pixel_size_um = true` would load as 1 µm.
        return _no_boolean(str(info.field_name), value)

    @field_validator("mirrored", mode="before")
    @classmethod
    def _mirrored_is_a_boolean(cls, value: Any) -> Any:
        # pydantic reads 1 and "true" as a boolean: a camera that is mirrored or
        # not is a TOML `true` or `false`, and a number here is a typo.
        if not isinstance(value, bool):
            raise ValueError(
                f"mirrored must be true or false, got {value!r}: it says whether "
                "the camera image is mirrored (camera-calibration's convention)"
            )
        return value

    @field_validator("index", "well")
    @classmethod
    def _not_blank(cls, value: str, info: ValidationInfo) -> str:
        if not value.strip():
            what = (
                "the probe's index.json, a path that follows this file when it is "
                "relative"
                if info.field_name == "index"
                else 'the well its frames are of, such as "B4"'
            )
            raise ValueError(f"{info.field_name} is blank: name {what}")
        return value

    @field_validator("well")
    @classmethod
    def _well_as_a_person_types_it(cls, value: str) -> str:
        # `b4`, `B 4` and `B04` are B4, as every well the layer names. The
        # profile is pure data and cannot import the plugins at module level, so
        # the rule of the plate slot is imported here, where a survey is read.
        from smc.plugins.slots import normalise_well

        return normalise_well(value)

    @field_validator("pixel_size_um")
    @classmethod
    def _pixel_size_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and 0.0 < value <= _MAX_SURVEY_PIXEL_SIZE_UM):
            raise ValueError(
                f"pixel_size_um must be a finite number of µm per pixel in (0, "
                f"{_MAX_SURVEY_PIXEL_SIZE_UM:g}], got {value}"
            )
        return value

    @field_validator("camera_rotation_deg")
    @classmethod
    def _rotation_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and -180.0 <= value <= 180.0):
            raise ValueError(
                f"camera_rotation_deg must be a finite number of degrees in "
                f"[-180, 180], got {value}"
            )
        return value

    @field_validator("measured")
    @classmethod
    def _measured_is_one_line(cls, value: str) -> str:
        if not value.strip():
            raise ValueError(
                "measured must say when and how pixel_size_um, camera_rotation_deg "
                "and mirrored were got (a session, an issue, an estimate said to "
                "be one); it is blank"
            )
        if "\n" in value or "\r" in value:
            raise ValueError(
                "measured must be one line: the replay prints it in a line of its own"
            )
        return value


class ReplaySection(_Section):
    """The recordings a replay stand serves frames from: run documents and surveys (m1 §8, "The replay stand" and "A survey as a source of frames").

    Present only on a replay profile (``profiles/replay-2026-12-01.toml``,
    ``profiles/replay-zeiss-2026-12-10.toml``): ``Microscope.from_core`` then
    replaces the demo camera's pixels with the frames of the scans these run
    documents hold and of the surveys it names, at the stage positions they were
    taken at. The paths are checked when the stand opens, not when the profile
    loads, so that a replay profile in ``profiles/`` loads (and is listed) on a
    machine that does not hold the recording.
    """

    #: Run documents whose ``scan`` frames are replayed, as typed; a relative
    #: one follows the profile file (``Profile.replay_runs``). With no survey,
    #: at least one.
    runs: tuple[str, ...] = ()
    #: ``[[replay.surveys]]``: folders of frames a probe took, each with its
    #: ``index.json`` and the camera typed beside it. With no run, at least one.
    surveys: tuple[ReplaySurveySection, ...] = ()
    #: In ``(0, 100]``: a position this close to a recorded frame's gets that
    #: frame as recorded. The default is three times the largest distance from
    #: a frame's readback to its target that was measured (0.33 µm).
    match_um: float = 1.0
    #: Stage Z of the recording that the demo's Z calls 0 (the demo's Z reaches
    #: ±300 µm only); finite, ``|v| <= 1e6``. ``None``: the median recorded Z.
    z_origin_um: float | None = None
    #: In ``[0, 1000]``: this close to a frame's recorded Z the frame is served
    #: sharp; beyond it, blurred by the synthetic sample's rule (assumed).
    z_tolerance_um: float = 10.0

    @field_validator("match_um", "z_origin_um", "z_tolerance_um", mode="before")
    @classmethod
    def _not_boolean(cls, value: Any, info: ValidationInfo) -> Any:
        # pydantic reads `true` as 1.0: `match_um = true` would load as 1 µm.
        return _no_boolean(str(info.field_name), value)

    @field_validator("runs")
    @classmethod
    def _runs_are_named(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for position, entry in enumerate(value):
            if not entry.strip():
                raise ValueError(
                    f"runs[{position}] is empty: name a run document, a path "
                    "that follows this file when it is relative"
                )
        return value

    @model_validator(mode="after")
    def _a_recording_is_named(self) -> ReplaySection:
        # `runs` is no longer required (a survey is a recording too), so the rule
        # that a replay has something to replay is the section's: one message that
        # names both keys, whichever the operator meant to write.
        if not self.runs and not self.surveys:
            raise ValueError(
                "a replay needs a recording: runs = [...] names run documents "
                '(such as runs = ["../local/scans/run.json"]), and '
                "[[replay.surveys]] names a probe's index.json; give at least one "
                "of them"
            )
        return self

    @field_validator("match_um")
    @classmethod
    def _match_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and 0.0 < value <= _MAX_REPLAY_MATCH_UM):
            raise ValueError(
                f"match_um must be a finite number of µm in (0, "
                f"{_MAX_REPLAY_MATCH_UM:g}], got {value}"
            )
        return value

    @field_validator("z_tolerance_um")
    @classmethod
    def _z_tolerance_bounded(cls, value: float) -> float:
        if not (math.isfinite(value) and 0.0 <= value <= _MAX_REPLAY_Z_TOLERANCE_UM):
            raise ValueError(
                f"z_tolerance_um must be a finite number of µm in [0, "
                f"{_MAX_REPLAY_Z_TOLERANCE_UM:g}], got {value}"
            )
        return value

    @field_validator("z_origin_um")
    @classmethod
    def _z_origin_bounded(cls, value: float | None) -> float | None:
        if value is not None and not (
            math.isfinite(value) and abs(value) <= _MAX_REPLAY_Z_ORIGIN_UM
        ):
            raise ValueError(
                f"z_origin_um must be a finite stage Z within "
                f"[-{_MAX_REPLAY_Z_ORIGIN_UM:g}, {_MAX_REPLAY_Z_ORIGIN_UM:g}] µm, "
                f"got {value}; omit it for the median recorded Z"
            )
        return value


class RoughSection(_Section):
    """A real stand's misbehaviours that have a fake, on at once (m1 §8, "The rough demo-sample stand", #1066, and "The rough demo-zeiss stand", #1069).

    Present only on the rough stands' profiles. ``like = "nikon-ti2"``
    (``profiles/demo-sample-rough.toml``): ``Microscope.open`` builds the demo's
    copy over ``FakeCore`` with the catalogue's misbehaviours switched on, in
    place of the demo adapters. ``like = "zeiss-observer7"``
    (``profiles/demo-zeiss-rough.toml``): the Zeiss-like demo stand, the ``.cfg``'s
    Python devices over a ``FakeMTB`` that a counted open makes misbehave, and two
    of the catalogue's entries are keys of the file (``[holder]``, ``[sample]``)
    that ``off`` cannot name. Which entries a catalogue holds, and where each was
    measured, is ``smc.testing.rough_stand``'s: this pure module cannot import it,
    so a name in ``off`` is checked when the stand opens, not when the profile
    loads. The Zeiss's catalogue has no plates: ``plate`` above 1 is refused at
    open.
    """

    #: The catalogue: the real stand whose measured misbehaviours are switched on,
    #: by the name of its microscope (the key ``scripts/dev/rehearse.py`` finds a
    #: rough stand by, #1071).
    like: Literal["nikon-ti2", "zeiss-observer7"]
    #: Entries of the catalogue left off, by name; each name at most once.
    off: tuple[str, ...] = ()
    #: Which of the catalogue's plates is on the stage, counted from 1 (m1 §8 D11): the
    #: offset law's constant is the kept one moved by that plate's shift, as it moved
    #: from plate to plate at the Ti2-E (#1047). A whole number (a boolean refused); one
    #: above the catalogue's plates is refused when the stand opens, with the plates listed,
    #: since this pure module cannot import the catalogue. The plate is per open: two
    #: plates are two opens.
    plate: int = 1

    @field_validator("plate", mode="before")
    @classmethod
    def _plate_is_not_boolean(cls, value: Any) -> Any:
        # pydantic reads `true` as 1: a plate that is "true" would load as the first.
        return _no_boolean("plate", value)

    @field_validator("plate")
    @classmethod
    def _plate_counts_from_one(cls, value: int) -> int:
        if value < 1:
            raise ValueError(
                f"plate counts from 1 (the catalogue's first plate), got {value}"
            )
        return value

    @field_validator("off")
    @classmethod
    def _off_names_each_entry_once(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        seen: set[str] = set()
        for name in value:
            if name in seen:
                raise ValueError(
                    f"off names {name!r} twice: name each entry once, or remove "
                    "the second"
                )
            seen.add(name)
        return value


def check_pairs(items: Sequence[str]) -> None:
    """Refuse ``items`` unless each is a ``key=value`` pair with a key of its own.

    The shape ``smc run --param`` takes, checked in one place for ``[suggest]``
    and for a preset's ``params`` (m5 §10.1), so that what a stand suggests and
    what an operator saves are refused with the same words. The key is the text
    before the first ``=``: a value may hold more, and may be empty. Whether
    the plugin has that key, and whether the value suits it, is the run's
    business (``parse_params``), not this pure module's.

    Raises:
        ValueError: An item has no ``=``, an empty key or a key with a blank,
            or two items give the same key.
    """
    seen: set[str] = set()
    for item in items:
        key, separator, _ = item.partition("=")
        if not separator or not key or any(c.isspace() for c in key):
            raise ValueError(
                "each item of params is key=value, as smc run --param takes "
                f"it; got '{item}'"
            )
        if key in seen:
            raise ValueError(f"'{key}' given twice")
        seen.add(key)


class SuggestSection(_Section):
    """What this stand suggests for one plugin's run: its ``--param`` pairs and why (m5 §8.1).

    One ``[suggest.<plugin>]`` table per plugin. The pairs are written as
    ``smc run --param`` takes them, so the suggestion *is* the command's call
    and the page runs exactly what it shows. This pure module imports no
    plugin: it checks the pairs' shape only, and the page checks that the
    plugin exists and takes those keys (m5 §8.3).
    """

    params: tuple[str, ...]
    #: One line, because the page prints it on one line beside the values.
    why: str

    @field_validator("params")
    @classmethod
    def _params_are_pairs_with_distinct_keys(
        cls, value: tuple[str, ...]
    ) -> tuple[str, ...]:
        if not value:
            raise ValueError(
                "params needs at least one key=value item, as smc run --param takes it"
            )
        check_pairs(value)
        return value

    @field_validator("why")
    @classmethod
    def _why_is_one_line(cls, value: str) -> str:
        if not value.strip() or "\n" in value or "\r" in value:
            raise ValueError(
                "why is one line that the page shows; give a non-empty text "
                "without a newline"
            )
        return value


class KeptSection(_Section):
    """How long, and how far, a measurement of the stand kept on its PC holds (m3 §30.3).

    ADR-0012 keeps a measurement of the stand (a camera calibration now) on the
    stand's PC and reuses it by default, refused past an age and when a check on
    the plate finds the camera turned or its pixel size changed more than these.
    The names carry their kind, so a later kind adds its own fields. The defaults
    are **assumed**, not measured at a stand: 14 days because the 10x drifted
    0.13 degrees in a week (#737) and a weekly visit is the stand's rhythm; 0.5
    degrees and 1.5 % from the check's prototype on the demo (m3 §30.1). A session
    at the stand that measures the check fills ``measured`` (#773).
    """

    #: A kept camera calibration older than this is refused (assumed, #737).
    camera_calibration_max_age_days: float = Field(default=14.0, gt=0.0, le=365.0)
    #: The check refuses a camera turned more than this since the kept calibration
    #: (assumed: a 0.9 degree turn read 0.9 to 1.1, an upright camera under 0.2 on
    #: the demo, m3 §30.1).
    camera_calibration_max_turn_deg: float = Field(default=0.5, gt=0.0, le=10.0)
    #: ... or a pixel size changed more than this share (assumed: a sparse field
    #: reads +-0.5 %, a change of objective or magnifier 50 % or more, m3 §30.1).
    camera_calibration_max_scale_pct: float = Field(default=1.5, gt=0.0, le=50.0)
    #: When and in which session the limits were measured at the stand; empty while
    #: they are assumed.
    measured: str = ""


class RecipeSection(_Section):
    """The objectives the recipe from the plate to the NIS list turns to on this stand (m5 §28.2 D5, §28.12).

    Three roles (m5 §28.12 D26): the operator's focus and lock, the map and the map's
    calibration are ``map_objective``'s; the scan is ``scan_objective``'s; the walls are
    the **registration objective**'s, which the recipe chooses at the stand (the lowest
    magnification with a usable kept camera calibration, D27) unless
    ``register_objective`` names it: that key is the override. A profile written before
    version 5 names ``register_objective`` and ``scan_objective`` and no
    ``map_objective``: its map objective is its ``register_objective`` (``map_label``),
    and the recipe runs as version 4 did (D29).

    They are the stand's, so they are its profile's, by the turret's labels as
    ``[condenser]`` keys them; the labels are not checked against the stand here, since
    a profile cannot know it: the recipe's first step checks them against the turret.
    The scan objective goes with a map objective (or the override that stands for one):
    a recipe with nothing to scan at, or nothing to map at, is no recipe; and the scan
    objective is neither of the two others, or the recipe would turn to the objective it
    is already at. ``register_objective`` equal to ``map_objective`` is allowed: an
    expert's way to keep version 4's registration.
    """

    register_objective: str | None = None
    map_objective: str | None = None
    scan_objective: str | None = None
    #: Whether the recipe measures the plate's shift between the map and the scan objectives
    #: (``objective-shift``, m3 §34 D9); ``false`` skips the step, and the list then says it
    #: is not corrected for the shift. The explicit skip of a stand where the walls cannot
    #: be imaged at the scan objective.
    measure_objective_shift: bool = True
    #: The recipe the operator's tool offers first on this stand, by ``Recipe.name`` (timelapse
    #: D2, D34): ``None`` is ``plate-to-nis``. Not checked against the recipes here, since the
    #: hardware layer imports no recipe: the tool's page checks it where they are known, and
    #: says a name it does not know once, then offers the first. An older smc refuses this key
    #: as it refuses any it does not know (FM-107): a profile that carries it needs the smc that
    #: reads it.
    default: str | None = None

    @property
    def map_label(self) -> str | None:
        """``map_objective``, else ``register_objective`` (m5 §28.12 D29): a profile before version 5 maps where it registers."""
        return (
            self.map_objective
            if self.map_objective is not None
            else (self.register_objective)
        )

    @model_validator(mode="after")
    def _named_together_and_distinct(self) -> RecipeSection:
        for key in ("register_objective", "map_objective", "scan_objective"):
            value = getattr(self, key)
            if value is not None and not value.strip():
                raise ValueError(
                    f"{key} must name an objective by its turret label, not a blank one"
                )
        mapped = self.map_label is not None
        if mapped != (self.scan_objective is not None):
            raise ValueError(
                "scan_objective goes with map_objective (or register_objective): name "
                "the objective the recipe maps at and the one it scans at, or neither "
                f"(got register_objective = {self.register_objective!r}, "
                f"map_objective = {self.map_objective!r}, "
                f"scan_objective = {self.scan_objective!r})"
            )
        for key in ("map_objective", "register_objective"):
            value = getattr(self, key)
            if value is not None and value == self.scan_objective:
                raise ValueError(
                    f"{key} and scan_objective are both {value!r}: the recipe maps "
                    "and registers at one objective and scans at another"
                )
        return self


class Profile(_Section):
    """One instrument's stand-specific facts, validated.

    ``source`` is where the profile was loaded from (``None`` for
    :meth:`demo`); it is set by :meth:`load` and never serialised, so a
    dumped profile is independent of where the file lived.
    """

    microscope: MicroscopeSection
    micromanager: MicroManagerSection = Field(default_factory=MicroManagerSection)
    #: The MTB a Zeiss stand's PC runs (m4 §5); empty on every other stand.
    zeiss: ZeissSection = Field(default_factory=ZeissSection)
    roles: RolesSection = Field(default_factory=RolesSection)
    safety: SafetySection = Field(default_factory=SafetySection)
    camera: CameraSection = Field(default_factory=CameraSection)
    autofocus: AutofocusSection = Field(default_factory=AutofocusSection)
    light_source: LightSourceSection = Field(default_factory=LightSourceSection)
    channels: ChannelsSection = Field(default_factory=ChannelsSection)
    objectives: ObjectivesSection = Field(default_factory=ObjectivesSection)
    #: Which condenser position follows each objective (m2 §14.6).
    condenser: CondenserSection = Field(default_factory=CondenserSection)
    #: Under which objective's focus an objective's glass plane lies (m3 §29).
    focus_plane: FocusPlaneSection = Field(default_factory=FocusPlaneSection)
    #: Where the plate holder puts a plate, an estimate the map draws (m5 §15 D2).
    holder: HolderSection = Field(default_factory=HolderSection)
    #: How long, and how far, a kept measurement of the stand holds (m3 §30.3).
    kept: KeptSection = Field(default_factory=KeptSection)
    #: The objectives the recipe from the plate to the NIS list turns to (m5 §28.2 D5).
    recipe: RecipeSection = Field(default_factory=RecipeSection)
    quirks: dict[str, Any] = Field(default_factory=dict)
    #: ``None`` on every stand but the Zeiss-like demo one (m1 §8, "The Zeiss-like
    #: demo stand"). After ``micromanager`` and ``zeiss``, which
    #: ``_fake_mtb_only_over_the_cfgs_devices`` reads, and before ``sample``, which
    #: ``_sample_only_on_the_demo`` reads it beside.
    fake_mtb: FakeMtbSection | None = None
    #: ``None`` on every stand but the demo-sample one. After ``micromanager``:
    #: ``_sample_only_on_the_demo`` reads it from ``info.data``.
    sample: SampleSection | None = None
    #: ``None`` on every stand but a replay one (m1 §8, "The replay stand"). After
    #: ``micromanager`` and ``sample``: ``_replay_only_on_the_demo`` reads both.
    replay: ReplaySection | None = None
    #: ``None`` on every stand but the rough demo-sample one (m1 §8, "The rough
    #: demo-sample stand"). After ``micromanager``, ``fake_mtb``, ``sample`` and
    #: ``replay``: ``_rough_only_on_the_sample_stand`` reads all four.
    rough: RoughSection | None = None
    #: Per plugin name; allowed on every stand, since what a real stand
    #: suggests is the owner's call after a session there (m5 §8.1).
    suggest: dict[str, SuggestSection] = Field(default_factory=dict)
    source: Path | None = Field(default=None, exclude=True)

    @field_validator("autofocus")
    @classmethod
    def _offset_law_agrees_with_the_direction_and_the_factors(
        cls, value: AutofocusSection, info: ValidationInfo
    ) -> AutofocusSection:
        # The seed is rounded down and lies under the eye's Z only if a lower
        # offset names a plane away from the sample (m2 §12.14 D20, D12's rule
        # for the factor). A field validator, as `_sample_only_on_the_demo`: the
        # error is located at `autofocus`, and a `safety` that failed is absent.
        safety = info.data.get("safety")
        direction = None if safety is None else safety.z_away_from_sample
        for objective, law in value.offset_law.items():
            slope = law.um_per_unit
            where = f"offset_law for objective {objective!r}"
            if direction is not None and (slope > 0) != (direction == "decreasing"):
                larger = "larger" if slope > 0 else "smaller"
                raise ValueError(
                    f"{where} has um_per_unit {slope:g}: a larger offset gives a "
                    f'{larger} Z, and [safety] z_away_from_sample is "{direction}", so '
                    f"a lower offset would name a plane toward the sample (m2 §12.14 "
                    f"D20); one of the two is wrong for this stand"
                )
            factor = value.offset_per_um.get(objective)
            if factor is not None and (factor > 0) != (slope > 0):
                raise ValueError(
                    f"{where} has um_per_unit {slope:g}, and [autofocus.offset_per_um] "
                    f"for the same objective is {factor:g}: their signs disagree, so "
                    f"one of the two is wrong for this stand (m2 §12.14 D20)"
                )
        return value

    @field_validator("fake_mtb")
    @classmethod
    def _fake_mtb_only_over_the_cfgs_devices(
        cls, value: FakeMtbSection | None, info: ValidationInfo
    ) -> FakeMtbSection | None:
        # The fake serves the Python devices a `.cfg` loads, so the demo
        # configuration (which has none) leaves it nothing to serve; and a profile
        # that names a stand's MTB would show the fake as that stand. A field
        # validator, as `_sample_only_on_the_demo`: the error is located at
        # `fake_mtb`, and a `micromanager` or a `zeiss` that failed is absent, so
        # that its own error stands alone.
        if value is None:
            return value
        micromanager = info.data.get("micromanager")
        if micromanager is not None and micromanager.config == "":
            raise ValueError(
                "[fake_mtb] serves the .cfg's Python devices, and the demo "
                "configuration has none: set micromanager.config to a .cfg that "
                "loads them, or remove [fake_mtb]"
            )
        zeiss = info.data.get("zeiss")
        if zeiss is not None:
            named = [
                key
                for key, entry in (
                    ("mtb_api_dll", zeiss.mtb_api_dll),
                    ("mtb_runtime_config", zeiss.mtb_runtime_config),
                )
                if entry
            ]
            if named:
                raise ValueError(
                    f"[fake_mtb] cannot go with [zeiss] {' or '.join(named)}: a "
                    "profile that names a stand's MTB would show the fake as that "
                    "stand; remove the [zeiss] key, or remove [fake_mtb]"
                )
        return value

    @field_validator("sample")
    @classmethod
    def _sample_only_on_the_demo(
        cls, value: SampleSection | None, info: ValidationInfo
    ) -> SampleSection | None:
        # Synthetic frames over a real stage would look like a working stand.
        # A field validator, not a root one, so the error is located at
        # `sample`; a `micromanager` that failed is absent, and then its own
        # error stands alone. A `.cfg` is accepted when `[fake_mtb]` is present
        # and valid: its devices are the Zeiss's Python ones over a fake, and
        # the camera check at install (`require_demo_camera`) still refuses a
        # `.cfg` whose camera is not the demo's.
        micromanager = info.data.get("micromanager")
        if (
            value is not None
            and micromanager is not None
            and micromanager.config != ""
            and info.data.get("fake_mtb") is None
        ):
            raise ValueError(
                "[sample] replaces the demo camera's pixels and is only for the "
                "demo configuration; it cannot go with micromanager.config "
                f'{micromanager.config!r}: set config = "" or remove [sample], or '
                "add [fake_mtb]"
            )
        return value

    @field_validator("sample")
    @classmethod
    def _lock_follows_a_factor(
        cls, value: SampleSection | None, info: ValidationInfo
    ) -> SampleSection | None:
        # The demo's lock puts Z at the offset over the objective's factor (m5 §30.13 D67):
        # with no factor at all it would follow nothing, and the key would read as applied.
        # An `autofocus` that failed is absent, and then its own error stands alone.
        autofocus = info.data.get("autofocus")
        if (
            value is not None
            and value.lock_follows_offset
            and autofocus is not None
            and not autofocus.offset_per_um
        ):
            raise ValueError(
                "[sample] lock_follows_offset needs [autofocus] offset_per_um: the lock "
                "puts Z at the offset divided by the objective's factor; give a factor "
                "for each objective, or set lock_follows_offset = false"
            )
        return value

    @field_validator("replay")
    @classmethod
    def _replay_only_on_the_demo(
        cls, value: ReplaySection | None, info: ValidationInfo
    ) -> ReplaySection | None:
        # Recorded frames over a real stage would look like a working stand,
        # and a sample is the other way to replace the camera's pixels. A
        # field validator, as `_sample_only_on_the_demo`: the error is located
        # at `replay`, and a `micromanager` or a `sample` that failed is
        # absent, so that its own error stands alone.
        if value is None:
            return value
        micromanager = info.data.get("micromanager")
        if micromanager is not None and micromanager.config != "":
            raise ValueError(
                "[replay] replaces the demo camera's pixels and is only for the "
                "demo configuration; it cannot go with micromanager.config "
                f'{micromanager.config!r}: set config = "" or remove [replay]'
            )
        if info.data.get("sample") is not None:
            raise ValueError(
                "[replay] and [sample] both replace the demo camera's pixels: "
                "a stand has one of them; remove [sample] to replay a recording"
            )
        return value

    @field_validator("rough")
    @classmethod
    def _rough_only_on_the_sample_stand(
        cls, value: RoughSection | None, info: ValidationInfo
    ) -> RoughSection | None:
        # The Ti2's rough stand is the demo's copy over `FakeCore` that misbehaves, so
        # it needs the demo configuration (no `.cfg` to load) and the sample the camera
        # renders; a real stand's profile with `[rough]` would show a fake as it, and
        # a replay or a Zeiss-like fake is another stand. The Zeiss's is the Zeiss-like
        # fake itself, and the rules below say so. A field validator, as
        # `_sample_only_on_the_demo`: the error is located at `rough`, and a section
        # that failed is absent from `info.data`, so that its own error stands alone.
        if value is None:
            return value
        if value.like == "zeiss-observer7":
            # The Zeiss's catalogue is `FakeMTB`'s and the file's keys: it needs the
            # Zeiss-like demo's three tables. The `.cfg` is `[fake_mtb]`'s own
            # validator's (it refuses the demo configuration), so it is not checked
            # twice here; a replay is named first, as it cannot load beside a
            # `[fake_mtb]` (a replay needs the demo configuration) and would be the
            # only one of the two a person wrote.
            if info.data.get("replay") is not None:
                raise ValueError(
                    "[rough] cannot go with [replay]: the rough stand serves the "
                    "sample's frames, and a replay serves recorded frames; remove "
                    "[rough] or [replay]"
                )
            if "fake_mtb" in info.data and info.data["fake_mtb"] is None:
                raise ValueError(
                    "[rough] like = 'zeiss-observer7' needs [fake_mtb]: the "
                    "catalogue's login and frame of Z are the Python devices' over "
                    "a fake MTB; add [fake_mtb] (profiles/demo-zeiss.toml has "
                    "one) or remove [rough]"
                )
            if "sample" in info.data and info.data["sample"] is None:
                raise ValueError(
                    "[rough] needs [sample]: the camera renders the plate the rough "
                    "stand is walked on, and two of the catalogue's entries are "
                    "its keys; add [sample] (profiles/demo-zeiss.toml has one) or "
                    "remove [rough]"
                )
            return value
        if info.data.get("fake_mtb") is not None:
            raise ValueError(
                "[rough] cannot go with [fake_mtb]: the rough stand is the demo "
                "devices that misbehave, and [fake_mtb] serves a .cfg's Python "
                "devices; remove [rough] or [fake_mtb]"
            )
        if info.data.get("replay") is not None:
            raise ValueError(
                "[rough] cannot go with [replay]: the rough stand renders the "
                "sample, and a replay serves recorded frames; remove [rough] or "
                "[replay]"
            )
        micromanager = info.data.get("micromanager")
        if micromanager is not None and micromanager.config != "":
            raise ValueError(
                "[rough] is built over the demo configuration and cannot go with "
                f'micromanager.config {micromanager.config!r}: set config = "" or '
                "remove [rough]"
            )
        if "sample" in info.data and info.data["sample"] is None:
            raise ValueError(
                "[rough] needs [sample]: the camera renders the plate the rough "
                "stand is walked on; add [sample] (profiles/demo-sample.toml has "
                "one) or remove [rough]"
            )
        return value

    @classmethod
    def demo(cls) -> Profile:
        """The simulator profile, built in code so it works with no file at all.

        It mirrors ``profiles/demo.toml`` exactly; a test enforces that.
        """
        return cls(
            microscope=MicroscopeSection(
                name="demo",
                vendor="Micro-Manager",
                description=(
                    "DemoCamera adapter: simulated camera, XY stage, Z, turret, "
                    "shutter, autofocus."
                ),
            ),
            micromanager=MicroManagerSection(
                config="", device_timeout_ms=60_000, adapter_search_paths=[]
            ),
            safety=SafetySection(
                max_jog_um=5000.0,
                max_z_jog_um=100.0,
                z_soft_limits_um=(-1000.0, 1000.0),
                turret_requires_confirm=True,
            ),
            camera=CameraSection(
                pixel_size_um={
                    "Nikon 10X S Fluor": 0.65,
                    "Nikon 40X Plan Fluor ELWD": 0.1625,
                }
            ),
        )

    @classmethod
    def load(cls, source: str | Path) -> Profile:
        """Load a profile from a path, or by name over :func:`search_paths`.

        A :class:`~pathlib.Path`, or a string that contains a directory
        separator or ends in ``.toml``, is read as given. Anything else is a
        name resolved to ``<dir>/<name>.toml``; ``"demo"`` falls back to
        :meth:`demo` when no ``demo.toml`` is found.

        Raises:
            ProfileError: the file is missing, unreadable, not UTF-8 (a
                UTF-8 byte-order mark is accepted), not TOML, or does not
                validate. The message names the file, the key or line and the
                fix.
        """
        if _is_path(source):
            return _load_file(Path(source))
        name = str(source)
        found = _find(name)
        if found is not None:
            return _load_file(found)
        if name == DEMO_NAME:
            log.debug("no demo.toml on the search path; using Profile.demo()")
            return cls.demo()
        raise ProfileError(_not_found_message(name))

    def config_path(self) -> Path | None:
        """The Micro-Manager configuration file, or ``None`` for the demo configuration.

        A relative ``config`` resolves against the profile file's directory
        (against the working directory for a profile built in code).
        """
        if not self.micromanager.config:
            return None
        return self._resolve_entry("micromanager.config", self.micromanager.config)

    def adapter_search_dirs(self) -> list[Path]:
        """The extra adapter directories, in file order, resolved like :meth:`config_path`.

        Order is the priority (the first directory wins when two hold the
        same adapter), so it is kept, and nothing is de-duplicated here:
        ``open_core`` does that once it knows what the core already searches.
        The Zeiss PC's MMStudio folder goes here, for an adapter that only
        the GUI install has (#77).
        """
        return [
            self._resolve_entry("micromanager.adapter_search_paths", e)
            for e in self.micromanager.adapter_search_paths
        ]

    def mtb_api_dll(self) -> Path | None:
        """The ``MTBApi.dll`` the profile names, resolved like :meth:`config_path`; ``None`` for the default.

        Resolved, never checked: the profile is read on the laptop and in CI,
        and ``dotnet.connect`` says at open that the file is missing and which
        key to fix (#873).
        """
        if not self.zeiss.mtb_api_dll:
            return None
        return self._resolve_entry("zeiss.mtb_api_dll", self.zeiss.mtb_api_dll)

    def mtb_runtime_config(self) -> Path | None:
        """The ``runtimeconfig.json`` of the .NET runtime MTB needs, resolved like :meth:`mtb_api_dll`; ``None`` for .NET Framework.

        Resolved, never checked, for the reason :meth:`mtb_api_dll` gives:
        ``dotnet.connect`` says at open that the file is missing and which key
        to fix (#878).
        """
        if not self.zeiss.mtb_runtime_config:
            return None
        return self._resolve_entry(
            "zeiss.mtb_runtime_config", self.zeiss.mtb_runtime_config
        )

    def replay_runs(self) -> tuple[Path, ...]:
        """The run documents a ``[replay]`` names, resolved like :meth:`config_path`; ``()`` with none.

        Resolved, never checked: whether the files exist is for the stand that
        opens them to say, naming the run as typed (m1 §8), so that a replay
        profile loads on a machine that does not hold the recording.
        """
        if self.replay is None:
            return ()
        return tuple(
            self._resolve_entry(f"replay.runs[{position}]", entry)
            for position, entry in enumerate(self.replay.runs)
        )

    def replay_surveys(self) -> tuple[Path, ...]:
        """The ``index.json`` of each ``[[replay.surveys]]``, resolved like :meth:`config_path`; ``()`` with none.

        Resolved, never checked, for the reason :meth:`replay_runs` gives: the
        recording is private and a replay profile loads on a machine that does
        not hold it.
        """
        if self.replay is None:
            return ()
        return tuple(
            self._resolve_entry(f"replay.surveys[{position}].index", survey.index)
            for position, survey in enumerate(self.replay.surveys)
        )

    def _resolve_entry(self, key: str, entry: str) -> Path:
        # One rule for every path in the profile: ``~`` expands, and a
        # relative path follows the file, not the working directory. ``key`` is
        # the full dotted key, for the messages (``micromanager.config``,
        # ``replay.runs[1]``).
        try:
            path = Path(entry).expanduser()
        except RuntimeError as exc:
            # "~user" with no such user, or no home directory: a ProfileError,
            # so that a listing of profiles reports this one and goes on.
            where = f"{self.source}: " if self.source is not None else ""
            raise ProfileError(
                f"{where}{key}: cannot expand '~' in {entry} ({exc}). "
                "Write an absolute path, or set HOME (USERPROFILE on Windows)."
            ) from exc
        if not path.is_absolute() and self.source is not None:
            try:
                path = (self.source.parent / path).resolve()
            except (OSError, ValueError) as exc:
                # An embedded NUL, or a drive that does not answer: a
                # ProfileError, so that a listing reports this profile and goes on.
                raise ProfileError(
                    f"{self.source}: {key}: cannot resolve {entry} "
                    f"({getattr(exc, 'strerror', None) or exc}). Write a path the "
                    "operating system accepts."
                ) from exc
        return path


def search_paths() -> list[Path]:
    """Directories searched for ``<name>.toml``, in priority order.

    ``$SMC_PROFILES`` (``os.pathsep``-separated, so ``;`` on Windows) comes
    first so a site can keep its profiles outside the repository, then
    ``./profiles``, then the working directory.
    """
    env = os.environ.get(PROFILES_ENV, "")
    dirs = [Path(entry).expanduser() for entry in env.split(os.pathsep) if entry]
    cwd = Path.cwd()
    return [*dirs, cwd / "profiles", cwd]


def list_profiles() -> list[tuple[str, Path]]:
    """Every ``(name, path)`` a bare name would resolve to, sorted by name.

    When the same name exists in several search paths only the one
    :meth:`Profile.load` would pick (the first) is listed.
    """
    found: dict[str, Path] = {}
    for directory in search_paths():
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.toml")):
            if path.stem not in found and _may_be_profile(path):
                found[path.stem] = path.resolve()
    return sorted(found.items())


def _may_be_profile(path: Path) -> bool:
    """False only for TOML that parses and has no ``[microscope]`` table.

    The working directory is a search path, so ``pyproject.toml`` would
    otherwise be listed as a profile. A file that cannot be read or parsed
    stays listed: loading it is how its owner learns what is wrong.
    """
    try:
        data = tomllib.loads(profile_text(path))
    except (ProfileError, tomllib.TOMLDecodeError):
        return True
    return "microscope" in data


# -- loading ------------------------------------------------------------------


def _is_path(source: str | Path) -> bool:
    if isinstance(source, Path):
        return True
    return source.endswith(".toml") or "/" in source or os.sep in source


def _find(name: str) -> Path | None:
    for directory in search_paths():
        candidate = directory / f"{name}.toml"
        if candidate.is_file():
            return candidate
    return None


def _not_found_message(name: str) -> str:
    looked = "\n".join(f"  - {d}" for d in search_paths())
    available = ", ".join(n for n, _ in list_profiles()) or "none"
    return (
        f"No profile named {name!r}; looked for {name}.toml in:\n{looked}\n"
        f"Available profiles: {available}. Pass a path to the .toml file, or add "
        f"its directory to {PROFILES_ENV} (separated by {os.pathsep!r})."
    )


def profile_text(path: Path) -> str:
    """The profile's text, or a ``ProfileError`` that says what to do about the file.

    Read as bytes and decoded as ``utf-8-sig``: Notepad before Windows 10 1903
    starts a "UTF-8" file with a byte-order mark, which ``tomllib`` refuses
    with an error at a line that is fine, and it also offers cp1252 and
    UTF-16, which no decoder here can tell from a typo (FM-80). Public because
    ``smc objective offset --write`` rewrites a profile from this text (m3
    §20.7): a profile with a mark is written back without it, which the
    loader reads the same.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ProfileError(
            f"{path}: cannot read profile ({exc.strerror or exc}). "
            "Check the path, or load it by name from one of the search paths."
        ) from exc
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # ``exc.start`` indexes ``exc.object``, which for utf-8-sig is the data
        # after the mark: ``raw`` would name a byte three places off.
        seen: bytes = exc.object
        line = seen.count(b"\n", 0, exc.start) + 1
        raise ProfileError(
            f"{path}: line {line} is not UTF-8 text ({exc.reason}, byte "
            f"0x{seen[exc.start]:02x}). Save the file as UTF-8 "
            "(Notepad: File > Save As > Encoding: UTF-8)."
        ) from exc


def _exists(source: Path, key: str, target: Path, *, directory: bool) -> bool:
    """Whether ``target`` is a file (a directory); a ``ProfileError`` if the OS will not say.

    ``Path.is_file`` answers False for a path that is not there but re-raises
    the rest: a folder this account may not search, a network share that
    needs a login. A listing of profiles reports the profile and goes on, so
    the loader raises only ``ProfileError`` for a problem with the file (FM-77).
    """
    try:
        return target.is_dir() if directory else target.is_file()
    except OSError as exc:
        raise ProfileError(
            f"{source}: micromanager.{key}: cannot look at {target} "
            f"({exc.strerror or exc}). Check that this account may read it (a "
            "network share may need a login)."
        ) from exc


def _load_file(path: Path) -> Profile:
    text = profile_text(path)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{path}: not valid TOML: {exc}") from exc

    if "source" in data:
        raise ProfileError(
            f"{path}: key 'source' is set by the loader, not the file — remove it."
        )
    try:
        profile = Profile.model_validate(data)
    except ValidationError as exc:
        raise ProfileError(_validation_message(path, exc)) from exc

    profile.source = path.resolve()
    config = profile.config_path()
    if config is not None and not _exists(path, "config", config, directory=False):
        raise ProfileError(
            f"{path}: micromanager.config points to {config}, which does not exist. "
            "Fix the path (relative paths resolve against the profile file; use "
            'forward slashes on Windows too), or set config = "" for the demo '
            "configuration."
        )
    # MMCore accepts a directory that does not exist without a word, so a
    # typo here would load nothing from it and say nothing (#77).
    for entry, directory in zip(
        profile.micromanager.adapter_search_paths,
        profile.adapter_search_dirs(),
        strict=True,
    ):
        if not _exists(path, "adapter_search_paths", directory, directory=True):
            looked = "" if str(directory) == entry else f" (looked for {directory})"
            raise ProfileError(
                f"{path}: micromanager.adapter_search_paths lists {entry}, which is "
                f"not a directory{looked}. Fix the path (relative paths resolve "
                "against the profile file; use forward slashes on Windows too), or "
                "remove the entry."
            )
    log.debug("loaded profile %r from %s", profile.microscope.name, path)
    return profile


# The model behind each table, to list the keys that do exist.
_SECTIONS: dict[tuple[str, ...], type[BaseModel]] = {
    (): Profile,
    ("microscope",): MicroscopeSection,
    ("micromanager",): MicroManagerSection,
    ("zeiss",): ZeissSection,
    ("roles",): RolesSection,
    ("safety",): SafetySection,
    ("camera",): CameraSection,
    ("autofocus",): AutofocusSection,
    ("light_source",): LightSourceSection,
    ("channels",): ChannelsSection,
    ("objectives",): ObjectivesSection,
    ("condenser",): CondenserSection,
    ("focus_plane",): FocusPlaneSection,
    ("kept",): KeptSection,
    ("fake_mtb",): FakeMtbSection,
    ("sample",): SampleSection,
    ("replay",): ReplaySection,
}


def _allowed_keys(section: tuple[str, ...]) -> str:
    model = _SECTIONS.get(section)
    # `[suggest.<plugin>]`: the table's keys are plugin names, so any second
    # part is one of them.
    if model is None and len(section) == 2 and section[0] == "suggest":
        model = SuggestSection
    # `[objectives.offsets."<label>"]`: the label is the third part.
    if model is None and len(section) == 3 and section[:2] == ("objectives", "offsets"):
        model = ObjectiveOffsetEntry
    # `[[replay.surveys]]`: the third part is the entry's position in the list.
    if (
        model is None
        and len(section) == 3
        and section[:2] == ("replay", "surveys")
        and section[2].isdigit()
    ):
        model = ReplaySurveySection
    if model is None:
        return ""
    keys = [k for k, f in model.model_fields.items() if not f.exclude]
    return ", ".join(keys)


def _validation_message(path: Path, exc: ValidationError) -> str:
    lines = [f"{path}: invalid profile ({exc.error_count()} problem(s))"]
    for error in exc.errors():
        loc = tuple(str(part) for part in error["loc"])
        is_key = bool(loc) and loc[-1] == "[key]"
        parts = loc[:-1] if is_key else loc
        key = ".".join(parts)
        kind = error["type"]
        if kind == "extra_forbidden":
            table = ".".join(parts[:-1])
            allowed = _allowed_keys(parts[:-1])
            problem = f"unknown key in [{table}]" if table else "unknown section"
            fix = f"fix the spelling or remove it; allowed keys: {allowed}"
        elif kind == "enum" and is_key:
            problem = "not a role"
            fix = "use one of: " + ", ".join(r.value for r in Role)
        elif kind == "missing":
            problem = "required but missing"
            fix = f"add [{key}]" if len(parts) == 1 else f"add {parts[-1]} = ..."
        elif kind == "value_error":
            # Our validators write the problem and the fix in one sentence.
            lines.append(f"  - {key}: {error['msg'].removeprefix('Value error, ')}")
            continue
        else:
            problem = error["msg"]
            fix = f"got {error['input']!r}"
        lines.append(f"  - {key}: {problem} — {fix}")
    return "\n".join(lines)
