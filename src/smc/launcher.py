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

import contextlib
import ctypes
import http.client
import json
import logging
import sys
import threading
import time
import webbrowser
from collections.abc import Callable, Collection, Iterator, Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Literal, NamedTuple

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
    "NOT_STARTED_LINES",
    "OPEN_WAIT_S",
    "PROBE_TIMEOUT_S",
    "RUN_DOCUMENT_NAME",
    "SILENT_WAIT_S",
    "STAND_FILE_ENV",
    "STAND_FILE_TODO",
    "STOPPED_LINE",
    "PageOpener",
    "Refusal",
    "StandFile",
    "StandFileError",
    "ToolProbe",
    "another_stand_refusal",
    "banner_lines",
    "found_line",
    "journal_wanted",
    "no_browser_took_it_line",
    "open_page",
    "opened_line",
    "other_refusal",
    "page_timeout_line",
    "probe_tool",
    "profile_refusal",
    "quick_edit_off",
    "read_stand_file",
    "runs_refusal",
    "silent_refusal",
    "silent_wait_line",
    "stand_file_path",
    "tool_url",
    "wait_for_tool",
]

log = logging.getLogger(__name__)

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

_KEYS: Final = "'profile', 'runs', 'port' and 'journal'"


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
    """What this PC's installation says about its stand: the values ``smc ui`` is typed with.

    ``journal`` is the switch of the record of the pages' actions (m5 §44 D9): ``false`` on a
    stand whose owner does not want it.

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
    journal: Annotated[bool, Field(strict=True)] = True

    @field_validator("runs", mode="before")
    @classmethod
    def _absolute_folder(cls, value: object) -> Path:
        """``~`` expanded, then an absolute path or nothing (FM-78: a relative one is another folder for every process)."""
        if isinstance(value, Path):  # a caller in Python; the file only has text
            value = str(value)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("must be a folder, written as text between quotes")
        if any(ord(char) < 0x20 for char in value):
            # `"D:\runs"` is valid TOML: `\r`, `\n`, `\t` and `\b` are escapes, so the file parses
            # and the value holds a control character. Printing it would overwrite the line in
            # the window, so the sentence names the cause and not the value.
            raise ValueError(
                "holds a control character: a backslash between double quotes is read as an "
                "escape. A Windows path goes between single quotes, as in "
                "runs = 'C:\\smc\\runs'"
            )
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


def journal_wanted(path: Path) -> tuple[bool, str]:
    """Whether this PC records the actions made on the pages, per the stand file at ``path`` (m5 §44 D9).

    No stand file means recorded. A stand file that is there and cannot be read means **not**:
    a stand that switched the record off is never recorded by mistake.

    Returns:
        Whether to record, and the log's line when a file that cannot be read said no
        (``""`` otherwise, a file that says ``journal = false`` included).
    """
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return True, ""
    except OSError as exc:
        return False, (
            f"the actions are not recorded: the stand file {path} cannot be read "
            f"({exc.strerror or type(exc).__name__})."
        )
    try:
        stand = read_stand_file(path)
    except StandFileError as exc:
        return False, f"the actions are not recorded: {exc}"
    return stand.journal, ""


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
        elif key == "journal":
            problems.append("'journal' must be true or false, without quotes")
        else:
            problems.append(f"'{key}' is not valid: {error['msg']}")
    return f"The stand file {path}: " + "; ".join(problems) + "."


# --- the probe: what is on the port -----------------------------------------------------------

ProbeKind = Literal["free", "tool", "silent", "other"]

#: How much of an answer the probe reads: the tool's body is a line, and a program that
#: streams an endless page on the port must not make the probe read it.
_MAX_ANSWER_BYTES: Final = 65536


class ToolProbe(NamedTuple):
    """What one ``GET /smc-ui.json`` on the port found (m5 section 32 D5).

    ``tool`` needs a 200 whose JSON body has ``app == IDENTITY_APP`` and a text ``stand``; any
    other answer is ``other``, so that a page of another program, or a title that changes, is
    never taken for the tool. ``silent`` is a program that holds the port and does not answer
    (a server still starting, one whose loop is busy); ``free`` is nothing listening.
    """

    kind: ProbeKind
    stand: str | None = None  # the identity's, when kind == "tool"
    version: str | None = None
    detail: str = ""  # a few words for the refusal: the status, the exception's class


def probe_tool(port: int, *, timeout_s: float = PROBE_TIMEOUT_S) -> ToolProbe:
    """Ask ``localhost:<port>`` who it is, with ``http.client`` (no proxy setting is ever read).

    ``localhost``, as the server binds it and the docs name it. The refused connection is the
    one answer that means "free"; a timeout means a program is there and says nothing; every
    other failure and every answer that is not the tool's is ``other`` with what it was in
    ``detail``, as text and never the exception (FM-98).
    """
    connection = http.client.HTTPConnection("localhost", port, timeout=timeout_s)
    try:
        connection.request("GET", IDENTITY_PATH)
        response = connection.getresponse()
        status = response.status
        body = response.read(_MAX_ANSWER_BYTES)
    except ConnectionRefusedError:
        return ToolProbe("free")
    except TimeoutError:
        return ToolProbe("silent")
    except (OSError, http.client.HTTPException) as exc:
        return ToolProbe("other", detail=type(exc).__name__)
    finally:
        connection.close()
    if status != 200:
        return ToolProbe("other", detail=f"HTTP {status}")
    try:
        identity = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ToolProbe("other", detail="HTTP 200 that is not the tool's JSON")
    if (
        not isinstance(identity, dict)
        or identity.get("app") != IDENTITY_APP
        or not isinstance(identity.get("stand"), str)
    ):
        return ToolProbe("other", detail="HTTP 200 whose JSON is not the tool's")
    version = identity.get("version")
    return ToolProbe(
        "tool", identity["stand"], version if isinstance(version, str) else None
    )


def wait_for_tool(
    port: int,
    *,
    wait_s: float,
    wait_while: Collection[str] = ("silent",),
    interval_s: float = 0.25,
    probe: Callable[[int], ToolProbe] | None = None,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], object] | None = None,  # an Event's wait returns a bool
) -> ToolProbe:
    """Probe until the answer is a kind not in ``wait_while``, or ``wait_s`` has passed; the last probe.

    D5's wait and the wait after a failed start are for ``silent`` only (nobody there, or
    another program, is an answer); the thread that opens the page waits while ``free`` or
    ``silent``. The wait is in slices of ``interval_s``, never one long sleep, so that a Ctrl-C
    reaches it on Windows (FM-83) and an Event's ``wait`` ends it at once. The defaults are
    looked up at the call (``probe_tool``, ``time.monotonic``, ``time.sleep``), so that a test
    can replace either the argument or the name.
    """
    ask = probe if probe is not None else probe_tool
    now = clock if clock is not None else time.monotonic
    pause = sleep if sleep is not None else time.sleep
    deadline = now() + wait_s
    while True:
        found = ask(port)
        if found.kind not in wait_while:
            return found
        remaining = deadline - now()
        if remaining <= 0:
            return found
        pause(min(interval_s, remaining))


def tool_url(port: int) -> str:
    """The page's address, as the docs and the server's own line name it."""
    return f"http://localhost:{port}/"


def open_page(url: str, *, opener: Callable[[str], bool] | None = None) -> bool:
    """Open ``url`` in the PC's browser; False when none took it or the attempt raised.

    The caller then says the address instead. ``webbrowser.open`` answers True when the system
    accepted the request, not when a page showed: the window always prints the address. Looked
    up at the call, so that a test replaces the argument or the module's function.
    """
    take = opener if opener is not None else webbrowser.open
    try:
        return bool(take(url))
    except Exception:
        # A browser that cannot be found (``webbrowser.Error``), a launcher that fails (OSError):
        # the operator is told the address, which is what matters. Text only (FM-98).
        log.warning("no browser could be asked to open %s", url)
        return False


# --- what the window says ---------------------------------------------------------------------
# Pure functions, in ASCII, one sentence a line, so that a test pins the words and the command
# only prints them (with `_say`: no markup, no wrapping; FM-36, FM-37). A path is `str(path)`,
# never `repr`: every backslash would be doubled (FM-288).

STOPPED_LINE: Final = "The operator's tool has stopped and the stand is released."
NOT_STARTED_LINES: Final = (
    "The operator's tool did not start. The line above says why.",
    "If it does not, copy this window's text to whoever maintains smc on this PC.",
)


class Refusal(NamedTuple):
    """A refusal the operator or the installer can fix: the sentence, then what to do."""

    sentence: str
    todo: str


def banner_lines(stand: str, port: int, *, no_browser: bool) -> list[str]:
    """What the window says before anything heavy is imported, so that it is not blank for seconds."""
    url = tool_url(port)
    return [
        f"The operator's tool for {stand} is starting. This takes a few seconds.",
        f"Open it in a browser: {url}"
        if no_browser
        else f"Its page opens in your browser by itself: {url}",
        "Keep this window open: the tool runs in it.",
        'The stand stays closed until you press "Connect the stand" on the page. '
        "Close NIS-Elements or ZEN first.",
        "To stop the tool, press Ctrl+C in this window and wait for the line "
        f'"{STOPPED_LINE}" Do not close the window with its X before that.',
    ]


def opened_line(port: int) -> str:
    """The page was handed to the browser."""
    return f"Opened {tool_url(port)} in your browser."


def no_browser_took_it_line(port: int) -> str:
    """No browser took the address: the operator opens it."""
    return f"No browser opened by itself: open {tool_url(port)} in a browser."


def page_timeout_line(port: int, wait_s: float) -> str:
    """The server did not answer in time: the operator is told when to try the address."""
    return (
        f"The page did not answer within {wait_s:.0f} s. Open {tool_url(port)} when "
        'this window shows "serving the plate page".'
    )


def silent_wait_line(port: int, wait_s: float) -> str:
    """A program holds the port and has not answered yet: the window says it waits, not that it hangs."""
    return (
        f"Port {port} holds a program that does not answer yet: waiting up to "
        f"{wait_s:.0f} s for it."
    )


def found_line(
    stand: str, version: str | None, port: int, *, no_browser: bool, opened: bool
) -> str:
    """The tool of this PC's stand already answers: nothing is started (exit 0)."""
    who = f"{stand}, smc {version}" if version else stand
    head = f"The operator's tool ({who}) is already running"
    if no_browser:
        return f"{head} at {tool_url(port)}."
    if opened:
        return f"{head}: opened {tool_url(port)} in your browser."
    return f"{head} at {tool_url(port)} - open it in a browser."


