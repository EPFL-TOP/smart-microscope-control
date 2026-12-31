"""``smc`` — the command line is the reference interface of this project.

Every plugin and every hardware capability is reachable from here before it
is reachable from any graphical interface (ADR-0006), because a command line
is scriptable, testable and works over SSH to a microscope PC.
"""

from __future__ import annotations

import codecs
import contextlib
import errno
import gc
import importlib
import ipaddress
import json
import logging
import math
import os
import platform
import secrets
import shutil
import socket
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from types import MappingProxyType, TracebackType
from typing import TYPE_CHECKING, Annotated, Any, Literal, NoReturn, TextIO

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text
from typing_extensions import assert_never

from smc import __version__, launcher
from smc.data.cli import dataset_app
from smc.drive import (
    DriveResult,
    disengage_autofocus,
    engage_autofocus,
    jog_xy,
    jog_z,
    move_xy,
    move_z,
    read_autofocus,
    read_autofocus_offset,
    read_in_range,
    recipe_stand_side,
    set_autofocus_offset,
    set_condenser,
    set_objective,
    switch_light,
    xy_text,
    z_frame_text,
)
from smc.hardware import core as core_mod
from smc.hardware.backends import nikon
from smc.hardware.backends.mm import as_hardware_errors
from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    Channels,
    Condenser,
    LightSource,
    ObjectiveOffset,
    ObjectiveTurret,
    Properties,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    CoreError,
    HardwareError,
    ProfileError,
    SafetyRefusedError,
    StopNote,
    StopOutcome,
    join_names,
    stop_notes,
)
from smc.hardware.microscope import Microscope, MicroscopeState
from smc.hardware.profile import (
    DEMO_NAME,
    ROLES_WITH_A_STOP,
    Profile,
    SafetySection,
    list_profiles,
    search_paths,
)
from smc.hardware.roles import Role
from smc.plugins import (
    ParamsError,
    PluginError,
    PluginNotFoundError,
    Progress,
    ResumeError,
    UpstreamError,
    check_ready,
    check_run_doc,
    describe_params,
    parse_params,
    run_plugin,
)
from smc.plugins import discover as discover_plugins
from smc.plugins import load as load_plugin
from smc.plugins.api import P, Plugin
from smc.plugins.presets import (
    Preset,
    PresetError,
    PresetExistsError,
    PresetFile,
    check_name,
    check_preset,
    command_pairs,
    list_presets,
    load_preset,
    preset_dirs,
    preset_from_document,
    registered_plate,
    save_preset,
)
from smc.recipes import LACKS_HEADLINE, RECIPES, lacks, recipe_named
from smc.run import RunDocument, RunDocumentError, StageRecord, StageStatus

app = typer.Typer(
    name="smc",
    help="Control several microscopes through one layer; run interchangeable tools.",
    no_args_is_help=True,
    rich_markup_mode="rich",
    # A --debug traceback must not dump every frame's locals, the core included.
    pretty_exceptions_show_locals=False,
)
console = Console()

#: Click settings for the commands that take signed numbers: ``-100`` is a
#: distance, not an unknown option. A misspelt option then fails as a bad
#: number or an extra argument, which is still a usage error (exit 2).
_NUMBERS: dict[str, Any] = {"ignore_unknown_options": True}

ProfileOption = Annotated[
    str,
    typer.Option(
        "--profile",
        "-p",
        envvar="SMC_PROFILE",
        help="The profile to open: a name found on the search paths (see smc "
        "profiles) or the path to a .toml file.",
    ),
]
DryRunOption = Annotated[
    bool,
    typer.Option(
        "--dry-run",
        help="Log the move and do not send it: the stage stays where it is.",
    ),
]

if TYPE_CHECKING:
    from smc.discovery.config_build import ConfigPlan
    from smc.ui.controller import PlatePage

    _StreamHandler = logging.StreamHandler[TextIO]
else:  # StreamHandler is subscriptable only from Python 3.11
    _StreamHandler = logging.StreamHandler


class _CliLogHandler(_StreamHandler):
    """The handler the CLI puts on the ``smc`` logger, and on the root when it has none.

    Marked so a leftover one can be replaced. Each command builds new ones on
    ``sys.stderr`` as it is at that moment: ``CliRunner`` swaps the stream for
    every invocation, and a handler bound to an earlier one writes into a
    closed buffer.
    """


class _NoOtherHandler(logging.Filter):
    """Pass a record only when no handler of its own chain would print it.

    This is ``logging.lastResort``'s rule, which a handler on the root turns
    off: a logger with a handler of its own (``smc``, ``pymmcore-plus``) has
    already printed the record, and the propagation that reaches the root
    would print it a second time. A record that finds no handler on the way
    up is the one nobody prints, and the root's handler is then the console's
    only chance to show it (``tornado.application``'s "Uncaught exception").
    """

    def filter(self, record: logging.LogRecord) -> bool:
        node: logging.Logger | None = logging.getLogger(record.name)
        # The root is not "below" itself: its handler is the one asking.
        while node is not None and node.parent is not None:
            if node.handlers:
                return False
            node = node.parent
        return True


@dataclass(frozen=True)
class _Settings:
    """The root options, handed to every command through ``ctx.obj``."""

    debug: bool = False


