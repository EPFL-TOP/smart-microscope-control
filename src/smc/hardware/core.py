"""Open a Micro-Manager core, on real hardware or on the demo devices.

Every hardware path in this project goes through one object: a
``CMMCorePlus`` from pymmcore-plus (ADR-0002). This module is the only place
that constructs one, so the tests, the CLI and the future UI agree on how a
core is created, how the Micro-Manager install is found, and what "no
hardware, use the simulator" means.

The demo configuration matters more than it looks: Micro-Manager's
``DemoCamera`` adapter simulates a camera, an XY stage, a Z drive, an
objective turret, a shutter and an autofocus. That is the regression bed of
this project (ADR-0005) — a plugin that cannot run on it is not finished.

Hardware behaviour encoded here (#77):

* **A stand may need an adapter that only the GUI install has.** A profile can
  name the installed MMStudio's folder and ``open_core`` searches it before
  pymmcore-plus's own. That does not fix a device-interface mismatch: an
  adapter whose version differs from pymmcore-plus's still does not load.
* **MMCore accepts a directory that does not exist without a word.** A typo
  would load nothing from it and say nothing, so every directory is checked
  before a core is built.
* **A Windows adapter loads its own DLLs through ``PATH``.** pymmcore-plus puts
  the search paths there, but skips one whose text occurs anywhere in ``PATH``
  (``MM-2.0`` inside ``MM-2.0.3``) and prepends the rest in reverse.
  ``open_core`` makes each directory an exact ``PATH`` entry, in search order,
  and writes none for one whose name contains ``os.pathsep`` (it would read back
  as two entries, more of them on every open) but a WARNING; the pieces that
  pymmcore-plus's override has already prepended stay. The change lasts for
  the whole process: ``close_core`` does not undo it and ``Microscope.close()``
  does not call it, because closing one core must not take a folder from under
  another that is still open (#110, design §7).
* **A core must not be freed while it delivers one of its own notifications.**
  MMCore calls back on a thread of its own, so a core in a reference cycle can
  be freed by the cyclic collector on that very thread, and the destructor then
  throws out of a callback and aborts the process. Both ways of releasing a core
  (``close_core``, ``Microscope.close()``) end with ``detach_callbacks``, which
  waits for the handler in flight (#311, design §7).
* **A core nobody released must not be freed while the interpreter finalizes.**
  Its destructor then waits for a notification whose thread can no longer take
  the GIL, and the process never ends (#538: about 1 exit in 25 on Linux CI,
  1 in 100 on Windows CI). Every core built here is detached from ``atexit``,
  while a handler in flight can still finish (design §7).
* **A stand reached through Python devices needs a ``UniMMCore``.** A plain
  ``CMMCorePlus`` reads a ``.cfg``'s ``#py`` lines as comments, without a word,
  and loads nothing but ``Core``; so the opener reads the file's bytes for one
  and builds a ``UniMMCore`` only then (ADR-0007, m4 §3). unicore only *logs* a
  Python device whose ``initialize()`` failed, so the opener reads every
  device's initialisation state after the load and fails the open naming each
  one that did not initialise.
"""

from __future__ import annotations

import atexit
import logging
import os
import weakref
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from smc.hardware.errors import CoreError

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

__all__ = [
    "INSTALL_HINT",
    "CoreError",
    "MicroManagerStatus",
    "close_core",
    "declares_mtb_devices",
    "declares_python_devices",
    "detach_callbacks",
    "find_install",
    "new_core",
    "open_core",
    "opened",
    "status",
]

log = logging.getLogger("smc.hardware.core")

#: Every core :func:`_new_core` built that is still alive, for the exit (#538).
#: Weak, so that tracking a core never keeps a released one alive.
_live_cores: weakref.WeakSet[CMMCorePlus] = weakref.WeakSet()

#: What to run when the device adapters are missing. Kept in one place so every
#: error message and every doc says the same thing.
INSTALL_HINT = (
    "Micro-Manager device adapters are not installed for this Python. Run "
    "`mmcore install --test-adapters` for the demo devices (any OS), or "
    "`mmcore install` for a full nightly build (Windows / Intel macOS)."
)


