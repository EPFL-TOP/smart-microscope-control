"""The time-lapse's parameters, its plan and its schedule: pure (timelapse §2.2, ADR-0013).

What the loop needs, decided before anything moves: the positions (names that are
folder names on every OS, FM-24), the channels in order, the planes around each
position's Z (``useq.ZRangeAround``, ascending), the time points
(``useq.TIntervalLoops``), and the schedule's rule. The schedule is pure so that it
is tested on a fake clock (FM-197), never on Windows' coarse one.

**No time point is skipped.** A time point whose nominal start has passed starts at
once and is an *overrun*, recorded with how late it was (D6); the next ones keep
their own nominal starts, so a long overrun makes several late time points, never
fewer.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Literal

import useq
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from smc.inference.tracker import RoiPx
from smc.plugins.api import PluginParams
from smc.plugins.scan.algorithm import RESERVED_NAMES

__all__ = [
    "NAME_PATTERN",
    "NO_CHANNEL",
    "TimelapseParams",
    "TimelapsePlan",
    "TimelapsePosition",
    "plan_of",
    "plane_offsets_um",
    "start_of",
    "wait_before",
]

#: A folder name on every OS (FM-24): a position's name and a channel's become parts of
#: a file's path, so they are held to letters, digits, ``_`` and ``-``.
NAME_PATTERN: Final = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
#: The files' channel name when the plan names no channel: the light as it stands.
NO_CHANNEL: Final = "current"


class TimelapsePosition(BaseModel):
    """One place the time-lapse visits: its name, its baseline and the boxes it tracks."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    name: str = Field(pattern=NAME_PATTERN)
    x_um: float
    y_um: float
    #: The baseline: the stack's centre, never read back from the stage.
    z_um: float
    #: Who holds Z at the position; ``"autofocus"`` is #556's.
    z_owner: Literal["stage"] = "stage"
    #: Pixel boxes in the tracking channel's frame; ``()`` is the whole frame.
    rois: tuple[RoiPx, ...] = ()

    @field_validator("rois")
    @classmethod
    def _boxes_with_an_inside(cls, value: tuple[RoiPx, ...]) -> tuple[RoiPx, ...]:
        # A stdlib dataclass inside the model: ``allow_inf_nan`` does not reach its floats.
        for roi in value:
            numbers = (roi.col0_px, roi.row0_px, roi.col1_px, roi.row1_px)
            if not all(math.isfinite(n) for n in numbers):
                raise ValueError(f"an ROI holds a number that is not finite: {roi}")
            if not (roi.col0_px < roi.col1_px and roi.row0_px < roi.row1_px):
                raise ValueError(
                    f"an ROI needs col0_px < col1_px and row0_px < row1_px, got {roi}"
                )
        return value


class TimelapseParams(PluginParams):
    """The positions, the channels, the stack, the time points and the tracker of a time-lapse."""

    positions: tuple[TimelapsePosition, ...] = Field(
        min_length=1,
        max_length=48,
        description=(
            'The places to visit, as JSON: [{"name": "B4_1", "x_um": ..., "y_um": ..., '
            '"z_um": ...}]; each name a folder name, z_um the stack\'s centre.'
        ),
    )
    channels: tuple[str, ...] = Field(
        default=(),
        max_length=8,
        description=(
            "The Channels presets to take at each position, in order, as JSON; [] "
            "takes the light as it stands, in files named 'current'."
        ),
    )
    time_points: int = Field(default=3, ge=1, le=10_000)
    interval_s: float = Field(
        default=0.0,
        ge=0.0,
        le=86_400.0,
        description=(
            "From one time point's start to the next's, in seconds; a time point "
            "that starts late is an overrun and none is skipped."
        ),
    )
    z_planes: int = Field(
        default=1, ge=1, le=201, description="The planes of each stack."
    )
    z_step_um: float = Field(
        default=1.0, gt=0.0, le=50.0, description="Between two planes, in µm."
    )
    tracker: str = Field(
        default="",
        description="A tracker's name (smc.trackers); empty tracks nothing.",
    )
    tracking_channel: str = Field(
        default="",
        description=(
            "The channel the tracker follows, one of channels; empty: the first."
        ),
    )
    clamp_xy_um: float = Field(
        default=50.0,
        gt=0.0,
        le=1000.0,
        description="The most one step moves a position in X or in Y, in µm.",
    )
    clamp_z_um: float = Field(
        default=20.0,
        ge=0.0,
        le=500.0,
        description="The most one step moves a position in Z, in µm.",
    )

    @model_validator(mode="after")
    def _names_and_tracking(self) -> TimelapseParams:
        seen: set[str] = set()
        for position in self.positions:
            if position.name.upper() in RESERVED_NAMES:
                raise ValueError(
                    f"position {position.name!r} is a device name Windows keeps: it "
                    "cannot be a folder there"
                )
            # Compared without case: NTFS and APFS do not tell B4_1 from b4_1.
            folded = position.name.casefold()
            if folded in seen:
                raise ValueError(
                    f"two positions are named {position.name!r} (names are compared "
                    "without case): each needs a folder of its own"
                )
            seen.add(folded)
        names: set[str] = set()
        for channel in self.channels:
            if not _is_a_name(channel) or channel.upper() in RESERVED_NAMES:
                raise ValueError(
                    f"channel {channel!r} cannot be part of a file name: a channel "
                    "takes letters, digits, '_' and '-', and no device name Windows "
                    "keeps"
                )
            if channel.casefold() == NO_CHANNEL:
                raise ValueError(
                    f"'{NO_CHANNEL}' names the files of a run with no channel: it is "
                    "no channel's name"
                )
            if channel.casefold() in names:
                raise ValueError(f"channels names {channel!r} twice")
            names.add(channel.casefold())
        if self.tracking_channel and not self.tracker:
            raise ValueError("tracking_channel is read only with a tracker")
        if self.tracking_channel and self.tracking_channel not in self.channels:
            raise ValueError(
                f"tracking_channel {self.tracking_channel!r} is not one of channels"
            )
        return self