def _configure_logging(level: int) -> Callable[[], None]:
    """Send the ``smc`` loggers to stderr at ``level``; return the call that undoes it.

    A root logger that has no handler gets the CLI's own for the command's life
    (WARNING, ``LEVEL name: message``, only for a record no other handler of its
    chain prints). Without it, a library's module-level ``logging.debug()``
    (bokeh's "Dropping a patch") runs ``basicConfig()`` mid-session: a handler
    on the root prints every ``smc`` record a second time, then every library's
    DEBUG, on the console of the loop that handles STOP (#624, FM-148). Not a
    ``NullHandler``: a handler on the root turns off ``logging.lastResort``, so
    a library's warning would print nowhere. A root that already has handlers
    (an application's, ``pytest``'s) is left alone, and records still propagate
    to it. The root's level is never touched.

    The undo runs when the command ends and removes only what this call added:
    ``app`` also runs inside other programs (``CliRunner``), where a handler left
    on a stream that was closed turns every later record into a "Logging error"
    traceback.
    """
    logger = logging.getLogger("smc")
    root = logging.getLogger()
    # A command whose undo never ran must not make the next one see "a root that
    # has handlers", nor print through its stale stream.
    for owner in (logger, root):
        for stale in list(owner.handlers):
            if isinstance(stale, _CliLogHandler):
                owner.removeHandler(stale)
    previous_level = logger.level
    handler = _CliLogHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(level)
    root_handler: _CliLogHandler | None = None
    if not root.handlers:
        root_handler = _CliLogHandler(sys.stderr)
        root_handler.setLevel(logging.WARNING)
        root_handler.addFilter(_NoOtherHandler())
        root_handler.setFormatter(
            logging.Formatter("%(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(root_handler)

    def undo() -> None:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
        if root_handler is not None:
            root.removeHandler(root_handler)

    return undo


def _log_ui_at_info() -> Callable[[], None]:
    """Put the ``smc.ui`` logger at INFO, unless it is lower already; return the call that puts its level back.

    The page's outcomes (``connect: ... connected``, a failed Connect, ``disconnect:
    ... released``) and STOP's note are INFO lines, and a service has no ``-v``: at
    the default WARNING its log would hold none of what the page did (m5 §7.1, #305).
    Only this logger: nothing from ``smc.hardware`` changes level, so a device
    command per tick is still not written. ``-v`` and ``--debug`` keep their lower
    levels. Put back when the command ends, as ``_configure_logging``'s undo does:
    ``app`` also runs inside other programs, whose loggers outlive it.
    """
    logger = logging.getLogger("smc.ui")
    previous_level = logger.level
    if logger.getEffectiveLevel() > logging.INFO:
        logger.setLevel(logging.INFO)

    def undo() -> None:
        logger.setLevel(previous_level)

    return undo


# --- output ------------------------------------------------------------------
# Nothing below goes through rich markup (FM-36): exception messages, device
# labels and role lines carry brackets ("[roles.assign]", "[core]") that rich
# would silently drop. Nothing is wrapped either (FM-37): a one-line error
# must stay one line in a redirected log.


def _say(text: str) -> None:
    """Print a line verbatim: no markup, no highlighting, no emoji codes, no wrapping."""
    console.print(text, markup=False, highlight=False, emoji=False, soft_wrap=True)


def _fail(message: str, *, indent: str = "") -> None:
    """Print ``✗ message``; only the mark is styled."""
    console.print(Text.assemble(indent, ("✗ ", "red"), message), soft_wrap=True)


def _ok(message: str) -> None:
    """Print ``✓ message``; only the mark is styled."""
    console.print(Text.assemble(("✓ ", "green"), message), soft_wrap=True)


def _aligned(rows: Sequence[Sequence[str]]) -> list[str]:
    """Columns padded to their widest cell, two spaces apart, no trailing blanks."""
    if not rows:
        return []
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return [
        "  ".join(
            cell.ljust(width) for cell, width in zip(row, widths, strict=True)
        ).rstrip()
        for row in rows
    ]


# --- errors ------------------------------------------------------------------

#: Exit codes (design §9): 1 for a hardware, profile or file error, 2 for a
#: refusal (nothing was sent; Click's usage errors exit 2 as well), 130 for
#: Ctrl-C, as a shell reports a process ended by SIGINT.
_EXIT_ERROR = 1
_EXIT_REFUSED = 2
#: ``smc tool`` only: the tool this window started has ended (m5 §32 D7). Neither a success
#: (0 is "the page of a tool that already ran was opened") nor a failure.
_EXIT_STOPPED = 3
_EXIT_INTERRUPTED = 130

#: In ``ctx.meta``: the stand file ``smc tool`` read, for ``ui_command`` to read it too.
_STAND_FILE_META = "smc.stand_file"


class _Reported:
    """Turn what a command body raises into one ``✗`` line and an exit code.

    Wrapped around the ``with Microscope.open(...)`` block, so the stand is
    released before the line is printed. Ctrl-C is the ``KeyboardInterrupt``
    on which the Executor sent a stop to any move under way (FM-17) and noted
    what that stop did, which the line says (m2 §11.6); there is no signal
    handler (FM-70).

    A class, not a ``@contextmanager`` generator: a generator that converts an
    exception into another keeps the command's frames, and the stand with
    them, in a reference cycle on Python 3.11+ (through contextlib's frame),
    which only the cyclic collector frees, at the exit of the process (#148,
    FM-92). It keeps no exception on ``self`` for the same reason.

    Args:
        ctx: The command's context; ``--debug`` lets every error through,
            so Typer prints the traceback.
        force_hint: What the operator types to force a forceable refusal; it
            replaces the API's ``how_to_force`` (``force=True``).
        after_report: Called with the error once its ``✗`` line is printed,
            for a command that has more to say after it (``doctor``'s
            diagnosis of a stand that would not open). Not called under
            ``--debug``, which prints the traceback instead of the line.
    """

    def __init__(
        self,
        ctx: typer.Context,
        *,
        force_hint: str = "",
        after_report: Callable[[BaseException], None] | None = None,
    ) -> None:
        self._ctx = ctx
        self._force_hint = force_hint
        self._after_report = after_report

    def __enter__(self) -> None:
        return None

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> Literal[False]:
        # Never swallows: it lets the exception through or raises ``typer.Exit``.
        if exc is None or isinstance(
            exc, typer.Exit | typer.Abort | typer.BadParameter
        ):
            return False
        if not isinstance(exc, Exception | KeyboardInterrupt):
            return False
        settings = self._ctx.find_object(_Settings)
        if settings is not None and settings.debug:
            return False
        code = _report(exc, self._force_hint)
        if self._after_report is not None:
            self._after_report(exc)
        raise typer.Exit(code=code) from None


def _report(exc: BaseException, force_hint: str) -> int:
    """Print the one line for ``exc``; return the exit code."""
    if isinstance(exc, SafetyRefusedError):
        fix = f" — {force_hint or exc.how_to_force}" if exc.how_to_force else ""
        _fail(f"{exc.reason}{fix}")
        return _EXIT_REFUSED
    if isinstance(exc, HardwareError):
        _fail(str(exc))
        return _EXIT_ERROR
    if isinstance(exc, KeyboardInterrupt):
        _fail(_interrupted_line(stop_notes(exc)))
        return _EXIT_INTERRUPTED
    # Plugin errors (m3 §1.9): a refusal the operator fixes with a command exits 2,
    # a plugin that does not load, a stand that lacks a capability and a run
    # document that cannot be read or written exit 1.
    if isinstance(exc, PluginNotFoundError | ParamsError | UpstreamError | ResumeError):
        _fail(str(exc))
        return _EXIT_REFUSED
    if isinstance(exc, PluginError | RunDocumentError):
        _fail(str(exc))
        return _EXIT_ERROR
    # The plate page's server that ended alone (m3 §15.3). Looked up, not imported:
    # `smc` starts without the ui modules, and the error exists only once they are.
    controller = sys.modules.get("smc.ui.controller")
    if controller is not None and isinstance(exc, controller.PageServerError):
        _fail(str(exc))
        return _EXIT_ERROR
    _fail(
        f"unexpected {type(exc).__name__}: {exc} — run it again as smc --debug … "
        "for the traceback, and file an issue"
    )
    return _EXIT_ERROR


def _interrupted_line(notes: Sequence[StopNote]) -> str:
    """The Ctrl-C line: what each stop the interrupt caused did (m2 §11.6, #206).

    It said "any move under way was stopped" whatever the stop did, and on
    the Ti2-E, which refuses every stop, the stage went the full 20000 µm
    (#208, FM-117). The layer sends a move only inside the ``Executor``'s
    ``_move``, and every Ctrl-C there leaves a note; one that leaves the
    stand's ``with`` is also noted with each motion the registry still tracks
    (``Microscope.__exit__``, m2 §11.11 E6). So no note means that no move was
    under way that the layer knows of: the Ti2-E's Z drive never reads busy,
    so a Z move still running there is not tracked (m2 §11.10).
    """
    read = "read the position (smc stage get, smc z get) before the next move"
    if not notes:
        return f"interrupted — no move was under way; {read}"
    # A motion cut into segments runs to the end of its current one, not to the
    # move's target (m2 §11.12 D5).
    cut = {note.motion for note in notes if note.outcome is StopOutcome.rest_not_sent}
    clauses = "; ".join(_note_clause(note, cut=note.motion in cut) for note in notes)
    if any(
        note.outcome not in (StopOutcome.accepted, StopOutcome.rest_not_sent)
        for note in notes
    ):
        read = f"let it finish or stop it with the stand's own controls, then {read}"
    return f"interrupted — {clauses}; {read}"


def _note_clause(note: StopNote, *, cut: bool = False) -> str:
    """One stop of the Ctrl-C line, in the words of m2 §11.6 and §11.12 D5.

    ``cut``: the same motion has a ``rest_not_sent`` note, so a refused stop
    lets it run to the end of its current segment, not to its target.
    """
    name = note.motion
    outcome = note.outcome
    # One branch per outcome, so that a member added later fails here and never
    # falls into another one's text (it read "second Ctrl-C" for every member
    # that had no branch). mypy reports the member with no branch at the
    # `assert_never`; the test of the same name is its twin at run time.
    if outcome is StopOutcome.accepted:
        return f"{name} was stopped"
    if outcome is StopOutcome.refused:
        runs_to = "the end of its current segment" if cut else "its target"
        return (
            f"{name} refuses a stop on this stand ([safety] stop_refused_by), "
            f"so it runs to {runs_to}"
        )
    if outcome is StopOutcome.rest_not_sent:
        return (
            f"the rest of {name}'s move was not sent: the profile cuts it into segments"
        )
    if outcome is StopOutcome.failed:
        return f"the stop of {name} failed, so it may still be moving"
    if outcome is StopOutcome.impossible:
        return f"{name} cannot be stopped from smc, so it may still be moving"
    if outcome is StopOutcome.interrupted:
        return f"the stop of {name} was cut by a Ctrl-C, so it may still be moving"
    if outcome is StopOutcome.still_moving:
        return (
            f"{name} was still tracked as moving when the stand was released; "
            f"close()'s log line says what its stop did"
        )
    assert_never(outcome)


#: Per role whose moves a ``[safety]`` key cuts into segments: how the ``!`` line
#: names its move, and the key (m2 §11.12 D5).
_SEGMENTED_MOVE: Mapping[Role, tuple[str, str]] = MappingProxyType(
    {
        Role.xy_stage: ("an xy_stage move", "max_segment_um"),
        Role.focus: ("a focus move", "max_z_segment_um"),
    }
)
_NO_SEGMENTS: Mapping[Role, float] = MappingProxyType({})


def _stop_refused_line(
    roles: Iterable[Role], segments_um: Mapping[Role, float] = _NO_SEGMENTS
) -> str | None:
    """The ``!`` line before a move on a role whose stop the stand refuses; ``None`` if none.

    Printed once the stand is open and before anything is sent, never in
    dry-run (m2 §11.6): on such a stand, Ctrl-C ends smc and not the move,
    and the operator must know it before the move, not after it.
    ``segments_um`` holds the segment of each role whose key is set: such a
    move ends at the end of its current segment (m2 §11.12 D5).
    """
    declared = set(roles)
    named = [role for role in ROLES_WITH_A_STOP if role in declared]
    if not named:
        return None
    # A role whose moves the profile cuts into segments: Ctrl-C ends the move
    # at the end of the current segment (m2 §11.12 D5).
    segments = "".join(
        f"; but {_SEGMENTED_MOVE[role][0]} is sent in segments of at most "
        f"{segments_um[role]:g} µm ([safety] {_SEGMENTED_MOVE[role][1]}), so Ctrl-C "
        f"ends it at the end of the current segment"
        for role in named
        if role in _SEGMENTED_MOVE and role in segments_um
    )
    return (
        f"! the profile declares that this stand refuses stop() on "
        f"{join_names([role.value for role in named])} ([safety] stop_refused_by): "
        f"once sent, a move runs to its target, and Ctrl-C ends smc, not the move"
        f"{segments}"
    )


def _say_stop_refused(
    safety: SafetySection, roles: Iterable[Role] | None = None
) -> None:
    """Print ``_stop_refused_line`` for ``roles`` the profile declares (every one by default).

    Takes the profile's safety section, not the facade, so that the decision is
    made in one place: the commands that hold a stand pass ``microscope.profile.safety``,
    and ``smc ui`` the profile it has loaded, before any stand is open (m5 §7.1).
    """
    declared = safety.stop_refused_by
    caps = {Role.xy_stage: safety.max_segment_um, Role.focus: safety.max_z_segment_um}
    line = _stop_refused_line(
        declared if roles is None else [r for r in roles if r in declared],
        {role: cap for role, cap in caps.items() if cap is not None},
    )
    if line is not None:
        _say(line)


def tolerate_unencodable_output(stream: TextIO) -> None:
    """Let a non-UTF-8 stream replace what it cannot encode instead of crashing.

    A redirected stream on Windows gets the ANSI code page (cp1252) with
    strict errors, and ``✓`` / ``✗`` have no cp1252 encoding: ``smc doctor >
    f.txt`` used to die with ``UnicodeEncodeError`` (#42). Only the error
    handler changes; the encoding is the one the operator's shell chose.
    """
    try:
        encoding = codecs.lookup(stream.encoding or "").name
    except LookupError:
        encoding = ""
    reconfigure = getattr(stream, "reconfigure", None)
    if encoding != "utf-8" and reconfigure is not None:
        reconfigure(errors="replace")


@app.callback()
def _main(
    ctx: typer.Context,
    verbose: Annotated[
        bool,
        typer.Option(
            "--verbose",
            "-v",
            help="Log on stderr, one line per command sent to a device.",
        ),
    ] = False,
    debug: Annotated[
        bool,
        typer.Option(
            "--debug",
            help="Log everything, and show the traceback instead of the "
            "one-line error.",
        ),
    ] = False,
) -> None:
    """Control several microscopes through one layer; run interchangeable tools."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            tolerate_unencodable_output(stream)
    ctx.call_on_close(
        _configure_logging(
            logging.DEBUG if debug else logging.INFO if verbose else logging.WARNING
        )
    )
    ctx.obj = _Settings(debug=debug)


@app.command()
def version() -> None:
    """Print the versions that matter when reporting a problem."""
    # A version number, not hardware access: the one sanctioned import here.
    import pymmcore_plus  # noqa: TID251

    table = Table(show_header=False, box=None)
    table.add_row("smc", __version__)
    table.add_row("pymmcore-plus", pymmcore_plus.__version__)
    table.add_row("python", platform.python_version())
    table.add_row("platform", platform.platform())
    console.print(table)


@app.command()
def profiles(ctx: typer.Context) -> None:
    """List the profiles found on the search paths, and the search paths.

    Reads files only; no stand is opened. A profile that does not load is
    listed with its error, so its owner sees what to fix; the command still
    succeeds. A TOML file without a microscope table is not a profile and is
    skipped without a word (./pyproject.toml is on the search path).
    """
    with _Reported(ctx):
        found: list[tuple[str, Path | None]] = list(list_profiles())
        if all(name != DEMO_NAME for name, _ in found):
            found = sorted([*found, (DEMO_NAME, None)], key=lambda entry: entry[0])
        lines = _aligned(
            [[name, str(path) if path else "(built in)"] for name, path in found]
        )
        for line, (_, path) in zip(lines, found, strict=True):
            _say(line)
            if path is not None and (error := _load_error(path)):
                _fail(error, indent="  ")
        _say("Search paths:")
        for directory in search_paths():
            _say(f"  {directory}" + ("" if directory.is_dir() else " (not found)"))


def _load_error(path: Path) -> str:
    """Why the profile at ``path`` does not load, on one line; empty when it loads."""
    try:
        Profile.load(path)
    except ProfileError as exc:
        message = str(exc).removeprefix(f"{path}: ")
    else:
        return ""
    return " ".join(line.strip() for line in message.splitlines() if line.strip())


@app.command()
def devices(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """List the loaded devices and the roles they fill, then the role table.

    The table shows, for each role, the device chosen, the other candidates
    and where the choice came from, so a wrong pick can be fixed in the
    profile.
    """
    with _Reported(ctx), Microscope.open(profile) as microscope:
        filled: dict[str, list[str]] = {}
        for role in Role:
            label = microscope.roles.get(role)
            if label is not None:
                filled.setdefault(label, []).append(role.value)
        rows = [["label", "type", "library/name", "roles"]]
        rows += [
            [
                device.label,
                device.type,
                f"{device.library}/{device.name}",
                ", ".join(filled.get(device.label, [])),
            ]
            for device in microscope.devices
        ]
        for line in _aligned(rows):
            _say(line)
        _print_roles(microscope)


def _print_roles(microscope: Microscope) -> None:
    """The role table, then each role warning.

    The warnings are logged as well; printing them here keeps them in a
    report whose stderr was not redirected with it.
    """
    _say("Roles")
    for line in microscope.roles.describe():
        _say(f"  {line}")
    for warning in microscope.roles.warnings:
        _say(f"! {warning}")


#: The properties of a focus drive and an XY stage that bound how a move ends: the
#: drive's speed and the distance at which it reads a move as arrived (m2 §16 D8).
#: Micro-Manager's own names, which the Nikon adapter and the demo share.
_DRIVE_SETTINGS = ("Speed", "Tolerance")


def _drive_settings_lines(microscope: Microscope) -> list[str]:
    """``focus <device>: Speed <v>, Tolerance <v>`` and the same for the XY stage (m2 §16 D8).

    Ti2-E session 8 read Z 8 µm off at the end of its moves, and the drive's
    ``Speed`` and ``Tolerance`` were last read on 2026-10-14: a doctor that
    prints them each time shows a change at once. The devices are the ones the
    role map names, never a label in code. A property the device lacks is ``not
    reported`` (a ``get`` of a missing property raises, so the list of the
    device's own properties says first), and a read that fails is ``? (<cause>)``:
    reading these never changes the exit code. A stand with no such role, or
    no property access, prints nothing for it.
    """
    properties = microscope.get(Properties)
    if properties is None:
        return []
    lines: list[str] = []
    for role, what in ((Role.focus, "focus"), (Role.xy_stage, "xy stage")):
        device = microscope.roles.get(role)
        if device is None:
            continue
        names: set[str] | None = None
        listing_failed = ""
        try:
            names = {info.name for info in properties.describe(device)}
        except Exception as exc:
            # Text, never the exception (FM-98); a doctor line is not a failure.
            listing_failed = _one_line(exc)
        values: list[str] = []
        for name in _DRIVE_SETTINGS:
            if names is None:
                values.append(f"{name} ? ({listing_failed})")
            elif name not in names:
                values.append(f"{name} not reported")
            else:
                try:
                    values.append(f"{name} {properties.get(device, name)}")
                except Exception as exc:
                    values.append(f"{name} ? ({_one_line(exc)})")
        lines.append(f"{what} {device}: {', '.join(values)}")
    return lines


def _one_line(error: BaseException) -> str:
    """The first line of ``error``'s message, or its type's name when it has none."""
    text = str(error).strip()
    return text.splitlines()[0] if text else type(error).__name__


def _status_line(microscope: Microscope, state: MicroscopeState) -> str:
    """``Microscope.describe()``'s line, built from a snapshot already taken.

    describe() reads the stand again, and doctor must print the snapshot
    whose errors decide its exit code. The format is describe()'s, kept
    equal by a test; a failed read shows ``?``, its reason is in the errors.
    """
    parts: list[str] = []
    if microscope.has(XYStage):
        xy = state.xy
        parts.append("XY ?" if xy is None else f"XY ({xy.x_um:.1f}, {xy.y_um:.1f}) µm")
    if microscope.has(ZStage):
        parts.append("Z ?" if state.z_um is None else f"Z {state.z_um:.2f} µm")
    if microscope.has(Camera):
        exposure_ms = state.exposure_ms
        parts.append("exposure ?" if exposure_ms is None else f"{exposure_ms:g} ms")
    if microscope.has(Shutter):
        if state.shutter_open is None:
            parts.append("shutter ?")
        else:
            parts.append("shutter open" if state.shutter_open else "shutter closed")
    if microscope.has(Autofocus):
        engaged, locked = state.autofocus_engaged, state.autofocus_locked
        if engaged is None or (engaged and locked is None):
            parts.append("autofocus ?")
        elif not engaged:
            parts.append("autofocus off")
        else:
            parts.append("autofocus locked" if locked else "autofocus on, not locked")
    if state.moving:
        parts.append("moving: " + ", ".join(state.moving))
    if state.halted:
        parts.append("HALTED")
    return " | ".join(parts) or "no stage, camera or shutter"


def _install_dirs(status: core_mod.MicroManagerStatus) -> list[Path]:
    """The install's adapter folder, for the end of the list MMCore searches."""
    return [status.install_dir] if status.install_dir is not None else []


def _nikon_checks(
    config: Path | None, adapter_dirs: Sequence[Path]
) -> list[nikon.StandCheck]:
    """The file checks of each Nikon stand that ``config`` loads (design m2 §7.4)."""
    if config is None:
        return []
    return [
        nikon.check_stand(stand, adapter_dirs)
        for stand in nikon.stands_in_config(config)
    ]


def _print_nikon_readiness(checks: Sequence[nikon.StandCheck]) -> None:
    """The adapter and driver rows of each Nikon stand, before it is opened.

    They are information: a stand that opens is a stand that opens, whatever
    the file checks said, so they never change the exit code.
    """
    for check in checks:
        _say(f"{check.stand.name} ({check.stand.adapter})")
        for line in _aligned([[name, text] for name, text in nikon.readiness(check)]):
            _say(f"  {line}")


def _diagnose_nikon(checks: Sequence[nikon.StandCheck], error: BaseException) -> None:
    """What to check when a Nikon stand's configuration would not open.

    Only for a ``CoreError``, which is what a failed open raises: any other
    error is reported as it always was. It runs once the open has failed and
    MMCore has unloaded what it had loaded, so no probe competes with a core
    for the stand. The diagnosis is help: if it fails itself, that is one more
    line, never the loss of the error it follows.
    """
    if not isinstance(error, CoreError):
        return
    try:
        for check in checks:
            probes = nikon.deep_check(check, extra_path=check.searched)
            _say(f"{check.stand.name}: what to check")
            for line in nikon.diagnosis(check, probes):
                _say(f"  {line}")
    except KeyboardInterrupt:
        # The probe killed its child before it re-raised. Said here, since the
        # report of the body's own Ctrl-C is already behind us.
        _fail("interrupted while checking the stand; the remaining checks were not run")
        raise typer.Exit(code=_EXIT_INTERRUPTED) from None
    except Exception as exc:
        _fail(f"could not diagnose the stand: {exc}")


@app.command()
def doctor(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            "-c",
            help="A Micro-Manager .cfg to test-load as it is, without a profile. "
            "It wins over --profile.",
        ),
    ] = None,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Check that this machine can drive a microscope, or at least the simulator.

    Without --config, it opens the profile and prints its role table and the
    stand's state. Exits 1 when Micro-Manager is missing, the stand does not
    open or a device does not answer a read, so it can gate a session script.
    A role warning is printed and still exits 0. After the stand's state it
    prints the focus drive's and the XY stage's Speed and Tolerance, which bound
    how a move ends (m2 §16); a property the device lacks is "not reported",
    and none of it changes the exit code.

    A configuration that loads a Nikon stand (from the profile, or --config)
    gets its adapter and driver checks printed before it is opened; they never
    change the exit code. When it does not open, what to check follows, with
    Windows' own reason when a DLL will not load.
    """
    st = core_mod.status()
    table = Table(title="Micro-Manager", show_header=False, box=None)
    table.add_row(
        "install", str(st.install_dir) if st.install_dir else "[red]NOT FOUND[/red]"
    )
    table.add_row("device API", st.api_version)
    table.add_row("core", st.core_version)
    table.add_row("adapters", str(len(st.adapters)))
    table.add_row(
        "demo devices",
        "[green]yes[/green]" if st.has_demo_devices else "[yellow]no[/yellow]",
    )
    console.print(table)

    if not st.installed:
        _fail(core_mod.INSTALL_HINT)
        raise typer.Exit(code=1)

    if config is None:
        profile_checks: list[nikon.StandCheck] = []
        with _Reported(
            ctx, after_report=lambda error: _diagnose_nikon(profile_checks, error)
        ):
            loaded = Profile.load(profile)
            # The profile's folders first, then the install: MMCore's order (FM-76).
            profile_checks += _nikon_checks(
                loaded.config_path(),
                [*loaded.adapter_search_dirs(), *_install_dirs(st)],
            )
            _print_nikon_readiness(profile_checks)
            with Microscope.open(loaded) as microscope:
                name = loaded.microscope.name
                _say(f"Profile {name} ({loaded.source or 'built in'})")
                _print_roles(microscope)
                unused = loaded.holder.unused_centre_line
                if unused:
                    _say(unused)
                # The sample the stand has: a rough stand's catalogue completes the
                # file's table (a depth of field per objective, m1 §8 D10), and the
                # facade's profile says so; for every other stand it is the file's.
                stand_sample = microscope.profile.sample
                if stand_sample is not None:
                    # Inside the branch: only this stand loads the module (m1 §8).
                    from smc.testing.sample_stand import sample_lines

                    for line in sample_lines(
                        stand_sample,
                        mirrored=loaded.holder.stage_mirrored is True,
                    ):
                        _say(line)
                if loaded.rough is not None:
                    # Inside the branch, as the sample's: only the rough stand loads
                    # it. After the sample's lines: the plate is what it misbehaves on.
                    from smc.testing.rough_stand import rough_lines

                    for line in rough_lines(loaded.rough, loaded):
                        _say(line)
                if loaded.fake_mtb is not None:
                    # Inside the branch, as the sample's: only this stand loads it.
                    from smc.testing.fake_mtb import fake_mtb_lines

                    for line in fake_mtb_lines(loaded.fake_mtb):
                        _say(line)
                if loaded.replay is not None:
                    # Inside the branch, as the sample's: only a replay loads it.
                    from smc.testing.replay_stand import ReplayCamera, replay_lines

                    camera = microscope.require(Camera)
                    if isinstance(camera, ReplayCamera):
                        for line in replay_lines(camera.replay):
                            _say(line)
                _say_stop_refused(microscope.profile.safety)
                # One read decides the exit code and is the line printed: a
                # flaky device read twice could show "XY ?" beside the ✓.
                state = microscope.state()
                _say(_status_line(microscope, state))
                for line in _drive_settings_lines(microscope):
                    _say(line)
                errors = state.errors
        if errors:
            for error in errors:
                _fail(error)
            raise typer.Exit(code=_EXIT_ERROR)
        _ok(f"{name} loads and answers.")
        return

    target = str(config)
    # With no profile, the install alone is searched for the adapter.
    config_checks = _nikon_checks(config, _install_dirs(st))
    _print_nikon_readiness(config_checks)
    # No profile, so no role: the raw core is read through the same proxy
    # under the name "core" (#120). _Reported wraps the whole block, so the
    # core is released before the one line is printed, and a bug that is not
    # a device fault is reported like on every other command.
    with (
        _Reported(
            ctx, after_report=lambda error: _diagnose_nikon(config_checks, error)
        ),
        core_mod.opened(config) as core,
    ):
        reads = as_hardware_errors(core, "core")
        roles = {
            "camera": reads.getCameraDevice(),
            "xy stage": reads.getXYStageDevice(),
            "focus": reads.getFocusDevice(),
            "autofocus": reads.getAutoFocusDevice(),
            "shutter": reads.getShutterDevice(),
        }
        rt = Table(title=f"Core roles — {target}", show_header=False, box=None)
        for role, device in roles.items():
            rt.add_row(role, device or "[yellow]— not set —[/yellow]")
        # A fault on the position read is a finding, not the end of the
        # inventory: the table still says which device is the XY stage, hence
        # which cable. One read decides the table and the verdict (FM-39).
        fault: HardwareError | None = None
        if roles["xy stage"]:
            try:
                x, y = reads.getXYPosition()
            except HardwareError as exc:
                fault = exc
            else:
                rt.add_row("xy position", f"({x:.1f}, {y:.1f}) µm")
        console.print(rt)
        try:
            if fault is not None:
                raise fault
        finally:
            # Exception -> traceback -> this frame -> this local: a cycle that
            # keeps the core until the cyclic collector (#148, FM-92).
            del fault
    _ok(f"{target} loads and answers.")


@app.command("install-driver")
def install_driver(
    ctx: typer.Context,
    stand: Annotated[str, typer.Argument(help="The stand: ti2 or tie.")],
    source: Annotated[
        Path | None,
        typer.Option(
            "--from",
            help="The driver DLL to copy; default: the one in the vendor's SDK folder.",
        ),
    ] = None,
    to: Annotated[
        Path | None,
        typer.Option(
            "--to",
            help="The folder of the stand's adapter; default: its folder in the "
            "Micro-Manager install.",
        ),
    ] = None,
) -> None:
    """Copy a Nikon stand's driver DLL to the folder its adapter loads it from.

    The Ti2 adapter loads Ti2_Mic_Driver.dll from its own folder, and the copy
    in the Ti2 SDK folder is not enough. This copies, never moves, and never
    overwrites a DLL that differs. The Ti-E adapter finds its driver on the
    system path, so there is nothing to copy for it. Exits 0 when the driver is
    in place, 1 when it is not.
    """
    with _Reported(ctx):
        found = nikon.stand_for_key(stand)
        if found is None:
            keys = ", ".join(known.key for known in nikon.STANDS)
            _fail(f"unknown stand '{stand}'; use one of: {keys}")
            raise typer.Exit(code=_EXIT_REFUSED)
        destination = to
        if destination is None and found.driver.beside_adapter:
            install = core_mod.find_install()
            if install is None:
                _fail(
                    f"there is no Micro-Manager install to take the folder of "
                    f"{found.adapter_file} from; pass --to with that folder"
                )
                raise typer.Exit(code=_EXIT_ERROR)
            if not (install / found.adapter_file).is_file():
                _fail(
                    f"{found.adapter_file} is not in the Micro-Manager install "
                    f"({install}); pass --to with the folder that holds it"
                )
                raise typer.Exit(code=_EXIT_ERROR)
            destination = install
        # A stand whose driver is on the system path is refused before the
        # folder is looked at, so any folder will do for it.
        ok, message = nikon.install_driver(
            found, destination if destination is not None else Path(), source=source
        )
        if not ok:
            _fail(message)
            raise typer.Exit(code=_EXIT_ERROR)
        _ok(message)


@app.command()
def discover(
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help="Folder to (over)write inventory.json and inventory.txt in, "
            "UTF-8. Named after the stand, e.g. local/surveys/nikon-ti2.",
        ),
    ] = None,
    all_adapters: Annotated[
        bool,
        typer.Option(
            "--all-adapters",
            help="List the devices of every installed adapter (slow: loads "
            "every DLL). Default: the lab's adapters and the hinted ones.",
        ),
    ] = False,
    probe_adapter: Annotated[
        str | None,
        typer.Option(
            "--probe-adapter",
            help="Load and initialise every device of ONE adapter. Contacts "
            "the hardware: stand powered, vendor software closed.",
        ),
    ] = None,
    port: Annotated[
        str | None,
        typer.Option(
            "--port",
            help="Serial port to give, before they initialise, to the probed "
            "devices that need one (COM3, /dev/ttyUSB0). Needs --probe-adapter.",
        ),
    ] = None,
    timeout_s: Annotated[
        float,
        typer.Option(
            "--timeout-s",
            min=1.0,
            max=3600.0,
            help="How long the adapter child process may run (1-3600 s).",
        ),
    ] = 180.0,
    no_os: Annotated[
        bool, typer.Option("--no-os", help="Skip serial, USB / PnP and PCI.")
    ] = False,
) -> None:
    """Survey this PC: OS devices, vendor hints, Micro-Manager adapters.

    Read-only: nothing is initialised unless --probe-adapter is given, and
    nothing is written unless --out is. A failing tool or adapter becomes a
    note in the report, never the end of the survey.
    """
    from smc.discovery import inventory
    from smc.discovery import report as report_mod
    from smc.discovery.mm_inventory import check_port

    if not math.isfinite(timeout_s):  # click's range check lets nan through
        _fail(f"--timeout-s must be a number of seconds, not {timeout_s}")
        raise typer.Exit(code=2)
    if port is not None:
        if not probe_adapter:
            _fail("--port needs --probe-adapter")
            raise typer.Exit(code=2)
        try:
            port = check_port(port)
        except ValueError as exc:
            _fail(str(exc))
            raise typer.Exit(code=2) from None
    # --out is checked before the survey and written before the report is
    # printed: a broken pipe or Ctrl-C while printing must not lose the files.
    if out is not None:
        try:
            report_mod.prepare(out)
        except OSError as exc:
            _fail(f"cannot write to {out}: {exc}")
            raise typer.Exit(code=1) from None
    if probe_adapter:
        # Text, not markup: the adapter and the port are what the owner typed.
        where = f" (port {port})" if port is not None else ""
        console.print(
            Text.assemble(
                ("! ", "yellow"),
                f"Probing {probe_adapter}{where}: the stand must be powered and "
                "its vendor software closed.",
            ),
            soft_wrap=True,
        )
    with console.status("Surveying this PC…"):
        inv = inventory(
            all_adapters=all_adapters,
            probe_adapter=probe_adapter,
            probe_port=port,
            include_os=not no_os,
            timeout_s=timeout_s,
        )
    written: tuple[Path, Path] | None = None
    write_error: OSError | None = None
    if out is not None:
        try:
            written = report_mod.write(inv, out)
        except OSError as exc:
            # The survey took minutes: a failed write costs the files, not
            # the report on screen.
            write_error = exc
    for item in report_mod.renderables(inv):
        console.print(item)
    if write_error is not None:
        _fail(f"could not write the survey to {out}: {write_error}")
        # Dropped with its traceback's frame once the line is printed (#148, FM-92).
        del write_error
        raise typer.Exit(code=1)
    if written is not None:
        json_path, text_path = written
        _ok(f"wrote {json_path} and {text_path.name}")


# --- config build ---------------------------------------------------------------
# `smc config build` initialises every device of one adapter, in the adapter child
# of `smc discover`, and writes a Micro-Manager configuration from the ones that
# answer (design m2 §10). Nothing in it moves a stage.

config_app = typer.Typer(
    help="Micro-Manager configuration files.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
app.add_typer(config_app, name="config")

#: ``BUILD_TIMEOUT_S`` of ``smc.discovery.mm_inventory``, which is not imported at
#: module level (it loads pydantic models); a test keeps the two equal.
_BUILD_TIMEOUT_DEFAULT_S = 300.0


def _adapter_name(value: str, option: str) -> str:
    """An adapter named on the command line, or a usage error (exit 2)."""
    from smc.discovery.mm_inventory import check_device_name

    try:
        return check_device_name(value)
    except ValueError as exc:
        said = str(exc).replace("the device name", "the adapter name")
        _fail(f"{option}: {said}")
        raise typer.Exit(code=_EXIT_REFUSED) from None


def _stand_adapter(loaded: Profile) -> str:
    """The adapter of the one Nikon stand the profile's configuration loads.

    Without ``--adapter`` a build needs to know which adapter's devices to
    initialise; guessing among several would contact a stand nobody named.
    """
    config = loaded.config_path()
    if config is None:
        why = f"profile {loaded.microscope.name} loads the demo configuration"
    else:
        stands = nikon.stands_in_config(config)
        if len(stands) == 1:
            return stands[0].adapter
        why = (
            f"{config} loads no Nikon stand"
            if not stands
            else f"{config} loads {len(stands)} Nikon stands: "
            + ", ".join(stand.adapter for stand in stands)
        )
    _fail(
        f"name the stand's adapter with --adapter ({why}; smc discover lists the "
        "installed ones)"
    )
    raise typer.Exit(code=_EXIT_REFUSED)


def _backup_path(out: Path) -> Path:
    return out.with_name(out.name + ".bak")


def _check_build_out(out: Path, *, replace: bool, writing: bool) -> None:
    """Refuse a destination that cannot be written, before anything is initialised.

    The build is minutes of hardware work and the file is its whole result
    (FM-30). An existing file is refused unless it is to be replaced
    (``--force``) or only read (``--dry-run``).
    """
    if out.is_dir():
        _fail(f"{out} is a folder; name the file to write")
        raise typer.Exit(code=_EXIT_REFUSED)
    if not out.parent.is_dir():
        _fail(f"the folder {out.parent} does not exist")
        raise typer.Exit(code=_EXIT_REFUSED)
    if out.exists() and not replace:
        _fail(
            f"{out} exists: pass --force to replace it (its presets, pixel sizes "
            f"and labels are carried over, and it is saved as {_backup_path(out)})"
        )
        raise typer.Exit(code=_EXIT_REFUSED)
    if writing:
        try:
            with tempfile.TemporaryFile(dir=out.parent):
                pass
        except OSError as exc:
            _fail(f"cannot write to {out.parent}: {exc}")
            raise typer.Exit(code=_EXIT_ERROR) from None


def _write_config(out: Path, text: str, *, keep_previous: bool) -> Path | None:
    """Replace ``out`` by ``text``, after saving what was there as ``<out>.bak``.

    The ``.bak`` comes first, so that the previous bytes are saved before they
    are replaced, and both go through a temporary file and ``os.replace``
    (FM-38). When the ``.bak`` cannot be made (Windows antivirus or an editor
    holds it, FM-24), ``out`` is not replaced, and the new text, the result of
    minutes of hardware work, is kept beside it as ``<out>.new``: it must be on
    disk somewhere that the message names (FM-34). The text is UTF-8 with
    ``surrogateescape`` (a carried cp1252 byte comes back as it was) and LF line
    ends on every OS: MMCore loads either (measured).

    Returns:
        The ``.bak`` path when the previous file was saved.

    Raises:
        OSError: ``out`` could not be written; the message says what was kept.
    """

    def write(partial: Path) -> None:
        partial.write_text(
            text, encoding="utf-8", errors="surrogateescape", newline="\n"
        )

    backup = None
    if keep_previous:
        backup = _backup_path(out)
        try:
            _save_backup(out, backup)
        except OSError as exc:
            kept = out.with_name(out.name + ".new")
            why = f"could not save the previous file as {backup}: {exc.strerror or exc}"
            try:
                _replace(kept, write)
            except OSError as second:
                raise OSError(
                    f"{why}; and the new configuration could not be kept as "
                    f"{kept} either: {second.strerror or second}"
                ) from exc
            raise OSError(
                f"{why}; {out} was not replaced, and the new configuration is "
                f"kept as {kept}"
            ) from exc
    _replace(out, write)
    return backup


def _save_backup(out: Path, backup: Path) -> None:
    """Copy ``out`` onto ``backup`` through a temporary file, or leave ``backup`` as it was.

    ``_replace`` would keep the temporary file when the final rename fails and
    word it as "the new file": here that file holds the old bytes, and the
    message would lie about what it is.
    """
    partial = backup.with_name(f".{backup.name}.{secrets.token_hex(4)}.part")
    try:
        shutil.copyfile(out, partial)
        os.replace(partial, backup)
    except BaseException:
        with contextlib.suppress(OSError):
            partial.unlink()
        raise


def _printable(text: str) -> str:
    """``text`` as a UTF-8 console can print it.

    A line carried from the previous file may hold bytes that are not UTF-8,
    read as lone surrogates (``surrogateescape``), which a strict UTF-8 stream
    refuses; the file keeps the bytes, the screen shows a replacement character.
    """
    return text.encode("utf-8", errors="surrogateescape").decode(
        "utf-8", errors="replace"
    )


def _carried_summary(plan: ConfigPlan, out: Path) -> str | None:
    """``carried over from <out>: 3 presets, 2 pixel sizes, labels of 4 devices``."""
    counts = {"preset": 0, "pixel": 0, "labels": 0, "device": 0}
    for block in plan.carried:
        counts[block.kind] += 1

    def many(n: int, one: str, more: str) -> str:
        return f"{n} {one if n == 1 else more}"

    parts = []
    if counts["preset"]:
        parts.append(many(counts["preset"], "preset", "presets"))
    if counts["pixel"]:
        parts.append(many(counts["pixel"], "pixel size", "pixel sizes"))
    if counts["labels"]:
        parts.append(many(counts["labels"], "device's labels", "devices' labels"))
    if counts["device"]:
        parts.append(
            many(
                counts["device"],
                "delay or focus direction",
                "delays or focus directions",
            )
        )
    if not parts:
        return None
    return f"carried over from {out}: " + ", ".join(parts)


@config_app.command("build")
def config_build(
    ctx: typer.Context,
    out: Annotated[
        Path,
        typer.Option(
            "--out",
            help="The configuration file to write, in a folder that exists. An "
            "existing file needs --force: its presets, pixel sizes and labels are "
            "carried over, and it is saved as <out>.bak.",
        ),
    ],
    profile: ProfileOption = DEMO_NAME,
    adapter: Annotated[
        str | None,
        typer.Option(
            "--adapter",
            help="The stand's adapter, whose devices are all initialised. "
            "Default: the one Nikon stand the profile's configuration loads.",
        ),
    ] = None,
    camera_adapter: Annotated[
        str | None,
        typer.Option(
            "--camera-adapter",
            help="The adapter of a camera to add (smc discover lists the "
            "installed ones). Only its cameras, and their hub, are written.",
        ),
    ] = None,
    skip: Annotated[
        list[str] | None,
        typer.Option(
            "--skip",
            help="A device never to load, as the walk names it; repeat it. For "
            "a device that crashes the build.",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Print the configuration and write nothing. An existing --out "
            "is read, to show what is carried over.",
        ),
    ] = False,
    force: Annotated[
        bool,
        typer.Option(
            "--force", help="Replace an existing --out, saved first as <out>.bak."
        ),
    ] = False,
    timeout_s: Annotated[
        float,
        typer.Option(
            "--timeout-s",
            min=1.0,
            max=3600.0,
            help="How long the build child process may run (1-3600 s).",
        ),
    ] = _BUILD_TIMEOUT_DEFAULT_S,
) -> None:
    """Write a Micro-Manager configuration from the devices that answer.

    Initialises every device of the stand's adapter (and the cameras of
    --camera-adapter), so the stand must be powered and its vendor software
    closed. Use --dry-run first. A device that crashes the build is named, and
    --skip leaves it out on the next run. A hub that will not initialise writes
    nothing and prints the likely causes. Nothing here moves a stage.
    """
    from smc.discovery import report as report_mod
    from smc.discovery.config_build import (
        cut_short,
        plan_config,
        read_previous,
        render_config,
    )
    from smc.discovery.mm_inventory import build_section, check_device_name

    def say(text: str) -> None:
        _say(_printable(text))

    # Usage first, then the destination: both before any child starts.
    if not math.isfinite(timeout_s):  # click's range check lets nan through
        _fail(f"--timeout-s must be a number of seconds, not {timeout_s}")
        raise typer.Exit(code=_EXIT_REFUSED)
    skips: list[str] = []
    for name in skip or []:
        try:
            skips.append(check_device_name(name))
        except ValueError as exc:
            _fail(f"--skip: {exc}")
            raise typer.Exit(code=_EXIT_REFUSED) from None
    named_camera = (
        _adapter_name(camera_adapter, "--camera-adapter")
        if camera_adapter is not None
        else None
    )
    named_stand = _adapter_name(adapter, "--adapter") if adapter is not None else None
    with _Reported(ctx):
        loaded = Profile.load(profile)
        stand = named_stand if named_stand is not None else _stand_adapter(loaded)
        search_dirs = loaded.adapter_search_dirs()
    if named_camera is not None and named_camera == stand:
        _fail(
            f"--camera-adapter is the stand's adapter ({stand}): its devices "
            "are initialised once; name the camera's own adapter"
        )
        raise typer.Exit(code=_EXIT_REFUSED)
    _check_build_out(out, replace=force or dry_run, writing=not dry_run)
    try:
        previous = read_previous(out)
    except OSError as exc:
        _fail(f"cannot read {out}: {exc}")
        raise typer.Exit(code=_EXIT_ERROR) from None

    where = stand + (f" and {named_camera}" if named_camera else "")
    console.print(
        Text.assemble(
            ("! ", "yellow"),
            f"Building from {where}: every device is initialised, so the "
            "stand must be powered and its vendor software closed.",
        ),
        soft_wrap=True,
    )
    try:
        with console.status("Building…"):
            run = build_section(
                stand,
                camera=named_camera,
                skip=skips,
                search_paths=search_dirs,
                timeout_s=timeout_s,
            )
    except KeyboardInterrupt:
        # build_section killed the child's whole tree before it re-raised.
        _fail("interrupted — the build child was stopped; nothing was written")
        raise typer.Exit(code=_EXIT_INTERRUPTED) from None

    scan = run.scan
    plan = (
        plan_config(
            scan,
            previous=previous,
            overrides=loaded.roles.assign,
            exclusions=loaded.roles.exclude,
            skip=skips,
        )
        if scan is not None
        else None
    )
    text: str | None = None
    if plan is not None and plan.writable:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        text = render_config(
            plan,
            header=[
                f"Generated by smc config build on {stamp} from {where}",
                f"Profile {loaded.microscope.name}",
            ],
        )

    # The file comes before the report: a broken pipe or a Ctrl-C while the
    # report is printed must not lose minutes of hardware work (FM-30).
    backup: Path | None = None
    write_error: OSError | None = None
    if text is not None and not dry_run:
        try:
            backup = _write_config(out, text, keep_previous=previous is not None)
        except OSError as exc:
            write_error = exc

    if scan is not None:
        for probe in (scan.stand, scan.camera):
            if probe is not None:
                for item in report_mod.probe_renderables(probe):
                    console.print(item)
    notes = [*(scan.notes if scan else []), *(plan.notes if plan else [])]
    for note in [*notes, *run.notes]:
        say(f"- {note}")
    if plan is not None and plan.writable:
        say("Roles")
        for line in plan.roles.describe():
            say(f"  {line}")
        for warning in plan.roles.warnings:
            say(f"! {warning}")
        summary = _carried_summary(plan, out)
        if summary is not None:
            say(summary)
        for block, why in plan.not_carried:
            say(f"! set aside: {block.key}: {why}")

    if write_error is not None:
        _fail(f"could not write {out}: {write_error}")
        # Dropped with its traceback's frame once the line is printed (#148, FM-92).
        del write_error
        raise typer.Exit(code=_EXIT_ERROR)
    if text is None:
        refusals = (
            plan.refusals if plan is not None else ["the build child left no result"]
        )
        for refusal in refusals:
            _fail(_printable(refusal))
        if run.stopped_at and (scan is None or cut_short(scan)):
            say(f"re-run with --skip {run.stopped_at} to leave it out")
            if any("did not finish in" in note for note in run.notes):
                # The deadline stopped it on whatever it was doing: a slow device
                # is not a crashing one, and leaving it out costs the file.
                say(
                    f"or, if {run.stopped_at} was only slow, raise --timeout-s "
                    f"(it was {timeout_s:g} s)"
                )
        raise typer.Exit(code=_EXIT_ERROR)
    if dry_run:
        say(f"--- would write {out} ---")
        for line in text.splitlines():
            say(line)
        return
    saved = f", previous saved as {backup}" if backup is not None else ""
    _ok(f"wrote {out}{saved}")
    say(f"check it with: smc doctor --config {out}")


# --- stage and z ---------------------------------------------------------------
# Every move opens the stand, moves, and releases it: positions are read back
# from the device, never remembered between two commands. No short option
# but -p: with ignore_unknown_options, Click reads "-inf" letter by letter,
# so a registered letter would turn part of a number into an option.

stage_app = typer.Typer(
    help="The XY stage, in µm (X right, Y up).",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
z_app = typer.Typer(
    help="The focus drive, in µm (Z up).",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
app.add_typer(stage_app, name="stage")
app.add_typer(z_app, name="z")

#: For a jog the fix is the CLI flag, not the API's ``force=True``.
_JOG_FORCE_HINT = "re-run with --force if the distance is intended"


def _drive_command(
    ctx: typer.Context,
    profile: str,
    dry_run: bool,
    capability: type,
    action: Callable[[Microscope], DriveResult],
    *,
    force_hint: str = "",
    stop_refused: Sequence[Role] = (),
    refusals: tuple[type[Exception], ...] = (),
) -> None:
    """Open the stand, run one ``smc.drive`` action, print its text (m5 §6.2).

    The page calls the same action (ADR-0006, principle 5), so what a command
    prints is what the page's outcome says. ``capability`` is required before
    anything is printed: a stand without it exits 1 with the facade's text and
    no warning line. ``stop_refused`` are the roles whose refused stop the line
    of ``_say_stop_refused`` names before a move: the four moves of the stage and
    the focus drive pass theirs. A turret, an autofocus and a light pass none: a
    turn is no move of those axes and cannot be stopped at all, a light moves
    nothing, and an engage's Z move is ended by the stop's first act, switching
    the autofocus off, so no refused stop leaves it running (FM-117, m5 §6.2). An
    exception of ``refusals`` is a refusal whose message is the line (exit 2):
    only its text is kept, so no traceback keeps the stand open (FM-92).
    """
    refused: str | None = None
    with (
        _Reported(ctx, force_hint=force_hint),
        Microscope.open(profile, dry_run=dry_run) as microscope,
    ):
        microscope.require(capability)
        if stop_refused and not dry_run:
            _say_stop_refused(microscope.profile.safety, stop_refused)
        try:
            result = action(microscope)
        except refusals as exc:
            refused = str(exc)
    if refused is not None:
        _fail(refused)
        raise typer.Exit(code=_EXIT_REFUSED)
    if not result.reached:
        _fail(result.text)
        raise typer.Exit(code=_EXIT_ERROR)
    _say(result.text)


@stage_app.command("get")
def stage_get(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """Print where the XY stage reports it is, in µm."""
    with _Reported(ctx), Microscope.open(profile) as microscope:
        position = microscope.require(XYStage).position_um()
    _say(xy_text(position))


@stage_app.command("move", context_settings=_NUMBERS)
def stage_move(
    ctx: typer.Context,
    x_um: Annotated[float, typer.Argument(help="The target X, in µm.")],
    y_um: Annotated[float, typer.Argument(help="The target Y, in µm.")],
    dry_run: DryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Move the XY stage to a position in µm; the profile's soft limits apply."""
    _drive_command(
        ctx,
        profile,
        dry_run,
        XYStage,
        lambda microscope: move_xy(microscope, x_um, y_um),
        stop_refused=[Role.xy_stage],
    )


@stage_app.command("jog", context_settings=_NUMBERS)
def stage_jog(
    ctx: typer.Context,
    dx_um: Annotated[
        float, typer.Argument(help="How far to move in X, in µm (negative: left).")
    ],
    dy_um: Annotated[
        float, typer.Argument(help="How far to move in Y, in µm (negative: down).")
    ],
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Move further than the profile's safety.max_jog_um allows.",
        ),
    ] = False,
    dry_run: DryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Move the XY stage by a distance in µm; a long jog needs --force.

    A jog longer than the profile's safety.max_jog_um is refused, because a
    typo in a relative move (1000 for 100) is how a stage leaves the well.
    """
    _drive_command(
        ctx,
        profile,
        dry_run,
        XYStage,
        lambda microscope: jog_xy(microscope, dx_um, dy_um, force=force),
        force_hint=_JOG_FORCE_HINT,
        stop_refused=[Role.xy_stage],
    )


@z_app.command("get")
def z_get(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """Print where the focus drive reports it is, in µm, and the stand's own display."""
    with _Reported(ctx), Microscope.open(profile) as microscope:
        z_um = microscope.require(ZStage).position_um()
        frame = microscope.z_frame()
    _say(z_frame_text(z_um, frame))