@dataclass(frozen=True)
class MicroManagerStatus:
    """What this machine can drive, before any device is loaded."""

    install_dir: Path | None
    api_version: str
    core_version: str
    adapters: tuple[str, ...] = field(default_factory=tuple)

    @property
    def installed(self) -> bool:
        """Whether device adapters were found at all."""
        return self.install_dir is not None

    @property
    def has_demo_devices(self) -> bool:
        """Whether the simulator (``DemoCamera``) is available."""
        return "DemoCamera" in self.adapters


def find_install() -> Path | None:
    """Where the Micro-Manager device adapters live, if anywhere.

    pymmcore-plus looks at ``MICROMANAGER_PATH``, then its own install
    directory (``mmcore install``), then the usual application folders.
    """
    from pymmcore_plus import find_micromanager

    found = find_micromanager()
    return Path(found) if found else None


def status() -> MicroManagerStatus:
    """Report the Micro-Manager install without loading any device.

    Cheap and side-effect free, so a UI can call it at startup and a
    ``doctor`` command can print it.
    """
    from pymmcore_plus import CMMCorePlus

    install = find_install()
    core = CMMCorePlus()
    adapters: tuple[str, ...] = ()
    if install is not None:
        # A broken install reports as "no adapters" rather than crashing doctor.
        with suppress(Exception):
            adapters = tuple(sorted(str(a) for a in core.getDeviceAdapterNames()))
    return MicroManagerStatus(
        install_dir=install,
        api_version=str(core.getAPIVersionInfo()),
        core_version=str(core.getVersionInfo()),
        adapters=adapters,
    )


def _checked_dirs(paths: Sequence[str | Path]) -> list[str]:
    """Absolute form of each extra adapter directory; one that is not a directory is an error.

    MMCore accepts a missing directory silently, so this is the only place a
    typo in a profile's ``adapter_search_paths`` is caught for a profile built
    in code (a profile file was already checked when it was loaded).
    """
    if isinstance(paths, (str, os.PathLike)):
        # A str is a Sequence[str]: each character would be read as a directory.
        raise TypeError(
            "adapter_search_paths takes a sequence of directories, not a single "
            f"path ({paths!r}); wrap it in a list"
        )
    where = "(set in [micromanager] adapter_search_paths of the profile)"
    checked: list[str] = []
    for entry in paths:
        # Path("") is ".": the working directory would silently become the
        # first place adapters and DLLs are taken from. A profile file cannot
        # say this (its validator refuses it); a direct caller can.
        if isinstance(entry, str) and not entry.strip():
            raise CoreError(f"adapter search path is empty {where}; remove the entry")
        try:
            directory = Path(entry).expanduser().absolute()
        except RuntimeError as exc:  # "~user" with no such user, or no HOME
            raise CoreError(
                f"adapter search path cannot be expanded: {entry} ({exc}) {where}"
            ) from exc
        if not directory.is_dir():
            raise CoreError(f"adapter search path is not a directory: {entry} {where}")
        checked.append(str(directory))
    return checked


def _same_dir_key(entry: str) -> str:
    return os.path.normcase(os.path.abspath(entry))


def _merge_search_paths(extras: Sequence[str], current: Sequence[object]) -> list[str]:
    """Extras first, then what the core already searches; a repeat keeps its first place."""
    merged: list[str] = []
    seen: set[str] = set()
    for entry in [*extras, *(str(p) for p in current)]:
        key = _same_dir_key(entry)
        if key not in seen:
            seen.add(key)
            merged.append(entry)
    return merged


