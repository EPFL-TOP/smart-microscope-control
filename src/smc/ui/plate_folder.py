"""The folder a plate is written to: the check that refuses it before anything moves, and the estimate of what it needs (m5 §33, #950).

The operator's tool lets the person at the PC type the folder of the plate on the plate screen.
A plate writes **everything under one folder** (the run document's, §33 D1), so what has to be
checked is one folder: that it can be made and written, that nothing of another plate is in it, that
Windows can hold the longest path the recipe writes inside it, and that the disk has room for an
upper bound of the plate. Each refusal is one sentence in the operator's words, and the check
changes nothing: the only file it writes is a probe, gone at close.

Pure but for the file system calls it names (no Panel, no Bokeh, no session). The numbers of the
estimate are **assumed** and labelled so wherever they are shown; the scan's own disk check at its
start is the authority, minutes later and with the real frames.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path, PurePath
from typing import Final, NamedTuple, TypeVar

import useq

from smc.plugins.scan.algorithm import RESERVED_NAMES
from smc.plugins.scan_plan.algorithm import grid_size
from smc.run.journal import only_a_journal
from smc.ui.tool import LABEL_PLATE_ON

__all__ = [
    "COVERAGE",
    "ESTIMATE_MARGIN",
    "FOLDER_DRIVE",
    "FOLDER_EMPTY",
    "FOLDER_FIXED",
    "FOLDER_HOLDS_A_RUN",
    "FOLDER_HOLDS_FILES",
    "FOLDER_IS_A_FILE",
    "FOLDER_NOT_FULL",
    "FOLDER_NOT_WRITABLE",
    "FOLDER_NO_PARENT",
    "FOLDER_REFUSALS",
    "FOLDER_RESERVED",
    "FOLDER_SAME",
    "FOLDER_SPACE_UNKNOWN",
    "FOLDER_TOO_LONG",
    "FOLDER_TOO_SMALL",
    "FOLDER_UNREADABLE",
    "FOLDER_USED",
    "FOLDER_USED_BARE",
    "ITEMSIZE_ASSUMED",
    "JSON_BYTES_PER_FIELD",
    "OTHER_FRAMES",
    "OVERLAP",
    "RECIPE_LONGEST_PATH_CHARS",
    "RUN_DOCUMENT_NAME",
    "Estimate",
    "FrameBasis",
    "PlateFolder",
    "PlateFolderError",
    "check_open_folder",
    "check_plate_folder",
    "estimate_bytes",
    "human_bytes",
    "typed_folder",
]

#: The longest path the recipe writes inside a plate's folder, with the temporary name that
#: ``write_atomically`` writes first (``temporary_path``, 18 characters more than the name).
#: Measured 63 on the demo-sample walk to the list (``objective-shift/<12 hex>/target/B3_-X.tif``
#: is 45 characters): the walk of ``tests/test_tool_plate_folder_demo.py`` fails when a plugin
#: writes a longer one, and this constant is raised on purpose.
RECIPE_LONGEST_PATH_CHARS: Final = 90
#: The scan's own margin on the disk it needs (``_DISK_MARGIN``).
ESTIMATE_MARGIN: Final = 1.1
#: Frames besides the scan's: the registration's walls, the plate check, the objective shift and
#: the calibration probes (the demo wrote 28). Assumed.
OTHER_FRAMES: Final = 40
#: The run document and the focus map weigh 3 000 bytes a field on the demo. Assumed.
JSON_BYTES_PER_FIELD: Final = 4_000
#: The kept calibration holds no bit depth, so a 16-bit camera is assumed. Assumed.
ITEMSIZE_ASSUMED: Final = 2
#: The scan plan's defaults (a test pins them against ``ScanPlanParams``): a profile's smaller
#: coverage and the clip to a round well only need less, so the estimate is an upper bound.
COVERAGE: Final = 1.0
OVERLAP: Final = 0.1
#: The run document's file name inside a plate's folder: a folder that holds one is another plate's.
RUN_DOCUMENT_NAME: Final = "run.json"

#: How many wells a sentence names before it says ``and 3 more``.
_WELLS_NAMED = 5

FOLDER_EMPTY: Final = "Type the folder this plate is written to."
FOLDER_NOT_FULL: Final = (
    "{text} is not a full path: type it from the drive, for example D:\\Data\\plate-1."
)
FOLDER_RESERVED: Final = (
    "{part} is a name Windows keeps for a device: choose another name."
)
FOLDER_TOO_LONG: Final = (
    "{folder} is {n} characters long and the recipe writes paths of up to {m} "
    "characters inside it: Windows takes {limit} at most. Choose a shorter folder."
)
FOLDER_NO_PARENT: Final = (
    "{parent} does not exist. The tool makes one folder, inside a folder that "
    "exists: check the name{drive}."
)
FOLDER_DRIVE: Final = (
    " (the service does not see mapped drive letters such as Z: use a local drive "
    "or a \\\\server\\share path)"
)
FOLDER_IS_A_FILE: Final = "{folder} is a file, not a folder."
FOLDER_HOLDS_A_RUN: Final = (
    "{folder} holds another plate's run document: a plate is written in a folder "
    "of its own. Type a new folder, for example {suggestion}."
)
FOLDER_HOLDS_FILES: Final = (
    "{folder} already holds files: a plate is written in a folder of its own. "
    "Type a new folder, for example {suggestion}."
)
FOLDER_NOT_WRITABLE: Final = (
    "{folder} cannot be written to ({why}): choose a folder that the service's "
    "account may write."
)
#: Capitalised, unlike the design's draft: the line is shown on its own, red, under the row.
FOLDER_UNREADABLE: Final = "Could not look into {folder}: {why}."
FOLDER_TOO_SMALL: Final = (
    "{where} has {free} free and this plate needs up to {need}: an upper bound for "
    "{wells}, {fields} fields of {width} x {height} pixels at {objective}, with the "
    "registration's and the list's files. Free some space or choose another disk."
)
FOLDER_SPACE_UNKNOWN: Final = (
    "The free space is checked against the scan when you press {button}: no usable "
    "camera calibration is kept for {objective} yet."
)
FOLDER_FIXED: Final = (
    "The recipe has begun: this plate's files are written to {folder}."
)
FOLDER_SAME: Final = "That is the folder in use."
#: What a success says; ``FOLDER_USED_BARE`` is the same sentence without the free space, for a
#: folder whose check a caller did not keep (a page that was handed the folder, not asked).
FOLDER_USED_BARE: Final = "This plate's files go to {folder}."
FOLDER_USED: Final = FOLDER_USED_BARE + " {free} free."

#: What a press on *Use this folder* can be refused with, their placeholders unfilled: the
#: journal keeps these sentences and none of what was typed (m5 §44 D7).
FOLDER_REFUSALS: Final = (
    FOLDER_EMPTY,
    FOLDER_NOT_FULL,
    FOLDER_RESERVED,
    FOLDER_TOO_LONG,
    FOLDER_NO_PARENT,
    FOLDER_IS_A_FILE,
    FOLDER_HOLDS_A_RUN,
    FOLDER_HOLDS_FILES,
    FOLDER_NOT_WRITABLE,
    FOLDER_UNREADABLE,
    FOLDER_TOO_SMALL,
    FOLDER_FIXED,
)

#: What ``{objective}`` says when the estimate has none: the calibration is the objective's.
_THE_MAP_OBJECTIVE = "the map objective"

_T = TypeVar("_T")


class PlateFolderError(Exception):
    """One sentence in the operator's words; ``str(exc)`` is the line shown.

    ``suggestion`` is a folder the operator can use instead, when the refusal has one (a folder
    that holds files or another plate's run document): the line already says it in words, and
    the tool offers it as one press that types it and checks it again (m5 §38 D3.3, #1072's
    F4). The text is the same with or without it.
    """

    def __init__(self, text: str, *, suggestion: Path | None = None) -> None:
        super().__init__(text)
        self.suggestion = suggestion


class FrameBasis(NamedTuple):
    """What the estimate rests on: the map objective's kept calibration."""

    objective: str
    pixel_size_um: float
    shape_px: tuple[int, int]  # (height, width)


class Estimate(NamedTuple):
    """D7's number, and what it was counted from, so that a refusal can say so."""

    need_bytes: int
    fields: int
    wells: tuple[str, ...]
    basis: FrameBasis


class PlateFolder(NamedTuple):
    """A folder the check accepted."""

    path: Path  # absolute, as typed (never resolved: a link in it is the operator's)
    free_bytes: int | None
    note: str  # "" or FOLDER_SPACE_UNKNOWN


def human_bytes(count: int) -> str:
    """``412.0 GB`` from 1e9 bytes, else ``85.7 MB``: decimal, one decimal, as the scan writes its own.

    The scan's disk check says ``free / 1e6`` megabytes, so a number the operator reads here and
    in the scan's refusal is the same number.
    """
    if count >= 1_000_000_000:
        return f"{count / 1e9:.1f} GB"
    return f"{count / 1e6:.1f} MB"


def estimate_bytes(
    plate: str,
    wells: Sequence[str],
    basis: FrameBasis,
    *,
    coverage: float = COVERAGE,
) -> Estimate:
    """What ``wells`` of ``plate`` need on the disk at most: D7's number, never presented as the scan's own.

    ``1.1 x (fields x (h x w x 2 + h x w + 4000) + 40 x h x w x 2)``: the frames at two bytes a
    pixel, a byte a pixel of mosaic PNG at worst, 4 000 bytes of JSON a field, and the other
    frames of the recipe. The grid is the scan plan's (``grid_size``, which ignores the clip to a
    round well) from the camera's frame at the kept pixel size, so it is an upper bound on the
    fields.

    Args:
        plate: A ``useq`` plate name (``96-well``).
        wells: The wells the plate scans; at least one.
        basis: The map objective's kept calibration.
        coverage: The part of a well the grid spans; the plugin's default unless a profile lowers it.

    Raises:
        ValueError: ``useq`` does not know ``plate``, no well is given, or the grid cannot be
            laid (a size that is not finite and positive).
    """
    named = tuple(wells)
    if not named:
        raise ValueError("an estimate needs at least one well")
    width_mm, height_mm = useq.WellPlate.from_str(plate).well_size
    height_px, width_px = basis.shape_px
    rows, columns = grid_size(
        (width_px * basis.pixel_size_um, height_px * basis.pixel_size_um),
        (float(width_mm) * 1000.0, float(height_mm) * 1000.0),
        coverage=coverage,
        overlap=OVERLAP,
    )
    fields = rows * columns * len(named)
    pixels = height_px * width_px
    scan = fields * (pixels * ITEMSIZE_ASSUMED + pixels + JSON_BYTES_PER_FIELD)
    others = OTHER_FRAMES * pixels * ITEMSIZE_ASSUMED
    return Estimate(
        # ``round``: 1.1 x 737 856 000 is 811 641 600.0000001 in floats, and a byte of float noise
        # is not an upper bound worth a ``ceil``.
        need_bytes=round(ESTIMATE_MARGIN * (scan + others)),
        fields=fields,
        wells=named,
        basis=basis,
    )


def typed_folder(text: str) -> Path:
    """D6's step 1: what was typed as an absolute path, as typed (never resolved, FM-24).

    Explorer's *Copy as path* puts one pair of quotes around a path, and a paste carries spaces:
    both are cut; ``~`` is expanded. A relative path is another folder for each process that
    reads it (FM-78), and ``Path("")`` is the working directory, so neither is accepted.

    Raises:
        PlateFolderError: Nothing is typed, or the path is not absolute.
    """
    cut = text.strip()
    if len(cut) >= 2 and cut[0] == cut[-1] == '"':
        cut = cut[1:-1].strip()
    if not cut:
        raise PlateFolderError(FOLDER_EMPTY)
    folder = Path(cut)
    try:
        folder = folder.expanduser()
    except RuntimeError:
        # ``~user`` of a user the PC does not know, or no home: the text stays as typed and is
        # refused below as the relative path it then is.
        folder = Path(cut)
    if not folder.is_absolute():
        raise PlateFolderError(FOLDER_NOT_FULL.format(text=cut))
    return folder


def check_plate_folder(
    text: str,
    *,
    max_path: int | None,
    estimate: Estimate | None,
    suggestion: Path,
) -> PlateFolder:
    """D6's steps 1 to 7, in the order that refuses the cheapest and surest first; nothing is made.

    Args:
        text: What the operator typed.
        max_path: The platform's limit, ``None`` where there is none (the caller reads it from
            ``smc.plugins.plate_walls.loop`` at the call, so that a test sets it).
        estimate: D7's number for the wells, or ``None`` when none can be made (the check then
            passes with a note, and the answer's check makes it, D8).
        suggestion: The dated folder offered when the typed one holds files.

    Raises:
        PlateFolderError: One sentence naming the folder and what to do.
    """
    folder = typed_folder(text)
    _refuse_a_device_name(folder)
    if max_path is not None:
        _refuse_a_long_path(folder, max_path)
    exists = _folder_is_there(folder)
    if exists:
        _refuse_a_folder_that_holds_something(folder, suggestion)
    _refuse_an_unwritable_folder(folder if exists else folder.parent, folder)
    free, note = _free_space(folder, estimate)
    return PlateFolder(path=folder, free_bytes=free, note=note)


def check_open_folder(
    folder: Path, *, max_path: int | None, estimate: Estimate | None
) -> int | None:
    """D8: steps 4, 6 and 7 for the folder in use, with the wells now chosen. Returns its free bytes.

    The folder may have dropped (a share), filled or become read-only since it was chosen, and the
    wells are known only now. Nothing else of the first check is asked again: what it does not
    look at cannot have changed, and the folder's content is the plate's own by now.
    ``max_path`` is the length's limit, which a folder already in use cannot have outgrown and
    which the recipe's own frame check measures exactly: it is accepted so that both checks are
    called alike, and not read.

    Raises:
        PlateFolderError: One sentence naming the folder and what to do.
    """
    del max_path
    exists = _folder_is_there(folder)
    _refuse_an_unwritable_folder(folder if exists else folder.parent, folder)
    free, _note = _free_space(folder, estimate)
    return free


def _why(error: OSError) -> str:
    """The system's reason, in its own words: ``strerror`` is the text, ``str`` the repr that doubles backslashes (FM-288)."""
    return error.strerror or type(error).__name__


def _look(what: Callable[[], _T], folder: Path) -> _T:
    """``what()`` for ``folder``; an ``OSError`` of the file system is a sentence with its reason (FM-116).

    A share that dropped and a folder the service's account may not search answer ``exists``,
    ``is_dir``, ``iterdir`` and ``disk_usage`` with an ``OSError``: a traceback would end the
    handler without a line. The sentence is raised after the handler (FM-98): nothing here
    keeps the system's error, whose traceback would keep these frames.
    """
    problem = ""
    try:
        return what()
    except OSError as exc:
        problem = _why(exc)
    raise PlateFolderError(FOLDER_UNREADABLE.format(folder=folder, why=problem))


def _refuse_a_device_name(folder: Path) -> None:
    """D6's step 2: no part of the path is a name Windows keeps for a device, on every platform.

    ``NUL.txt`` is the null device there whatever follows the first dot, and a plate written under
    one would lose its files, so the answer is the same on the PC and on a laptop (FM-24).
    """
    for part in folder.parts:
        if part == folder.anchor:
            continue
        if part.split(".", 1)[0].rstrip().upper() in RESERVED_NAMES:
            raise PlateFolderError(FOLDER_RESERVED.format(part=part))


def _refuse_a_long_path(folder: Path, max_path: int) -> None:
    """D6's step 3, where there is a limit: the longest path the recipe writes inside the folder.

    #352's rule and #922's check: the folder as typed (never resolved, Windows applies its limit
    to the string it is given), a separator, the longest relative path with its temporary name.
    ``MAX_PATH`` counts the terminating NUL, so a path of ``max_path`` characters is too long.
    """
    length = len(str(folder))
    if length + 1 + RECIPE_LONGEST_PATH_CHARS >= max_path:
        raise PlateFolderError(
            FOLDER_TOO_LONG.format(
                folder=folder,
                n=length,
                m=RECIPE_LONGEST_PATH_CHARS,
                limit=max_path - 1,
            )
        )


def _folder_is_there(folder: Path) -> bool:
    """D6's step 4: the folder exists as a folder (``True``), or it does not and its parent does (``False``).

    One level is made, never a tree: a typo in a drive or a parent is refused and not made twice.
    A file in the folder's place is refused. A drive letter that is not there is named for what
    it usually is, a mapped drive the service does not see.
    """
    if _look(folder.exists, folder):
        if not _look(folder.is_dir, folder):
            raise PlateFolderError(FOLDER_IS_A_FILE.format(folder=folder))
        return True
    parent = folder.parent
    if not (_look(parent.exists, parent) and _look(parent.is_dir, parent)):
        anchor = Path(folder.anchor)
        hint = _drive_hint(folder, lambda: _look(anchor.exists, anchor))
        raise PlateFolderError(FOLDER_NO_PARENT.format(parent=parent, drive=hint))
    return False


def _drive_hint(folder: PurePath, anchor_is_there: Callable[[], bool]) -> str:
    """``FOLDER_DRIVE`` when the folder's drive letter is not there, else nothing.

    A service does not see the drive letters a person maps in Explorer (they belong to the
    person's logon session): a ``Z:`` typed from habit is the commonest reason for a parent that
    does not exist, and the sentence says what to do instead. ``anchor_is_there`` is asked only
    for a drive letter (a UNC share that does not answer is not a mapped drive), and
    ``folder`` is a ``PurePath`` so that a Windows spelling is tested on any platform.
    """
    drive = folder.drive
    is_a_letter = len(drive) == 2 and drive[1] == ":"
    return FOLDER_DRIVE if is_a_letter and not anchor_is_there() else ""


def _refuse_a_folder_that_holds_something(folder: Path, suggestion: Path) -> None:
    """D6's step 5: an existing folder holds nothing; another plate's run document is named so.

    A plate is copied to the lab's share whole and read there, so it is a folder of its own: a
    folder that already holds files would mix two plates' files, and a ``run.json`` is a plate's
    document, which the session would refuse anyway (``new_run``) with less help. The suggestion
    is a folder the operator can type.
    """
    # A journal alone is no plate's files (m5 §44 D11): the operator never made it, and a
    # folder chosen, left and chosen again holds one.
    if _look(lambda: only_a_journal(entry.name for entry in folder.iterdir()), folder):
        return
    document = folder / RUN_DOCUMENT_NAME
    template = (
        FOLDER_HOLDS_A_RUN if _look(document.exists, document) else FOLDER_HOLDS_FILES
    )
    raise PlateFolderError(
        template.format(folder=folder, suggestion=suggestion), suggestion=suggestion
    )


def _refuse_an_unwritable_folder(probe_in: Path, folder: Path) -> None:
    """D6's step 6: a file made in the folder (or in its parent, for a folder to be made) and gone at close.

    ``os.access`` does not read an ACL on Windows, so the write is the check that does. The
    probe is ``tempfile.TemporaryFile`` looked up at the call: it deletes itself at close on every
    platform and leaves nothing behind when it fails.
    """
    problem = ""
    try:
        with tempfile.TemporaryFile(dir=probe_in):
            pass
    except OSError as exc:
        problem = _why(exc)
    if problem:
        raise PlateFolderError(FOLDER_NOT_WRITABLE.format(folder=folder, why=problem))


def _free_space(folder: Path, estimate: Estimate | None) -> tuple[int, str]:
    """D6's step 7: the free bytes of the nearest folder that exists, against the estimate when there is one.

    ``shutil.disk_usage`` raises ``FileNotFoundError`` for a folder that does not exist yet, which
    is the normal case of a folder to be made, so the nearest ancestor that exists is asked
    (FM-260). With no estimate the check passes with a note, and the answer's check makes it.

    Raises:
        PlateFolderError: The free space cannot be read, or is below the estimate.
    """
    where = folder
    while not _look(where.exists, where) and where.parent != where:
        where = where.parent
    free = _look(lambda: shutil.disk_usage(where).free, where)
    if estimate is None:
        note = FOLDER_SPACE_UNKNOWN.format(
            button=LABEL_PLATE_ON, objective=_THE_MAP_OBJECTIVE
        )
        return free, note
    if free < estimate.need_bytes:
        height, width = estimate.basis.shape_px
        raise PlateFolderError(
            FOLDER_TOO_SMALL.format(
                where=where,
                free=human_bytes(free),
                need=human_bytes(estimate.need_bytes),
                wells=_wells_text(estimate.wells),
                fields=estimate.fields,
                width=width,
                height=height,
                objective=estimate.basis.objective or _THE_MAP_OBJECTIVE,
            )
        )
    return free, ""


def _wells_text(wells: Sequence[str]) -> str:
    """``A1, B2`` and, past five, ``A1, B2, C3, D4, E5 and 3 more``."""
    named = ", ".join(wells[:_WELLS_NAMED])
    more = len(wells) - _WELLS_NAMED
    return f"{named} and {more} more" if more > 0 else named