def another_stand_refusal(
    port: int, other: str, stand: str, stand_file: Path
) -> Refusal:
    """The port serves the tool of another stand."""
    return Refusal(
        f"Port {port} already serves the operator's tool for {other}, and this PC's "
        f"stand is {stand}.",
        f"Stop that tool, or give the right port as 'port' in {stand_file}.",
    )


def silent_refusal(port: int, stand_file: Path) -> Refusal:
    """A program holds the port and does not answer, even after the wait."""
    return Refusal(
        f"Port {port} is held by a program that does not answer.",
        "If the operator's tool is running and busy, wait a minute and double-click "
        f"again. Otherwise give a free port as 'port' in {stand_file}.",
    )


def other_refusal(port: int, detail: str, stand_file: Path) -> Refusal:
    """Another program answers on the port."""
    return Refusal(
        f"Port {port} is used by a program that is not the operator's tool ({detail}).",
        f"Close that program, or give a free port as 'port' in {stand_file}; if a "
        "service runs the tool, give the same port in its parameters.",
    )


def profile_refusal(profile: str, stand_file: Path) -> Refusal:
    """The sentence ends with a colon: the profile loader's own text follows it."""
    return Refusal(
        f'The stand file names the profile "{profile}", which does not load:',
        f"Correct 'profile' in {stand_file}, or ask whoever installed smc on this PC.",
    )


