"""The timelapse slot: a visit's line, the checkpoint, the result (timelapse §2.9).

A visit's line is written to ``timelapse/<token>/visits.jsonl`` as it ends, appended
and never rewritten (D16): the run document holds the result and the checkpoint, and
the lines hold what each visit did, so a night of 24 positions every 10 minutes does
not grow the run document by a record per visit.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import Field

from smc.inference.tracker import RoiPx, TrackState, TrackStep
from smc.plugins.api import PluginResult
from smc.plugins.slots.base import SlotValue

__all__ = [
    "NOTHING_IMAGED",
    "CorrectionRecord",
    "TimelapseCheckpoint",
    "TimelapseResult",
    "TrackStepRecord",
    "Visit",
    "visits_problem_head",
]

Vector3 = tuple[float, float, float]

#: What the plugin's two refusals of a run that took no image say (timelapse §4.9 D85, D86),
#: and what the recipe knows them by.
NOTHING_IMAGED: Final = "no image was taken"


def visits_problem_head(failed: int, visits: int) -> str:
    """How the line that counts the visits with a problem starts (FM-350).

    The plugin writes it into ``assumed`` and the recipe's done screen finds that line by it
    (timelapse §4.9 D88), so it is said once.
    """
    return f"{failed} of {visits} visits had a problem"


class TrackStepRecord(SlotValue):
    """A tracker's ``TrackStep`` as a record: the object's displacement in the frame's axes."""

    dx_px: float
    dy_px: float
    dz_planes: float
    state: TrackState
    rois: tuple[RoiPx, ...] = ()
    took_s: float

    @classmethod
    def of(cls, step: TrackStep) -> TrackStepRecord:
        """The record of ``step``; a step that is not finite is refused (``ValidationError``)."""
        return cls(
            dx_px=step.dx_px,
            dy_px=step.dy_px,
            dz_planes=step.dz_planes,
            state=step.state,
            rois=step.rois,
            took_s=step.took_s,
        )


class CorrectionRecord(SlotValue):
    """What a step did to the position's drift, in stage axes (D12)."""

    step_um: Vector3
    applied_um: Vector3
    clamped: bool


class Visit(SlotValue):
    """One visit of one position at one time point: one line of ``visits.jsonl``."""

    t: int
    position: str
    target_um: Vector3
    #: XY read back after the move, Z of the middle plane; ``None`` when not read.
    readback_um: tuple[float | None, float | None, float | None]
    #: The drift the target carried.
    drift_um: Vector3
    #: One per channel taken, run-relative POSIX.
    files: tuple[str, ...]
    #: From the run's origin.
    started_s: float
    took_s: float
    #: The time point's overrun, on its first visit; else 0.
    late_s: float
    #: The tracker's, ``None`` when nothing was tracked at this visit.
    step: TrackStepRecord | None = None
    correction: CorrectionRecord | None = None
    #: A failed move, snap or tracker call, in one line.
    problem: str = ""


class TimelapseCheckpoint(SlotValue):
    """What a resume continues from (D22): the folder, the time points done, the drift."""

    #: A path part, held to what ``new_token`` makes: ``../..`` is refused when read.
    token: str = Field(pattern=r"^[0-9a-f]{12}$")
    time_points_done: int = Field(ge=0)
    drift_um: dict[str, Vector3]
    #: How many times each position's track was started.
    epochs: dict[str, int]
    #: ``(t, position)`` of a STOP; ``None`` at a time point's end.
    stopped_at: tuple[int, str] | None = None


class TimelapseResult(PluginResult):
    """What a time-lapse took, where it is, and what it followed."""

    #: ``timelapse/<token>``, run-relative POSIX.
    folder: str
    positions: tuple[str, ...]
    channels: tuple[str, ...]
    time_points_planned: int
    time_points_done: int
    #: ``(t, late_s)`` of each time point that started late.
    overruns: tuple[tuple[int, float], ...]
    #: Each position's drift at the end.
    drift_um: dict[str, Vector3]
    #: ``""``: none.
    tracker: str
    tracker_identity: str
    #: Per position at the end; ``"off"`` when not tracked.
    tracked: dict[str, TrackState | Literal["off"]]
    pixel_size_um: float | None
    calibration_objective: str | None
    #: The visits that ended, and those of them that had a problem (timelapse §4.9 D88).
    visits: int = 0
    visits_failed: int = 0
    #: The first visit's that had one: ``(t, position, message)``, the message without its
    #: exception's class, for a page that is read by an operator.
    first_failure: tuple[int, str, str] | None = None
