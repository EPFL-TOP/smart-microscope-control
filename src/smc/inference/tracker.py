"""What the time-lapse asks of a tracker, and how one is found by name (timelapse §2.3, ADR-0013).

A tracker follows an object from one time point to the next: ``start`` keeps the
reference stack of a position, and each ``update`` with the next stack says how far
the object moved from it, **in the frame's own axes** (columns, rows, planes). The
conversion to stage axes is the plugin's (``correction.py``), with the camera's
measured matrix, so that a tracker never needs to know the stand.

A tracker is found through the entry-point group ``smc.trackers``, as a selector is
through ``smc.selectors`` (``smc.selection.registry``): one read of the group, a name
given twice with different targets refused, a target that fails to import or to be
built named in the error by its text only (FM-98). smc's own ``pyproject.toml``
registers the synthetic tracker of the demo stand here; this module imports nothing
of ``smc.testing``, ``smc.hardware`` or ``smc.plugins`` (``tests/test_kit_imports.py``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from typing import Any, Final, Literal, Protocol, runtime_checkable

import numpy.typing as npt

from smc.inference.errors import ModelError

__all__ = [
    "TRACKER_GROUP",
    "RoiPx",
    "Track",
    "TrackState",
    "TrackStep",
    "Tracker",
    "TrackerError",
    "load_tracker",
    "tracker_names",
]

#: The entry-point group trackers are registered in.
TRACKER_GROUP: Final = "smc.trackers"

#: A reason that comes from a third party's exception is cut here.
_MAX_REASON = 1000

#: ``tracking``: the step is a measurement; ``waiting``: the tracker has no step yet;
#: ``lost``: the object is not found. Only ``tracking`` moves the stage (D12).
TrackState = Literal["tracking", "waiting", "lost"]


@dataclass(frozen=True, slots=True)
class RoiPx:
    """A box in the tracking channel's frame, in pixels: columns ``[col0, col1)``, rows ``[row0, row1)``."""

    col0_px: float
    row0_px: float
    col1_px: float
    row1_px: float


@dataclass(frozen=True, slots=True)
class TrackStep:
    """The object's displacement from its reference, in the frame's own axes (ADR-0013)."""

    #: Along the columns, in pixels.
    dx_px: float
    #: Along the rows, in pixels (rows grow downwards).
    dy_px: float
    #: Along the stack's planes, in the order they were acquired.
    dz_planes: float
    state: TrackState
    #: The boxes as they now stand.
    rois: tuple[RoiPx, ...]
    #: How long the update took, in seconds.
    took_s: float


@runtime_checkable
class Track(Protocol):
    """One position's track: its reference, kept by ``Tracker.start``."""

    def update(self, stack: npt.NDArray[Any], t: int) -> TrackStep:
        """The object's displacement in ``stack`` (time point ``t``) from the reference."""
        ...


@runtime_checkable
class Tracker(Protocol):
    """A tracker by name: ``start`` keeps a position's reference and measures nothing (D8)."""

    name: str
    #: What makes two runs comparable: the name, the version, the weights' SHA-256, the parameters.
    identity: str

    def start(
        self,
        position: str,
        stack: npt.NDArray[Any],
        rois: Sequence[RoiPx],
        voxel_um: tuple[float, float],
    ) -> Track:
        """Keep ``stack`` (the tracking channel's ZYX array, as acquired) as ``position``'s reference.

        ``voxel_um`` is ``(pixel size, Z step)``; ``rois`` are boxes in the frame,
        empty for the whole frame.
        """
        ...


class TrackerError(ModelError):
    """A tracker that cannot be used here: unknown, failed to import or to build, or not a tracker."""


def tracker_names() -> tuple[str, ...]:
    """The registered trackers' names, sorted; no module is imported."""
    return tuple(sorted(_by_name()))


def load_tracker(name: str) -> Tracker:
    """The tracker registered as ``name``, built with no argument: only its entries are imported.

    Raises:
        TrackerError: No such name (the known ones are listed; with none registered
            the text says to reinstall), two entries with different targets, or the
            entry fails to import, to be built, or is not a ``Tracker``.
    """
    by_name = _by_name()
    entries = by_name.get(name)
    if entries is None:
        known = sorted(by_name)
        if not known:
            raise TrackerError(
                "no tracker is registered: run pip install -e . in the smc folder "
                "(entry points are read when smc is installed)"
            )
        raise TrackerError(f"no tracker named {name!r}; known: {', '.join(known)}")
    distinct: dict[str, EntryPoint] = {}
    for ep in entries:
        # An editable install can list one distribution twice: identical values are one.
        distinct.setdefault(ep.value, ep)
    if len(distinct) > 1:
        listed = ", ".join(sorted(distinct))
        raise TrackerError(
            f"tracker {name!r} is registered twice, with different targets: {listed}"
        )
    (ep,) = distinct.values()
    instance, reason = _built(ep)
    if instance is None:
        raise TrackerError(f"tracker {name!r} {reason}")
    return instance


def _by_name() -> dict[str, list[EntryPoint]]:
    """The group's entry points by name; this module's ``entry_points``, so that a test can put its own in place."""
    grouped: dict[str, list[EntryPoint]] = {}
    for ep in entry_points(group=TRACKER_GROUP):
        grouped.setdefault(ep.name, []).append(ep)
    return grouped


def _built(ep: EntryPoint) -> tuple[Tracker | None, str]:
    """Import ``ep`` and build it; ``(instance, "")`` or ``(None, reason)``.

    Every step is inside one guard that turns an ``Exception`` into text (FM-98,
    FM-113): a tracker's package is code nobody here reviewed. ``KeyboardInterrupt``
    passes.
    """
    phase = "imported"
    reason = ""
    try:
        target = ep.load()
        if not isinstance(target, type):
            return None, f"names a {type(target).__name__}, not a class"
        phase = "created with no argument"
        instance = target()
        phase = "inspected"
        if not isinstance(instance, Tracker):
            return None, "is not a Tracker: it needs name, identity and start"
        texts = (getattr(instance, "name", None), getattr(instance, "identity", None))
        if not all(isinstance(text, str) for text in texts):
            return None, "has a name or an identity that is not a string"
    except Exception as exc:
        reason = f"could not be {phase}: {_text_of(exc)}"
    if reason:
        return None, reason
    return instance, ""


def _text_of(error: BaseException) -> str:
    """``Type: message`` on one line, cut short, and never an exception."""
    try:
        message = " ".join(str(error).split())
    except Exception:
        message = "the message cannot be printed"
    if len(message) > _MAX_REASON:
        message = message[: _MAX_REASON - 1] + "…"
    return f"{type(error).__name__}: {message}"