def _put_on_path(directories: Sequence[str]) -> None:
    """Make ``directories`` the first entries of ``PATH``, exactly and in order.

    A Windows adapter finds its vendor DLLs through ``PATH``. pymmcore-plus
    adds the search paths there, but by substring (so ``MM-2.0`` is skipped
    when ``MM-2.0.3`` is on ``PATH``) and one by one (so two directories end up
    in reverse order, and the later one would win a DLL that both hold).

    A directory whose name contains ``os.pathsep`` (legal on every OS) cannot
    be one entry: written as it is, it reads back as two, and each later open
    would add those two again. It is left off, with a WARNING, and MMCore still
    searches it; only a vendor DLL beside an adapter in it is not found through
    ``PATH``. pymmcore-plus's own override has already prepended the pieces it
    reads back as (the part before the separator is a real folder, the rest a
    relative entry) and they stay: matching them back would also take out an
    entry that happens to read the same. The next open finds them, so ``PATH``
    stays bounded, except when an ordinary search path equals the first piece
    (``a`` beside ``a<sep>b``): moving it to the front breaks the odd string
    apart, and the override writes the pieces again on every open (#110).

    The change lasts for the whole process, like pymmcore-plus's own. Nothing
    takes it back when a core closes (``close_core``, and ``Microscope.close()``
    does not call it): that would need a count of the open cores that use each
    directory, or closing one core would remove a folder from under another
    one that is still open. A later open puts its own directories first, so an
    earlier open's only come behind them (design §7). A caller that opens stands
    in sequence and wants a clean ``PATH`` saves ``os.environ["PATH"]`` before
    the first open and restores it after the last close.
    """
    writable: list[str] = []
    for directory in directories:
        if os.pathsep in directory:
            log.warning(
                "adapter search path %s contains %r, so it cannot be an entry of "
                "PATH; MMCore still searches it, but a vendor DLL beside an "
                "adapter in it will not be found through PATH",
                directory,
                os.pathsep,
            )
        else:
            writable.append(directory)
    current = os.environ.get("PATH", "")
    entries = current.split(os.pathsep) if current else []
    wanted = {os.path.normcase(d) for d in writable}
    rest = [e for e in entries if os.path.normcase(e) not in wanted]
    updated = os.pathsep.join([*writable, *rest])
    if updated != current:
        os.environ["PATH"] = updated


def new_core(adapter_search_paths: Sequence[str | Path] = ()) -> CMMCorePlus:
    """Create a core that searches for adapters as ``open_core`` would, and load nothing.

    This is what ``open_core`` does before it loads a file, taken out of it so
    that a build of a configuration (``smc config build``, design m2 §10.3)
    finds adapters in the folders the profile's stand will be opened with
    (FM-76), and puts their DLL folders on ``PATH`` the same way (FM-81). The
    arguments, the checks, the effect on ``PATH`` and the INFO line are those of
    :func:`open_core`; the caller owns the core and releases it
    (:func:`close_core`).

    Raises:
        CoreError: An entry of ``adapter_search_paths`` is empty, cannot be
            expanded or is not a directory; no core was built.
        TypeError: ``adapter_search_paths`` is a single path, not a sequence.
    """
    return _new_core(adapter_search_paths)[0]


def declares_python_devices(config: Path) -> bool:
    """Whether a line of ``config``, stripped of leading spaces, starts with ``#py ``.

    The file is read as bytes, never as text: a ``.cfg`` saved in cp1252 holds
    bytes (a ``µ`` is ``0xB5``) that UTF-8 refuses (FM-05, FM-80), and the
    marker is ASCII in every encoding a ``.cfg`` is saved in.
    """
    return any(
        line.lstrip(b" \t").startswith(b"#py ")
        for line in config.read_bytes().splitlines()
    )


#: The package of the Zeiss MTB Python devices, as a ``.cfg`` names their module (m4 §7).
_MTB_DEVICE_PACKAGE = b"smc.hardware.backends.zeiss_mtb"


