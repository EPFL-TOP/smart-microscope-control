"""Serve one of the repository's demo stands, prepared as ``/ui-check`` prepares it, for a person to walk.

``smc ui -p demo-sample-rough`` alone serves a stand with nothing kept: the first recipe ends at
``calibrate-map`` with *no camera calibration is kept* (the owner's walk of 2026-12-27, #1215).
``ui_snap.py`` prepares a copy of the profile and keeps the calibrations before its own walk; this
script does the same, by the same functions, and serves the operator's tool until Ctrl-C:

    python scripts/dev/walk_stand.py <stand> [--port N] [--out DIR]

``<stand>`` is ``demo-sample``, ``demo-sample-rough``, ``demo-zeiss`` or ``demo-zeiss-rough``, and
nothing else: the page can move a stage, so ``ui_snap``'s own guard (``stand_profile``) is asked.
Each launch makes a new folder, ``<DIR>/<stand>/<date-time>/`` (``local/walks`` by default), that
holds the profile copy, the stand's own data (``stand-data``, ``SMC_STAND_DATA``: neither the
developer's nor a PC's store is written), the logs and an empty ``plate/`` for the run document and
the plate's files, since the page refuses a plate folder that already holds files. Nothing is ever
deleted. No step time is made up (``--no-times``): the first walk shows no time left, as a first
run at a stand does.

Before anything is made the interpreter is checked: an editable install older than the entry points
of ``pyproject.toml`` knows fewer plugins than the checkout, and the walk would end at the
registration with ``PluginNotFoundError``, long after it began (2026-12-28: 13 of 24 known).

Exit codes: 0 served and ended (Ctrl-C, or the server ending with 0); 1 the interpreter differs,
a seed failed, the server did not serve or ended with another code; 2 a refused stand or a usage
error; 130 Ctrl-C before it served.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _load_script(name: str, path: Path) -> Any:
    """The module at ``path`` loaded under ``name`` (once): a script's functions are not copied."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # before it runs: its dataclasses read it
    spec.loader.exec_module(module)
    return module


snap = _load_script("smc_dev_walk_ui_snap", HERE / "ui_snap.py")

#: Where a walk's folder is made unless ``--out`` says otherwise (``/local/`` is git-ignored).
DEFAULT_WALKS: Path = snap.ROOT / "local" / "walks"
#: How long the server is given, after a Ctrl-C that reached it too, to end by itself.
INTERRUPT_GRACE_S = 10.0
#: The distribution whose registrations ``pyproject.toml`` speaks for.
DISTRIBUTION = "smart-microscope-control"


# --- the interpreter --------------------------------------------------------


def declared_entry_points(pyproject: Path) -> dict[str, dict[str, str]]:
    """``[project.entry-points]`` of ``pyproject``: each group's names and what they point at."""
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    groups = data.get("project", {}).get("entry-points", {})
    return {group: dict(names) for group, names in groups.items()}


def _distribution_of(entry: EntryPoint) -> str | None:
    dist = getattr(entry, "dist", None)  # an EntryPoint built by hand has none
    return None if dist is None else str(dist.name)


def _is_smc_own(entry: EntryPoint) -> bool:
    name = _distribution_of(entry)
    return name is not None and re.sub(r"[-_.]+", "-", name).lower() == DISTRIBUTION


