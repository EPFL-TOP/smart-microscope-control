"""Crop the frames of the Ti2-E's session 10 into the test data of ``objective-shift`` (m3 §34.8.2 D20, #1043).

    python scripts/dev/crop_shift_frames.py
    python scripts/dev/crop_shift_frames.py --run-dir <the run folder> --out <a folder>

The run of 2026-12-15 (plate-to-nis v10, well B3 of a Greiner 24-well glass-bottom plate with
water droplets and old objects) kept, for each of the two edges ``+Y`` and ``-X``, the
10x and the 40x frame taken at one stage position. They are the only frames that hold both
objectives at one position, and they are what put the shift at (+17, -38) um when the walls
gave (-48.1, +51.2) um. They live on the laptop (``local/`` is ignored), 4 MB each: this
script writes what the repository can hold, each file under the 500 KB of the
``check-added-large-files`` hook.

* The 10x frame is cut to its central 480 x 480 px (rows and columns 466 to 945 of 1412), so
  that it still holds the droplets the 40x frame sees and the search around them.
* The 40x frame is binned 2 x 2 by the mean, rounded to ``uint16`` (706 x 706 px), and its
  matrix is doubled. Both crops keep the frame's centre ``((W - 1) / 2, (H - 1) / 2)``, so
  the readbacks of the run stay the readbacks of the crops. The shift they give is the
  full frames' within 0.03 um (measured, m3 §34.8.1).
* Each crop is an ``.npy`` file compressed by the standard library's ``lzma`` (preset 9,
  extreme), no TIFF: a zlib TIFF of the ``-X`` 40x frame is 544 to 575 KB.

Each file is read back and compared with the array it was written from before
``frames.json`` is written, so that a data file that does not hold its frame never leaves
here with a description of one.

Nothing here touches the stand or the run: the run document, the frames and the 40x
calibration document are read, and the output folder is written.
"""

from __future__ import annotations

import argparse
import io
import json
import lzma
import sys
from pathlib import Path, PureWindowsPath
from typing import Any

import numpy as np
import numpy.typing as npt
import tifffile

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUN_DIR = ROOT / "local" / "scans" / "2026-12-15-s12" / "t3"
DEFAULT_OUT = ROOT / "tests" / "data" / "objective-shift-ti2-2026-12-15"
WELL = "B3"
#: The shift the droplets of the two frames give, to add to a position found with the
#: 10x to have it with the 40x (m3 §34.8.1, #1049): written here, never read from the code.
EXPECTED_XY_UM = [17.0, -38.0]
#: The 10x's central rows and columns, inclusive: 480 px about the centre of 1412.
CROP_FIRST_PX = 466
CROP_LAST_PX = 945
BIN = 2
#: The hook of the repository that refuses a file above this.
MAX_BYTES = 500 * 1024


