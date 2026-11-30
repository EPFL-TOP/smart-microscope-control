"""The store of the cells found while the scan goes: one line a frame, keyed by the frame's pixels (inference.md §10.3).

``LiveCells`` (``live.py``) detects each frame as the scan hands it and appends what
it finds here; ``cells`` (``plugin.py``) reads every store of the run folder and uses
a line for a frame whose pixels, model and threshold are the line's, and detects the
others itself. Two decisions shape the module:

* **The key is the pixels' digest, never the frame's name.** A scan resumed in the
  middle of a well scans the well again whole and writes new pixels under the same file
  names (m3 §8): a memo keyed by the name would hand the old frame's cells to the new
  one (FM-278). The digest is of the pixels as the TIFF holds them, so the worker's
  digest of the array the scan handed and the stage's digest of the file read back are
  the same.
* **A store is read as a memo, never trusted as state.** A line cut short by a crash,
  a line of another schema and a file that cannot be read are skipped and named, and
  every frame they covered is detected again by the stage (FM-194): the worst a damaged
  store costs is time.

This module imports nothing of ``plugin.py`` or ``live.py``: both import it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from smc.inference.detector import Detection
from smc.run.files import relative_to_run, retry_on_permission_error

__all__ = [
    "LIVE_FOLDER",
    "LIVE_SCHEMA",
    "LiveHit",
    "LiveIndex",
    "LiveMissKind",
    "LiveRecord",
    "encode_record",
    "frame_digest",
    "read_live",
]

#: The folder of the stores, relative to the run folder.
LIVE_FOLDER = "cells/live"
#: The one version of a store line this smc writes and reads.
LIVE_SCHEMA = 1

LiveMissKind = Literal[
    "unreachable",  # inference.md §8.4's kinds, for a served model
    "timeout",
    "error",  # §8.4's error, and a ModelError of a local model
    "identity",
    "malformed",
    "failed",  # another Exception from detect (a frame it refused, a bug)
    "label",  # a label the detector does not declare
    "no-model",  # the model could not be resolved
    "stopped",  # after LIVE_MAX_FAILED_IN_ROW failures in a row
    "full",  # the backlog was full when the frame came
    "store",  # the store could not be written
    "unfinished",  # not detected when finish() returned
]


def frame_digest(pixels: npt.NDArray[Any]) -> str:
    """SHA-256 hex of ``f"{h}x{w}|{dtype.str}|"`` and the C-contiguous bytes of a 2-D frame.

    The shape and the dtype are in it so that two frames with the same bytes and not
    the same meaning (a 4 x 6 and a 6 x 4, a ``uint16`` and an ``int16``) are not one
    key. ``dtype.str`` carries the byte order, so a frame written big-endian is another
    key than the same numbers little-endian: the memo errs on the side of detecting
    again. The bytes are hashed through a ``uint8`` view, with no copy of a frame that
    is already contiguous.

    Raises:
        ValueError: ``pixels`` is not a 2-D array.
    """
    array = np.asarray(pixels)
    if array.ndim != 2:
        raise ValueError(
            f"a frame digest is of a 2-D array, got an array of shape {array.shape}"
        )
    height, width = array.shape
    digest = hashlib.sha256()
    digest.update(f"{height}x{width}|{array.dtype.str}|".encode("ascii"))
    digest.update(np.ascontiguousarray(array).reshape(-1).view(np.uint8))
    return digest.hexdigest()


class LiveRecord(BaseModel):
    """One line of a store: a frame's detections, or why the frame was missed.

    A line is a **hit** (``detections`` set, ``missed`` ``None``, and ``digest``,
    ``identity``, ``score_threshold``, ``seconds``, ``runs_on`` and ``device`` set) or a
    **miss** (``missed`` set, ``detections`` ``None``); anything else is refused. A
    detection is ``(row0, col0, row1, col1, label, score)`` as ``Detection``'s fields,
    the detector's output as it came: the score threshold was applied by the detector
    and nothing is suppressed. A miss carries the digest when it was computed (a frame
    whose call failed), never for ``full``, which the scan's thread does not hash.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    schema_version: Literal[1] = 1
    frame: str
    digest: str | None = None
    model: str | None = None
    identity: str | None = None
    runs_on: str | None = None
    device: str | None = None
    score_threshold: float | None = None
    seconds: float | None = Field(default=None, ge=0.0)
    detections: tuple[tuple[float, float, float, float, str, float], ...] | None = None
    missed: LiveMissKind | None = None
    message: str = ""

    @model_validator(mode="after")
    def _a_line_is_a_hit_or_a_miss(self) -> LiveRecord:
        if self.detections is not None:
            owed = {
                "digest": self.digest,
                "identity": self.identity,
                "score_threshold": self.score_threshold,
                "seconds": self.seconds,
                "runs_on": self.runs_on,
                "device": self.device,
            }
            lacking = [name for name, value in owed.items() if value is None]
            if self.missed is not None:
                raise ValueError("a line with detections is not a miss: missed is set")
            if lacking:
                raise ValueError(f"a hit has {lacking[0]} (it is not set)")
        elif self.missed is None:
            raise ValueError("a line is a hit (detections) or a miss (missed): neither")
        return self


