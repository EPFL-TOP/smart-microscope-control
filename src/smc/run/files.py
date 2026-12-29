"""The files a stage writes next to the run document (m3 §3.6).

The run document names what a stage produced (a cells file, a TIFF, a report)
by a path relative to the run folder, and a run folder is copied between PCs
and attached to issues. So this module holds the three things every stage
needs and none should write twice:

* **a write that is never half-done** (``write_atomically``, FM-38): the old
  file or the whole new one, never a prefix of it, even after a Ctrl-C or a
  full disk;
* **a name that is new for every run** (``new_token``), so a file that a
  ``done`` result names is never rewritten by the next run;
* **a path that cannot leave the folder** (``relative_to_run``,
  ``resolve_in_run``): a document written on Windows must be refused on macOS
  and the reverse, and a document copied from elsewhere must not make a stage
  read or write outside its folder, or open a device instead of a file
  (``RESERVED_NAMES``, FM-24).

Nothing here imports ``smc.plugins`` or ``smc.hardware``: the run document and
the plugins depend on this module, not the reverse.
"""

from __future__ import annotations

import os
import secrets
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any, TypeVar

__all__ = [
    "RESERVED_NAMES",
    "AtomicWriteError",
    "append_lines",
    "new_token",
    "relative_to_run",
    "resolve_in_run",
    "retry_on_permission_error",
    "temporary_path",
    "write_atomically",
]

T = TypeVar("T")

#: Windows refuses to read or replace a file that antivirus or a search indexer
#: holds open for a moment (``PermissionError``), and the file was written a
#: moment ago (FM-24): a few short waits, not a lost result. As
#: ``_mm_child._write``.
_LOCK_TRIES = 5
_LOCK_WAIT_S = 0.05

#: The names Windows keeps for devices, in upper case: a file named ``NUL.tif``
#: is the null device there, and opening ``COM3.tif`` waits on a serial port, so
#: no part of a path that smc opens may be one, on any OS (FM-24). The list is
#: smc's own: ``PurePath.is_reserved`` is deprecated in Python 3.13.
RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{n}" for n in range(10)}
    | {f"LPT{n}" for n in range(10)}
)
#: Windows takes these for devices too: the console's two streams and the ports numbered in
#: superscript. No name that smc writes can hold them, so only the reader of a path asks.
_DEVICE_SPELLINGS = RESERVED_NAMES | frozenset(
    {"CONIN$", "CONOUT$"}
    | {
        f"{port}{digit}"
        for port in ("COM", "LPT")
        for digit in (
            "\N{SUPERSCRIPT ONE}",
            "\N{SUPERSCRIPT TWO}",
            "\N{SUPERSCRIPT THREE}",
        )
    }
)


class AtomicWriteError(OSError):
    """``write_atomically`` could not write the file; it is as it was.

    ``kept`` is the temporary file that holds the whole new content when only
    the final rename failed (so the caller can tell the operator where it is),
    ``None`` when nothing was kept. The cause is the ``OSError`` this was
    raised from; ``errno``, ``strerror`` and ``filename`` are the cause's.
    """

    def __init__(self, cause: OSError, kept: Path | None = None) -> None:
        super().__init__(cause.errno, cause.strerror, cause.filename)
        self.cause = cause
        self.kept = kept

    def __reduce__(self) -> tuple[Any, ...]:
        # Rebuilt from the arguments, not from OSError's own ``args``, so that
        # ``kept`` survives a worker process (pickle) as the errors of
        # ``smc.hardware`` do.
        return (type(self), (self.cause, self.kept))


def write_atomically(path: Path, data: bytes, *, make_parents: bool = True) -> None:
    """Replace ``path`` by ``data`` so that it is either the old file or the new one (FM-38).

    A temporary file in the same folder, created with ``O_EXCL`` and the mode
    a plain write gives (``mkstemp``'s 0600 would survive the rename), then
    ``os.replace``, all in one ``try`` so that a Ctrl-C between two blocks does
    not leave a file nothing names. On a failure the temporary file is
    removed, except when only the rename failed: it then holds the whole new
    content, so it is kept and the error names it. The rename is retried on
    ``PermissionError`` (FM-24).

    Args:
        path: The file to write.
        data: Its whole new content.
        make_parents: Create the missing folders above ``path`` first. The run
            document passes ``False``: a mistyped ``--run-doc`` folder is
            refused, not created. The folders are made inside the same
            ``try``, so a parent that is a file is an ``AtomicWriteError``
            with no temporary file, like any other failure.

    Raises:
        AtomicWriteError: The file could not be written; it is as it was.
            ``kept`` is set when only the rename failed.
    """
    temporary = temporary_path(path)
    renaming = False
    opened = False
    try:
        if make_parents:
            path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
            0o666,
        )
        opened = True
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        renaming = True
        retry_on_permission_error(lambda: os.replace(temporary, path))
    except BaseException as exc:
        if renaming and isinstance(exc, OSError):
            raise AtomicWriteError(exc, kept=temporary) from exc
        # ``O_EXCL`` refused a name that is already there: it is not ours to remove.
        if opened or not isinstance(exc, FileExistsError):
            with suppress(OSError):
                temporary.unlink()
        if isinstance(exc, OSError):
            raise AtomicWriteError(exc) from exc
        raise