def _read_document(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return document


def _calibration_document(typed: str, run_dir: Path) -> Path:
    """The 40x's calibration document as the run recorded it, wherever the run folder now is.

    The record holds the path as it was typed at the stand, relative to the working
    directory of that day; the folder may have been copied since. The stand's PCs run
    Windows, where the path may be typed with backslashes: the file name is cut by the
    Windows rules, which split on both separators, so a run folder read on this machine
    (macOS, Linux) still finds its document under ``calibrations/``.
    """
    named = Path(typed)
    file_name = PureWindowsPath(typed).name
    for candidate in (
        named,
        ROOT / named,
        run_dir / named,
        run_dir / "calibrations" / file_name,
    ):
        if candidate.is_file():
            return candidate
    raise SystemExit(f"the 40x calibration document {typed} is not under {run_dir}")


def _matrix(document: dict[str, Any]) -> list[list[float]]:
    matrix: list[list[float]] = document["stages"]["camera-calibration"]["result"][
        "matrix_um_per_px"
    ]
    return matrix


def _frame(folder: Path, role: str, file: str) -> npt.NDArray[np.generic]:
    frame: npt.NDArray[np.generic] = tifffile.imread(folder / role / file)
    if frame.ndim != 2 or frame.shape[0] != frame.shape[1]:
        raise SystemExit(f"{role}/{file} is {frame.shape}: a square frame is expected")
    return frame


def _crop_origin(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
    """The central 480 x 480 px; refused unless it is centred on the frame's centre."""
    size = frame.shape[0]
    if size - 1 != CROP_FIRST_PX + CROP_LAST_PX:
        raise SystemExit(
            f"rows and columns {CROP_FIRST_PX} to {CROP_LAST_PX} are not about the "
            f"centre of a {size} px frame: the readback would no longer be the crop's"
        )
    return frame[CROP_FIRST_PX : CROP_LAST_PX + 1, CROP_FIRST_PX : CROP_LAST_PX + 1]


def _bin_target(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.uint16]:
    """2 x 2 means, rounded: the frame's centre stays the centre of the binned one."""
    size = frame.shape[0]
    if size % BIN:
        raise SystemExit(f"a {size} px frame does not bin by {BIN}")
    wide = frame.astype(np.float64)
    binned = wide.reshape(size // BIN, BIN, size // BIN, BIN).mean(axis=(1, 3))
    return np.round(binned).astype(np.uint16)


def _compressed(array: npt.NDArray[Any]) -> bytes:
    buffer = io.BytesIO()
    np.save(buffer, array, allow_pickle=False)
    return lzma.compress(buffer.getvalue(), preset=9 | lzma.PRESET_EXTREME)


def _written(path: Path, array: npt.NDArray[Any]) -> None:
    """Write ``array`` and read it back: the file must hold the array, within the hook's size."""
    data = _compressed(array)
    if len(data) > MAX_BYTES:
        raise SystemExit(
            f"{path.name} is {len(data)} bytes, over the {MAX_BYTES} limit"
        )
    path.write_bytes(data)
    back = np.load(io.BytesIO(lzma.decompress(path.read_bytes())), allow_pickle=False)
    if back.dtype != array.dtype or not np.array_equal(back, array):
        raise SystemExit(f"{path.name} does not hold the array it was written from")


def crop(run_dir: Path, out: Path) -> list[Path]:
    """Write the four crops and ``frames.json`` into ``out``; the paths written."""
    document = _read_document(run_dir / "run.json")
    record = document["stages"]["objective-shift"]["result"]
    well = next(w for w in record["wells"] if w["well"] == WELL)
    folder = run_dir / record["folder"]
    matrix_origin = _matrix(document)
    matrix_target = _matrix(
        _read_document(_calibration_document(record["calibration_target"], run_dir))
    )
    doubled = [[BIN * value for value in row] for row in matrix_target]
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    edges: list[dict[str, Any]] = []
    for edge in well["edges"]:
        side = edge["side"]
        origin_frame, target_frame = edge["origin"], edge["target"]
        origin_name = f"{WELL}_{side}_origin.npy.xz"
        target_name = f"{WELL}_{side}_target.npy.xz"
        origin = _crop_origin(_frame(folder, "origin", origin_frame["file"]))
        target = _bin_target(_frame(folder, "target", target_frame["file"]))
        _written(out / origin_name, origin)
        _written(out / target_name, target)
        written += [out / origin_name, out / target_name]
        edges.append(
            {
                "side": side,
                "origin": {
                    "file": origin_name,
                    "matrix_um_per_px": matrix_origin,
                    "readback_xy_um": [origin_frame["x_um"], origin_frame["y_um"]],
                    "objective": record["origin"],
                },
                "target": {
                    "file": target_name,
                    "matrix_um_per_px": doubled,
                    "readback_xy_um": [target_frame["x_um"], target_frame["y_um"]],
                    "objective": record["target"],
                },
            }
        )
    description = {
        "well": WELL,
        "expected_xy_um": EXPECTED_XY_UM,
        "edges": edges,
    }
    frames = out / "frames.json"
    frames.write_text(json.dumps(description, indent=2) + "\n", encoding="utf-8")
    written.append(frames)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUN_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    for path in crop(args.run_dir, args.out):
        print(f"{path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
