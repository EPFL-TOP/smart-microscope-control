"""A survey: the folder of frames a probe took and its ``index.json``, read with no camera and no profile (m1 §8, "A survey as a source of frames", #865).

The replay stand of #741 replays run documents. Zeiss session 2 recorded an 8 x 8
grid of well B4 with a probe that files one TIFF per field and an ``index.json`` of
the fields, and writes no scan, no plan and no calibration: a **survey**. Turning it
into a run document would make up the plan, the focus states and the timings that no
``scan`` ran, and ``load_scan`` would trust them. So the survey is read as it is:
this module knows the file format and nothing else. The camera (pixel size, rotation,
mirror) is not in the frames; ``[[replay.surveys]]`` of the profile types it, and
``smc.testing.replay_stand`` joins the two.

The index is a JSON **list** of records. Each has a ``file`` (a name in the index's
folder), an ``xy_um`` (the stage's *readback* at the frame, never its ``target_um``),
an ``objective`` and, when it was read, a ``z_um``; other keys are ignored, so that a
probe may add some. A record is named by its number in the list, counted from 1.
Every refusal is a ``DatasetError`` that starts with the path of the index, so that the
operator reads which file to fix. Nothing is cached: a frame's pixels are read when
asked, and the files are whatever the folder holds then.
"""

from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy.typing as npt
import tifffile

from smc.data import DatasetError
from smc.run.files import resolve_in_run, retry_on_permission_error

__all__ = ["Survey", "SurveyFrame", "load_survey"]

#: What reading a TIFF can raise besides a missing or locked file. ``tifffile.TiffFileError``
#: is a ``ValueError`` only from tifffile 2026 and the floor is 2024.1; a file cut inside its
#: header raises ``struct.error`` from the same read (as ``Scan.image`` has it).
_UNREADABLE = (OSError, ValueError, tifffile.TiffFileError, struct.error)
#: How many missing files a refusal names before it says how many more there are.
_NAMED_MISSING = 3


@dataclass(frozen=True, slots=True)
class SurveyFrame:
    """One record of the index: where the stage was and which file holds the frame.

    ``x_um`` and ``y_um`` are the stage's readback (``xy_um``), not the target the
    probe asked for: a frame is where the stage said it was. ``z_um`` is the Z after
    the move, ``None`` when the record has none, which is unknown and never blurred.
    """

    file: str
    x_um: float
    y_um: float
    z_um: float | None


@dataclass(frozen=True, slots=True)
class Survey:
    """The frames of one survey under one objective, in the index's order.

    ``image_shape_px`` is ``(height, width)``, read from the first file's header: the
    index does not carry it. ``folder`` is the index's folder, where ``file`` is
    looked up.
    """

    folder: Path
    objective: str
    image_shape_px: tuple[int, int]
    frames: tuple[SurveyFrame, ...]

    def image(self, frame: SurveyFrame) -> npt.NDArray[Any]:
        """The pixels of ``frame``, read from its file with the dtype and shape they were written with.

        Raises:
            DatasetError: The file is missing, locked, cut short or corrupt, or it
                holds another shape than the survey's (a transposed or cut file is
                the right size and the wrong shape, FM-73). The message starts with
                the file's path.
        """
        path = self.folder / frame.file
        try:
            pixels = retry_on_permission_error(lambda: tifffile.imread(path))
        except _UNREADABLE as exc:
            raise DatasetError(f"{path}: cannot be read ({exc})") from exc
        if tuple(pixels.shape) != self.image_shape_px:
            raise DatasetError(
                f"{path}: the file holds {tuple(pixels.shape)} pixels and the "
                f"survey's frames are {self.image_shape_px} (height, width); it is "
                "cut short or is not this survey's frame"
            )
        return pixels


def load_survey(index: Path) -> Survey:
    """The survey ``index`` (a probe's ``index.json``) describes; no pixel is read but the first file's header.

    Every file the index names must exist now: a survey is a folder copied by hand
    from the stand, and a file lost on the way is refused here, naming the first
    three and how many, instead of when a scan reaches that field.

    Raises:
        DatasetError: The path is a folder, cannot be read, is not UTF-8 text or JSON,
            or is not a non-empty list of objects; a record has no ``file`` that stays
            inside the folder, no ``xy_um`` of two finite numbers, a ``z_um`` that is
            there and is not a finite number, or no ``objective``; the records name two
            objectives; a file is missing; or the first file is not a two-dimensional
            TIFF. The message starts with the path of ``index``.
    """
    if _is_folder(index):
        hint = "is a folder, not an index.json; name the file"
        inside = index / "index.json"
        if _is_file(inside):
            hint += f" (did you mean {inside}?)"
        raise DatasetError(f"{index}: {hint}")
    records = _read_records(index)
    objective = ""
    frames: list[SurveyFrame] = []
    first: tuple[int, str] | None = None
    for number, record in enumerate(records, start=1):
        frame, recorded = _frame(index, number, record)
        if first is None:
            first = (number, recorded)
            objective = recorded
        elif recorded != objective:
            raise DatasetError(
                f"{index}: record {first[0]} is under {objective!r} and record "
                f"{number} under {recorded!r}: a survey is one objective's frames, "
                "so these are two surveys"
            )
        frames.append(frame)
    folder = index.parent
    _require_files(index, folder, frames)
    shape = _first_shape(index, folder / frames[0].file)
    return Survey(
        folder=folder,
        objective=objective,
        image_shape_px=shape,
        frames=tuple(frames),
    )