def encode_record(record: LiveRecord) -> str:
    """The text of one line of a store, newline included: ASCII JSON that cannot hold ``nan``.

    The worker and the tests share it, so a test writes the line the worker writes.
    """
    return (
        json.dumps(
            record.model_dump(mode="json"),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
        )
        + "\n"
    )


@dataclass(frozen=True, slots=True)
class LiveHit:
    """A frame's detections from a store, with where and how long they took."""

    frame: str
    detections: tuple[Detection, ...]
    seconds: float
    runs_on: str
    device: str


@dataclass(frozen=True, slots=True)
class LiveIndex:
    """The hits of every store of a run folder for one model and threshold, by digest.

    ``unreadable`` names, relative to the run folder, each file that could not be read
    and each file with a line that was skipped.
    """

    hits: Mapping[str, LiveHit]
    unreadable: tuple[str, ...]


def read_live(
    run_dir: Path,
    *,
    identity: str,
    score_threshold: float,
    classes: tuple[str, ...],
) -> LiveIndex:
    """The hits of every ``cells/live/*.jsonl`` that the stage may use, by the digest of their frame.

    The files are read in name order, each whole (``retry_on_permission_error``: the
    worker's own process holds the last one open, and an antivirus may hold it for a
    moment, FM-24), split into lines, and each line is decoded as UTF-8 and validated
    alone, so that one bad line costs only its own frame (FM-194). A line that is not
    UTF-8, does not parse, does not validate or is of another ``schema_version`` is
    skipped; a file that
    cannot be read is skipped whole; each is named in ``unreadable``. A hit is kept
    when its ``identity`` and ``score_threshold`` are the ones asked for (``==``: both
    come from the same parameter, through JSON's ``repr``, so the same float reads
    back as itself) and every label it holds is one of ``classes``; a later hit of a
    digest replaces an earlier one. No folder is an empty index.
    """
    folder = run_dir / LIVE_FOLDER
    unreadable: list[str] = []
    try:
        files = sorted(folder.glob("*.jsonl"))
    except OSError:
        return LiveIndex({}, (LIVE_FOLDER,))
    hits: dict[str, LiveHit] = {}
    for path in files:
        where = relative_to_run(run_dir, path)
        try:
            data = retry_on_permission_error(path.read_bytes)
        except OSError:
            unreadable.append(where)
            continue
        skipped = False
        # Each line is decoded alone: a byte that is not UTF-8 (a bad sector, a copy
        # tool) costs the frame of its line and not the file's other lines (FM-194).
        for raw in data.split(b"\n"):
            if not raw:
                continue
            try:
                record = LiveRecord.model_validate_json(raw.decode("utf-8"))
            except (ValidationError, UnicodeDecodeError):
                skipped = True
                continue
            kept = _kept(record, identity, score_threshold, classes)
            if kept is not None:
                hits[kept[0]] = kept[1]
        if skipped:
            unreadable.append(where)
    return LiveIndex(hits, tuple(unreadable))


def _kept(
    record: LiveRecord,
    identity: str,
    score_threshold: float,
    classes: tuple[str, ...],
) -> tuple[str, LiveHit] | None:
    """The digest and the hit a line gives for this model and threshold, or ``None``.

    ``None`` for a miss, for a line of another model or threshold, and for a hit
    with a label the model does not declare (its classes changed under one identity:
    the stage detects the frame again rather than count a label it cannot place).
    """
    digest, seconds = record.digest, record.seconds
    runs_on, device = record.runs_on, record.device
    if (
        record.detections is None
        or digest is None
        or seconds is None
        or runs_on is None
        or device is None
        or record.identity != identity
        or record.score_threshold != score_threshold
        or any(box[4] not in classes for box in record.detections)
    ):
        return None
    detections = tuple(Detection(*box) for box in record.detections)
    return digest, LiveHit(record.frame, detections, seconds, runs_on, device)