def runs_refusal(runs: Path, stand_file: Path) -> Refusal:
    """The folder the stand file names for the runs is not there."""
    return Refusal(
        f"The runs folder {runs} does not exist.",
        f"Create it, or correct 'runs' in {stand_file}.",
    )


# --- the thread that opens the page -----------------------------------------------------------

#: What a stopped opener's probe answers, so that the wait ends at once (not in ``wait_while``).
_STOPPED: Final = ToolProbe("other", detail="stopped")


class PageOpener:
    """Open the page once, when the tool of this PC's stand answers; say so, or say the address.

    A daemon thread that polls the probe while nothing answers (``free``: the server is still
    importing; ``silent``: it is starting) and opens the page at the first answer of **this
    PC's stand**, so that the operator is not left with a blank window and a page that is not
    there yet. ``stop()`` ends it: the waits are an ``Event``'s, so it ends at once, and
    the thread never outlives the command by more than the probe in flight (FM-83). It never
    raises into the console: what it cannot do is logged.

    Args:
        port: The tool's port.
        stand: This PC's stand (the profile's ``microscope.name``): another stand's tool that
            answers is not this window's page, and nothing is opened for it.
        say: Prints one line (the command's ``_say``).
        opener: Opens an address, True when a browser took it; ``webbrowser.open`` when None.
        no_browser: Open nothing: the banner gave the address.
    """

    def __init__(
        self,
        port: int,
        stand: str,
        *,
        say: Callable[[str], None],
        opener: Callable[[str], bool] | None = None,
        no_browser: bool = False,
    ) -> None:
        self._port = port
        self._stand = stand
        self._say = say
        self._opener = opener
        self._no_browser = no_browser
        self._took: bool | None = None
        self._stopping = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="smc-page-opener", daemon=True
        )

    @property
    def took(self) -> bool | None:
        """None until the page was handed to a browser; then whether one took it.

        A start that fails after this thread opened the page (a second double-click that lost
        the race: the winner answered while it still imported) must not open it again.
        """
        return self._took

    def start(self) -> None:
        """Start polling."""
        self._thread.start()

    def stop(self) -> None:
        """End the thread: the waits end at once, and the join is for at most a second."""
        self._stopping.set()
        if self._thread.is_alive():
            self._thread.join(1.0)

    def is_alive(self) -> bool:
        """Whether the thread still runs."""
        return self._thread.is_alive()

    def _probe(self, port: int) -> ToolProbe:
        return _STOPPED if self._stopping.is_set() else probe_tool(port)

    def _run(self) -> None:
        try:
            found = wait_for_tool(
                self._port,
                wait_s=OPEN_WAIT_S,
                wait_while=("free", "silent"),
                probe=self._probe,
                sleep=self._stopping.wait,
            )
            if self._stopping.is_set():
                return
            if found.kind in ("free", "silent"):
                self._say(page_timeout_line(self._port, OPEN_WAIT_S))
            elif (
                found.kind == "tool"
                and found.stand == self._stand
                and not self._no_browser
            ):
                took = open_page(tool_url(self._port), opener=self._opener)
                self._took = took
                self._say(
                    opened_line(self._port)
                    if took
                    else no_browser_took_it_line(self._port)
                )
        except Exception as exc:
            log.warning("the page opener stopped: %s: %s", type(exc).__name__, exc)