def declares_mtb_devices(config: Path) -> bool:
    """Whether a ``#py pyDevice,<label>,<module>,<class>`` line of ``config`` names a Zeiss MTB device.

    Those devices log in to the process's one MTB session when the ``.cfg``
    loads (m4 §6), so a stand whose ``.cfg`` has one is served whatever session
    is held at that moment: ``Microscope.open`` refuses it while a ``[fake_mtb]``
    stand holds the process's session (#902). A Python device of another module
    names no MTB. Read as bytes, as :func:`declares_python_devices` is (FM-05).
    """
    for line in config.read_bytes().splitlines():
        stripped = line.lstrip(b" \t")
        if not stripped.startswith(b"#py "):
            continue
        fields = [field.strip() for field in stripped[len(b"#py ") :].split(b",")]
        if len(fields) < 4 or fields[0] != b"pyDevice":
            continue
        module = fields[2]
        if module == _MTB_DEVICE_PACKAGE or module.startswith(
            _MTB_DEVICE_PACKAGE + b"."
        ):
            return True
    return False


def _new_core(
    adapter_search_paths: Sequence[str | Path], *, python_devices: bool = False
) -> tuple[CMMCorePlus, str]:
    """:func:`new_core`, and the suffix that tells a failed load where it searched.

    ``open_core`` appends the suffix to the errors of its load. It is empty when
    no extra directory was given, as before the split. With ``python_devices``
    the core is a ``UniMMCore``, imported only then, so that the Nikon stands
    and the demo never import unicore (ADR-0007 point 2).
    """
    from pymmcore_plus import CMMCorePlus

    # Checked before any core exists: MMCore would take a missing directory
    # without a word, and a failed check must not leave a core behind.
    extras = _checked_dirs(adapter_search_paths)
    if python_devices:
        from pymmcore_plus.experimental.unicore import UniMMCore

        core: CMMCorePlus = UniMMCore()
    else:
        core = CMMCorePlus()
    _live_cores.add(core)
    # Done on every open, with or without extras, so that the log and PATH
    # look the same everywhere. It replaces the core's list, hence the merge.
    effective = _merge_search_paths(extras, core.getDeviceAdapterSearchPaths())
    core.setDeviceAdapterSearchPaths(effective)
    _put_on_path(effective)
    log.info(
        "Micro-Manager adapter search paths, first wins: %s",
        "; ".join(effective) or "(none)",
    )
    # MMCore takes each adapter from the first directory that has it, with no
    # fallback: an extra folder holding a mismatched adapter fails a load that
    # worked without it. MMCore's message names the file; this names the folder
    # order, which the INFO line above hides unless the log level is raised.
    searched = (
        f" (adapter search paths, first wins: {'; '.join(effective)})" if extras else ""
    )
    return core, searched


def open_core(
    config: str | Path | None = None,
    *,
    adapter_search_paths: Sequence[str | Path] = (),
) -> CMMCorePlus:
    """Create a core and load a configuration into it.

    Args:
        config: A Micro-Manager ``.cfg`` file. ``None`` loads the demo
            configuration shipped with the device adapters.
        adapter_search_paths: Directories to search for device adapters
            *before* the ones pymmcore-plus already searches, in this order.
            A profile's ``[micromanager] adapter_search_paths`` arrive here
            (``Profile.adapter_search_dirs()``). They matter when the stand's
            ``.cfg`` needs an adapter that only an installed MMStudio has.
            A repeated directory keeps its first place. The directories
            are put on ``PATH`` for the whole process, as pymmcore-plus does,
            and ``close_core`` does not take them off (nor does
            ``Microscope.close()``, which never calls it), since another core
            may need them. A later open puts its own directories first, so
            these only come behind them. A caller that opens stands in
            sequence and wants a clean ``PATH`` saves ``os.environ["PATH"]``
            before the first open and restores it after the last close. A
            directory whose name contains ``os.pathsep`` is not written to
            ``PATH`` as an entry, with a WARNING, and is still searched by
            MMCore; the pieces pymmcore-plus has already written stay (see
            ``_put_on_path``).

    Returns:
        A fresh ``CMMCorePlus``. Callers own it and must release the devices
        (see :func:`opened`), because a Nikon or Zeiss stand accepts exactly
        one connection at a time and a core that is never closed keeps it.

    Raises:
        CoreError: When no adapters are installed, the file does not exist,
            or an entry of ``adapter_search_paths`` is empty, cannot be
            expanded or is not a directory. Load errors from Micro-Manager
            itself are re-raised as ``CoreError`` too, with the file name
            attached and, when extra directories were given, the order in
            which adapters were searched. A failed load leaves no device
            loaded: MMCore unloads what it had loaded before it raises
            (design §7, #132).
        TypeError: When ``adapter_search_paths`` is a single path, not a
            sequence of them.
    """
    if config is None:
        core, searched = _new_core(adapter_search_paths)
        if find_install() is None:
            raise CoreError(INSTALL_HINT)
        try:
            core.loadSystemConfiguration()
        except Exception as exc:
            _release_after_failed_load(core)
            raise CoreError(
                f"could not load the demo configuration: {exc}{searched}"
            ) from exc
        return core

    path = Path(config)
    if not path.exists():
        raise CoreError(f"configuration not found: {path}")
    try:
        python_devices = declares_python_devices(path)
    except OSError as exc:
        raise CoreError(f"could not read {path}: {exc}") from exc
    core, searched = _new_core(adapter_search_paths, python_devices=python_devices)
    try:
        core.loadSystemConfiguration(str(path))
    except Exception as exc:
        _release_after_failed_load(core)
        raise CoreError(f"could not load {path}: {exc}{searched}") from exc
    if python_devices:
        _require_initialized(core, path)
    return core