def append_lines(path: Path, texts: Sequence[str]) -> None:
    """Append ``texts`` to ``path``, one a line, in one write; no line, no file (FM-352).

    For a log that is only ever appended: a crash loses the line being written and no
    other, so a last line that a crash or a power cut left without its newline is ended
    first and the new ones are not glued to it. The file is opened and closed at each
    call, so it is flushed at once, and the open is retried on ``PermissionError``
    (FM-24). It makes no folder: the caller's run folder is there, and one that is not
    is a failure to say, not a tree to make.

    Raises:
        OSError: The file could not be read or written.
    """
    if not texts:
        return
    data = "".join(f"{text}\n" for text in texts).encode("utf-8")
    with retry_on_permission_error(lambda: path.open("a+b")) as handle:
        if handle.seek(0, os.SEEK_END) > 0:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                data = b"\n" + data
        handle.write(data)


def temporary_path(path: Path) -> Path:
    """The file ``write_atomically`` writes first, beside ``path``: ``.<name>.<8 hex>.smc-tmp``.

    It is 18 characters longer than ``path``'s own name, so it is the longest
    path a write makes: a caller that checks a path against Windows' MAX_PATH
    asks for this one, and the name is made here only so that the check and
    the write cannot differ.
    """
    return path.with_name(f".{path.name}.{secrets.token_hex(4)}.smc-tmp")


def retry_on_permission_error(action: Callable[[], T]) -> T:
    """``action()``, tried five times while it raises ``PermissionError``.

    A file that antivirus or an indexer holds open for a moment is refused, on
    Windows, to a read as well as to a rename (FM-24). The waits are 0.05 s;
    the last refusal is raised, and any other error at once.
    """
    attempt = 1
    while True:
        try:
            return action()
        except PermissionError:
            if attempt == _LOCK_TRIES:
                raise
            attempt += 1
            time.sleep(_LOCK_WAIT_S)


def new_token() -> str:
    """Twelve hex digits, new for every run of a stage.

    A file that a ``done`` result names is never rewritten (§2.3): the next run
    writes under another token, so a reader holding the old result still finds
    the old file.
    """
    return uuid.uuid4().hex[:12]


def relative_to_run(run_dir: Path, path: Path) -> str:
    """``path`` relative to ``run_dir``, as POSIX text on every OS (FM-24).

    Results name their files by this text, and the document is read on
    another OS than it was written on, so it never holds a backslash that
    came from a ``Path``.

    Raises:
        ValueError: ``path`` is not inside ``run_dir``, or is ``run_dir``
            itself.
    """
    relative = _below(path, run_dir)
    if relative is None:
        # macOS: a tmp folder is /var/... and resolves to /private/var/...; a
        # symlinked run folder is the same thing. Compare what both point at.
        relative = _below(path.resolve(), run_dir.resolve())
    if relative is None:
        raise ValueError(f"{path} is not inside the run folder {run_dir}")
    if not relative.parts:
        raise ValueError(f"{path} is the run folder itself, not a file in it")
    return relative.as_posix()


def _below(path: Path, folder: Path) -> PurePath | None:
    """``path`` relative to ``folder`` when it is lexically below it, else ``None``.

    A ``..`` in the result is not below anything: ``folder/a/../../x`` starts
    with ``folder`` and is outside it, so it is left to the resolved check.
    """
    try:
        relative = path.relative_to(folder)
    except ValueError:
        return None
    return None if ".." in relative.parts else relative


def resolve_in_run(run_dir: Path, relative: str) -> Path:
    """The absolute path of ``relative`` inside ``run_dir``; never one outside it.

    A run document may have been copied from elsewhere or written on another
    OS, and its paths are text: an absolute one, a drive, a ``..`` or a
    symlink must not make a stage read or write outside its folder, and a
    device's name must not make it wait on a port that is not a file. Both path
    flavours are consulted whatever the OS, so a Windows drive is refused on
    macOS too, and a ``..`` written with backslashes on Linux.

    Raises:
        ValueError: The text is empty, blank or holds a NUL; is absolute or
            has a drive in either flavour; has a ``..`` part or one that
            Windows takes for a device (``RESERVED_NAMES`` and the console's and
            superscript ports' names, whatever follows a ``.`` or a ``:``);
            cannot be resolved (the OS refused); is ``run_dir``
            itself once resolved; or leads outside it through a symlink. Every
            message starts with the text, quoted.
    """
    if not relative.strip() or "\x00" in relative:
        raise ValueError(
            f"{relative!r} is not a path in the run folder: it is empty, blank "
            f"or holds a NUL character"
        )
    posix = PurePosixPath(relative)
    windows = PureWindowsPath(relative)
    if posix.anchor or windows.anchor or windows.drive:
        raise ValueError(
            f"{relative!r} is absolute or names a drive; run-folder paths are "
            f"relative to the run folder"
        )
    if ".." in posix.parts or ".." in windows.parts:
        raise ValueError(
            f"{relative!r} has a '..' part; run-folder paths stay inside the run folder"
        )
    if any(
        part.split(".", 1)[0].split(":", 1)[0].rstrip().upper() in _DEVICE_SPELLINGS
        for part in (*posix.parts, *windows.parts)
    ):
        raise ValueError(
            f"{relative!r} names a Windows device (CON, NUL, COM1 and the like); "
            f"run-folder paths name files"
        )
    try:
        root = run_dir.resolve()
        resolved = (root / relative).resolve()
    except OSError as exc:
        # Windows re-raises a few network errors out of `resolve` (a share that
        # drops mid-run): the caller is promised a ValueError that names the text.
        raise ValueError(
            f"{relative!r} cannot be resolved in the run folder {run_dir} "
            f"({exc.strerror or exc})"
        ) from exc
    if resolved == root:
        raise ValueError(f"{relative!r} is the run folder itself, not a file in it")
    if not resolved.is_relative_to(root):
        raise ValueError(
            f"{relative!r} leads outside the run folder {run_dir} (through a symlink)"
        )
    return resolved
