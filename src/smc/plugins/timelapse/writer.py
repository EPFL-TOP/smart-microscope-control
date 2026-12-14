"""The time-lapse's files: one ZYX stack per position, time point and channel, in LiLiTTool's layout (timelapse §2.8 D14, D15).

``<run folder>/timelapse/<token>/<position>/t{t:04d}_{channel}.tif``, each an ImageJ
hyperstack (``axes="ZYX"``, the Z spacing and the pixel size when known) written
whole by ``write_atomically`` (FM-115), so that a reader never opens half a stack
and a resume that writes a time point again replaces it in one rename. The
companions (``companion.py``) are written again after each time point and once more
on ``close()``: a run killed at any moment leaves a companion of every complete time
point.

The writer keeps a record of every file it wrote; the companions are built from
those records, never by listing the folder. A resume gives it the files of the
earlier attempts (``restore``), read from the visits' own lines.
"""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt
import tifffile

import smc
from smc.plugins.timelapse.companion import (
    COMPANION_NAME,
    FileRecord,
    Image,
    build_ome,
    images_of,
)
from smc.run.files import resolve_in_run, write_atomically

__all__ = ["FrameWriter", "LiLiTToolLayout", "encode_stack", "file_name"]

_LOG = logging.getLogger("smc.plugins.timelapse")
#: ``t0012_DAPI.tif`` -> time point 12, channel ``DAPI``: the names this writer makes.
_NAME = re.compile(r"^t(\d{4,})_([A-Za-z0-9][A-Za-z0-9_-]*)\.tif$")

Vector3 = tuple[float, float, float]


class FrameWriter(Protocol):
    """Where a time-lapse's stacks go (§2.8)."""

    def write(
        self, position: str, t: int, channel: str, stack: npt.NDArray[Any]
    ) -> str:
        """Write one stack; its path relative to the run folder, POSIX."""
        ...

    def end_time_point(self, t: int) -> None:
        """Write the companions again: time point ``t`` is over."""
        ...

    def close(self) -> None:
        """Write the companions once more, on every path out."""
        ...


def file_name(t: int, channel: str) -> str:
    """LiLiTTool's name of one stack: ``t{t:04d}_{channel}.tif``."""
    return f"t{t:04d}_{channel}.tif"


def encode_stack(
    stack: npt.NDArray[Any], *, pixel_size_um: float | None, z_step_um: float
) -> bytes:
    """One stack as an ImageJ hyperstack, in memory (D14).

    ``spacing`` only with more than one plane, ``resolution`` and ``unit`` only with
    a known pixel size: a calibration is never invented. tifffile writes a
    resolution of 1 when given none, which ImageJ reads as 1 µm per pixel when the
    unit says µm, so without a pixel size the unit is left out too and ImageJ says
    pixels. ImageJ's axes need a 3-D array, so a stack of one plane is still
    ``ZYX`` with ``Z = 1``.
    """
    planes = np.asarray(stack)
    if planes.ndim != 3:
        raise ValueError(f"a stack is ZYX; this one has shape {planes.shape}")
    metadata: dict[str, Any] = {"axes": "ZYX"}
    if planes.shape[0] > 1:
        metadata["spacing"] = float(z_step_um)
    kwargs: dict[str, Any] = {}
    if pixel_size_um is not None:
        metadata["unit"] = "um"
        kwargs["resolution"] = (1.0 / pixel_size_um, 1.0 / pixel_size_um)
    buffer = io.BytesIO()
    tifffile.imwrite(buffer, planes, imagej=True, metadata=metadata, **kwargs)
    return buffer.getvalue()