def _release_after_failed_load(core: CMMCorePlus) -> None:
    """Close the core whose load just failed, so that no caller is left holding one nobody released (#902).

    MMCore unloads the devices it had loaded before it raises (#132), but the
    core object stays: its notification relay is still attached, and a core
    that nobody closes is freed by whichever thread runs the cyclic collector,
    which can be the notification thread (FM-179), or at the interpreter's
    exit (FM-246, which ``_detach_live_cores_at_exit`` covers late). A unicore
    core is held by the tracebacks of its own fallback to a Python device
    whatever we do (failure-modes.md), so the collector is what frees it; this
    call makes sure that it is detached and empty when it does. The error the
    caller raises is the load's own.
    """
    close_core(core)


def _require_initialized(core: CMMCorePlus, path: Path) -> None:
    """Fail the open, closing the core, when a device did not initialise.

    unicore runs a Python device's ``initialize()`` and only *logs* its failure
    (m4 §1.2), so without this check the stand would open with a device that
    does nothing: an XY stage that never moves, a light that is never gated.
    Every device is named, in load order, so the operator sees them all at once.
    """
    from pymmcore_plus import DeviceInitializationState

    failed: list[str] = []
    try:
        is_python = getattr(core, "isPyDevice", None)
        for label in core.getLoadedDevices():
            # A C++ device that fails its initialise fails the load itself.
            if is_python is None or not is_python(label):
                continue
            state = core.getDeviceInitializationState(label)
            if state != DeviceInitializationState.InitializedSuccessfully:
                failed.append(str(label))
    except Exception as exc:
        close_core(core)
        raise CoreError(
            f"could not read the initialisation state of the devices of {path}: {exc}"
        ) from exc
    if failed:
        close_core(core)
        raise CoreError(
            f"{path}: these devices did not initialise: {', '.join(failed)}; each "
            "one's own ERROR line in the log carries the cause"
        )