def registration_differences(
    declared: Mapping[str, Mapping[str, str]], registered: Iterable[EntryPoint]
) -> list[str]:
    """What an interpreter registers otherwise than ``pyproject.toml`` declares, one line each.

    An editable install writes its entry points when it is installed (FM-112): a checkout that
    gained a plugin since then does not register it. A declared name that is not registered; one
    registered with another target (the registry refuses two targets of one name, whoever
    registered them, so it says by whom); and a name that ``smart-microscope-control`` still
    registers after ``pyproject.toml`` dropped it. What another distribution adds under a name of
    its own is not a difference: third parties may add plugins.
    """
    found: dict[tuple[str, str], list[EntryPoint]] = {}
    for entry in registered:
        found.setdefault((entry.group, entry.name), []).append(entry)
    differences: list[str] = []
    for group, names in declared.items():
        for name, value in names.items():
            entries = found.get((group, name), [])
            if not entries:
                differences.append(f"{group}: {name} is not registered")
            for entry in {e.value: e for e in entries if e.value != value}.values():
                by = _distribution_of(entry)
                differences.append(
                    f"{group}: {name} is registered as {entry.value}"
                    f"{f' by {by}' if by else ''}, pyproject.toml declares {value}"
                )
    for (group, name), entries in sorted(found.items()):
        if name not in declared.get(group, {}) and any(map(_is_smc_own, entries)):
            differences.append(
                f"{group}: {name} is still registered by {DISTRIBUTION}, "
                "pyproject.toml declares it no longer"
            )
    return differences


def environment_problems(root: Path) -> list[str]:
    """Why this interpreter would not serve ``root``'s code as it is, one line each; ``[]`` when it would."""
    spec = importlib.util.find_spec("smc")
    if spec is None or spec.origin is None:
        return ["smc is not importable by this interpreter"]
    try:
        # ``samefile`` and not a path compare: a differently cased or linked path is the same file.
        same = os.path.samefile(spec.origin, root / "src" / "smc" / "__init__.py")
    except OSError:
        same = False
    if not same:
        return [
            f"smc is imported from {Path(spec.origin).parent}, not from {root / 'src'}"
        ]
    declared = declared_entry_points(root / "pyproject.toml")
    registered = [entry for group in declared for entry in entry_points(group=group)]
    return registration_differences(declared, registered)


# --- the walk ---------------------------------------------------------------


@dataclass(frozen=True)
class Walk:
    """One person's walk: its folder, what the server is given and the environment of its children."""

    folder: Path
    profile: Path
    run_doc: Path
    env: dict[str, str]
    dark: bool


def new_walk_folder(base: Path, stand: str, now: datetime) -> Path:
    """``<base>/<stand>/<date-time>`` made anew (``-2``, ``-3`` when taken), with an empty ``plate/`` in it.

    The page refuses a plate folder that already holds files, so each launch is a new plate;
    nothing is ever deleted, so an earlier walk's files stay where it said they were.
    """
    parent = base / stand
    parent.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    folder, number = parent / stamp, 1
    while True:
        try:
            folder.mkdir()
            break
        except FileExistsError:
            number += 1
            folder = parent / f"{stamp}-{number}"
    (folder / "plate").mkdir()
    return folder


def prepare(stand: str, base: Path, *, now: datetime) -> Walk:
    """Make the walk's folder, the profile copy and the kept calibrations; nothing is served yet.

    Raises:
        snap.RefusedStandError: The stand is not one this script may serve.
        snap.ChainFailedError: The copy or a calibration failed; the message names the folder.
    """
    source = snap.stand_profile(stand)  # the guard, before anything is made
    folder = new_walk_folder(base, stand, now)
    env = snap.child_env(os.environ, folder / "stand-data")
    dark = stand in snap.DARK_STANDS
    try:
        profile = snap.tool_profile(
            source, folder, dark=dark, embryos=stand in snap.ONE_SHOT_STANDS
        )
        # A run document of the seed's own, never the plate's: the seed writes what it measures
        # into it, and the page would open on a plate that already holds a stage.
        scratch = folder / "scratch.json"
        seeder = snap.Stand(sys.executable, profile, scratch, folder / "seed.log", env)
        snap.keep_tool_calibrations(seeder, scratch, dark=dark, times=False)
    except snap.ChainFailedError as exc:
        raise snap.ChainFailedError(f"{exc} (the walk's folder is {folder})") from exc
    return Walk(folder, profile, folder / "plate" / "run.json", env, dark)


def _announce(walk: Walk, port: int, log: Path) -> None:
    for line in (
        f"operator's tool: http://localhost:{port}/",
        f"walk folder: {walk.folder}",
        f"plate folder: {walk.run_doc.parent}",
        f"server log: {log}",
        "Ctrl-C ends it",
    ):
        print(line, flush=True)