class LiLiTToolLayout:
    """The files and companions of one time-lapse, under ``<run folder>/<folder>``.

    Args:
        run_dir: The run document's folder.
        folder: ``timelapse/<token>``, POSIX, relative to ``run_dir``.
        channels: The plan's channels, in order (``("current",)`` with none named).
        pixel_size_um: Written in the files and the companions; ``None``: none is.
        z_step_um: The stacks' Z spacing.
        interval_s: The companions' ``TimeIncrement``.
        baselines_um: Position -> its baseline, the companions' ``StageLabel``.
    """

    def __init__(
        self,
        run_dir: Path,
        folder: str,
        *,
        channels: Sequence[str],
        pixel_size_um: float | None,
        z_step_um: float,
        interval_s: float,
        baselines_um: Mapping[str, Vector3],
    ) -> None:
        self._run_dir = run_dir
        self._folder = folder
        self._root = resolve_in_run(run_dir, folder)
        self._channels = tuple(channels)
        self._pixel_size_um = pixel_size_um
        self._z_step_um = z_step_um
        self._interval_s = interval_s
        self._baselines = dict(baselines_um)
        #: Positions in the order they were first written: the root companion's order.
        self._positions: list[str] = []
        self._records: dict[tuple[str, int, str], FileRecord] = {}

    @property
    def root(self) -> Path:
        """The folder of the stacks, resolved once."""
        return self._root

    def write(
        self, position: str, t: int, channel: str, stack: npt.NDArray[Any]
    ) -> str:
        """Write one stack whole and keep its record; its path relative to the run folder.

        Raises:
            OSError: The file could not be written (``write_atomically``'s errors).
            ValueError: The stack is not 3-D.
        """
        planes = np.asarray(stack)
        data = encode_stack(
            planes, pixel_size_um=self._pixel_size_um, z_step_um=self._z_step_um
        )
        name = file_name(t, channel)
        write_atomically(self._root / position / name, data)
        self._keep(
            FileRecord(
                position=position,
                t=t,
                channel=channel,
                name=name,
                planes=int(planes.shape[0]),
                height=int(planes.shape[1]),
                width=int(planes.shape[2]),
                dtype=str(planes.dtype),
            )
        )
        return f"{self._folder}/{position}/{name}"

    def restore(self, files: Iterable[str]) -> int:
        """Take the files of an earlier attempt into the records; how many were taken.

        ``files`` are run-relative paths, as the visits recorded them. Each is read
        for its header only (its planes, shape and dtype). One that is not this
        layout's, is missing or cannot be read is left out, logged at WARNING: the
        companion then lists one time point fewer, and the visit's line keeps it.
        """
        taken = 0
        for relative in files:
            record = self._record_of(relative)
            if record is not None:
                self._keep(record)
                taken += 1
        return taken

    def end_time_point(self, t: int) -> None:
        """Write the companions: every position's, then the root's."""
        self._companions()

    def close(self) -> None:
        """Write the companions once more."""
        self._companions()

    # --- inside ---------------------------------------------------------------------

    def _keep(self, record: FileRecord) -> None:
        if record.position not in self._positions:
            self._positions.append(record.position)
        self._records[(record.position, record.t, record.channel)] = record

    def _record_of(self, relative: str) -> FileRecord | None:
        prefix = f"{self._folder}/"
        rest = relative[len(prefix) :] if relative.startswith(prefix) else ""
        parts = rest.split("/")
        matched = _NAME.match(parts[-1]) if len(parts) == 2 else None
        if matched is None or matched.group(2) not in self._channels:
            _LOG.warning(
                "timelapse: %s is not a file of %s: left out", relative, prefix
            )
            return None
        position = parts[0]
        problem = ""
        try:
            with tifffile.TiffFile(self._root / position / parts[1]) as tiff:
                series = tiff.series[0]
                shape = tuple(int(n) for n in series.shape)
                dtype = str(series.dtype)
        except (OSError, ValueError, tifffile.TiffFileError) as exc:
            problem = f"{type(exc).__name__}: {exc}"
        if problem:
            _LOG.warning(
                "timelapse: %s cannot be read (%s): left out", relative, problem
            )
            return None
        if len(shape) == 2:
            shape = (1, *shape)
        if len(shape) != 3:
            _LOG.warning("timelapse: %s is no ZYX stack %s: left out", relative, shape)
            return None
        return FileRecord(
            position=position,
            t=int(matched.group(1)),
            channel=matched.group(2),
            name=parts[1],
            planes=shape[0],
            height=shape[1],
            width=shape[2],
            dtype=dtype,
        )

    def _companions(self) -> None:
        """Each position's companion (bare names), then the root's (``<position>/``), atomically.

        A position with no complete time point has none, and the root has none while
        no position has one: a companion with no image crashes Bio-Formats.
        """
        records = list(self._records.values())
        every: list[Image] = []
        for position in self._positions:
            images = images_of(records, position, self._channels)
            if not images:
                continue
            every += images
            self._write_companion(self._root / position / COMPANION_NAME, images, "")
        if every:
            self._write_companion(self._root / COMPANION_NAME, every, None)

    def _write_companion(
        self, path: Path, images: list[Image], prefix: str | None
    ) -> None:
        text = build_ome(
            images,
            channels=self._channels,
            prefix=(lambda _image: "")
            if prefix is not None
            else (lambda image: f"{image.position}/"),
            baselines_um=self._baselines,
            pixel_size_um=self._pixel_size_um,
            z_step_um=self._z_step_um,
            interval_s=self._interval_s,
            creator=f"smc {smc.__version__}",
        )
        write_atomically(path, text.encode("utf-8"))