def _read_records(index: Path) -> list[dict[str, Any]]:
    """The index's records: a non-empty JSON list of objects, or a refusal that names the file.

    Read as the dataset's manifest is: through ``retry_on_permission_error``, since a
    sync client or an antivirus on the Windows PC holds a file it just copied for a
    moment (FM-24), and as ``utf-8-sig``, since an index fixed by hand in Notepad
    gains a byte-order mark that ``json`` refuses (FM-80).
    """
    try:
        data = retry_on_permission_error(index.read_bytes)
    except OSError as exc:
        raise DatasetError(f"{index}: cannot be read ({exc.strerror or exc})") from exc
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DatasetError(
            f"{index}: is not UTF-8 text ({exc.reason}); save it as UTF-8"
        ) from exc
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise DatasetError(f"{index}: is not valid JSON ({exc})") from exc
    if not isinstance(document, list) or not document:
        found = "an empty list" if document == [] else _describe(document)
        raise DatasetError(
            f"{index}: holds {found}, and a survey's index is a non-empty list of "
            "records, one per frame"
        )
    for number, record in enumerate(document, start=1):
        if not isinstance(record, dict):
            raise DatasetError(
                f"{index}: record {number} is {_describe(record)}, not an object"
            )
    return document


def _frame(index: Path, number: int, record: dict[str, Any]) -> tuple[SurveyFrame, str]:
    """The frame of one record and its objective, or a refusal that names the record."""
    where = f"{index}: record {number}"
    name = record.get("file")
    if not isinstance(name, str) or not name.strip():
        raise DatasetError(f"{where} has no file: expected the frame's file name")
    try:
        resolve_in_run(index.parent, name)
    except ValueError as exc:
        raise DatasetError(f"{where}: file {exc}") from exc
    position = record.get("xy_um")
    numbers = (
        [_finite(v) for v in position]
        if isinstance(position, (list, tuple)) and len(position) == 2
        else None
    )
    if numbers is None or numbers[0] is None or numbers[1] is None:
        raise DatasetError(
            f"{where} ({name}) has no position: xy_um must be two finite numbers "
            f"of µm, got {position!r}"
        )
    z_um: float | None = None
    if record.get("z_um") is not None:
        z_um = _finite(record["z_um"])
        if z_um is None:
            raise DatasetError(
                f"{where} ({name}): z_um must be a finite number of µm when it is "
                f"given, got {record['z_um']!r}"
            )
    objective = record.get("objective")
    if not isinstance(objective, str) or not objective.strip():
        raise DatasetError(
            f"{where} ({name}) names no objective: its frames could not be told "
            "apart from another objective's"
        )
    return SurveyFrame(name, numbers[0], numbers[1], z_um), objective


def _finite(value: Any) -> float | None:
    """``value`` as a float when it is a finite number (never a boolean), else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # an integer of a few hundred digits
        return None
    return number if math.isfinite(number) else None


def _require_files(index: Path, folder: Path, frames: list[SurveyFrame]) -> None:
    """Every frame's file is in the folder now, or the first few that are not are named."""
    missing = [f.file for f in frames if not _is_file(folder / f.file)]
    if missing:
        named = ", ".join(missing[:_NAMED_MISSING])
        more = len(missing) - _NAMED_MISSING
        tail = f" and {more} more" if more > 0 else ""
        raise DatasetError(
            f"{index}: {len(missing)} of {len(frames)} files it names are missing "
            f"from {folder} or cannot be looked at: {named}{tail}; copy the whole "
            "survey folder"
        )


def _first_shape(index: Path, first: Path) -> tuple[int, int]:
    """``(height, width)`` from the first file's header, two dimensions or a refusal."""

    def header() -> tuple[int, ...]:
        with tifffile.TiffFile(first) as tif:
            return tuple(int(n) for n in tif.pages[0].shape)

    try:
        shape = retry_on_permission_error(header)
    except (*_UNREADABLE, IndexError) as exc:
        raise DatasetError(
            f"{index}: its first file {first.name} cannot be read ({exc})"
        ) from exc
    if len(shape) != 2 or min(shape) < 1:
        raise DatasetError(
            f"{index}: its first file {first.name} holds {shape} pixels: a survey's "
            "frames are two-dimensional (height, width) greyscale images"
        )
    return shape[0], shape[1]


def _is_file(path: Path) -> bool:
    """Whether ``path`` is a file; ``False`` when the file system will not say (FM-24)."""
    try:
        return path.is_file()
    except OSError:
        return False


def _is_folder(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _describe(value: Any) -> str:
    """What a JSON value is, for a message: ``an object``, ``a number``, ``text``..."""
    if isinstance(value, dict):
        return "an object"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, str):
        return "text"
    if isinstance(value, bool):
        return "a boolean"
    if value is None:
        return "null"
    return "a number"