# --- the console the operator can click in ----------------------------------------------------

_STD_INPUT_HANDLE: Final = -10
_ENABLE_QUICK_EDIT_MODE: Final = 0x0040
_ENABLE_EXTENDED_FLAGS: Final = 0x0080


def _windows_kernel32() -> Any | None:
    """A private ``kernel32`` with the signatures of the three calls, or None off Windows.

    A ``WinDLL`` of its own, not ``ctypes.windll.kernel32``: the argument types set here are for
    these calls, and the shared object is every other library's. A handle is pointer-sized, so
    ``GetStdHandle`` returns a ``c_void_p`` and not the default ``int``.
    """
    # Each answer is in its own branch of an `if sys.platform`: mypy skips the branch of the
    # platform it is not checking for (Linux and macOS have no ``ctypes.WinDLL``), and would
    # call a `return` placed after the `if` unreachable when it checks for Windows.
    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        kernel32.GetConsoleMode.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        kernel32.GetConsoleMode.restype = ctypes.c_int
        kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetConsoleMode.restype = ctypes.c_int
        return kernel32
    else:
        return None


@contextlib.contextmanager
def quick_edit_off(*, kernel32: Any | None = None) -> Iterator[bool]:
    """Clear the console's QuickEdit while the tool this window started runs (m5 section 32 D8).

    A click or a drag in a Windows console with QuickEdit on starts a selection that **freezes
    the process's output until a key is pressed**, and the page's own lines (``connect: ...``,
    STOP's note) are written to that console on the loop that also handles the click on STOP
    (FM-62, FM-148, the Ti2-E). As a service nobody clicks in that console; in a window an
    operator opened, somebody will. The mode is read, QuickEdit cleared (with
    ``ENABLE_EXTENDED_FLAGS``, which Windows requires for the clear to hold), and the mode the
    console had is put back in a ``finally``, whatever ends the block.

    Yields whether the clear was done. It never raises: off Windows, with no console behind the
    input, or when a call fails, it yields False, says so once in the log, and the tool runs
    as it would have (a frozen window is a nuisance, not a reason to refuse to start).

    Args:
        kernel32: A test's stand-in for ``ctypes.windll.kernel32``.
    """
    api = kernel32 if kernel32 is not None else _windows_kernel32()
    if api is None:
        yield False
        return
    handle: Any = None
    original: int | None = None
    cleared = False
    try:
        handle = api.GetStdHandle(_STD_INPUT_HANDLE)
        mode = ctypes.c_uint32()
        if not api.GetConsoleMode(handle, ctypes.pointer(mode)):
            log.warning(
                "the console's input mode cannot be read (no console behind the input?): "
                "a click in this window may freeze it until a key is pressed"
            )
        else:
            original = mode.value
            changed = (original & ~_ENABLE_QUICK_EDIT_MODE) | _ENABLE_EXTENDED_FLAGS
            if api.SetConsoleMode(handle, changed):
                cleared = True
            else:
                log.warning(
                    "the console's QuickEdit cannot be cleared: a click in this window "
                    "may freeze it until a key is pressed"
                )
    except Exception as exc:
        # Text, never the error (FM-98).
        log.warning(
            "the console's QuickEdit cannot be cleared (%s: %s): a click in this window "
            "may freeze it until a key is pressed",
            type(exc).__name__,
            exc,
        )
    try:
        yield cleared
    finally:
        if cleared and original is not None:
            try:
                if not api.SetConsoleMode(handle, original):
                    log.warning("the console's input mode could not be put back")
            except Exception as exc:
                log.warning(
                    "the console's input mode could not be put back (%s: %s)",
                    type(exc).__name__,
                    exc,
                )