def _stop(child: Any) -> None:
    """Stop a server that is still there; a second Ctrl-C during that kills it (FM-35)."""
    if child.poll() is not None:
        return
    try:
        outcome = snap.stop_server(child)
    except KeyboardInterrupt:
        child.kill()
        raise
    print(f"server: {outcome.text}", file=sys.stderr)


def serve(walk: Walk, port: int) -> int:
    """``smc ui plate`` on the walk's profile, not in dry run, until it ends: ``0``, or ``1`` when it did not serve or ended badly.

    A Ctrl-C in the terminal reaches the server too, so it is given the time to release the stand
    by itself before anything stops it. It is started with **no** ``creationflags``:
    ``CREATE_NO_WINDOW`` would cut it off the console's Ctrl-C on Windows.

    Raises:
        KeyboardInterrupt: Ctrl-C before the server served; it is stopped first.
    """
    log = walk.folder / "server.log"
    command = snap.server_command(
        sys.executable, walk.profile, walk.run_doc, port, dry_run=False, dark=walk.dark
    )
    served = False
    with log.open("wb") as logfile:
        child = subprocess.Popen(
            command,
            cwd=snap.ROOT,
            stdin=subprocess.DEVNULL,
            stdout=logfile,
            stderr=subprocess.STDOUT,
            env=walk.env,
        )
        try:
            failure = snap.wait_for_serving(child, log)
            if failure is not None:
                print(f"error: {failure}", file=sys.stderr)
                return 1
            served = True
            _announce(walk, port, log)
            code = child.poll()
            while code is None:  # in slices, so that Ctrl-C is heard (FM-83)
                time.sleep(snap.WAIT_SLICE_S)
                code = child.poll()
        except KeyboardInterrupt:
            # A second Ctrl-C ends this wait, and the ``finally`` stops the server.
            with contextlib.suppress(KeyboardInterrupt):
                snap.wait_in_slices(child, INTERRUPT_GRACE_S)
            if not served:
                raise
            return 0
        finally:
            _stop(child)
    if code != 0:
        print(
            f"error: the server ended with exit {code}; its log is {log}",
            file=sys.stderr,
        )
        return 1
    return 0


# --- the command ------------------------------------------------------------


def _folder_option(text: str) -> Path:
    if not text.strip():  # an empty path is the working directory (FM-78)
        raise argparse.ArgumentTypeError("name a folder")
    return Path(text).resolve()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Serve a demo stand, prepared for a person's walk, until Ctrl-C."
    )
    parser.add_argument("stand", choices=sorted(snap.SAMPLES), help="the demo stand")
    parser.add_argument(
        "--port",
        type=int,
        help="the port to serve on (default: a free one, so that a check can run beside it)",
    )
    parser.add_argument(
        "--out",
        type=_folder_option,
        default=DEFAULT_WALKS,
        help="the folder the walks' folders are made in (default: local/walks of the checkout)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    # A job started in the background of a non-interactive shell hands its children SIGINT as
    # ignored, and Python then installs no handler: a handler set here is the default again, in
    # this process and in the server (FM-160).
    signal.signal(signal.SIGINT, signal.default_int_handler)
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")  # a redirected stream may be cp1252 (FM-20)
    args = build_parser().parse_args(argv)
    problems = environment_problems(snap.ROOT)
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        print(f"refresh this interpreter, in {snap.ROOT}:", file=sys.stderr)
        print(f'"{sys.executable}" -m pip install -e ".[dev,ui]"', file=sys.stderr)
        if sys.platform == "win32":  # PowerShell reads a quoted start as a string
            print("in PowerShell, put & in front of that line", file=sys.stderr)
        return 1
    try:
        walk = prepare(args.stand, args.out, now=datetime.now())
        return serve(walk, args.port if args.port is not None else snap.free_port())
    except snap.RefusedStandError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except (snap.ChainFailedError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
