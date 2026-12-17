"""The note a process leaves when MTB's logout or login did not return (#1039, m4 §6).

A stuck MTB server accepts no client until somebody restarts it, and the process
that met the hang is the only one that knows: MTB's pipe is there while MTB is
healthy, ``Get-Service`` reads ``Stopped`` about 15 s before the old process is
gone (#1036), and nothing offline tells a stuck server from a healthy one before
connecting. So that process writes one small file, and the next ``smc`` command
on the same PC reads it before it connects and says what it means. The note
never refuses a command: the login is bounded now, and the operator may have
done the recovery already.

The file is kept in the folder the calibrations are kept in, which a stand's PC
sets for every account (``SMC_STAND_DATA``, ``docs/hardware/microscope-pc-setup.md``),
so that a hang met by the service's account is read by the console's. The folder
is found by the rule of ``smc.plugins.kept.stand_data_root``, copied and not
imported: that package pulls the plugin registry in, and ``leave`` runs in a
process that is dying. A test pins that the two agree.

Nothing here raises: a process that cannot write its note is still ending, and a
note that cannot be read must not stop a login (FM-49). Every failure is a
WARNING with its reason, and the text an operator reads is ASCII (FM-20).
"""

from __future__ import annotations

import contextlib
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel

__all__ = ["NOTE_NAME", "StuckNote", "clear", "describe", "leave", "note_path"]

log = logging.getLogger("smc.hardware.zeiss_mtb")

#: The note's file name, in the stand data folder.
NOTE_NAME = "zeiss-mtb-stuck.json"

_STAND_DATA_ENV = "SMC_STAND_DATA"


class StuckNote(BaseModel):
    """What the process that met the hang knew: which call, when, and who."""

    kind: Literal["logout", "login"]
    at_utc: AwareDatetime
    pid: int
    #: The basename of ``sys.argv[0]``, empty when there is none.
    process: str


def _ascii(text: str) -> str:
    """``text`` with every non-ASCII character escaped: a redirected command on Windows prints cp1252 with strict errors (FM-20)."""
    return text.encode("ascii", "backslashreplace").decode("ascii")


def note_path() -> Path | None:
    """The note's file, or ``None`` when the stand data folder cannot be named.

    ``$SMC_STAND_DATA`` (stripped, not blank, absolute once ``~`` is expanded)
    else ``~/.smc/stand-data``. A relative value, which ``kept`` refuses
    because it would be the working directory's (FM-78), and a home folder
    the OS cannot name give ``None``, never an exception.
    """
    try:
        value = os.environ.get(_STAND_DATA_ENV, "").strip()
        if value:
            root = Path(value).expanduser()
            if not root.is_absolute():
                return None
        else:
            root = Path.home() / ".smc" / "stand-data"
        return root / NOTE_NAME
    except (RuntimeError, OSError, ValueError):
        return None


def _is_there(path: Path) -> bool:
    """Whether ``path`` is an entry that can be seen; ``False`` when even that cannot be asked."""
    try:
        return path.exists()
    except OSError:
        return False


def leave(kind: Literal["logout", "login"]) -> Path | None:
    """Write the note for a ``kind`` that did not return; the file, or ``None`` with a WARNING saying why.

    Written to a sibling temporary file and replaced into place, so that a
    process killed half-way leaves the old note or none, never half of one
    (FM-38). Never raises (FM-49).
    """
    path = note_path()
    if path is None:
        log.warning(
            "could not leave a note of the stuck MTB: the folder for it cannot be "
            "named (%s must be an absolute path, or the home folder must exist)",
            _STAND_DATA_ENV,
        )
        return None
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        note = StuckNote(
            kind=kind,
            at_utc=datetime.now(timezone.utc),
            pid=os.getpid(),
            process=Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "",
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(note.model_dump_json(), encoding="utf-8")
        os.replace(temporary, path)
    except Exception as exc:
        # On Windows a note another process holds open refuses the replace
        # (PermissionError): the sibling file must not stay in the shared folder,
        # under a name that carries this process's pid and is never reused.
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        log.warning(
            "could not leave a note of the stuck MTB in %s: %s",
            _ascii(str(path)),
            _ascii(str(exc)),
        )
        return None
    return path


def describe() -> str | None:
    """What the note on this PC says, as the words after ``MTB STUCK:`` of the next command; ``None`` when there is none.

    A note that cannot be read (a file of garbage, a folder in its place, a
    file another process is replacing) is said as that, with its path, so that
    the operator can look at it: the next command still goes on.
    """
    path = note_path()
    if path is None:
        return None
    try:
        note = StuckNote.model_validate_json(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        # No note, or a stand data folder that is a file: nothing can be kept there.
        return None
    except (OSError, ValueError) as exc:  # pydantic's ValidationError is a ValueError
        if isinstance(exc, OSError) and not _is_there(path):
            # A drive that is not ready, a name Windows refuses: no note was
            # ever read, and "MTB STUCK" with a block that stops the server
            # would be a false alarm on every command of the PC.
            log.debug("the stuck-MTB note %s cannot be looked for: %s", path, exc)
            return None
        return (
            f"a note of a stuck MTB is in {_ascii(str(path))} and cannot be read "
            f"({type(exc).__name__}): an earlier smc process probably left MTB stuck, "
            "and MTB accepts no client until it is restarted"
        )
    when = note.at_utc.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    who = _ascii(note.process) if note.process else "unnamed"
    return (
        f"an earlier smc process ({who}, pid {note.pid}) left MTB stuck in its "
        f"{note.kind} at {when}, and MTB accepts no client until it is restarted"
    )


def clear() -> bool:
    """Remove the note; whether there was one to remove. Never raises (FM-49).

    A failure to remove it is a WARNING: the next command would say it again.
    """
    path = note_path()
    if path is None:
        return False
    try:
        path.unlink()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as exc:
        log.warning(
            "could not remove the note of the stuck MTB %s: %s", _ascii(str(path)), exc
        )
        return False
    return True