@z_app.command("move", context_settings=_NUMBERS)
def z_move(
    ctx: typer.Context,
    z_um: Annotated[float, typer.Argument(help="The target Z, in µm.")],
    dry_run: DryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Move the focus drive to a position in µm; the profile's soft limits apply."""
    _drive_command(
        ctx,
        profile,
        dry_run,
        ZStage,
        lambda microscope: move_z(microscope, z_um),
        stop_refused=[Role.focus],
    )


@z_app.command("jog", context_settings=_NUMBERS)
def z_jog(
    ctx: typer.Context,
    dz_um: Annotated[
        float, typer.Argument(help="How far to move, in µm (negative: down).")
    ],
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Move further than the profile's safety.max_z_jog_um allows.",
        ),
    ] = False,
    dry_run: DryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Move the focus drive by a distance in µm; a long jog needs --force.

    A jog longer than the profile's safety.max_z_jog_um is refused, because a
    typo in a focus jog (1000 for 10) drives the objective into the sample.
    --force passes that guard only: the profile's safety.z_soft_limits_um
    still bound the target.
    """
    _drive_command(
        ctx,
        profile,
        dry_run,
        ZStage,
        lambda microscope: jog_z(microscope, dz_um, force=force),
        force_hint=_JOG_FORCE_HINT,
        stop_refused=[Role.focus],
    )


# --- objective, autofocus and light (m5 §6.2) ------------------------------------
# One command per drive action, each the same smc.drive call as the page's
# control (ADR-0006, principle 5). Only `smc autofocus offset --to` takes a free
# number: finite, then the offset's soft limits (FM-32). None forces a guard: the
# turret's confirmation is the one the operator answers.

objective_app = typer.Typer(
    help="The objective turret; a turn needs --confirm.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
autofocus_app = typer.Typer(
    help="The autofocus (Nikon PFS, Zeiss Definite Focus): engage, disengage, read, "
    "set the offset.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
light_app = typer.Typer(
    help="The light source: on, off, read.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
condenser_app = typer.Typer(
    help="The condenser's turret: read, list, set.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
app.add_typer(objective_app, name="objective")
app.add_typer(condenser_app, name="condenser")
app.add_typer(autofocus_app, name="autofocus")
app.add_typer(light_app, name="light")

#: For a turn the fix is the CLI flag, not the API's ``confirm=True``.
_CONFIRM_HINT = "re-run with --confirm once the stage is clear"

SwitchDryRunOption = Annotated[
    bool,
    typer.Option(
        "--dry-run",
        help="Log the action and do not send it; switching off is sent all the same.",
    ),
]


@objective_app.command("get")
def objective_get(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """Print the objective in the light path, as the turret names it."""
    with _Reported(ctx), Microscope.open(profile) as microscope:
        label = microscope.require(ObjectiveTurret).current()
    _say(f"objective {label!r}")


@objective_app.command("list")
def objective_list(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """Print the turret's labels in position order; the current one is marked."""
    with _Reported(ctx), Microscope.open(profile) as microscope:
        turret = microscope.require(ObjectiveTurret)
        labels = turret.labels()
        current = turret.current()
    for label in labels:
        _say(f"{label!r}  (current)" if label == current else repr(label))