def _is_a_name(text: str) -> bool:
    return re.fullmatch(NAME_PATTERN, text) is not None


@dataclass(frozen=True, slots=True)
class TimelapsePlan:
    """What the loop follows: built once by ``plan_of``, before anything moves."""

    positions: tuple[TimelapsePosition, ...]
    #: Never empty: ``(NO_CHANNEL,)`` when the params name none.
    channels: tuple[str, ...]
    #: ``range=(z_planes - 1) * z_step_um``, ``step=z_step_um``.
    z_plan: useq.ZRangeAround
    #: ``interval=interval_s``, ``loops=time_points``.
    time_plan: useq.TIntervalLoops
    #: ``None`` when ``tracker`` is ``""``.
    tracking_channel: str | None
    clamp_xy_um: float
    clamp_z_um: float


def plan_of(params: TimelapseParams) -> TimelapsePlan:
    """The plan of ``params``.

    Raises:
        ValueError: The planes ``useq`` makes are not ``z_planes`` (never seen; a
            guard, not a rule).
    """
    channels = params.channels or (NO_CHANNEL,)
    tracking: str | None = None
    if params.tracker:
        tracking = params.tracking_channel or channels[0]
    z_plan = useq.ZRangeAround(
        range=(params.z_planes - 1) * params.z_step_um, step=params.z_step_um
    )
    planes = len(tuple(z_plan))
    if planes != params.z_planes:
        raise ValueError(
            f"z_planes={params.z_planes} with z_step_um={params.z_step_um:g} made "
            f"{planes} planes: choose another step"
        )
    return TimelapsePlan(
        positions=params.positions,
        channels=channels,
        z_plan=z_plan,
        time_plan=useq.TIntervalLoops(
            interval=timedelta(seconds=params.interval_s), loops=params.time_points
        ),
        tracking_channel=tracking,
        clamp_xy_um=params.clamp_xy_um,
        clamp_z_um=params.clamp_z_um,
    )


def plane_offsets_um(plan: TimelapsePlan) -> tuple[float, ...]:
    """The planes' offsets from a position's Z, ascending (measured on useq 0.9.2, §1)."""
    # ``+ 0.0`` turns useq's ``-0.0`` of one plane into ``0.0``.
    return tuple(float(offset) + 0.0 for offset in plan.z_plan)


def start_of(plan: TimelapsePlan, t: int) -> float:
    """The nominal start of time point ``t``, in seconds from the run's origin.

    ``tuple(plan.time_plan)[t]`` is ``t * interval`` (measured, §1), and building
    the tuple at each of 10 000 time points would cost a quadratic loop: the
    product is taken, and a test pins it against useq's own sequence.

    Raises:
        IndexError: ``t`` is not a time point of the plan.
    """
    if not 0 <= t < plan.time_plan.loops:
        raise IndexError(f"time point {t} is not in 0..{plan.time_plan.loops - 1}")
    return plan.time_plan.interval.total_seconds() * t


def wait_before(
    plan: TimelapsePlan, t: int, *, origin_s: float, now_s: float
) -> tuple[float, float]:
    """``(wait_s, late_s)`` before time point ``t`` (D6).

    The nominal start is ``origin_s + start_of(plan, t)``; ``wait_s`` is how long
    until then (0 when it has passed), ``late_s`` how far past it ``now_s`` is, for
    ``t >= 1``. The first time point is never late: it starts the run.
    """
    nominal = origin_s + start_of(plan, t)
    wait_s = max(0.0, nominal - now_s)
    late_s = 0.0 if t == 0 else max(0.0, now_s - nominal)
    return wait_s, late_s
