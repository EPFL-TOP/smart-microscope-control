"""What a double-click on the stand's PC needs before the operator's tool exists (m5 section 32, #949).

``smc tool`` is ``smc ui`` with the PC's own arguments, read from a small file the installer
wrote (the stand file) instead of typed. This module holds what that needs and nothing heavy:
the stand file, the probe that tells whether the tool already answers on its port, the waits
and the thread that opens the page, and the console setting that keeps a click in the window
from freezing the page. It imports no Panel and no Micro-Manager (stdlib and pydantic only),
so that ``smc`` still starts without the ui extra and a PC that is not set up says so in
a second, not after six seconds of imports.

Every sentence the operator reads is a pure function here, in ASCII and without brackets
that a console would eat, so that a test pins the words and the command only prints them.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised on the 3.10 CI job
    import tomli as tomllib

__all__ = [
    "DEFAULT_PORT",
    "IDENTITY_APP",
    "IDENTITY_PATH",
    "OPEN_WAIT_S",
    "PROBE_TIMEOUT_S",
    "RUN_DOCUMENT_NAME",
    "SILENT_WAIT_S",
    "STAND_FILE_ENV",
    "StandFile",
    "StandFileError",
    "read_stand_file",
    "stand_file_path",
]

STAND_FILE_ENV: Final = "SMC_STAND_FILE"
DEFAULT_PORT: Final = 5006
RUN_DOCUMENT_NAME: Final = "run.json"
#: ``smc.ui.plate_page.serve`` routes it and the probe reads it, from here, so that they cannot drift.
IDENTITY_PATH: Final = "/smc-ui.json"
IDENTITY_APP: Final = "smc-ui"
PROBE_TIMEOUT_S: Final = 3.0
SILENT_WAIT_S: Final = 30.0
OPEN_WAIT_S: Final = 120.0

#: What to do about a stand file that is missing or wrong: the installer's step, or the one who did it.
STAND_FILE_TODO: Final = (
    "Write it as docs/hardware/microscope-pc-setup.md says (The operator's tool on "
    "the desktop), or ask whoever installed smc on this PC."
)

_KEYS: Final = "'profile', 'runs' and 'port'"


class StandFileError(Exception):
    """What is wrong with the stand file, as one sentence; ``todo`` is what to do about it.

    Two attributes and not one long message: the command prints the sentence as a refusal and
    the advice as an ordinary line under it, as its other refusals do.
    """

    todo: str

    def __init__(self, sentence: str, *, todo: str = STAND_FILE_TODO) -> None:
        super().__init__(sentence)
        self.todo = todo


class StandFile(BaseModel):
    """What this PC's installation says about its stand: the three values ``smc ui`` is typed with.

    ``runs`` is read, not checked (m5 section 32 D3): whether the folder exists is the start's to
    say, so that a PC where a service runs the tool needs no runs folder of its own, and another
    reader of the file (#950's default folder for a plate) needs no folder either.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, strict=True)
    ]
    runs: Path
    port: Annotated[int, Field(strict=True, ge=1, le=65535)] = DEFAULT_PORT

    @field_validator("runs", mode="before")
    @classmethod
    def _absolute_folder(cls, value: object) -> Path:
        """``~`` expanded, then an absolute path or nothing (FM-78: a relative one is another folder for every process)."""
        if isinstance(value, Path):  # a caller in Python; the file only has text
            value = str(value)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("must be a folder, written as text between quotes")
        try:
            folder = Path(value.strip()).expanduser()
        except RuntimeError:
            # ``~`` on an account that has no home folder.
            raise ValueError(
                f"{value} names a home folder this account does not have"
            ) from None
        if not folder.is_absolute():
            raise ValueError(
                f"must be an absolute folder (like 'C:\\smc\\runs'), and {value} is not"
            )
        return folder

    @property
    def run_document(self) -> Path:
        """The run document the tool serves: the file the service's ``--run-doc`` names."""
        return self.runs / RUN_DOCUMENT_NAME


def stand_file_path(*, environ: Mapping[str, str], platform: str, home: Path) -> Path:
    r"""Where this PC's stand file is: the variable, else the machine-wide place, else the home.

    The machine-wide place on Windows (``%PROGRAMDATA%\smc\stand.toml``) is read by the service's
    account, the expert's and the operator's alike, as ``SMC_STAND_DATA`` is. An empty variable is
    no path (FM-78: ``Path("")`` is the working directory).
    """
    named = environ.get(STAND_FILE_ENV, "").strip()
    if named:
        return Path(named).expanduser()
    if platform == "win32":
        program_data = environ.get("PROGRAMDATA", "").strip()
        if program_data:
            return Path(program_data) / "smc" / "stand.toml"
    return home / ".smc" / "stand.toml"


def read_stand_file(path: Path) -> StandFile:
    """The stand file at ``path``.

    Read as bytes and decoded as ``utf-8-sig``: Notepad before Windows 10 1903 starts a "UTF-8"
    file with a byte-order mark, which ``tomllib`` refuses at a line that is fine (FM-80), and
    cp1252 or UTF-16, which Notepad also offers, are told from a typo by nobody.

    Raises:
        StandFileError: The file is not there, cannot be read, is not UTF-8 or not TOML (a Windows
            path in double quotes gets its hint), has a key it does not know, lacks one, or
            has a bad value.
    """
    try:
        raw = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        raise StandFileError(
            f"This PC has no stand file: {path} does not exist."
        ) from None
    except OSError as exc:
        raise StandFileError(
            f"The stand file {path} cannot be read ({exc.strerror or type(exc).__name__})."
        ) from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # ``exc.start`` indexes ``exc.object``, which is the data after the mark.
        seen: bytes = exc.object
        line = seen.count(b"\n", 0, exc.start) + 1
        raise StandFileError(
            f"The stand file {path} is not UTF-8 text (line {line}, byte "
            f"0x{seen[exc.start]:02x}). Save it as UTF-8 (Notepad: File > Save As > "
            "Encoding: UTF-8)."
        ) from None
    try:
        data: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        # Text, never the error: nothing here keeps it (FM-98).
        sentence = f"The stand file {path} is not valid TOML: {exc}."
        if "\\" in text:
            # Added because the file holds a backslash and does not parse, not by
            # matching the library's wording, which is its own to change.
            sentence += (
                " A Windows path goes between single quotes, as in "
                "runs = 'C:\\smc\\runs': double quotes read a backslash as an escape."
            )
        raise StandFileError(sentence) from None
    try:
        return StandFile.model_validate(data)
    except ValidationError as exc:
        raise StandFileError(_validation_sentence(path, exc)) from None


def _validation_sentence(path: Path, exc: ValidationError) -> str:
    """One sentence for every problem of the file, each naming its key."""
    problems: list[str] = []
    for error in exc.errors():
        key = str(error["loc"][0]) if error["loc"] else ""
        kind = error["type"]
        if kind == "extra_forbidden":
            problems.append(
                f"it has the key '{key}', which smc does not know "
                f"(the keys are {_KEYS})"
            )
        elif kind == "missing":
            problems.append(f"it has no '{key}' (the keys are {_KEYS})")
        elif key == "port":
            problems.append("'port' must be a whole number from 1 to 65535")
        elif key == "profile":
            problems.append(
                "'profile' must be a profile's name, or the path of a .toml file, "
                "between quotes"
            )
        elif key == "runs":
            problems.append(f"'runs' {error['msg'].removeprefix('Value error, ')}")
        else:
            problems.append(f"'{key}' is not valid: {error['msg']}")
    return f"The stand file {path}: " + "; ".join(problems) + "."