def _offset_text(offset: ObjectiveOffset) -> str:
    """One objective's offset as the read-out prints it; unknown stays ``unknown``, never ``0``."""
    if offset.xy_um is None:
        xy = "xy unknown"
    else:
        # `+ 0.0` turns a `-0.0` read from the profile into `+0.00`.
        x_um, y_um = (value + 0.0 for value in offset.xy_um)
        xy = f"xy ({x_um:+.2f}, {y_um:+.2f}) µm"
    z = "z unknown" if offset.z_um is None else f"z {offset.z_um + 0.0:+.2f} µm"
    text = f"{xy}  {z}"
    return f"{text}  measured {offset.measured}" if offset.measured else text


@objective_app.command("offset")
def objective_offset(
    ctx: typer.Context,
    profile: ProfileOption = DEMO_NAME,
    from_run_doc: Annotated[
        str | None,
        typer.Option(
            "--from-run-doc",
            help="Show what the objective-offsets result in this run document would "
            "put into the profile's objectives section, and write it with --write. "
            "Opens no stand and moves nothing.",
        ),
    ] = None,
    session: Annotated[
        str | None,
        typer.Option(
            "--session",
            help="With --from-run-doc: the session the offsets were measured in, "
            "such as 'session 3 (#412)'; it goes into each entry's measured text.",
        ),
    ] = None,
    write: Annotated[
        bool,
        typer.Option(
            "--write",
            help="With --from-run-doc: write the offsets into the profile's file, in "
            "one block that the next write replaces. Without it, nothing is written.",
        ),
    ] = False,
) -> None:
    """Print each objective's XY and Z offset from the profile's reference objective; or, with --from-run-doc, show and write what objective-offsets measured.

    The offsets are what a plate registered with one objective needs to be
    scanned with another: the same feature is not centred at the same stage
    position under both. They are written in the profile's objectives section
    (objectives.reference and objectives.offsets), measured at the stand with
    the magnifier lever at 1.0x, and signed as the stage under the objective
    minus the stage under the reference. An offset that was not measured is
    printed unknown, never 0. This only reads the profile: the turret does not
    turn.

    With --from-run-doc it opens no stand: it reads the objective-offsets
    result (smc run objective-offsets) and prints what it would write, the old
    values included; --write then writes it, in a block of its own between two
    marker lines, and no other line of the profile is touched.
    """
    if from_run_doc is None and write:
        raise typer.BadParameter("it needs --from-run-doc", param_hint="--write")
    if from_run_doc is None and session is not None:
        raise typer.BadParameter("it needs --from-run-doc", param_hint="--session")
    if session is not None and any(ord(char) < 0x20 for char in session):
        raise typer.BadParameter(
            "it is one line of text: no tab, no line break", param_hint="--session"
        )
    if from_run_doc is not None:
        _offsets_from_run_doc(ctx, profile, Path(from_run_doc), session, write)
        return
    with _Reported(ctx), Microscope.open(profile) as microscope:
        turret = microscope.require(ObjectiveTurret)
        labels = turret.labels()
        current = turret.current()
        # An empty position has no label to measure an offset for.
        offsets = [turret.offset(label) for label in labels if label.strip()]
        section = microscope.profile.objectives
    for offset in offsets:
        label = offset.objective
        marker = "  (current)" if label == current else ""
        body = "reference" if label == offset.reference else _offset_text(offset)
        _say(f"{label!r}{marker}  {body}")
    # What the profile names and no turret position carries is a typo or another
    # stand's label: its offset would never be applied, so the read-out says so.
    stray = [label for label in section.offsets if label not in labels]
    if section.reference.strip() and section.reference not in labels:
        stray.append(section.reference)
    for label in stray:
        _say(
            f"{label!r} is in the profile's [objectives] but not on the turret: "
            "check the label"
        )
    if not section.reference.strip():
        _say(
            "the profile names no reference objective ([objectives] reference): "
            "every offset is unknown"
        )