def detach_callbacks(core: object) -> None:
    """Wait for the notification MMCore is delivering, then stop it delivering more.

    MMCore delivers its callbacks on a thread of its own, a moment after the
    call that caused them, and pymmcore-plus's relay runs Python there. A core
    that is freed while one of its own notifications is still being delivered
    aborts the process: ``CMMCorePlus.__del__`` unregisters the callback and the
    C++ destructor does it again, which throws ``CMMError: Cannot call
    registerCallback from within an MMEventCallback handler`` out of a
    destructor. A core in a reference cycle is freed by whichever thread runs
    the cyclic collector, and that can be the notification thread (#311).

    ``registerCallback(None)`` called from another thread blocks until the
    handler in flight has returned and releases the GIL while it waits, so the
    destructor never runs inside a callback afterwards. It is called through
    ``pymmcore.CMMCore`` because ``CMMCorePlus.registerCallback`` is overridden
    to refuse. Both ways of releasing a core call this after unloading, which
    queues notifications of its own: :func:`close_core` and
    ``Microscope.close()``.

    A core that is not an MMCore (a ``FakeCore``, a wrapper that delegates to
    one) is left alone, so whoever owns a wrapper releases the core it wraps
    through :func:`close_core` itself (the doctor tests' ``_FailingCore`` does).
    A failure is logged, never raised: ``close()`` from inside a callback of the
    same core is the one case, and the caller can do nothing more than say so.

    The wait has no limit of its own: it lasts as long as the slowest handler
    connected to ``core.events``, which is only pymmcore-plus's relay today; a
    subscriber that blocks would hang the close. A Ctrl-C does not end it
    either: it is one native call, and two interrupts sent during it were
    measured to take effect only once the handler returned. The signal handler's
    ``stop()`` never gets here, but a Ctrl-C that unwinds a ``with
    Microscope.open()`` block or :func:`opened` does.
    """
    import pymmcore

    if not isinstance(core, pymmcore.CMMCore):
        return
    try:
        pymmcore.CMMCore.registerCallback(core, None)
    except Exception as exc:
        # Text, never the error: its traceback holds the core (FM-92).
        log.warning(
            "could not detach the core's callbacks (%s); the core is still "
            "delivering a notification and may abort the process if it is "
            "freed now",
            str(exc),
        )


def _detach_live_cores_at_exit() -> None:
    """Detach every core still alive, before the interpreter finalizes (#538).

    A core left open at exit (an ``smc`` command, ``smc ui`` quit while
    connected, the MTB session's exit test) is otherwise freed during the
    interpreter's finalization, and ``CMMCorePlus.__del__`` calls
    ``registerCallback(None)``, which waits for the notification MMCore's own
    thread is delivering. That thread can no longer take the GIL once
    finalization has begun, so neither ends: on CI, 15 and 10 children in 300
    on Linux and 3 in 300 on Windows hung there, never one on macOS, every one
    after its last ``atexit`` handler had run. From ``atexit`` the delivering
    thread can still run, so the wait ends when its handler returns
    (:func:`detach_callbacks`), and afterwards MMCore calls no Python at all.

    Registered when this module is imported, so before any MTB login: ``atexit``
    runs last in, first out, and the MTB session's own handler (darken, every
    LED off, logout) runs first; the light never waits for a detach (m4 §8).
    Only a detach: the devices are unloaded later by the C++ destructor, as
    before, now with no relay into Python.
    """
    # Each core tried whatever the others do: a Ctrl-C that lands as one wait
    # ends is no `Exception`, and the cores after it would be left to hang the
    # finalization; it is raised once every core is detached (FM-49).
    interrupted: BaseException | None = None
    for core in list(_live_cores):
        try:
            detach_callbacks(core)
        except BaseException as exc:
            interrupted = interrupted or exc
    if interrupted is not None:
        raise interrupted


atexit.register(_detach_live_cores_at_exit)


def close_core(core: CMMCorePlus) -> None:
    """Release every device, then detach the notification relay. Safe to call twice.

    Detaching is what keeps the core's destructor out of a callback
    (:func:`detach_callbacks`, #311).
    """
    # Nothing useful can be done if unloading fails; the process is ending. The
    # detach is in a `finally`: a second Ctrl-C inside the unload is not an
    # Exception, and a step queued after it would be skipped (FM-49).
    try:
        with suppress(Exception):
            core.unloadAllDevices()
    finally:
        detach_callbacks(core)


@contextmanager
def opened(
    config: str | Path | None = None,
    *,
    adapter_search_paths: Sequence[str | Path] = (),
) -> Iterator[CMMCorePlus]:
    """Context manager around :func:`open_core` that always releases the core."""
    core = open_core(config, adapter_search_paths=adapter_search_paths)
    try:
        yield core
    finally:
        close_core(core)