def _offsets_from_run_doc(
    ctx: typer.Context,
    profile_name: str,
    run_doc: Path,
    session: str | None,
    write: bool,
) -> None:
    """``smc objective offset --from-run-doc``: what the run measured would put into the profile; with ``--write``, put it there (m3 §20.7, §20.11).

    A shell around ``smc.plugins.objective_offsets.profile_offsets``, which the plate
    page shares. No stand is opened. In this order, each failure a ``✗`` line and exit
    1: the profile (it must be a file), the run document, then what the plan refuses
    (a result that is not usable, of this profile, one this smc reads, the reference
    as the profile has it now, the new section). Then the lines, plain (FM-36), and
    either the preview (``nothing was written``) or the write. The preview is the
    confirmation: the CLI has no prompt anywhere, and the old values are printed
    before they are replaced (FM-172).
    """
    # Imported here: the plate-scan slots and pydantic are not what `smc --help` and
    # the stage commands load, and the library imports `tomli-w` only to write.
    from smc.plugins.objective_offsets.profile_offsets import (
        OffsetsWriteError,
        plan_offsets,
        write_offsets,
    )

    with _Reported(ctx):
        loaded = Profile.load(profile_name)
        source = loaded.source
        if source is None:
            _fail(
                f"{loaded.microscope.name} is not loaded from a file: give the path "
                "of its .toml to -p"
            )
            raise typer.Exit(code=_EXIT_ERROR)

        document = RunDocument.load(run_doc)
        try:
            plan = plan_offsets(loaded, document, run_doc, session=session)
        except OffsetsWriteError as exc:
            _fail(str(exc))
            raise typer.Exit(code=_EXIT_ERROR) from None

        for line in plan.lines:
            _say(line)

        if not write:
            _say(f"nothing was written: add --write to write these into {source}")
            return
        try:
            write_offsets(plan)
        except OffsetsWriteError as exc:
            _fail(str(exc))
            raise typer.Exit(code=_EXIT_ERROR) from None
        _ok(
            f"wrote [objectives] into {source}; smc objective offset -p "
            f"{profile_name} reads them back against the turret"
        )


@objective_app.command("set")
def objective_set(
    ctx: typer.Context,
    label: Annotated[
        str,
        typer.Argument(
            help="The objective, exactly as the turret names it (smc objective list)."
        ),
    ],
    confirm: Annotated[
        bool,
        typer.Option(
            "--confirm",
            help="The stage is clear: turning the turret can drive an objective "
            "into a loaded plate.",
        ),
    ] = False,
    dry_run: DryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    r"""Turn the turret to an objective; refused without --confirm.

    A turn switches an engaged autofocus off and does not engage it again: the
    new objective's offset is not known. The stand may change the autofocus
    offset across a turn; the text says so.

    When the profile names a condenser position for the objective (\[condenser]
    for_objective), the condenser follows, and the text says where it is.

    Where the profile sets \[safety] turret_turn_z_um, Z goes down to it before
    the turn and comes back by the stand's own step after it.
    """
    _drive_command(
        ctx,
        profile,
        dry_run,
        ObjectiveTurret,
        lambda microscope: set_objective(microscope, label, confirm=confirm),
        force_hint=_CONFIRM_HINT,
        # The facade checks the confirmation, then the label: an unknown label
        # sent nothing, and is the operator's to fix.
        refusals=(ValueError,),
    )


@condenser_app.command("get")
def condenser_get(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """Print the condenser's position, as its turret names it."""
    with _Reported(ctx), Microscope.open(profile) as microscope:
        label = microscope.require(Condenser).current()
    _say(f"condenser {label!r}")


@condenser_app.command("list")
def condenser_list(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    r"""Print the condenser's labels in position order, the current one and the objectives each follows.

    Then a line for each entry of the profile's \[condenser] for_objective that
    names an objective the turret does not have, or a position the condenser
    does not have: a typo there leaves an objective under the wrong module.
    """
    with _Reported(ctx), Microscope.open(profile) as microscope:
        condenser = microscope.require(Condenser)
        labels = condenser.labels()
        current = condenser.current()
        mapping = microscope.profile.condenser.for_objective
        turret = microscope.get(ObjectiveTurret)
        objectives = None if turret is None else turret.labels()
    for label in labels:
        line = repr(label)
        if label == current:
            line += "  (current)"
        for objective, position in mapping.items():
            if position == label:
                line += f"  for {objective!r}"
        _say(line)
    for objective, position in mapping.items():
        if objectives is not None and objective not in objectives:
            _say(
                f"{objective!r} is in the profile's [condenser] for_objective but "
                "not on the objective turret: check the label"
            )
        if position not in labels:
            _say(
                f"{objective!r} takes {position!r} in the profile's [condenser] "
                "for_objective, but the condenser has no such position: check the "
                "label"
            )


@condenser_app.command("set")
def condenser_set(
    ctx: typer.Context,
    label: Annotated[
        str,
        typer.Argument(
            help="The position, exactly as the condenser names it (smc condenser list)."
        ),
    ],
    dry_run: DryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    r"""Turn the condenser to a position; no --confirm, it moves nothing towards the sample.

    The next turn of the objective sets the position the profile names for it
    (\[condenser] for_objective); the text says when that differs.
    """
    _drive_command(
        ctx,
        profile,
        dry_run,
        Condenser,
        lambda microscope: set_condenser(microscope, label),
        # The label is checked before anything is sent: the operator's to fix.
        refusals=(ValueError,),
    )


@autofocus_app.command("get")
def autofocus_get(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """Print whether the autofocus is off, on, or locked, and whether its reference is in range.

    When the profile names the in-range property (autofocus.in_range_property),
    the line ends with `; in range: yes` or `; in range: no`; a range read
    that fails says `in range: ?` with its cause. A state that cannot be read
    exits 1 with its cause: the exit code follows the state only.
    """
    with _Reported(ctx), Microscope.open(profile) as microscope:
        microscope.require(Autofocus)
        reading = read_autofocus(microscope)
        in_range = read_in_range(microscope)
    text = f"{reading.text}; {in_range}" if in_range else reading.text
    if not reading.known:
        # Unknown is not off: a script must not read it as a state (as `smc z get`).
        _fail(text)
        raise typer.Exit(code=_EXIT_ERROR)
    _say(text)


@autofocus_app.command("engage")
def autofocus_engage(
    ctx: typer.Context,
    timeout_s: Annotated[
        float | None,
        typer.Option(
            "--timeout-s",
            # ``\[`` is rich's escape: a bare ``[autofocus]`` is read as markup and
            # vanishes from the help.
            help="How long to wait for the lock, in seconds: in (0, 600] and above "
            "\\[autofocus] settle_s. Default: the profile's lock_timeout_s, else 5 s "
            "(assumed).",
        ),
    ] = None,
    dry_run: SwitchDryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Engage the autofocus and wait for the lock (--timeout-s, else the profile's lock timeout)."""
    # No bound of its own: engage() checks before it sends anything, with one
    # text, and its ValueError is a refusal (exit 2). Only engage_autofocus is
    # inside the lambda: refusals turns *any* ValueError of the action into one.
    _drive_command(
        ctx,
        profile,
        dry_run,
        Autofocus,
        lambda microscope: engage_autofocus(microscope, timeout_s=timeout_s),
        refusals=(ValueError,),
    )


@autofocus_app.command("disengage")
def autofocus_disengage(
    ctx: typer.Context,
    dry_run: SwitchDryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Switch the autofocus off; never refused, sent in dry run too."""
    _drive_command(ctx, profile, dry_run, Autofocus, disengage_autofocus)


@autofocus_app.command("offset", context_settings=_NUMBERS)
def autofocus_offset(
    ctx: typer.Context,
    to: Annotated[
        float | None,
        typer.Option(
            "--to",
            help="Set the offset to this value, in its own units (the profile's "
            "autofocus.offset_unit); the soft limits apply.",
        ),
    ] = None,
    floor: Annotated[
        bool,
        typer.Option(
            "--floor",
            help="Set the offset to its floor, the lower bound of "
            "safety.autofocus_offset_soft_limits: before a first lock (m2 §12.10).",
        ),
    ] = False,
    dry_run: DryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Read the autofocus offset, or set it with --to or --floor; prints the readback.

    A first lock from below (m2 §12.10): with the autofocus off, focus on the
    sample by eye, then `smc autofocus offset --floor` (Z does not move), `smc
    autofocus engage` (Z drops away from the sample), then turn the knob with
    the autofocus on until the sample is sharp.

    An offset outside the soft limits is said to be, with what that means.
    """
    if to is not None and floor:
        raise typer.BadParameter("use --to or --floor, not both")
    if to is not None and not math.isfinite(to):
        raise typer.BadParameter(f"--to must be a finite number, got {to}")
    if to is None and not floor:
        _drive_command(ctx, profile, dry_run, Autofocus, read_autofocus_offset)
        return
    value = None if floor else to
    _drive_command(
        ctx,
        profile,
        dry_run,
        Autofocus,
        lambda microscope: set_autofocus_offset(microscope, value),
    )


@light_app.command("get")
def light_get(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """Print whether the light is on or off; a light with no on/off that smc knows says so."""
    with _Reported(ctx), Microscope.open(profile) as microscope:
        light = microscope.require(LightSource)
        on = light.is_on()
        device = light.device()
    if on is None:
        _say(f"light {device}: no on/off that smc knows")
    else:
        _say("light on" if on else "light off")


@light_app.command("on")
def light_on(
    ctx: typer.Context,
    dry_run: SwitchDryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Switch the light source on."""
    _drive_command(ctx, profile, dry_run, LightSource, lambda m: switch_light(m, True))


@light_app.command("off")
def light_off(
    ctx: typer.Context,
    dry_run: SwitchDryRunOption = False,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Switch the light source off; never refused, sent in dry run too."""
    _drive_command(ctx, profile, dry_run, LightSource, lambda m: switch_light(m, False))


# --- snap ----------------------------------------------------------------------

#: A snap cannot be interrupted (FM-32): ``snapImage`` holds the driver for
#: the whole exposure, so the CLI refuses one longer than a minute.
_MAX_SNAP_EXPOSURE_MS = 60_000.0


def _check_out(path: Path) -> Path:
    """Refuse a destination that cannot be written, before the stand is opened (FM-30)."""
    if path.suffix.lower() not in (".tif", ".tiff"):
        raise typer.BadParameter(f"{path} must end in .tif or .tiff")
    if path.is_dir():
        raise typer.BadParameter(f"{path} is a folder; name the file to write")
    if not path.parent.is_dir():
        raise typer.BadParameter(f"the folder {path.parent} does not exist")
    return path


def _replace(out: Path, write: Callable[[Path], object]) -> None:
    """Have ``write`` fill a new file next to ``out``, then move it onto ``out``.

    tifffile opens its target with ``"wb"``, which truncates it at once: a
    Ctrl-C or an error half-way through would leave a broken file where an
    earlier capture was. The new file gets the mode a plain write gives
    (0o666 less the umask); ``mkstemp``'s 0600 would survive the rename and
    leave every capture readable by its owner only. When the rename fails
    (Windows refuses to replace a TIFF that Fiji holds open), ``out`` stays
    as it was and the new file is kept: it holds a frame that was taken.
    On any other failure, a Ctrl-C before the rename included, the new file
    is removed, since no message would name it.

    Raises:
        OSError: The folder cannot be written, or ``out`` cannot be replaced;
            the message then names the file that was kept.
    """
    partial = out.with_name(f".{out.name}.{secrets.token_hex(4)}.part")
    # O_EXCL: never write into a file that something else created.
    os.close(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
    written = False
    try:
        write(partial)
        written = True
        os.replace(partial, out)
    except BaseException as exc:
        if written and isinstance(exc, OSError):
            # strerror alone: str(exc) already names both files.
            raise OSError(
                f"{exc.strerror or exc}; the new file is kept as {partial}"
            ) from exc
        with contextlib.suppress(OSError):
            partial.unlink()
        raise


def _check_exposure(value_ms: float | None) -> float | None:
    """Refuse an exposure that is not finite or not in (0, 60 000] ms (FM-32)."""
    if value_ms is not None and not (
        math.isfinite(value_ms) and 0 < value_ms <= _MAX_SNAP_EXPOSURE_MS
    ):
        raise typer.BadParameter(
            f"must be more than 0 and at most {_MAX_SNAP_EXPOSURE_MS:g} ms, "
            f"got {value_ms:g}"
        )
    return value_ms


def _select_channel(microscope: Microscope, name: str) -> None:
    """Select channel ``name`` of the open stand, or refuse it as a usage error.

    A name can be checked only against the stand's own presets (m4 §13.5), so
    this runs once the stand is open, and nothing has been sent when it
    refuses. A stand with no ``Channels`` is refused as any capability it
    lacks is. A channel that the stand then reads otherwise is the layer's own
    WARNING, from ``select``.
    """
    channels = microscope.require(Channels)
    known = channels.names()
    if name not in known:
        listed = ", ".join(repr(known_name) for known_name in known) or "none"
        raise typer.BadParameter(
            f"{name!r} is not a channel of this stand; its channels are: {listed}",
            param_hint="--channel",
        )
    channels.select(name)


@app.command()
def snap(
    ctx: typer.Context,
    out: Annotated[
        Path,
        typer.Option(
            "--out",
            callback=_check_out,
            help="The TIFF to write, .tif or .tiff, in a folder that exists. "
            "An existing file is overwritten.",
        ),
    ] = Path("frame.tif"),
    exposure_ms: Annotated[
        float | None,
        typer.Option(
            "--exposure-ms",
            callback=_check_exposure,
            help="The exposure to set first, in ms (more than 0, at most "
            "60000). Default: the camera's current exposure.",
        ),
    ] = None,
    channel: Annotated[
        str | None,
        typer.Option(
            "--channel",
            help="A channel of the stand (its Channel preset: the light, the "
            "cube, the camera's port) to select before the exposure. It is "
            "checked once the stand is open; the usage error lists the stand's "
            "channels. A channel does not outlive the command.",
        ),
    ] = None,
    profile: ProfileOption = DEMO_NAME,
) -> None:
    """Snap one frame and write it as a TIFF, with its exposure in ms.

    The frame keeps the camera's own dtype (uint8 or uint16) and is never
    rescaled. The TIFF's metadata holds the profile, the camera, the channel
    (null without --channel), the exposure, the pixel size in µm (0.0 when
    unknown) and the stage position. With --channel the channel is selected
    first, so a preset's exposure is set before --exposure-ms, which wins.
    On a stand whose shutter is a Python device (the Zeiss's), the snap opens
    and closes it for the exposure: that is how a frame is lit.
    """
    write_error: OSError | None = None
    with _Reported(ctx):
        import tifffile

        with Microscope.open(profile) as microscope:
            camera = microscope.require(Camera)
            if channel is not None:
                _select_channel(microscope, channel)
            if exposure_ms is not None:
                camera.set_exposure_ms(exposure_ms)
            frame_exposure_ms = camera.exposure_ms()
            frame = camera.snap()
            if not (
                frame.ndim == 2
                and frame.dtype.kind == "u"
                and frame.dtype.itemsize <= 2
            ):
                raise HardwareError(
                    f"the camera returned a {frame.dtype} frame of shape "
                    f"{frame.shape}; smc snap writes 2-D uint8 or uint16 frames"
                )
            state = microscope.state()
            meta: dict[str, object] = {
                "smc_version": __version__,
                "profile": microscope.profile.microscope.name,
                "camera": microscope.roles.get(Role.camera),
                "channel": channel,
                "exposure_ms": float(frame_exposure_ms),
                # 0.0 is the camera saying "unknown"; it is written as such.
                "pixel_size_um": state.pixel_size_um,
                "xy_um": None if state.xy is None else [state.xy.x_um, state.xy.y_um],
                "z_um": state.z_um,
                "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            height, width = frame.shape
            # Everything printed later is computed here: nobody measured
            # whether the frame's buffer survives the devices being unloaded.
            summary = (
                f"{height}x{width} {frame.dtype}, "
                + ("" if channel is None else f"channel {channel}, ")
                + f"exposure {frame_exposure_ms:g} ms, "
                f"min {int(frame.min())}, max {int(frame.max())}"
            )
            try:
                _replace(out, lambda path: tifffile.imwrite(path, frame, metadata=meta))
            except OSError as exc:
                # FM-34: the frame was taken; the summary still gets printed.
                write_error = exc
    if write_error is None:
        _say(f"wrote {out}: {summary}")
        return
    _say(f"snapped (not written): {summary}")
    _fail(f"could not write {out}: {write_error}")
    # Dropped with its traceback's frame once the line is printed (#148, FM-92).
    del write_error
    raise typer.Exit(code=_EXIT_ERROR)


# --- run -----------------------------------------------------------------------
# `smc run` runs one plugin on the stand and records the outcome in a run document
# (design m3 §1.10). Everything that needs no stand is checked before the stand is
# opened (FM-30), and the result is printed once it is released.

#: The progress printer's pace: the first call, then one a second, and always the last.
_PROGRESS_INTERVAL_S = 1.0


def _progress_printer() -> Callable[[Progress], None]:
    """A progress callback that prints plain text, at most a line a second.

    The first call is printed, then a call at least a second after the last
    printed one, and every call that reaches its total: a fast loop prints its
    first and last lines, a long one a line a second, and a scan of a plate does
    not drown the result.
    """
    last_printed: float | None = None

    def show(progress: Progress) -> None:
        nonlocal last_printed
        now = time.monotonic()
        finished = progress.total is not None and progress.done == progress.total
        if (
            last_printed is not None
            and not finished
            and now - last_printed < _PROGRESS_INTERVAL_S
        ):
            return
        last_printed = now
        count = (
            str(progress.done)
            if progress.total is None
            else f"{progress.done}/{progress.total}"
        )
        message = f" {progress.message}" if progress.message else ""
        _say(f"{progress.plugin}: {count}{message}")

    return show


def _check_run_doc(value: str | None) -> Path:
    """The run document's path, or a usage error (exit 2) before anything is opened.

    A run document is never created where the operator did not say, so there is
    no default. ``Path("")`` is ``.``, a folder, so an empty or blank value is
    refused by itself (FM-78); its folder must exist.
    """
    if value is None:
        raise typer.BadParameter(
            "a run needs --run-doc: a run document is never created where you did "
            "not say",
            param_hint="--run-doc",
        )
    if not value.strip():
        raise typer.BadParameter(
            "is empty; name the file to write (an empty path would be the current "
            "folder)",
            param_hint="--run-doc",
        )
    path = Path(value)
    if path.is_dir():
        raise typer.BadParameter(
            f"{path} is a folder; name the file to write", param_hint="--run-doc"
        )
    if not path.parent.is_dir():
        raise typer.BadParameter(
            f"the folder {path.parent} does not exist", param_hint="--run-doc"
        )
    return path


def _check_offline(plugin: Plugin[Any, Any], *, dry_run: bool) -> None:
    """Refuse ``--offline`` for a plugin that drives the stand and for ``--dry-run`` (usage errors, exit 2).

    A plugin opts in with the class attribute ``offline = True``; it is read
    with ``is True``, so a plugin that sets something truthy still drives the
    stand. A dry run rehearses moves on a stand that is open; offline there is
    none, so the two do not combine.
    """
    if getattr(plugin, "offline", False) is not True:
        offline = sorted(
            name
            for name, entry in discover_plugins().plugins.items()
            if getattr(entry.plugin, "offline", False) is True
        )
        raise typer.BadParameter(
            f"{plugin.name} drives the stand; --offline runs: "
            f"{', '.join(offline) or 'none'}",
            param_hint="--offline",
        )
    if dry_run:
        raise typer.BadParameter(
            "--offline and --dry-run cannot be combined: an offline run opens no "
            "stand, so there is nothing to rehearse",
            param_hint="--offline",
        )


def _offline_profile(
    plugin: Plugin[Any, Any], doc: RunDocument, profile: str, *, given: bool
) -> Profile:
    """The profile an offline run uses: the one ``doc`` recorded, loaded by name (usage errors, exit 2).

    The profiles recorded are those of the stages that fill the slots the
    plugin reads (``unusable`` has already made them agree when the run goes
    on). No stage upstream means nothing was made at a stand. The recorded name
    is a value from a file: it is looked up as a name, and one that
    ``Profile.load`` would read as a path is refused (FM-125). ``given`` says
    that ``--profile`` or ``SMC_PROFILE`` was set: that profile is loaded as on
    a stand, and must be the recorded one, so that a run is never made on a
    stand's profile by accident. A ``ProfileError`` of the recorded name is
    told as a usage error, raised outside the ``except`` (FM-98).
    """
    recorded = {
        provider.profile
        for slot in plugin.reads
        if (provider := doc.provider(slot, excluding=plugin.name)) is not None
    }
    if not recorded:
        raise typer.BadParameter(
            "nothing upstream: an offline run reads a run document made at a stand",
            param_hint="--run-doc",
        )
    if len(recorded) > 1:
        raise typer.BadParameter(
            f"the run document's stages were made on different profiles "
            f"({', '.join(sorted(recorded))}); an offline run needs one",
            param_hint="--run-doc",
        )
    (name,) = recorded
    # The rule of Profile.load: a ".toml" or a separator is a path, not a name.
    # A drive-relative name ("D:evil") is no path to Profile.load either, but
    # Windows joins it to the search folder as "D:evil.toml", outside it.
    if (
        name.endswith(".toml")
        or "/" in name
        or os.sep in name
        or PureWindowsPath(name).drive
    ):
        raise typer.BadParameter(
            f"the run document names the profile {name!r}, which is not a profile name",
            param_hint="--run-doc",
        )
    if given:
        loaded = Profile.load(profile)
    else:
        by_name: Profile | None = None
        problem = ""
        try:
            by_name = Profile.load(name)
        except ProfileError as exc:
            problem = str(exc)
        if by_name is None:
            raise typer.BadParameter(
                f"the run document was made on profile {name!r}: {problem}",
                param_hint="--profile",
            )
        loaded = by_name
    if loaded.microscope.name != name:
        raise typer.BadParameter(
            f"the run document was made on profile {name!r}, this is "
            f"{loaded.microscope.name!r}; an offline run uses the profile the "
            f"document recorded",
            param_hint="--profile",
        )
    return loaded


def _params_of_preset(
    name: str,
    model: type[P],
    found: PresetFile,
    loaded: Profile,
    before: RunDocument,
    pairs: Sequence[str],
) -> P:
    """The parameters a preset gives ``name``, with the ``--param`` pairs over them.

    What of the preset does not apply on this stand or run document is printed
    and left out (m5 §10.3).
    """
    check = check_preset(
        found,
        {name: model},
        stand=loaded.microscope.name,
        registered=registered_plate(before),
        only=name,
    )
    for mismatch in check.mismatches:
        _say(mismatch)
    return _parse_params_of(name, model, command_pairs(check, name, pairs))


def _list_plugins() -> None:
    """One aligned line per plugin, then a ``✗`` line per entry that did not load.

    A plugin that does not load is a finding, so the listing still exits 0.
    """
    registry = discover_plugins()
    rows = []
    for name, entry in registry.plugins.items():
        plugin = entry.plugin
        requires = ", ".join(capability.__name__ for capability in plugin.requires)
        reads = ", ".join(
            [*plugin.reads, *(f"({slot})" for slot in plugin.reads_optional)]
        )
        rows.append(
            [
                name,
                plugin.summary,
                f"requires {requires or '-'}",
                f"provides {plugin.provides}",
                f"reads {reads or '-'}",
            ]
        )
    for line in _aligned(rows):
        _say(line)
    for failure in registry.failures:
        _fail(f"{failure.name} ({failure.target}): {failure.reason}")
    if not rows and not registry.failures:
        _say(
            "no plugin is registered in the smc.plugins group; if smc was updated "
            "without reinstalling, run pip install -e . in the smc folder (plugins "
            "are registered when it is installed)"
        )


def _outdated(doc: RunDocument, slot: str, read: Any, reader: str) -> bool:
    """Whether what a stage read of ``slot`` is no longer what the document holds.

    The per-slot form of ``RunDocument.is_stale``, to say which slot: the
    provider is gone, was run again or by another plugin, is itself stale, or an
    optional slot that was empty now has a result. ``reader``'s own record is left
    out of the providers, as ``is_stale`` leaves it out (m3 §24 D8).
    """
    current = doc.provider(slot, excluding=reader)
    if read is None:
        return current is not None and current.status is StageStatus.done
    return (
        current is None
        or (current.plugin, current.attempt) != (read.plugin, read.attempt)
        or doc.is_stale(current.plugin)
    )


def _stale_lines(before: RunDocument, after: RunDocument) -> list[str]:
    """A warning for each stage that this run made stale: stale after, not before."""
    lines = []
    for plugin, record in sorted(after.stages.items()):
        if before.is_stale(plugin) or not after.is_stale(plugin):
            continue
        for slot, read in record.reads.items():
            if _outdated(after, slot, read, plugin):
                lines.append(
                    f"! {plugin} read {slot} from an earlier run; run it again"
                )
    return lines


def _print_result(result: dict[str, Any]) -> None:
    """The result as indented JSON, as a console can show it.

    A lone surrogate from an adapter (FM-05) is in the run document escaped, and
    on a UTF-8 console it would be an ``UnicodeEncodeError``: it prints as a
    replacement character.
    """
    _say(_printable(json.dumps(result, indent=2, ensure_ascii=False)))


def _print_unsaved_result(error: BaseException) -> None:
    """After the ``✗`` line of a run document that could not be written: the result.

    The stage ran, and its result is minutes or hours of work: losing the file
    must not lose what was measured (FM-34).
    """
    if (
        isinstance(error, RunDocumentError)
        and error.record is not None
        and error.record.result is not None
    ):
        _say(
            f"! {error.record.plugin} ran, but its record could not be written; "
            f"its result:"
        )
        _print_result(error.record.result)


def _finish(name: str, path: Path, record: StageRecord, before: RunDocument) -> None:
    """Say how the run ended, once the stand is released."""
    if record.status is StageStatus.stopped:
        # A plugin's own StopRequested: an outcome, recorded, and a stop's exit code.
        _fail(f"{name} stopped")
        raise typer.Exit(code=_EXIT_INTERRUPTED)
    seconds = (
        (record.finished_utc - record.started_utc).total_seconds()
        if record.finished_utc is not None
        else 0.0
    )
    _ok(f"{name} done in {seconds:.1f} s — {path}, stage {name}")
    if record.result is not None:
        _print_result(record.result)
    try:
        after = RunDocument.load_or_new(path)
    except RunDocumentError as exc:
        _say(f"! could not check for stale stages: {exc}")
        return
    for line in _stale_lines(before, after):
        _say(line)


@app.command("run")
def run_command(
    ctx: typer.Context,
    name: Annotated[
        str | None,
        typer.Argument(help="The plugin to run; smc run --list shows them."),
    ] = None,
    list_plugins: Annotated[
        bool,
        typer.Option(
            "--list",
            help="List the plugins, what each requires, provides and reads, and "
            "the ones that do not load. Opens no stand.",
        ),
    ] = False,
    show_params: Annotated[
        bool,
        typer.Option(
            "--show-params",
            help="List the plugin's parameters with type, default and bounds. "
            "Opens no stand.",
        ),
    ] = False,
    profile: ProfileOption = DEMO_NAME,
    run_doc: Annotated[
        str | None,
        typer.Option(
            "--run-doc",
            help="The run document: the JSON file that holds the stages of one "
            "experiment. Required for a run; created by the first stage that "
            "writes it, never where you did not say.",
        ),
    ] = None,
    param: Annotated[
        list[str] | None,
        typer.Option(
            "--param",
            help="A parameter as key=value; repeat it. A list or a tuple takes "
            "JSON, and null is none. --show-params lists the keys.",
        ),
    ] = None,
    preset: Annotated[
        str | None,
        typer.Option(
            "--preset",
            help="A preset's name or a .toml path: its values first, then --param.",
        ),
    ] = None,
    dry_run: DryRunOption = False,
    resume: Annotated[
        bool,
        typer.Option(
            "--resume",
            help="Continue the stage's last attempt from its checkpoint; the "
            "parameters and the profile must be the same.",
        ),
    ] = False,
    offline: Annotated[
        bool,
        typer.Option(
            "--offline",
            help="Run a plugin that never drives the stand on a copied run "
            "folder, with no Micro-Manager, under the profile the run document "
            "recorded.",
        ),
    ] = False,
) -> None:
    """Run a plugin on the stand and record the outcome in a run document.

    A plugin is an interchangeable tool: smc run --list shows them and what each
    one needs. The stand must have every capability the plugin requires, and the
    stages it reads must be in the run document and current: both are checked,
    and the run document read, before the stand is opened. The result is printed
    after the stand is released, and is in the run document, which is rewritten
    atomically and never overwritten when it cannot be read. A plugin may take
    a while: Ctrl-C sends a stop to any move under way and records the stage as
    stopped; a stand that refuses stop() lets a sent move run to its target, and
    the line printed says what each stop did.

    A preset (smc presets list) gives the parameters an assay repeats: each of
    its values that does not apply on this stand or run document is printed and
    left out, and --param wins over the preset. The stage's record names it.

    A plugin that never drives the stand (cells, density, route, report and
    nis-export) runs on a run folder copied to a machine with no Micro-Manager
    when --offline is given: no stand is opened, the profile is the one the run
    document recorded, and the stage's record says it was made offline. The run
    document must exist, with a stage made at a stand upstream of the plugin.
    """
    with _Reported(ctx, after_report=_print_unsaved_result):
        if list_plugins:
            if name is not None:
                raise typer.BadParameter(
                    "--list takes no plugin name", param_hint="--list"
                )
            _list_plugins()
            return
        if name is None:
            raise typer.BadParameter(
                "name the plugin to run; smc run --list shows the plugins",
                param_hint="NAME",
            )
        entry = load_plugin(name)
        if show_params:
            rows = describe_params(entry.plugin.Params)
            for line in _aligned([list(row) for row in rows]) or ["none"]:
                _say(line)
            return
        preset_name: str | None = None
        if offline:
            # The profile comes from the document, so the document is read
            # first; the preset then reads that profile and that document, as
            # on a stand (algorithms §4.1).
            _check_offline(entry.plugin, dry_run=dry_run)
            path = _check_run_doc(run_doc)
            if not path.exists():
                raise typer.BadParameter(
                    f"{path} does not exist: an offline run reads a run document "
                    f"made at a stand",
                    param_hint="--run-doc",
                )
            before = RunDocument.load(path)
            source = ctx.get_parameter_source("profile")
            loaded = _offline_profile(
                entry.plugin,
                before,
                profile,
                given=source is not None and source.name != "DEFAULT",
            )
            if preset is None:
                params = _parse_params_of(name, entry.plugin.Params, param or [])
            else:
                try:
                    found = load_preset(preset, loaded)
                except PresetError as exc:
                    raise typer.BadParameter(str(exc), param_hint="--preset") from None
                params = _params_of_preset(
                    name, entry.plugin.Params, found, loaded, before, param or []
                )
                preset_name = found.name
        elif preset is None:
            params = _parse_params_of(name, entry.plugin.Params, param or [])
            path = _check_run_doc(run_doc)
            loaded = Profile.load(profile)
            before = RunDocument.load_or_new(path)
        else:
            # The preset needs the profile (its folders, its stand) and the
            # document (its registered plate) before the parameters are known
            # (m5 §10.3), so this path reads them first.
            loaded = Profile.load(profile)
            try:
                found = load_preset(preset, loaded)
            except PresetError as exc:
                raise typer.BadParameter(str(exc), param_hint="--preset") from None
            path = _check_run_doc(run_doc)
            before = RunDocument.load_or_new(path)
            params = _params_of_preset(
                name, entry.plugin.Params, found, loaded, before, param or []
            )
            preset_name = found.name
        check_ready(
            entry.plugin,
            before,
            params,
            profile=loaded.microscope.name,
            dry_run=dry_run,
            resume=resume,
        )
        # Before the stand opens and before anything is written (FM-30, F15).
        check_run_doc(entry.plugin, params, path)
        if offline:
            _say(
                f"offline: no stand is opened; the profile, "
                f"{loaded.microscope.name}, is the run document's"
            )
        with (
            Microscope.offline(loaded)
            if offline
            else Microscope.open(loaded, dry_run=dry_run)
        ) as microscope:
            if not (dry_run or offline):
                _say_stop_refused(microscope.profile.safety)
            record = run_plugin(
                entry.plugin,
                microscope,
                params,
                path,
                resume=resume,
                on_progress=_progress_printer(),
                plugin_version=entry.version,
                preset=preset_name,
            )
        _finish(name, path, record, before)


def _parse_params_of(name: str, model: type[P], pairs: Sequence[str]) -> P:
    """``parse_params``, its error told with the plugin's name, which the model does not know."""
    try:
        return parse_params(model, pairs)
    except ParamsError as exc:
        raise ParamsError(name, exc.problems) from None


recipes_app = typer.Typer(
    help="The operator's recipes: what each one needs of a stand.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
app.add_typer(recipes_app, name="recipes")


@recipes_app.command("check")
def recipes_check(
    ctx: typer.Context,
    name: Annotated[
        str,
        typer.Argument(
            help="The recipe's name, as the operator's tool lists it: "
            + ", ".join(recipe.name for recipe in RECIPES)
            + "."
        ),
    ],
    profile: ProfileOption = DEMO_NAME,
    no_stand: Annotated[
        bool,
        typer.Option(
            "--no-stand",
            help="Judge the profile alone and do not open the stand: for an expert "
            "who checks a profile at a desk, away from its stand.",
        ),
    ] = False,
) -> None:
    """Say what this stand lacks of what a recipe needs, in the words the operator's tool says.

    The profile is judged first (the objectives and the plate holder's position the
    recipe needs, which the profile names); then the stand is opened, as smc devices
    opens it, and judged as it is (an autofocus that holds focus). Exits 2 when
    something is lacking, 1 when the stand does not open, 0 when the stand has what the
    recipe needs. Moves nothing.
    """
    found = recipe_named(name)
    if found is None:
        known = ", ".join(recipe.name for recipe in RECIPES)
        _fail(f"no recipe is called {name!r}; the recipes are: {known}")
        raise typer.Exit(code=_EXIT_REFUSED)
    with _Reported(ctx):
        loaded = Profile.load(profile)
        lacking = lacks(found.needs, recipe_stand_side(loaded, None))
        if not no_stand:
            # The held judgment holds the profile's needs too, so it is the whole answer.
            with Microscope.open(loaded) as microscope:
                lacking = lacks(found.needs, recipe_stand_side(loaded, microscope))
    if lacking:
        _fail(LACKS_HEADLINE.format(title=found.title))
        for lack in lacking:
            _say(f"  {lack}")
        raise typer.Exit(code=_EXIT_REFUSED)
    unopened = "; the stand itself was not opened (--no-stand)" if no_stand else ""
    _ok(f"{found.title}: this stand has what the recipe needs{unopened}")


presets_app = typer.Typer(
    help="Presets: the choices an assay repeats, kept in a file and applied by name.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
app.add_typer(presets_app, name="presets")
app.add_typer(dataset_app, name="dataset")


@presets_app.command("list")
def presets_list(ctx: typer.Context, profile: ProfileOption = DEMO_NAME) -> None:
    """List the presets of this stand's folders, and the folders searched.

    A file that cannot be read or is not a valid preset is listed with its
    error: nothing is hidden.
    """
    with _Reported(ctx):
        loaded = Profile.load(profile)
        listed = list_presets(loaded)
        searched = ", ".join(str(folder) for folder in preset_dirs(loaded))
        if not listed:
            _say(f"no presets; searched: {searched}")
            return
        width = max(len(entry.name) for entry in listed)
        rows = [
            [
                entry.name.ljust(width),
                entry.preset.stand or "-",
                entry.preset.plate or "-",
                ",".join(entry.preset.params) or "-",
                str(entry.path),
            ]
            for entry in listed
            if entry.preset is not None
        ]
        lines = iter(_aligned(rows))
        for entry in listed:
            if entry.preset is None:
                _say(
                    f"{entry.name.ljust(width)}  cannot be read: {entry.error}  "
                    f"{entry.path}"
                )
            else:
                _say(next(lines))
        _say(f"searched: {searched}")


@presets_app.command("show")
def presets_show(
    ctx: typer.Context,
    source: Annotated[
        str,
        typer.Argument(
            metavar="NAME|PATH",
            help="A preset's name (smc presets list) or the path to its .toml file.",
        ),
    ],
    profile: ProfileOption = DEMO_NAME,
    run_doc: Annotated[
        str | None,
        typer.Option(
            "--run-doc",
            help="Check the preset's plate against the plate this run document has "
            "registered. A file that does not exist registers nothing.",
        ),
    ] = None,
) -> None:
    """Print a preset and what of it this stand and run document cannot use.

    Every plugin is looked at, not only the one a run would use. Opens no stand.
    """
    with _Reported(ctx):
        loaded = Profile.load(profile)
        try:
            found = load_preset(source, loaded)
        except PresetError as exc:
            _fail(str(exc))
            raise typer.Exit(code=_EXIT_REFUSED) from None
        preset = found.preset
        assert preset is not None  # load_preset always sets it, or raises
        registered = (
            None
            if run_doc is None
            else registered_plate(RunDocument.load_or_new(Path(run_doc)))
        )
        models = {
            plugin_name: entry.plugin.Params
            for plugin_name, entry in discover_plugins().plugins.items()
        }
        stand = loaded.microscope.name
        check = check_preset(found, models, stand=stand, registered=registered)
        _say(f"preset {found.name}  {found.path}")
        _say_preset_lines(preset)
        for mismatch in check.mismatches:
            _say(mismatch)
        if not check.mismatches:
            _say(f"no mismatch on {stand}")


def _say_preset_lines(preset: Preset) -> None:
    """What a preset holds, one field per line: ``show`` and ``save`` print it the same way."""
    _say(f"stand: {preset.stand or '-'}")
    _say(f"plate: {preset.plate or '-'}")
    _say(f"wells: {preset.wells or '-'}")
    _say(f"saved_utc: {preset.saved_utc.isoformat() if preset.saved_utc else '-'}")
    for plugin_name, pairs in preset.params.items():
        _say(f"{plugin_name}: {' '.join(pairs)}")


@presets_app.command("save")
def presets_save(
    ctx: typer.Context,
    name: Annotated[
        str,
        typer.Argument(
            metavar="NAME",
            help="The preset's name: 1 to 64 lower-case letters, digits, - and _.",
        ),
    ],
    run_doc: Annotated[
        str,
        typer.Option(
            "--run-doc",
            help="The run document whose finished stages give the preset: their "
            "plate, wells and the parameters that differ from the plugins' defaults.",
        ),
    ],
    profile: ProfileOption = DEMO_NAME,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Replace a preset of that name; it is refused otherwise.",
        ),
    ] = False,
) -> None:
    """Save what a run document's finished stages used as a preset.

    Written beside the profile (smc presets list shows where). A stage that did
    not finish, a position (refs, walls, the search's centre) and a value equal
    to its plugin's default are left out; whatever else is left out is printed
    after the preset. Opens no stand and moves nothing.
    """
    try:
        check_name(name)
    except PresetError as exc:
        raise typer.BadParameter(str(exc), param_hint="NAME") from None
    with _Reported(ctx):
        loaded = Profile.load(profile)
        document = RunDocument.load(Path(run_doc))
        models = {
            plugin_name: entry.plugin.Params
            for plugin_name, entry in discover_plugins().plugins.items()
        }
        try:
            made = preset_from_document(
                document,
                models,
                stand=loaded.microscope.name,
                saved_utc=datetime.now(timezone.utc).replace(microsecond=0),
            )
        except PresetError as exc:
            _fail(str(exc))
            raise typer.Exit(code=_EXIT_REFUSED) from None
        try:
            path = save_preset(name, made.preset, loaded, overwrite=overwrite)
        except PresetExistsError as exc:
            _fail(f"{exc}; pass --overwrite to replace it")
            raise typer.Exit(code=_EXIT_REFUSED) from None
        except PresetError as exc:
            _fail(str(exc))
            raise typer.Exit(code=_EXIT_ERROR) from None
        _say(f"saved {name} to {path}")
        _say_preset_lines(made.preset)
        for note in made.notes:
            _say(note)


#: What the operator types to get the page's dependencies (FM-36: the brackets are
#: part of the advice, and are printed as text).
_UI_EXTRA_FIX = 'install the ui extra: pip install -e ".[ui]"'

#: The pages ``smc ui`` serves: one, and its name stays accepted (``smc ui plate``),
#: so the notes written for M3 stay true (m5 §1).
_UI_PAGES = ("plate",)


@app.command("ui")
def ui_command(
    ctx: typer.Context,
    page: Annotated[str | None, typer.Argument(hidden=True)] = None,
    profile: ProfileOption = DEMO_NAME,
    run_doc: Annotated[
        str | None,
        typer.Option(
            "--run-doc",
            help="The run document the page reads and its tools write; the same "
            "file smc run takes. Required.",
        ),
    ] = None,
    port: Annotated[
        int,
        typer.Option(
            "--port",
            min=1,
            max=65535,
            help="The port to serve on. The page listens on localhost only: it has "
            "no login, so whoever reaches the port can move the stage.",
        ),
    ] = 5006,
    dry_run: DryRunOption = False,
) -> None:
    """Serve the plate page (needs the ui extra): connect the stand, click wells, run the tools, snap a frame.

    The page starts with the stand closed: Connect opens the profile's stand and
    Disconnect releases it, for NIS-Elements or ZEN. Every tool button is a plugin
    run with the parameters smc run takes, so each has a command-line equivalent,
    and each tool shows its last result. Ctrl-C sends a stop to any move under way
    and tells what is going to stop, then ends the server, then releases the
    stand. A stand that refuses stop() lets a sent move run to its target, and
    the line printed says what each stop did.
    """
    # Checked first: a word that names no page is no reason to look at the rest.
    if page is not None and page not in _UI_PAGES:
        _fail(f"unknown page {page}: smc ui serves one page")
        raise typer.Exit(code=_EXIT_REFUSED)
    path = _check_run_doc(run_doc)
    with _Reported(ctx):
        # Text, never the error: nothing here keeps it (FM-98). `import_module`
        # reads `sys.modules` as `import` does, so a test's stand-in is found.
        missing: str | None = None
        try:
            plate_page = importlib.import_module("smc.ui.plate_page")
        except ImportError as exc:
            missing = str(exc)
        if missing is not None:
            _fail(_UI_EXTRA_FIX)
            _say(missing)
            raise typer.Exit(code=_EXIT_ERROR)
        if _port_is_taken(port):
            _fail(f"port {port} is in use; choose another with --port")
            raise typer.Exit(code=_EXIT_REFUSED)
        from smc.ui.controller import PlatePage

        loaded = Profile.load(profile)
        # Read before the page is served: an unreadable document is refused as it
        # is, and left untouched.
        RunDocument.load_or_new(path)
        if not dry_run:
            # From the profile: the stand is not open yet, and the operator must
            # know before the first move that Ctrl-C does not end it (m2 §11.6).
            _say_stop_refused(loaded.safety)
        # The checks have passed: from here the log holds what the page does, at
        # the default level too (m5 §7.1). Put back by the outermost `finally`.
        restore_log_level = _log_ui_at_info()
        try:
            # The stand is the operator's: Connect opens it on the page, Disconnect
            # releases it. A service that (re)starts never takes it (m5 §7).
            controller = PlatePage.closed(loaded, path, dry_run=dry_run)
            try:
                _record_the_actions(ctx, controller)
                plate_page.serve(controller, port=port)
            finally:
                try:
                    # The stop is sent before the wait, so a second Ctrl-C during it
                    # still loses nothing, and the inner `finally` releases whatever
                    # stand the page holds (FM-71). A page that `serve` already
                    # closed returns at once.
                    controller.close()
                finally:
                    # The exception this command is leaving with, or None: the
                    # release ends the facade as the old `with` block did, so a
                    # Ctrl-C is noted with the motions still tracked (m2 §11.11 E6).
                    controller.release(sys.exc_info()[1])
        finally:
            restore_log_level()
        # `release()` may add to these (a Connect that was still opening), so they
        # are read after it.
        closing, ended = controller.close_lines, controller.close_ended
        # After the stand is released: what the stop did and how the run ended, as the
        # page worded them. A run that did not end is a failure, and the stand was
        # released under it (FM-117: never "stopped" by default).
        for line in closing[:-1]:
            _say(line)
        if closing:
            (_say if ended else _fail)(closing[-1])
        if not ended:
            raise typer.Exit(code=_EXIT_ERROR)


def _record_the_actions(ctx: typer.Context, controller: PlatePage) -> None:
    """Keep the pages' actions in the run's journal, unless this PC's stand file says no (m5 §44 D9).

    ``smc tool`` hands down the file it read (``_STAND_FILE_META``); ``smc ui``, typed or run
    by a service, has no other place to say it and reads the usual one.
    """
    place: Path | None = ctx.meta.get(_STAND_FILE_META)
    if place is None:
        try:
            place = launcher.stand_file_path(
                environ=os.environ, platform=sys.platform, home=Path.home()
            )
        except RuntimeError as exc:  # an account with no home folder
            logging.getLogger(__name__).warning("the actions are not recorded: %s", exc)
            return
    wanted, why = launcher.journal_wanted(place)
    if why:
        logging.getLogger(__name__).warning("%s", why)
    if wanted:
        controller.record_actions()


@app.command("tool")
def tool_command(
    ctx: typer.Context,
    file: Annotated[
        Path | None,
        typer.Option(
            "--file",
            envvar=launcher.STAND_FILE_ENV,
            help="This PC's stand file: the profile, the runs folder and the port, "
            "as the PC's installation wrote them. Else the variable SMC_STAND_FILE, "
            "else the machine-wide place (%PROGRAMDATA%\\smc\\stand.toml on Windows, "
            "~/.smc/stand.toml elsewhere).",
        ),
    ] = None,
    no_browser: Annotated[
        bool,
        typer.Option(
            "--no-browser",
            help="Start or find the tool and open nothing: the address is printed.",
        ),
    ] = False,
) -> None:
    """Start the operator's tool on this PC's stand, or open the one that already runs, with nothing typed.

    What a double-click on scripts/windows/smc-tool.bat runs: smc ui with the arguments
    this PC's stand file holds (profile, runs folder, port), after a look at the port.
    The tool of this stand that already answers is opened in the browser and nothing is
    started; a port held by anything else is refused, with what to do. The stand stays
    closed until Connect on the page. Ctrl-C stops the tool, releases the stand, and exits 3.
    """
    with _Reported(ctx):
        # Inside, so that a PC with no home folder is a reported failure and not a traceback.
        place = (
            file
            if file is not None
            else launcher.stand_file_path(
                environ=os.environ, platform=sys.platform, home=Path.home()
            )
        )
        _run_tool(ctx, place, no_browser=no_browser)


def _refuse_tool(refusal: launcher.Refusal, *, between: str | None = None) -> NoReturn:
    """Print a refusal of the launcher itself: the sentence, any text the loader added, what to do; exit 2."""
    _fail(refusal.sentence)
    if between is not None:
        _say(between)
    _say(refusal.todo)
    raise typer.Exit(code=_EXIT_REFUSED)


def _run_tool(ctx: typer.Context, place: Path, *, no_browser: bool) -> None:
    """The body of ``smc tool``: m5 §32 D6's order, and D5's table."""
    # What is wrong with the stand file or the profile is text, never the error (FM-98).
    stand: launcher.StandFile | None = None
    stand_problem = launcher.Refusal("", "")
    try:
        stand = launcher.read_stand_file(place)
    except launcher.StandFileError as exc:
        stand_problem = launcher.Refusal(str(exc), exc.todo)
    if stand is None:
        _refuse_tool(stand_problem)
    loaded: Profile | None = None
    loader_text = ""
    try:
        loaded = Profile.load(stand.profile)
    except ProfileError as exc:
        loader_text = str(exc)
    if loaded is None:
        _refuse_tool(
            launcher.profile_refusal(stand.profile, place), between=loader_text
        )
    name = loaded.microscope.name

    waited = False

    def probe(port: int) -> launcher.ToolProbe:
        """One probe of the port, and a line the first time what is there does not answer."""
        nonlocal waited
        answer = launcher.probe_tool(port)
        if answer.kind == "silent" and not waited:
            waited = True
            _say(launcher.silent_wait_line(port, launcher.SILENT_WAIT_S))
        return answer

    found = launcher.wait_for_tool(
        stand.port, wait_s=launcher.SILENT_WAIT_S, probe=probe
    )
    if found.kind == "tool" and found.stand == name:
        _open_the_running_tool(found, stand.port, no_browser=no_browser, already=None)
        return
    if found.kind == "tool":
        _refuse_tool(
            launcher.another_stand_refusal(stand.port, found.stand or "", name, place)
        )
    if found.kind == "silent":
        _refuse_tool(launcher.silent_refusal(stand.port, place))
    if found.kind == "other":
        _refuse_tool(launcher.other_refusal(stand.port, found.detail, place))

    # Free: the start. Its folder is checked here and not at the read, so that a PC whose
    # service runs the tool needs none (D3).
    if not stand.runs.is_dir():
        _refuse_tool(launcher.runs_refusal(stand.runs, place))
    # Before the imports of Panel (inside ``ui_command``): the window is not blank for seconds.
    for line in launcher.banner_lines(name, stand.port, no_browser=no_browser):
        _say(line)
    opener = launcher.PageOpener(stand.port, name, say=_say, no_browser=no_browser)
    code: int | None = None
    try:
        with launcher.quick_edit_off():
            opener.start()
            ctx.meta[_STAND_FILE_META] = place
            try:
                ui_command(
                    ctx, None, stand.profile, str(stand.run_document), stand.port, False
                )
            finally:
                opener.stop()
    except typer.Exit as exc:
        code = exc.exit_code
    except typer.BadParameter as exc:
        # What ``ui_command`` refuses before anything is opened: Click would print it as a usage
        # error, and a window that must say what to do prints it itself.
        _fail(exc.format_message())
        code = _EXIT_REFUSED
    # From here the console has its own mode back: nothing printed can be held by a selection.
    if code is None:
        _say(launcher.STOPPED_LINE)
        raise typer.Exit(code=_EXIT_STOPPED)
    # A start that fails is followed by one more probe (D5): a second double-click that lost the
    # race for the port, or the bind, meets the first one's tool, which is what it wanted.
    again = launcher.wait_for_tool(
        stand.port, wait_s=launcher.SILENT_WAIT_S, probe=probe
    )
    if again.kind == "tool" and again.stand == name:
        _open_the_running_tool(
            again, stand.port, no_browser=no_browser, already=opener.took
        )
        return
    for line in launcher.NOT_STARTED_LINES:
        _say(line)
    raise typer.Exit(code=code)


def _open_the_running_tool(
    found: launcher.ToolProbe,
    port: int,
    *,
    no_browser: bool,
    already: bool | None,
) -> None:
    """The tool of this PC's stand answers: open its page once, say what was done, exit 0.

    ``already`` is what the thread that waits for the page did before the start failed (None:
    it did nothing): a page that was handed to the browser is not handed twice.
    """
    if no_browser:
        opened = False
    elif already is not None:
        opened = already
    else:
        opened = launcher.open_page(launcher.tool_url(port))
    _say(
        launcher.found_line(
            found.stand or "", found.version, port, no_browser=no_browser, opened=opened
        )
    )


#: What the operator types to get the model server's dependencies (FM-36).
_SERVE_EXTRA_FIX = 'install the serve extra: pip install -e ".[serve]"'
#: The devices ``TorchDetector`` takes, for ``smc serve-models --device``.
_SERVE_DEVICES = ("auto", "cpu", "cuda", "mps")


def _is_loopback(host: str) -> bool:
    """Whether ``host`` can only be reached from this PC: ``localhost`` or a loopback address."""
    name = host.strip().strip("[]")
    if name.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _log_at_info(name: str) -> Callable[[], None]:
    """Put the logger ``name`` at INFO, unless it is lower already; return the call that puts its level back.

    The model server's per-call line (``cell-classes-v2: a 1412x1412 frame in 0.6 s``)
    is an INFO record, and a service has no ``-v``: at the default WARNING its log would
    show no call at all. Only this logger, and put back when the command ends, as
    ``_log_ui_at_info`` does.
    """
    logger = logging.getLogger(name)
    previous_level = logger.level
    if logger.getEffectiveLevel() > logging.INFO:
        logger.setLevel(logging.INFO)

    def undo() -> None:
        logger.setLevel(previous_level)

    return undo


@app.command("serve-models")
def serve_models_command(
    ctx: typer.Context,
    host: Annotated[
        str,
        typer.Option(
            "--host",
            help="The interface to listen on. The default is this PC only: serving "
            "the lab's network is a choice of the deployment. The server has no "
            "login, so whoever reaches the port can run the models.",
        ),
    ] = "127.0.0.1",
    port: Annotated[
        int,
        typer.Option("--port", min=1, max=65535, help="The port to serve on."),
    ] = 8000,
    device: Annotated[
        str,
        typer.Option(
            "--device", help="The device the models run on: auto, cpu, cuda or mps."
        ),
    ] = "auto",
    model: Annotated[
        list[str] | None,
        typer.Option(
            "--model",
            help="A card to serve, by name; repeat it for several. None serves every "
            "card whose weights are on this PC.",
        ),
    ] = None,
) -> None:
    """Serve the models of the cards to the acquisition PCs (needs the serve extra): load them, list them, listen.

    Run it on the machine that has the GPU. An acquisition PC with `SMC_MODEL_SERVER`
    set to this server's address (`http://<host>:<port>`) asks it for the cells of
    each frame instead of loading the weights. Each model is loaded with its own
    card's pre-processing and answers with its identity, which the client compares
    with the one it works out from the card. Ctrl-C ends it.
    """
    if device not in _SERVE_DEVICES:
        _fail(f"unknown device {device}: it is one of auto, cpu, cuda or mps")
        raise typer.Exit(code=_EXIT_REFUSED)
    if not host.strip():
        _fail("--host is empty; name the interface to listen on")
        raise typer.Exit(code=_EXIT_REFUSED)
    with _Reported(ctx):
        # Imported here: the module is light, but `smc` starts without it, and the
        # kit and uvicorn are imported by its functions only.
        from smc.inference import server as serving
        from smc.inference.cards import model_card
        from smc.inference.errors import ModelError
        from smc.inference.served import decode_listing

        # The names first: from the cards alone, before a library or a weight file.
        for name in model or ():
            try:
                model_card(name)
            except ModelError as exc:
                _fail(str(exc))
                raise typer.Exit(code=_EXIT_REFUSED) from None
        # Text, never the error: nothing here keeps it (FM-98).
        missing: str | None = None
        try:
            serving.check_serve_extra()
        except ImportError as exc:
            missing = str(exc)
        if missing is not None:
            _fail(_SERVE_EXTRA_FIX)
            _say(missing)
            raise typer.Exit(code=_EXIT_ERROR)
        try:
            socket.getaddrinfo(
                host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
            )
        except socket.gaierror:
            _fail(f"{host} is not an address this PC knows; choose another with --host")
            raise typer.Exit(code=_EXIT_REFUSED) from None
        # Before a model is loaded: a model is seconds of torch and 166 MB, and a
        # server that cannot bind is found out after all of it (FM-144, FM-150).
        taken, bindable = _probe_port(host, port)
        if taken:
            _fail(f"port {port} is in use; choose another with --port")
            raise typer.Exit(code=_EXIT_REFUSED)
        if bindable == 0:
            # The host resolves, and no address of it is this PC's: another machine's
            # address, or a typo. uvicorn would find out after the models were loaded.
            _fail(f"{host} is not an address of this PC; choose another with --host")
            raise typer.Exit(code=_EXIT_REFUSED)
        try:
            server, notes = serving.prepare(model or None, device=device)
        except ModelError as exc:
            _fail(str(exc))
            raise typer.Exit(code=_EXIT_ERROR) from None
        for note in notes:
            _say(note)
        for served in decode_listing(server.listing()):
            _say(
                f"serving {served.name}  on {served.device}  identity {served.identity}"
            )
        if not _is_loopback(host):
            _say(
                f"listening on {host}: anyone who reaches this port can run the "
                "models; it has no login"
            )
        restore_log_level = _log_at_info("smc.inference.server")
        try:
            serving.serve(server, host=host, port=port)
        finally:
            restore_log_level()


def _port_is_taken(port: int) -> bool:
    """Whether ``localhost:<port>`` is held, on any address the page's server will bind.

    Tornado resolves ``localhost`` with ``AF_UNSPEC`` and binds each address it
    gets (``::1`` and ``127.0.0.1``), so a probe of the IPv4 one alone passes a port
    that is held on ``[::1]`` only, and the stand is opened for a server that then
    dies (measured). An address this host cannot bind at all (no IPv6) is not a
    taken port.
    """
    return _port_is_taken_on("localhost", port)


def _port_is_taken_on(host: str, port: int) -> bool:
    """Whether ``<host>:<port>`` is held, on every address ``host`` resolves to: the rules of ``_port_is_taken``.

    The model server's host is the operator's (``127.0.0.1``, a LAN address, ``localhost``
    that is two addresses), and a probe of one address of several passes a port that the
    other holds. A host that does not resolve holds nothing (the command says so before
    it asks); ``localhost`` that does not resolve is the IPv4 loopback.
    """
    return _probe_port(host, port)[0]


def _probe_port(host: str, port: int) -> tuple[bool, int]:
    """Whether ``<host>:<port>`` is held, and how many of its addresses this PC could bind.

    The second number tells a host that is not an address of this PC (every address of it
    cannot be bound here: ``EADDRNOTAVAIL``, or ``EAFNOSUPPORT`` for IPv6 on a PC with
    none) from a free port: the first is skipped as no taken port (FM-150), and a server
    that cannot bind any address would load its models and then fail (FM-144).
    """
    bindable = 0
    try:
        found = socket.getaddrinfo(
            host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
        )
    except socket.gaierror:
        found = (
            [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))]
            if host == "localhost"
            else []
        )
    for family, kind, proto, _name, address in found:
        try:
            with socket.socket(family, kind, proto) as probe:
                probe.bind(address)
        except OSError as exc:
            if exc.errno in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
                continue
            return True, bindable
        bindable += 1
    return False, bindable


def main() -> None:
    """Entry point used by ``python -m smc.cli`` and the ``smc`` console script.

    Reconfigures the streams before ``app()`` runs, not inside the Typer
    callback: Click prints ``--help`` and exits before a callback ever runs,
    so the callback's own fix (kept for ``CliRunner``, which never goes
    through this entry point) never reaches it (FM-42).

    Collects garbage once the command has ended, while the interpreter is
    still whole. What a command left in a reference cycle is then freed here,
    not by the cyclic collector during finalization, where destroying a
    ``CMMCorePlus`` aborted the process when a thread was still inside MMCore
    (#142, FM-92). Click ends a command with ``SystemExit``; its exit code is
    re-raised once the exception and its traceback are gone, which is what
    keeps the command's frames from being alive during the collection. An
    exception that escapes ``app()`` (``--debug``) keeps its traceback, and so
    its frames, alive until the interpreter exits: it is not covered.
    """
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            tolerate_unencodable_output(stream)
    exited = False
    code: int | str | None = None  # SystemExit.code's type
    try:
        app()
    except SystemExit as exc:
        exited, code = True, exc.code
    gc.collect()
    if exited:
        sys.exit(code)


if __name__ == "__main__":  # pragma: no cover
    main()
