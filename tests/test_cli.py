"""The ``smc`` command line (design §9): CliRunner on the demo devices.

The runner pins the width (FM-37: rich wraps at 80 columns when it is not
writing to a terminal) and clears ``SMC_PROFILE``, so an operator's
``SMC_PROFILE=nikon-ti2`` never makes ``pytest`` open a real stand (FM-40).
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import logging
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

import numpy as np
import pytest
import tifffile
from typer.testing import CliRunner, Result

import smc.cli as cli
from channel_stand import channel_stand
from smc import __version__
from smc.cli import app
from smc.discovery import dll_probe
from smc.discovery.dll_probe import DllProbe, describe_winerror
from smc.hardware import Microscope
from smc.hardware import core as core_mod
from smc.hardware import microscope as microscope_mod
from smc.hardware.backends import nikon
from smc.hardware.backends.mm import MMXYStage, MMZStage
from smc.hardware.capabilities import XY
from smc.hardware.errors import (
    CoreError,
    HardwareError,
    StopNote,
    StopOutcome,
    note_stop,
)
from smc.hardware.microscope import MicroscopeState
from smc.hardware.profile import Profile
from smc.hardware.roles import Role
from smc.testing.rough_stand import NIKON_TI2

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})


@pytest.fixture(autouse=True)
def _restore_smc_logging() -> Iterator[None]:
    # The root callback replaces the smc logger's handler and level; a later
    # caplog test would otherwise lose its INFO records.
    logger = logging.getLogger("smc")
    saved = (logger.level, list(logger.handlers), logger.propagate)
    yield
    logger.setLevel(saved[0])
    logger.handlers[:] = saved[1]
    logger.propagate = saved[2]


@pytest.fixture
def demo(mm_available: bool) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")


@pytest.fixture
def noxy_profile(tmp_path: Path) -> Path:
    """The demo devices with the XY stage excluded, so the role stays unfilled."""
    path = tmp_path / "noxy.toml"
    path.write_text(
        '[microscope]\nname = "noxy"\n\n[roles.exclude]\nxy_stage = ["xy"]\n',
        encoding="utf-8",
    )
    return path


@pytest.fixture
def no_stand(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if the command opens a microscope."""

    def refuse(cls: type[Microscope], *args: object, **kwargs: object) -> Microscope:
        pytest.fail("the command opened a microscope")

    monkeypatch.setattr(Microscope, "open", classmethod(refuse))


def test_version_prints_the_package_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_the_cli_leaves_the_smc_logger_as_it_found_it() -> None:
    # A handler left on CliRunner's closed stream turned every later smc log
    # record into a "Logging error" traceback in other test modules (CI, #11).
    logger = logging.getLogger("smc")
    before = (logger.level, list(logger.handlers))

    result = runner.invoke(app, ["-v", "version"])

    assert result.exit_code == 0, result.output
    assert (logger.level, list(logger.handlers)) == before


@contextlib.contextmanager
def _root_holding(
    *handlers: logging.Handler, level: int | None = None
) -> Iterator[logging.Logger]:
    """Give the root logger exactly ``handlers`` (and ``level``), then put it back.

    Under pytest the root always holds the plugin's capture handlers, and a
    library's module-level ``logging.debug()`` only configures a root that has
    none. Used inside the test body and never as a fixture: a fixture's restore
    would run after pytest has taken its own call-phase handler off the root,
    and would put the old list back for the rest of the session.
    """
    root = logging.getLogger()
    saved = (list(root.handlers), root.level)
    root.handlers[:] = list(handlers)
    if level is not None:
        root.setLevel(level)
    try:
        yield root
    finally:
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])


def _library(
    monkeypatch: pytest.MonkeyPatch, calls: Callable[[], None]
) -> list[list[str]]:
    """Run ``calls`` from inside ``smc version``, as a library's code would.

    ``version`` calls ``platform.platform()``; the stand-in records the root's
    handlers before and after ``calls`` (the class names, in order) and returns
    a platform string. The list is filled when the command runs.
    """
    seen: list[list[str]] = []

    def stand_in(*args: object, **kwargs: object) -> str:
        root = logging.getLogger()
        seen.append([type(h).__name__ for h in root.handlers])
        calls()
        seen.append([type(h).__name__ for h in root.handlers])
        return "test-platform"

    monkeypatch.setattr(platform, "platform", stand_in)
    return seen


@pytest.mark.parametrize("flag", ["-v", "--debug"])
def test_a_librarys_module_level_debug_call_does_not_configure_the_root_logger(
    flag: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #624: bokeh's `logging.debug("Dropping a patch ...")` ran basicConfig() on
    # the page's console: every smc line twice, then every library's DEBUG.
    def calls() -> None:
        logging.debug("library debug at module level")
        logging.getLogger("markdown_it").debug("markdown rule debug")
        smc_ui = logging.getLogger("smc.ui")
        smc_ui.info("an smc line")
        smc_ui.debug("an smc debug line")

    seen = _library(monkeypatch, calls)

    with _root_holding(level=logging.DEBUG):
        result = runner.invoke(app, [flag, "version"])

    assert result.exit_code == 0, result.output
    assert seen == [["_CliLogHandler"], ["_CliLogHandler"]]
    lines = result.output.splitlines()
    assert "library debug" not in result.output
    assert "markdown rule debug" not in result.output
    assert "DEBUG:root" not in result.output
    assert lines.count("INFO an smc line") == 1
    assert not any(line.startswith("INFO:smc.ui") for line in lines)
    # smc's own level: --debug is "everything" for the smc loggers, once.
    assert lines.count("DEBUG an smc debug line") == (flag == "--debug")


def test_the_root_logger_is_as_it_was_after_a_command_that_added_a_handler_to_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _library(monkeypatch, lambda: logging.debug("x"))

    for flag in ("-v", "--debug"):
        with _root_holding(level=logging.DEBUG) as root:
            result = runner.invoke(app, [flag, "version"])

            assert result.exit_code == 0, result.output
            assert root.handlers == []
            assert root.level == logging.DEBUG


def test_a_command_leaves_the_handlers_of_a_root_that_has_some_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An application's (or pytest's) handlers are neither counted as ours nor
    # added to: the CLI gives a root a handler only when it has none.
    sentinel = logging.NullHandler()
    seen = _library(monkeypatch, lambda: logging.debug("x"))

    with _root_holding(sentinel, level=logging.DEBUG) as root:
        result = runner.invoke(app, ["-v", "version"])

        assert result.exit_code == 0, result.output
        assert seen == [["NullHandler"], ["NullHandler"]]
        assert root.handlers == [sentinel]


def test_the_undo_spares_a_handler_that_a_library_put_on_the_root_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # "Not ours: not counted, not removed" (#624): tornado's pretty logging or an
    # application's setup can add a root handler while the command runs, and the
    # command's end takes off only the CLI's own.
    late = logging.NullHandler()
    _library(monkeypatch, lambda: logging.getLogger().addHandler(late))

    with _root_holding(level=logging.DEBUG) as root:
        result = runner.invoke(app, ["-v", "version"])

        assert result.exit_code == 0, result.output
        assert root.handlers == [late]


def test_a_librarys_warning_reaches_the_console_once_with_its_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A handler on the root turns off logging.lastResort, which printed these
    # (tornado's "Uncaught exception GET /ws"): the CLI's handler gives the
    # rule back, with the logger's name.
    def calls() -> None:
        logging.getLogger("tornado.application").error("Uncaught exception GET /ws")
        logging.warning("a root warning")
        # The smc logger has a handler of its own: only the filter keeps these
        # two (the lines the operator reads on the STOP loop) from a second print.
        logging.getLogger("smc.ui").warning("an smc warning")
        logging.getLogger("smc").error("an smc error")

    _library(monkeypatch, calls)

    with _root_holding(level=logging.DEBUG):
        result = runner.invoke(app, ["version"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines.count("ERROR tornado.application: Uncaught exception GET /ws") == 1
    assert lines.count("WARNING root: a root warning") == 1
    assert "WARNING:root" not in result.output
    assert lines.count("WARNING an smc warning") == 1
    assert lines.count("ERROR an smc error") == 1
    assert not any("smc.ui:" in line or "smc:" in line for line in lines)


def test_a_library_with_a_console_handler_of_its_own_prints_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # pymmcore-plus's case: a console handler on its own logger, propagation on.
    # The root handler must not print the same record a second time.
    def calls() -> None:
        own = logging.StreamHandler(sys.stderr)
        own.setFormatter(logging.Formatter("OWN %(message)s"))
        library = logging.getLogger("libwithconsole")
        library.addHandler(own)
        try:
            library.warning("lib warning")
            logging.getLogger("libwithconsole.sub").error("sub error")
        finally:
            library.removeHandler(own)

    _library(monkeypatch, calls)

    with _root_holding(level=logging.DEBUG):
        result = runner.invoke(app, ["version"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines.count("OWN lib warning") == 1
    assert lines.count("OWN sub error") == 1
    assert "WARNING libwithconsole" not in result.output
    assert "ERROR libwithconsole.sub" not in result.output


def test_a_second_configure_without_an_undo_leaves_one_root_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A command whose undo never ran must not leave its handler to be counted
    # as "the root already has one" by the next (CliRunner swaps the stream for
    # every invocation, and the stale handler is bound to the closed one).
    smc_logger = logging.getLogger("smc")

    def cli_handlers(logger: logging.Logger) -> list[logging.Handler]:
        return [h for h in logger.handlers if isinstance(h, cli._CliLogHandler)]

    first_stream, second_stream = io.StringIO(), io.StringIO()
    with _root_holding() as root:
        monkeypatch.setattr(sys, "stderr", first_stream)
        first_undo = cli._configure_logging(logging.INFO)
        monkeypatch.setattr(sys, "stderr", second_stream)
        second_undo = cli._configure_logging(logging.INFO)

        assert len(cli_handlers(root)) == 1
        assert len(cli_handlers(smc_logger)) == 1
        assert len(root.handlers) == 1
        (root_handler,) = cli_handlers(root)
        assert isinstance(root_handler, logging.StreamHandler)
        assert root_handler.stream is second_stream

        second_undo()
        first_undo()

        assert root.handlers == []
        assert cli_handlers(smc_logger) == []


def test_no_arguments_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "doctor" in result.output


@pytest.mark.demo
def test_doctor_passes_on_the_demo_devices(mm_available: bool) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "loads and answers" in result.output


def test_doctor_fails_cleanly_on_a_missing_config(tmp_path: Path) -> None:
    result = runner.invoke(app, ["doctor", "--config", str(tmp_path / "nope.cfg")])
    assert result.exit_code == 1
    assert "not found" in result.output


# --- profiles ------------------------------------------------------------------


def test_profiles_lists_the_built_in_demo_when_no_file_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["profiles"])

    assert result.exit_code == 0, result.output
    assert re.search(r"^demo\s+\(built in\)$", result.output, re.M), result.output


def test_profiles_lists_smc_profiles_and_reports_an_invalid_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sites = tmp_path / "sites"
    sites.mkdir()
    (sites / "good.toml").write_text('[microscope]\nname = "good"\n', encoding="utf-8")
    (sites / "bad.toml").write_text(
        '[microscope]\nname = "bad"\n\n[safety]\nmax_jog_um = -1.0\n', encoding="utf-8"
    )
    (sites / "other.toml").write_text('[tool]\nname = "x"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["profiles"], env={"SMC_PROFILES": str(sites)})

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    good = next(line for line in lines if line.startswith("good"))
    assert str((sites / "good.toml").resolve()) in good
    bad = lines.index(next(line for line in lines if line.startswith("bad")))
    assert lines[bad + 1].lstrip().startswith("✗")
    # FM-45: the key, not a word the tmp path could contain.
    assert "safety.max_jog_um" in lines[bad + 1]
    assert not any(line.startswith("other") for line in lines)
    searched = lines[lines.index("Search paths:") + 1 :]
    assert searched[0].strip() == str(sites)


def test_profiles_lists_a_cp1252_profile_with_its_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Notepad's "ANSI" (FM-80): the listing says what is wrong with the file
    # and goes on, as it does for any other profile that does not load.
    sites = tmp_path / "sites"
    sites.mkdir()
    (sites / "latin.toml").write_bytes(
        '[microscope]\nname = "t"\n# café\n'.encode("cp1252")
    )
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["profiles"], env={"SMC_PROFILES": str(sites)})

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    latin = lines.index(next(line for line in lines if line.startswith("latin")))
    assert lines[latin + 1].lstrip().startswith("✗")
    assert "line 3 is not UTF-8 text" in lines[latin + 1]
    # The path is on the name's line; the error does not repeat it.
    shown = str((sites / "latin.toml").resolve())
    assert shown in lines[latin]
    assert shown not in lines[latin + 1]


@pytest.fixture
def unreadable_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``sites/aaa.toml`` names an ``mm.cfg`` that exists but cannot be looked at.

    ``Path.is_file`` is patched to raise, because a folder the account may not
    search (``chmod 000``) cannot be built on Windows, nor a share that wants a
    login anywhere (#93, FM-77). ``sites/zzz.toml`` is a good profile.
    """
    sites = tmp_path / "sites"
    sites.mkdir()
    (sites / "aaa.toml").write_text(
        '[microscope]\nname = "aaa"\n\n[micromanager]\nconfig = "mm.cfg"\n',
        encoding="utf-8",
    )
    (sites / "mm.cfg").write_text("", encoding="utf-8")
    (sites / "zzz.toml").write_text('[microscope]\nname = "zzz"\n', encoding="utf-8")
    real_is_file = Path.is_file

    def is_file(self: Path, *args: object, **kwargs: object) -> bool:
        if self.name == "mm.cfg":
            raise PermissionError(13, "Permission denied", str(self))
        return real_is_file(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.chdir(tmp_path)
    return sites


def test_profiles_lists_a_profile_whose_config_cannot_be_looked_at_and_goes_on(
    unreadable_config: Path,
) -> None:
    result = runner.invoke(
        app, ["profiles"], env={"SMC_PROFILES": str(unreadable_config)}
    )

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    aaa = lines.index(next(line for line in lines if line.startswith("aaa")))
    assert lines[aaa + 1].lstrip().startswith("✗ micromanager.config: cannot look at ")
    assert "Permission denied" in lines[aaa + 1]
    # The profiles after it, and the search paths, are still printed.
    assert any(line.startswith("zzz") for line in lines[aaa + 2 :])
    assert "Search paths:" in lines
    assert "unexpected" not in result.output


def test_stage_get_on_a_profile_whose_config_cannot_be_looked_at_exits_1(
    unreadable_config: Path,
) -> None:
    path = unreadable_config / "aaa.toml"

    result = runner.invoke(app, ["stage", "get", "-p", str(path)])

    assert result.exit_code == 1, result.output
    assert f"✗ {path}: micromanager.config: cannot look at " in result.output
    assert "unexpected" not in result.output


def test_stage_get_on_a_cp1252_profile_exits_1_naming_the_file_and_the_line(
    tmp_path: Path,
) -> None:
    # The report of #93: this printed "✗ unexpected UnicodeDecodeError: …", with
    # no file name, and asked the operator to file an issue.
    path = tmp_path / "latin.toml"
    path.write_bytes('[microscope]\n# café\nname = "t"\n'.encode("cp1252"))

    result = runner.invoke(app, ["stage", "get", "-p", str(path)])

    assert result.exit_code == 1, result.output
    assert f"✗ {path}: line 2 is not UTF-8 text (" in result.output
    assert "Save the file as UTF-8" in result.output
    assert "unexpected" not in result.output


def test_missing_profile_exits_1_with_the_search_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["stage", "get", "-p", "nosuch"])

    assert result.exit_code == 1, result.output
    assert "No profile named 'nosuch'" in result.output
    assert str(Path.cwd() / "profiles") in result.output


def test_smc_profile_env_selects_the_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["stage", "get"], env={"SMC_PROFILE": "nosuch"})

    assert result.exit_code == 1, result.output
    assert "No profile named 'nosuch'" in result.output


# --- devices, doctor -----------------------------------------------------------


def _demo_role_lines() -> list[str]:
    with Microscope.open("demo") as microscope:
        return microscope.roles.describe()


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_devices_lists_each_device_with_the_roles_it_fills() -> None:
    result = runner.invoke(app, ["devices"])

    assert result.exit_code == 0, result.output
    out = result.output
    assert re.search(r"^XY\s+XYStage\s+DemoCamera/DXYStage\s+xy_stage$", out, re.M)
    assert re.search(r"^DHub\s+Hub\s+DemoCamera/DHub$", out, re.M)
    # A shutter candidate that is not assigned: it fills no role.
    assert re.search(
        r"^LED Shutter\s+Shutter\s+Utilities/State Device Shutter$", out, re.M
    ), out


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_devices_prints_every_role_line_with_its_source() -> None:
    expected = _demo_role_lines()

    result = runner.invoke(app, ["devices"])

    assert result.exit_code == 0, result.output
    # FM-36: "[core]" and "(also: LED Shutter)" survive the printing.
    assert any("[core]" in line for line in expected)
    assert any("(also: LED Shutter)" in line for line in expected)
    for line in expected:
        assert line in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_with_profile_prints_the_role_table() -> None:
    expected = _demo_role_lines()

    result = runner.invoke(app, ["doctor", "-p", "demo"])

    assert result.exit_code == 0, result.output
    assert "Profile demo" in result.output
    assert "loads and answers" in result.output
    for line in expected:
        assert line in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_on_the_demo_says_speed_and_tolerance_not_reported() -> None:
    # m2 §16 D8 (#838): the demo's drives have neither property, so doctor says so
    # for each, in the words of a device that lacks one, and still exits 0.
    result = runner.invoke(app, ["doctor", "-p", "demo"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "focus Z: Speed not reported, Tolerance not reported" in lines
    assert "xy stage XY: Speed not reported, Tolerance not reported" in lines


DEMO_SAMPLE_TOML = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
DEMO_ZEISS_TOML = Path(__file__).resolve().parents[1] / "profiles" / "demo-zeiss.toml"


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_names_the_sample_and_its_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(DEMO_SAMPLE_TOML.parent.parent)  # `-p demo-sample` is a name

    result = runner.invoke(app, ["doctor", "-p", "demo-sample"])

    assert result.exit_code == 0, result.output
    assert "Profile demo-sample" in result.output
    assert "Sample: a synthetic 96-well plate" in result.output
    assert "z = 0" in result.output
    assert "detector=blobs" in result.output
    # After the role table, which is the stand's: the demo's, and the demo
    # condenser that [sample] condenser loads (m2 §14.7).
    with Microscope.open("demo-sample") as microscope:
        roles = microscope.roles.describe()
    assert roles[-1].split() == ["condenser", "Condenser", "[heuristic]"]
    assert result.output.index(roles[-1]) < result.output.index("Sample:")
    # The default demo says nothing of a sample.
    plain = runner.invoke(app, ["doctor", "-p", "demo"])
    assert plain.exit_code == 0, plain.output
    assert "Sample:" not in plain.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_prints_the_sample_under_cp1252(tmp_path: Path) -> None:
    # A redirected Windows stream is cp1252 with strict errors: `µ` and `°` have a
    # byte there, and the line must reach the file whole (FM-20, FM-42).
    out = tmp_path / "doctor.txt"
    with out.open("wb") as handle:
        done = subprocess.run(
            [sys.executable, "-m", "smc.cli", "doctor", "-p", str(DEMO_SAMPLE_TOML)],
            stdout=handle,
            stderr=subprocess.PIPE,
            env={
                **os.environ,
                "PYTHONIOENCODING": "cp1252",
                "PYTHONUTF8": "0",
                "COLUMNS": "200",
            },
            check=False,
            timeout=120,
        )

    assert done.returncode == 0, done.stderr.decode("utf-8", errors="replace")
    text = out.read_bytes().decode("cp1252")
    assert "Sample: a synthetic 96-well plate, A1 at (-49500.0, 31500.0) µm" in text
    assert "turned 0°" in text


DEMO_SAMPLE_ROUGH_TOML = (
    Path(__file__).resolve().parents[1] / "profiles" / "demo-sample-rough.toml"
)


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_on_the_rough_stand_names_each_misbehaviour_and_its_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(DEMO_SAMPLE_ROUGH_TOML.parent.parent)  # `-p ...` is a name

    result = runner.invoke(app, ["doctor", "-p", "demo-sample-rough"])

    assert result.exit_code == 0, result.output
    assert "Profile demo-sample-rough" in result.output
    assert "Rough: FakeCore's copy of the demo devices (no adapter is loaded)" in (
        result.output
    )
    lines = result.output.splitlines()
    for entry in NIKON_TI2:
        line = next(ln for ln in lines if ln.startswith(f"  on   {entry.name}: "))
        # Not wrapped: its source is on the same line (FM-37).
        assert f"(measured: {entry.measured}" in line
    assert "  not faked yet: " in result.output
    # After the sample's lines: the plate is what it misbehaves on.
    assert result.output.index("Sample:") < result.output.index("Rough:")
    # The Ti2-E's stop refusal is declared (D5), and said as for the Ti2-E.
    assert "! the profile declares that this stand refuses stop() on" in result.output
    # The kind stand says nothing of it.
    kind = runner.invoke(app, ["doctor", "-p", "demo-sample"])
    assert kind.exit_code == 0, kind.output
    assert "Rough:" not in kind.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_on_the_rough_stand_says_the_new_entries_and_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # #1070: the three entries, the plate on the stage and the depth of field the catalogue set
    # in [sample], printed with `_say` so that the brackets of `[sample]` survive (FM-36).
    monkeypatch.chdir(DEMO_SAMPLE_ROUGH_TOML.parent.parent)  # `-p ...` is a name

    result = runner.invoke(app, ["doctor", "-p", "demo-sample-rough"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    for name in (
        "forty-sharp-near-plane",
        "offset-constant-per-plate",
        "lock-refused-once",
    ):
        line = next(ln for ln in lines if ln.startswith(f"  on   {name}: "))
        assert "(measured: " in line
        assert "assumed: " in line
    forty = next(ln for ln in lines if ln.startswith("  on   forty-sharp-near-plane"))
    assert "[sample] depth_of_field_um" in forty
    plate = next(
        ln for ln in lines if ln.startswith("  on   offset-constant-per-plate")
    )
    assert "plate 1 is on the stage: 2026-12-15 C3, shift -66 µm" in plate
    # The sample's own line says the depth of field the camera applies: the file has none, the
    # catalogue sets it, and doctor reads the facade's profile, which has it (D10).
    depth = next(ln for ln in lines if "the depth of field of an objective" in ln)
    assert "'Nikon 40X Plan Fluor ELWD' 3 µm" in depth
    assert result.output.index(depth) < result.output.index("Rough:")
    # What is not faked yet is said with the issues that measured it.
    assert "  not faked yet: " in result.output
    for issue in ("#988", "#926", "#1049"):
        assert issue in result.output
    # The kind stand has no such line.
    kind = runner.invoke(app, ["doctor", "-p", "demo-sample"])
    assert "the depth of field of an objective" not in kind.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_names_the_second_plate_and_leaves_the_depth_of_field_off_when_named_off(
    tmp_path: Path,
) -> None:
    text = DEMO_SAMPLE_ROUGH_TOML.read_text(encoding="utf-8")
    assert "\nplate = 1" in text
    assert "\noff = []" in text
    copy = tmp_path / "rough-plate-2-without-the-depth.toml"
    copy.write_text(
        text.replace("\nplate = 1", "\nplate = 2").replace(
            "\noff = []", '\noff = ["forty-sharp-near-plane"]'
        ),
        encoding="utf-8",
    )

    result = runner.invoke(app, ["doctor", "-p", str(copy)])

    assert result.exit_code == 0, result.output
    assert "plate 2 is on the stage: 2026-12-10 B3, shift +57 µm" in result.output
    assert "  off  forty-sharp-near-plane: named in [rough] off" in result.output
    assert "the depth of field of an objective" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_refuses_a_plate_beyond_the_catalogue_with_the_plates_listed(
    tmp_path: Path,
) -> None:
    text = DEMO_SAMPLE_ROUGH_TOML.read_text(encoding="utf-8")
    copy = tmp_path / "rough-plate-3.toml"
    copy.write_text(text.replace("\nplate = 1", "\nplate = 3"), encoding="utf-8")

    result = runner.invoke(app, ["doctor", "-p", str(copy)])

    assert result.exit_code != 0
    assert "[rough] plate is 3" in result.output
    assert "2026-12-10 B3" in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_says_off_for_a_misbehaviour_the_profile_names_in_rough_off(
    tmp_path: Path,
) -> None:
    # The case `[rough] off` exists for: walking one misbehaviour at a time. Doctor is where
    # the person checks which are on, so it must carry the profile's `off` through.
    text = DEMO_SAMPLE_ROUGH_TOML.read_text(encoding="utf-8")
    assert "\noff = []" in text
    copy = tmp_path / "rough-without-stop-refused.toml"
    copy.write_text(
        text.replace("\noff = []", '\noff = ["stop-refused"]'), encoding="utf-8"
    )

    result = runner.invoke(app, ["doctor", "-p", str(copy)])

    assert result.exit_code == 0, result.output
    assert "  off  stop-refused: named in [rough] off" in result.output
    assert "  on   stop-refused" not in result.output
    assert "  on   z-lands-off: " in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_prints_the_rough_stand_under_cp1252(tmp_path: Path) -> None:
    # `µ` has a byte in cp1252, and the lines of the catalogue carry it (FM-20, FM-42).
    out = tmp_path / "doctor.txt"
    with out.open("wb") as handle:
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "smc.cli",
                "doctor",
                "-p",
                str(DEMO_SAMPLE_ROUGH_TOML),
            ],
            stdout=handle,
            stderr=subprocess.PIPE,
            env={
                **os.environ,
                "PYTHONIOENCODING": "cp1252",
                "PYTHONUTF8": "0",
                "COLUMNS": "200",
            },
            check=False,
            timeout=120,
        )

    assert done.returncode == 0, done.stderr.decode("utf-8", errors="replace")
    text = out.read_bytes().decode("cp1252")
    assert "  on   z-lands-off: one Z move in 8 ends with two reads 8.0 µm off" in text


@pytest.mark.demo
def test_doctor_names_the_replay_and_its_limits(
    replay_profile: Path, replay_set: Path
) -> None:
    result = runner.invoke(app, ["doctor", "-p", str(replay_profile)])

    assert result.exit_code == 0, result.output
    assert "Profile replay-demo" in result.output
    # The runs as the profile types them (never resolved, FM-50), the objective's
    # frames, wells and pixel size, and what the frames are not.
    assert f"Replay: 9 recorded frames from {replay_set.as_posix()}" in result.output
    assert (
        "'Nikon 10X S Fluor': 9 frames of E7, 1.0000 µm per pixel, 512 x 512"
        in result.output
    )
    assert "frames are recorded, not imaged" in result.output
    assert (
        "within 1 µm of a recorded position the frame is as recorded" in result.output
    )
    assert "Z is the recording's minus 0.00 µm" in result.output
    assert "blurred (assumed)" in result.output
    # After the role table, and nothing of a sample.
    with Microscope.open(replay_profile) as microscope:
        roles = microscope.roles.describe()
    assert result.output.index(roles[-1]) < result.output.index("Replay:")
    assert "Sample:" not in result.output
    # The default demo says nothing of a replay.
    plain = runner.invoke(app, ["doctor", "-p", "demo"])
    assert plain.exit_code == 0, plain.output
    assert "Replay:" not in plain.output


@pytest.mark.demo
def test_doctor_prints_a_run_with_brackets_as_typed_and_not_as_markup(
    replay_profile: Path, replay_set: Path, tmp_path: Path
) -> None:
    # FM-36: a folder named `[draft]` is not a style tag; the line is printed whole.
    folder = tmp_path / "[draft]"
    shutil.copytree(replay_set.parent, folder)
    typed = (folder / "run.json").as_posix()
    text = replay_profile.read_text(encoding="utf-8")
    bracketed = re.sub(
        r"^runs = .*$", lambda _: f'runs = ["{typed}"]', text, flags=re.M
    )
    assert bracketed != text
    profile = tmp_path / "bracketed.toml"
    profile.write_text(bracketed, encoding="utf-8")

    result = runner.invoke(app, ["doctor", "-p", str(profile)])

    assert result.exit_code == 0, result.output
    assert f"Replay: 9 recorded frames from {typed}" in result.output


@pytest.mark.demo
def test_doctor_prints_the_replay_under_cp1252(
    replay_profile: Path, tmp_path: Path
) -> None:
    # A redirected Windows stream is cp1252 with strict errors: `µ` has a byte
    # there, and the lines must reach the file whole (FM-20, FM-42).
    out = tmp_path / "doctor.txt"
    with out.open("wb") as handle:
        done = subprocess.run(
            [sys.executable, "-m", "smc.cli", "doctor", "-p", str(replay_profile)],
            stdout=handle,
            stderr=subprocess.PIPE,
            env={
                **os.environ,
                "PYTHONIOENCODING": "cp1252",
                "PYTHONUTF8": "0",
                "COLUMNS": "200",
            },
            check=False,
            timeout=120,
        )

    assert done.returncode == 0, done.stderr.decode("utf-8", errors="replace")
    text = out.read_bytes().decode("cp1252")
    assert "1.0000 µm per pixel, 512 x 512" in text
    assert "Z is the recording's minus 0.00 µm" in text


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_snap_on_demo_sample_writes_the_plate_not_the_demo_camera(
    tmp_path: Path,
) -> None:
    sample_frame, demo_frame = tmp_path / "sample.tif", tmp_path / "demo.tif"

    on_sample = runner.invoke(
        app, ["snap", "-p", str(DEMO_SAMPLE_TOML), "--out", str(sample_frame)]
    )
    on_demo = runner.invoke(app, ["snap", "-p", "demo", "--out", str(demo_frame)])

    assert on_sample.exit_code == 0, on_sample.output
    assert on_demo.exit_code == 0, on_demo.output
    # The stage is at the origin: plastic (800) on the sample, and the demo
    # camera's noise (3276 at 10 ms) where it ignores the stage.
    assert float(tifffile.imread(sample_frame).mean()) < 1500
    assert float(tifffile.imread(demo_frame).mean()) > 2500
    with tifffile.TiffFile(sample_frame) as tif:
        assert tif.shaped_metadata[0]["profile"] == "demo-sample"


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_prints_the_role_warnings(noxy_profile: Path) -> None:
    result = runner.invoke(app, ["doctor", "-p", str(noxy_profile)])

    assert result.exit_code == 0, result.output
    assert "! xy_stage: the configuration names 'XY'" in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_fails_when_a_read_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    # describe() shows the failed read as "XY ?"; a session script that
    # gates on doctor (#16) must not go on to drive that stage.
    def timed_out(self: MMXYStage) -> XY:
        raise RuntimeError("Serial port timed out")

    monkeypatch.setattr(MMXYStage, "position_um", timed_out)

    result = runner.invoke(app, ["doctor", "-p", "demo"])

    assert result.exit_code == 1, result.output
    assert "XY ?" in result.output
    assert "✗ xy: RuntimeError: Serial port timed out" in result.output
    assert "loads and answers" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
@pytest.mark.parametrize("failing_read", [1, 2])
def test_doctor_judges_the_snapshot_it_prints(
    failing_read: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A flaky serial line fails one read and answers the next. Read twice,
    # the line could show "XY ?" beside the ✓ and exit 0.
    real = MMXYStage.position_um
    reads: list[int] = []

    def flaky(self: MMXYStage) -> XY:
        reads.append(1)
        if len(reads) == failing_read:
            raise RuntimeError("Serial port timed out")
        return real(self)

    monkeypatch.setattr(MMXYStage, "position_um", flaky)

    result = runner.invoke(app, ["doctor", "-p", "demo"])

    failed = result.exit_code == 1
    assert result.exit_code in (0, 1), result.output
    assert ("XY ?" in result.output) == failed, result.output
    assert ("✗ xy: RuntimeError" in result.output) == failed, result.output
    assert ("loads and answers" in result.output) != failed, result.output


_SNAPSHOTS = {
    "readings": MicroscopeState(
        xy=XY(1234.5, -56.25), z_um=12.5, exposure_ms=25.0, shutter_open=False
    ),
    # The autofocus part, in each of its states (m2 §3.11).
    "autofocus-off": MicroscopeState(
        autofocus_engaged=False, autofocus_locked=False, autofocus_offset_native=0.0
    ),
    "autofocus-locked": MicroscopeState(
        autofocus_engaged=True, autofocus_locked=True, autofocus_offset_native=0.0
    ),
    "autofocus-searching": MicroscopeState(
        autofocus_engaged=True, autofocus_locked=False, autofocus_offset_native=0.0
    ),
    "autofocus-unreadable-lock": MicroscopeState(
        autofocus_engaged=True, errors=["autofocus: HardwareError: d"]
    ),
    "failed-reads": MicroscopeState(
        errors=["xy: RuntimeError: a", "z: RuntimeError: b", "shutter: OSError: c"]
    ),
    "moving-halted": MicroscopeState(
        xy=XY(0.0, 0.0),
        z_um=0.0,
        exposure_ms=10.0,
        shutter_open=True,
        moving=("XY", "Z"),
        halted=True,
    ),
}


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
@pytest.mark.parametrize("snapshot", sorted(_SNAPSHOTS))
@pytest.mark.parametrize("stand", ["demo", "noxy"])
def test_doctor_prints_the_status_line_of_describe(
    stand: str, snapshot: str, noxy_profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # doctor builds the line from the snapshot it judges; it must stay the
    # line Microscope.describe() prints for that snapshot, a missing stage
    # left out included. Both get the same one: the demo's shutter reads
    # open or closed from one open to the next.
    state = _SNAPSHOTS[snapshot]
    monkeypatch.setattr(Microscope, "state", lambda self: state)
    profile = "demo" if stand == "demo" else str(noxy_profile)
    with Microscope.open(profile) as microscope:
        expected = microscope.describe()

    result = runner.invoke(app, ["doctor", "-p", profile])

    assert result.exit_code == (1 if state.errors else 0), result.output
    assert re.search(f"^{re.escape(expected)}$", result.output, re.M), result.output
    assert expected.startswith("XY") == (stand == "demo")
    # Both stands have the demo's autofocus: the line names its state.
    shown = {
        "autofocus-off": "autofocus off",
        "autofocus-locked": "autofocus locked",
        "autofocus-searching": "autofocus on, not locked",
        "autofocus-unreadable-lock": "autofocus ?",
    }
    if snapshot in shown:
        assert f"| {shown[snapshot]}" in expected


# --- stage, z ------------------------------------------------------------------

_XY_LINE = re.compile(r"^XY \((-?\d+\.\d\d), (-?\d+\.\d\d)\) µm$", re.M)
_Z_LINE = re.compile(r"^Z (-?\d+\.\d\d) µm$", re.M)


def _xy_printed(output: str) -> tuple[float, float]:
    match = _XY_LINE.search(output)
    assert match, output
    return float(match[1]), float(match[2])


def _z_printed(output: str) -> float:
    match = _Z_LINE.search(output)
    assert match, output
    return float(match[1])


def test_a_misspelt_dry_run_flag_exits_2_before_opening_the_stand(
    no_stand: None,
) -> None:
    result = runner.invoke(app, ["stage", "move", "100", "0", "--dryrun"])

    assert result.exit_code == 2, result.output


def test_stage_z_and_snap_help_name_their_units() -> None:
    for args, unit in [
        (["stage", "--help"], "µm"),
        (["stage", "jog", "--help"], "µm"),
        (["z", "--help"], "µm"),
        (["snap", "--help"], "ms"),
    ]:
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        assert unit in result.output, args


#: Typer forces colour when GITHUB_ACTIONS is set, and rich then styles an
#: option name in pieces (``-`` and ``-force``): the plain text is what a
#: help test can compare, in CI and in a terminal alike.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def test_z_jog_help_documents_the_force_option() -> None:
    result = runner.invoke(app, ["z", "jog", "--help"])

    assert result.exit_code == 0, result.output
    plain = _ANSI.sub("", result.output)
    # One row of the options table carries the flag and its own help text. The
    # command's docstring also says "--force", so the flag alone, or the help
    # text alone, would pass without the option being declared.
    help_text = "Move further than the profile's safety.max_z_jog_um allows."
    rows = [
        row
        for row in plain.splitlines()
        if re.search(r"--force\s", row) and help_text in row
    ]
    assert rows, plain


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_stage_get_prints_the_position_in_um() -> None:
    result = runner.invoke(app, ["stage", "get"])

    assert result.exit_code == 0, result.output
    # The demo reads -0.0 at the origin; the line shows 0.00.
    assert "XY (0.00, 0.00) µm" in result.output.splitlines()


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_stage_move_prints_the_readback_at_the_target() -> None:
    result = runner.invoke(app, ["stage", "move", "1234.5", "-56.25"])

    assert result.exit_code == 0, result.output
    x, y = _xy_printed(result.output)
    assert abs(x - 1234.5) < 0.5
    assert abs(y + 56.25) < 0.5


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_stage_jog_takes_negative_distances() -> None:
    result = runner.invoke(app, ["stage", "jog", "-100", "-50"])

    assert result.exit_code == 0, result.output
    x, y = _xy_printed(result.output)
    assert abs(x + 100) < 0.5
    assert abs(y + 50) < 0.5


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_stage_jog_above_the_limit_exits_2_and_names_the_force_flag() -> None:
    result = runner.invoke(app, ["stage", "jog", "6000", "0"])

    assert result.exit_code == 2, result.output
    assert (
        "✗ jog (6000.0, 0.0) µm exceeds the jog limit of 5000.0 µm — re-run with "
        "--force if the distance is intended"
    ) in result.output.splitlines()
    assert "force=True" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_stage_jog_with_force_passes_the_guard() -> None:
    result = runner.invoke(app, ["stage", "jog", "6000", "0", "--force"])

    assert result.exit_code == 0, result.output
    x, y = _xy_printed(result.output)
    assert abs(x - 6000) < 0.5
    assert abs(y) < 0.5


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_stage_jog_dry_run_prints_the_target_and_leaves_the_stage() -> None:
    result = runner.invoke(app, ["stage", "jog", "100", "0", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert (
        "[dry-run] would move to XY (100.00, 0.00) µm; the stage is at "
        "XY (0.00, 0.00) µm"
    ) in result.output.splitlines()


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_a_non_finite_target_exits_2() -> None:
    result = runner.invoke(app, ["stage", "move", "nan", "0"])

    assert result.exit_code == 2, result.output
    assert "is not a finite position" in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_z_move_and_jog_print_the_readback() -> None:
    moved = runner.invoke(app, ["z", "move", "12.5"])
    jogged = runner.invoke(app, ["z", "jog", "-2.5"])

    assert moved.exit_code == 0, moved.output
    assert "Z 12.50 µm" in moved.output.splitlines()
    assert jogged.exit_code == 0, jogged.output
    assert abs(_z_printed(jogged.output) + 2.5) < 0.5


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_z_move_outside_the_soft_limits_exits_2_without_a_force_hint() -> None:
    result = runner.invoke(app, ["z", "move", "5000"])

    assert result.exit_code == 2, result.output
    assert "outside the soft limits [-1000.0, 1000.0] µm" in result.output
    assert "--force" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
@pytest.mark.parametrize("distance", ["150", "-150"])
def test_z_jog_above_the_limit_exits_2_and_names_the_force_flag(distance: str) -> None:
    result = runner.invoke(app, ["z", "jog", distance])

    assert result.exit_code == 2, result.output
    assert (
        f"✗ Z jog {float(distance)} µm exceeds the Z jog limit of 100.0 µm — "
        "re-run with --force if the distance is intended"
    ) in result.output.splitlines()
    assert "force=True" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_z_jog_with_force_passes_the_guard() -> None:
    result = runner.invoke(app, ["z", "jog", "150", "--force"])

    assert result.exit_code == 0, result.output
    assert abs(_z_printed(result.output) - 150) < 0.5


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_a_forced_z_jog_still_obeys_the_soft_limits() -> None:
    result = runner.invoke(app, ["z", "jog", "5000", "--force"])

    assert result.exit_code == 2, result.output
    assert "outside the soft limits [-1000.0, 1000.0] µm" in result.output
    # The soft limit cannot be forced, so the line must not suggest it.
    assert "--force" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_z_jog_refusal_says_when_the_limit_is_assumed(tmp_path: Path) -> None:
    # FM-36: "[safety]" is bracketed text that rich would read as markup and drop.
    path = tmp_path / "nokey.toml"
    path.write_text('[microscope]\nname = "nokey"\n', encoding="utf-8")

    result = runner.invoke(app, ["z", "jog", "150", "-p", str(path)])

    assert result.exit_code == 2, result.output
    assert (
        "✗ Z jog 150.0 µm exceeds the Z jog limit of 100.0 µm (assumed: the "
        "profile sets no [safety] max_z_jog_um) — re-run with --force if the "
        "distance is intended"
    ) in result.output.splitlines()


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_z_jog_dry_run_refuses_an_oversized_jog() -> None:
    result = runner.invoke(app, ["z", "jog", "150", "--dry-run"])

    assert result.exit_code == 2, result.output
    assert "exceeds the Z jog limit of 100.0 µm" in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_z_jog_dry_run_leaves_the_drive() -> None:
    result = runner.invoke(app, ["z", "jog", "5", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert (
        "[dry-run] would move to Z 5.00 µm; the drive is at Z 0.00 µm"
        in result.output.splitlines()
    )


# --- errors and the release of the stand ---------------------------------------


@pytest.fixture
def close_calls(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count ``Microscope.close`` calls; the real close still runs."""
    calls: list[int] = []
    real_close = Microscope.close

    def counting_close(self: Microscope) -> None:
        calls.append(1)
        real_close(self)

    monkeypatch.setattr(Microscope, "close", counting_close)
    return calls


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_a_missing_role_exits_1_and_points_at_roles_assign(noxy_profile: Path) -> None:
    result = runner.invoke(app, ["stage", "get", "-p", str(noxy_profile)])

    assert result.exit_code == 1, result.output
    assert "XYStage needs the 'xy_stage' role" in result.output
    assert "[roles.assign]" in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_the_stand_is_released_after_a_refusal(close_calls: list[int]) -> None:
    result = runner.invoke(app, ["stage", "jog", "6000", "0"])

    assert result.exit_code == 2, result.output
    assert len(close_calls) == 1


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_ctrl_c_during_a_move_exits_130_and_releases_the_stand(
    monkeypatch: pytest.MonkeyPatch, close_calls: list[int]
) -> None:
    def interrupted(self: MMXYStage, x_um: float, y_um: float) -> XY:
        raise KeyboardInterrupt

    monkeypatch.setattr(MMXYStage, "move_to_um", interrupted)

    result = runner.invoke(app, ["stage", "move", "10", "0"])

    assert result.exit_code == 130, result.output
    # The move is patched out, so nothing was sent and no stop was given up on.
    assert "✗ interrupted — no move was under way" in result.output
    assert len(close_calls) == 1
    assert "Traceback" not in result.output
    assert "Aborted" not in result.output


# --- a stand whose stages refuse stop() (m2 §11.6) ----------------------------

_READ = "read the position (smc stage get, smc z get) before the next move"
_LET_IT_FINISH = f"let it finish or stop it with the stand's own controls, then {_READ}"


@pytest.mark.parametrize(
    ("notes", "line"),
    [
        pytest.param((), f"interrupted — no move was under way; {_READ}", id="none"),
        pytest.param(
            (StopNote("xy_stage XY", StopOutcome.accepted),),
            f"interrupted — xy_stage XY was stopped; {_READ}",
            id="accepted",
        ),
        pytest.param(
            (StopNote("xy_stage XYStage", StopOutcome.refused),),
            "interrupted — xy_stage XYStage refuses a stop on this stand ([safety] "
            f"stop_refused_by), so it runs to its target; {_LET_IT_FINISH}",
            id="declared-refusal",
        ),
        pytest.param(
            (StopNote("xy_stage XY", StopOutcome.failed),),
            "interrupted — the stop of xy_stage XY failed, so it may still be moving; "
            f"{_LET_IT_FINISH}",
            id="failed",
        ),
        pytest.param(
            (StopNote("Dichroic", StopOutcome.impossible),),
            "interrupted — Dichroic cannot be stopped from smc, so it may still be "
            f"moving; {_LET_IT_FINISH}",
            id="impossible",
        ),
        pytest.param(
            (
                StopNote("z Z", StopOutcome.accepted),
                StopNote("xy_stage XY", StopOutcome.interrupted),
            ),
            "interrupted — z Z was stopped; the stop of xy_stage XY was cut by a "
            f"Ctrl-C, so it may still be moving; {_LET_IT_FINISH}",
            id="interrupted",
        ),
        pytest.param(
            (StopNote("xy_stage XY", StopOutcome.still_moving),),
            "interrupted — xy_stage XY was still tracked as moving when the stand "
            "was released; close()'s log line says what its stop did; "
            f"{_LET_IT_FINISH}",
            id="still-moving",
        ),
        pytest.param(
            (
                StopNote("xy_stage XYStage", StopOutcome.refused),
                StopNote("xy_stage XYStage", StopOutcome.rest_not_sent),
            ),
            "interrupted — xy_stage XYStage refuses a stop on this stand ([safety] "
            "stop_refused_by), so it runs to the end of its current segment; the "
            "rest of xy_stage XYStage's move was not sent: the profile cuts it into "
            f"segments; {_LET_IT_FINISH}",
            id="refused-then-rest-not-sent",
        ),
        pytest.param(
            (StopNote("xy_stage XYStage", StopOutcome.rest_not_sent),),
            "interrupted — the rest of xy_stage XYStage's move was not sent: the "
            f"profile cuts it into segments; {_READ}",
            id="rest-not-sent",
        ),
        pytest.param(
            (
                StopNote("z ZDrive", StopOutcome.refused),
                StopNote("xy_stage XYStage", StopOutcome.rest_not_sent),
            ),
            "interrupted — z ZDrive refuses a stop on this stand ([safety] "
            "stop_refused_by), so it runs to its target; the rest of xy_stage "
            "XYStage's move was not sent: the profile cuts it into segments; "
            f"{_LET_IT_FINISH}",
            id="another-motion-is-not-cut",
        ),
    ],
)
def test_the_ctrl_c_line_says_what_the_stop_did(
    notes: tuple[StopNote, ...], line: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # #206: it said "any move under way was stopped" whatever the stop did.
    interrupt = KeyboardInterrupt()
    for note in notes:
        note_stop(interrupt, note)
    assert cli._report(interrupt, "") == 130
    assert capsys.readouterr().out.splitlines() == [f"✗ {line}"]


def test_every_stop_outcome_has_its_own_ctrl_c_clause() -> None:
    # A member with no branch of its own used to fall into the last one's text:
    # `interrupted` said "second Ctrl-C" for whatever came after it.
    clauses = {
        outcome: cli._note_clause(StopNote("xy_stage XY", outcome))
        for outcome in StopOutcome
    }
    assert len(set(clauses.values())) == len(StopOutcome), clauses
    cut = clauses[StopOutcome.interrupted]
    assert [o for o, text in clauses.items() if text == cut] == [
        StopOutcome.interrupted
    ]
    assert all("second" not in text for text in clauses.values()), clauses


def test_smc_run_help_says_ctrl_c_sends_a_stop() -> None:
    # A stand may refuse the stop and let a sent move run to its target, so
    # "stops any move" promised what the Ti2-E cannot do (m2 §11.11 E8, #224).
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0, result.output
    # Plain text (typer forces colour on CI, FM-72), joined: the help wraps lines.
    help_text = " ".join(_ANSI.sub("", result.output).split())
    assert "Ctrl-C sends a stop to any move under way" in help_text
    assert "a stand that refuses stop() lets a sent move run to its target" in help_text
    assert "Ctrl-C stops any move" not in help_text


def _declaring(tmp_path: Path, roles: str, name: str = "declared") -> Path:
    """The demo devices, with ``[safety] stop_refused_by = <roles>``."""
    path = tmp_path / f"{name}.toml"
    path.write_text(
        f'[microscope]\nname = "declared"\n\n[safety]\nstop_refused_by = {roles}\n',
        encoding="utf-8",
    )
    return path


_XY_DECLARED_LINE = (
    "! the profile declares that this stand refuses stop() on xy_stage ([safety] "
    "stop_refused_by): once sent, a move runs to its target, and Ctrl-C ends smc, "
    "not the move"
)


def test_say_stop_refused_reads_the_profile_section_and_filters_by_roles(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # One decision in one place (#305): the commands that hold a stand pass
    # `microscope.profile.safety`, `smc ui` the section of the profile it has loaded.
    demo = Profile.demo().safety
    cli._say_stop_refused(demo)
    assert capsys.readouterr().out == ""
    declared = demo.model_copy(update={"stop_refused_by": (Role.xy_stage, Role.focus)})
    cli._say_stop_refused(declared)
    assert capsys.readouterr().out.splitlines() == [
        "! the profile declares that this stand refuses stop() on xy_stage and "
        "focus ([safety] stop_refused_by): once sent, a move runs to its target, "
        "and Ctrl-C ends smc, not the move"
    ]
    # `roles` narrows what is named to what the profile declares of them.
    cli._say_stop_refused(declared, [Role.focus, Role.autofocus])
    assert capsys.readouterr().out.splitlines() == [
        "! the profile declares that this stand refuses stop() on focus "
        "([safety] stop_refused_by): once sent, a move runs to its target, and "
        "Ctrl-C ends smc, not the move"
    ]
    cli._say_stop_refused(declared, [Role.autofocus])
    assert capsys.readouterr().out == ""
    # A role the move touches but the profile does not declare is not named.
    only_xy = demo.model_copy(update={"stop_refused_by": (Role.xy_stage,)})
    cli._say_stop_refused(only_xy, [Role.xy_stage, Role.focus])
    assert capsys.readouterr().out.splitlines() == [_XY_DECLARED_LINE]
    # The keys of m2 §11.12 are read from the same section.
    cut = declared.model_copy(update={"max_segment_um": 5000.0})
    cli._say_stop_refused(cut, [Role.xy_stage])
    assert capsys.readouterr().out.splitlines() == [
        f"{_XY_DECLARED_LINE}; but an xy_stage move is sent in segments of at most "
        "5000 µm ([safety] max_segment_um), so Ctrl-C ends it at the end of the "
        "current segment"
    ]
    z_cut = cut.model_copy(update={"max_z_segment_um": 100.0})
    cli._say_stop_refused(z_cut, [Role.focus])
    assert capsys.readouterr().out.splitlines() == [
        "! the profile declares that this stand refuses stop() on focus ([safety] "
        "stop_refused_by): once sent, a move runs to its target, and Ctrl-C ends "
        "smc, not the move; but a focus move is sent in segments of at most 100 µm "
        "([safety] max_z_segment_um), so Ctrl-C ends it at the end of the current "
        "segment"
    ]


def test_the_stop_refused_line_names_the_segments_of_each_role_with_a_key() -> None:
    # m2 §11.12 D5: one clause per named role whose key is set, in role order.
    line = cli._stop_refused_line(
        [Role.focus, Role.xy_stage, Role.autofocus_offset],
        {Role.xy_stage: 5000.0, Role.focus: 100.0},
    )
    assert line == (
        "! the profile declares that this stand refuses stop() on xy_stage, focus "
        "and autofocus_offset ([safety] stop_refused_by): once sent, a move runs to "
        "its target, and Ctrl-C ends smc, not the move; but an xy_stage move is sent "
        "in segments of at most 5000 µm ([safety] max_segment_um), so Ctrl-C ends it "
        "at the end of the current segment; but a focus move is sent in segments of "
        "at most 100 µm ([safety] max_z_segment_um), so Ctrl-C ends it at the end of "
        "the current segment"
    )
    # A role not named gets no clause, even with its key set.
    assert cli._stop_refused_line([Role.focus], {Role.xy_stage: 5000.0}) == (
        "! the profile declares that this stand refuses stop() on focus ([safety] "
        "stop_refused_by): once sent, a move runs to its target, and Ctrl-C ends smc, "
        "not the move"
    )
    # Without a key, the line is §11.6's.
    assert cli._stop_refused_line([Role.xy_stage]) == _XY_DECLARED_LINE
    assert cli._stop_refused_line([], {Role.xy_stage: 5000.0}) is None


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_a_move_on_a_declared_axis_prints_that_ctrl_c_will_not_stop_it(
    tmp_path: Path,
) -> None:
    # Both axes declared: an XY move names the XY stage only.
    both = str(_declaring(tmp_path, '["xy_stage", "focus"]', "both"))
    for args in (["stage", "move", "10", "0"], ["stage", "jog", "5", "0"]):
        result = runner.invoke(app, [*args, "-p", both])
        assert result.exit_code == 0, result.output
        lines = result.output.splitlines()
        # Once, before the position the move landed at.
        assert lines.count(_XY_DECLARED_LINE) == 1, result.output
        assert lines.index(_XY_DECLARED_LINE) < len(lines) - 1
        assert lines[-1].startswith("XY (")
        assert "focus" not in result.output
    # Z is not declared on this stand: its moves say nothing.
    xy_only = str(_declaring(tmp_path, '["xy_stage"]', "xy-only"))
    result = runner.invoke(app, ["z", "jog", "1", "-p", xy_only])
    assert result.exit_code == 0, result.output
    assert "! the profile declares" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
@pytest.mark.parametrize(
    ("args", "role"),
    [
        (["stage", "move", "10", "0"], "xy_stage"),
        (["stage", "jog", "5", "0"], "xy_stage"),
        (["z", "move", "1"], "focus"),
        (["z", "jog", "1"], "focus"),
    ],
)
def test_the_stop_line_is_printed_before_the_move_is_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], role: str
) -> None:
    # A Ctrl-C during the move is when the operator needs the line: printed
    # after the move, it would never show (m2 §11.6).
    def interrupted(*_: object, **__: object) -> object:
        raise KeyboardInterrupt

    for stage in (MMXYStage, MMZStage):
        for name in ("move_to_um", "move_by_um"):
            monkeypatch.setattr(stage, name, interrupted)
    profile = str(_declaring(tmp_path, f'["{role}"]'))
    result = runner.invoke(app, [*args, "-p", profile])
    assert result.exit_code == 130, result.output
    assert (
        f"! the profile declares that this stand refuses stop() on {role} ([safety] "
        "stop_refused_by): once sent, a move runs to its target, and Ctrl-C ends "
        "smc, not the move"
    ) in result.output.splitlines()


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_a_z_move_on_a_declared_drive_prints_the_line(tmp_path: Path) -> None:
    profile = str(_declaring(tmp_path, '["focus"]'))
    result = runner.invoke(app, ["z", "move", "1", "-p", profile])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    line = (
        "! the profile declares that this stand refuses stop() on focus ([safety] "
        "stop_refused_by): once sent, a move runs to its target, and Ctrl-C ends "
        "smc, not the move"
    )
    assert lines.count(line) == 1, result.output
    assert lines.index(line) < len(lines) - 1
    assert lines[-1].startswith("Z ")


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_a_dry_run_move_on_a_declared_axis_prints_no_stop_line(
    tmp_path: Path,
) -> None:
    # Nothing is sent in dry-run, so there is nothing to warn about.
    profile = str(_declaring(tmp_path, '["xy_stage", "focus"]'))
    for args in (["stage", "jog", "5", "0"], ["z", "jog", "1"]):
        result = runner.invoke(app, [*args, "--dry-run", "-p", profile])
        assert result.exit_code == 0, result.output
        assert "! the profile declares" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_names_the_declared_stop_refusals(tmp_path: Path) -> None:
    # The order of the key's values does not matter; the line's is fixed.
    profile = _declaring(tmp_path, '["autofocus_offset", "focus", "xy_stage"]')
    result = runner.invoke(app, ["doctor", "-p", str(profile)])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    line = (
        "! the profile declares that this stand refuses stop() on xy_stage, focus "
        "and autofocus_offset ([safety] stop_refused_by): once sent, a move runs to "
        "its target, and Ctrl-C ends smc, not the move"
    )
    assert line in lines
    # After the role table.
    assert lines.index("Roles") < lines.index(line)


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_on_a_stand_that_declares_nothing_prints_no_stop_line() -> None:
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "! the profile declares" not in result.output


@pytest.fixture
def broken_position(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: MMXYStage) -> XY:
        raise ValueError("boom")

    monkeypatch.setattr(MMXYStage, "position_um", boom)


@pytest.mark.demo
@pytest.mark.usefixtures("demo", "broken_position")
def test_an_unexpected_error_is_one_line_that_points_at_debug() -> None:
    result = runner.invoke(app, ["stage", "get"])

    assert result.exit_code == 1, result.output
    assert "unexpected ValueError: boom" in result.output
    assert "smc --debug" in result.output
    assert "Traceback" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo", "broken_position")
def test_debug_lets_the_traceback_through() -> None:
    result = runner.invoke(app, ["--debug", "stage", "get"])

    assert isinstance(result.exception, ValueError), result.output


class _FaultyCore:
    """The demo core, except that reading the X position raises, as a dead serial line does."""

    def __init__(self, core: object) -> None:
        self._core = core

    def __getattr__(self, name: str) -> object:
        return getattr(self._core, name)

    def getXPosition(self, label: str | None = None) -> float:  # noqa: N802 - MMCore's name
        raise RuntimeError("[COM3] Serial port timed out")


@pytest.fixture
def faulty_core(monkeypatch: pytest.MonkeyPatch) -> None:
    # The fault is raised by the *core*: patching MMXYStage.position_um, as
    # broken_position does, would skip the layer this test is about (FM-79).
    real_open_core = microscope_mod.open_core

    def wrapped(config: object = None, **kwargs: object) -> _FaultyCore:
        return _FaultyCore(real_open_core(config, **kwargs))  # type: ignore[arg-type]

    monkeypatch.setattr(microscope_mod, "open_core", wrapped)


@pytest.mark.demo
@pytest.mark.usefixtures("demo", "faulty_core")
def test_a_device_fault_exits_1_naming_the_role_and_the_call() -> None:
    result = runner.invoke(app, ["stage", "get"])

    assert result.exit_code == 1, result.output
    # The bracket proves the message is printed as text, not as rich markup (FM-36).
    assert (
        "✗ xy_stage: getXPosition('XY') failed ([COM3] Serial port timed out); "
        "check the device: power, cable, another program holding it"
    ) in result.output
    assert "unexpected" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo", "faulty_core")
def test_debug_shows_the_device_fault_chained_from_the_core_error() -> None:
    result = runner.invoke(app, ["--debug", "stage", "get"])

    assert type(result.exception) is HardwareError, result.output
    assert type(result.exception.__cause__) is RuntimeError


@pytest.mark.demo
@pytest.mark.usefixtures("demo", "faulty_core")
def test_doctor_prints_the_translated_fault_it_read() -> None:
    result = runner.invoke(app, ["doctor", "-p", "demo"])

    assert result.exit_code == 1, result.output
    # Nothing else pinned this line: the profile path already reports a device
    # fault, and a later change to the proxy must not turn it into "unexpected".
    assert any(
        line.startswith(
            "✗ xy: HardwareError: xy_stage: getXPosition('XY') failed "
            "([COM3] Serial port timed out)"
        )
        for line in result.output.splitlines()
    ), result.output
    assert "unexpected" not in result.output


class _TurretBetweenPositionsCore:
    """The demo core, except that the turret answers as the Ti2-E's did, unseated (#406)."""

    def __init__(self, core: object) -> None:
        self._core = core

    def __getattr__(self, name: str) -> object:
        return getattr(self._core, name)

    def getStateLabel(self, label: str) -> str:  # noqa: N802 - MMCore's name
        if label == "Objective":
            raise RuntimeError("Cannot get current position label")
        return str(self._core.getStateLabel(label))  # type: ignore[attr-defined]


@pytest.fixture
def turret_between_positions(monkeypatch: pytest.MonkeyPatch) -> None:
    # The core raises, as on the stand: the translator is the layer under test.
    real_open_core = microscope_mod.open_core

    def wrapped(config: object = None, **kwargs: object) -> _TurretBetweenPositionsCore:
        return _TurretBetweenPositionsCore(real_open_core(config, **kwargs))  # type: ignore[arg-type]

    monkeypatch.setattr(microscope_mod, "open_core", wrapped)


#: What the operator reads for a turret between positions, after ``✗ ``.
_TURRET_BETWEEN_POSITIONS = (
    "objective_turret: getStateLabel('Objective') failed (Cannot get current "
    "position label); the turret is likely between two positions: seat an "
    "objective from the stand (if it is seated, check the device: power, cable, "
    "another program holding it). Seating it may finish an interrupted turn and "
    "raise Z by itself to its height before that turn: check the clearance under "
    "the objective, or take the plate off, first"
)


@pytest.mark.demo
@pytest.mark.usefixtures("demo", "turret_between_positions")
def test_doctor_names_a_turret_between_positions() -> None:
    result = runner.invoke(app, ["doctor", "-p", "demo"])

    assert result.exit_code == 1, result.output
    # Session 3 (#406): the 10x unseated read as "power, cable" in the doctor.
    assert f"✗ objective: HardwareError: {_TURRET_BETWEEN_POSITIONS}" in " ".join(
        result.output.split()
    ), result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo", "turret_between_positions")
def test_objective_get_names_a_turret_between_positions() -> None:
    result = runner.invoke(app, ["objective", "get"])

    assert result.exit_code == 1, result.output
    assert f"✗ {_TURRET_BETWEEN_POSITIONS}" in " ".join(result.output.split()), (
        result.output
    )
    assert "unexpected" not in result.output


# --- doctor --config -------------------------------------------------------------


#: Printed by the fake when the core is released, so that the output shows
#: whether the stand was let go before or after the ``✗`` line.
_UNLOADED = "-- unloadAllDevices --"

#: What the demo's configuration answers for each row of the role table.
_DEMO_CORE_ROLES = {
    "camera": "Camera",
    "xy stage": "XY",
    "focus": "Z",
    "autofocus": "Autofocus",
    "shutter": "White Light Shutter",
}


class _FailingCore:
    """The demo core, except that the named calls raise; it counts calls and releases.

    ``doctor --config`` has no profile, so what fails is chosen per MMCore call:
    ``getXYPosition`` is the serial read of a dead line, ``getFocusDevice``
    stands for a bug that is not a device fault. ``calls`` is how a test sees
    that one read decided both the table and the verdict (FM-39).
    """

    def __init__(self, core: object, fails: dict[str, Exception]) -> None:
        self._core = core
        self._fails = fails
        self.calls: Counter[str] = Counter()
        self.unloads = 0

    def __getattr__(self, name: str) -> object:
        attr = getattr(self._core, name)
        if not callable(attr):
            return attr

        def call(*args: object, **kwargs: object) -> object:
            self.calls[name] += 1
            if name in self._fails:
                raise self._fails[name]
            return attr(*args, **kwargs)

        return call

    def unloadAllDevices(self) -> None:  # noqa: N802 - MMCore's name
        self.unloads += 1
        print(_UNLOADED)
        # Through close_core, not the bare unload: this wrapper is not an MMCore, so
        # `close_core(wrapper)` cannot detach the core it wraps, and a core freed
        # while it still delivers a notification aborts the process (#311).
        core_mod.close_core(self._core)  # type: ignore[arg-type]


@pytest.fixture
def config_core(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., list[_FailingCore]]:
    """Make ``doctor --config`` open the demo core, with the named calls failing.

    The seam is ``core.open_core``, which ``core.opened`` calls: the demo is
    opened whatever path the command is given, so no real stand and no
    install detection is involved (FM-40). The returned list holds the cores
    the command opened. The XY stage sits at (10, 20) µm, so that a swapped X
    and Y cannot read the same; ``no_xy_stage=True`` clears the core's XY
    stage, as on a stand that has none.
    """
    real_open_core = core_mod.open_core

    def install(*, no_xy_stage: bool = False, **fails: Exception) -> list[_FailingCore]:
        opened: list[_FailingCore] = []

        def wrapped(config: object = None, **kwargs: object) -> _FailingCore:
            real = real_open_core(None)
            real.setXYPosition(10.0, 20.0)
            # The demo stage simulates its travel: read at once, it is
            # a fraction of the way there.
            real.waitForSystem()
            if no_xy_stage:
                real.setXYStageDevice("")
            core = _FailingCore(real, fails)
            opened.append(core)
            return core

        monkeypatch.setattr(core_mod, "open_core", wrapped)
        return opened

    return install


def _doctor_config(tmp_path: Path, *options: str) -> Result:
    return runner.invoke(
        app, [*options, "doctor", "--config", str(tmp_path / "demo.cfg")]
    )


def _fail_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.lstrip().startswith("✗")]


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_config_prints_the_core_roles_and_the_position(
    tmp_path: Path, config_core: Callable[..., list[_FailingCore]]
) -> None:
    opened = config_core()

    result = _doctor_config(tmp_path)

    assert result.exit_code == 0, result.output
    # One row per role, from its own call: the labels differ, so a row fed by
    # the wrong getter shows.
    for role, label in _DEMO_CORE_ROLES.items():
        assert re.search(rf"^\s*{role}\s+{label}\s*$", result.output, re.M), role
    # X before Y. The decimals are #94's (it may print two): not pinned.
    assert re.search(r"^\s*xy position\s+\(10\.0+, 20\.0+\)", result.output, re.M), (
        result.output
    )
    assert "loads and answers" in result.output
    # One read of each decides the table and the verdict (FM-39): a flaky line
    # cannot show "xy stage XY" and then skip the position, or the reverse.
    (core,) = opened
    reads = ["getCameraDevice", "getXYStageDevice", "getFocusDevice"]
    reads += ["getAutoFocusDevice", "getShutterDevice", "getXYPosition"]
    assert {name: core.calls[name] for name in reads} == dict.fromkeys(reads, 1)


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_config_without_an_xy_stage_reads_no_position_and_passes(
    tmp_path: Path, config_core: Callable[..., list[_FailingCore]]
) -> None:
    # MMCore raises on getXYPosition() with no XY stage; the proxy would make
    # that a ✗, and a healthy camera-only stand would fail a script that gates
    # on doctor.
    opened = config_core(
        no_xy_stage=True, getXYPosition=RuntimeError('No device with label ""')
    )

    result = _doctor_config(tmp_path)

    assert result.exit_code == 0, result.output
    assert re.search(r"^\s*xy stage\s+— not set —\s*$", result.output, re.M), (
        result.output
    )
    assert "xy position" not in result.output
    assert _fail_lines(result.output) == []
    assert "loads and answers" in result.output
    assert opened[0].calls["getXYPosition"] == 0


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_config_device_fault_exits_1_naming_the_call(
    tmp_path: Path, config_core: Callable[..., list[_FailingCore]]
) -> None:
    config_core(getXYPosition=RuntimeError("[COM3] Serial port timed out"))

    result = _doctor_config(tmp_path)

    assert result.exit_code == 1, result.output
    # The bracket proves the message is printed as text, not as rich markup
    # (FM-36). The "check the device" tail is #121's to reword: not pinned.
    assert (
        "✗ core: getXYPosition() failed ([COM3] Serial port timed out)" in result.output
    )
    assert len(_fail_lines(result.output)) == 1, result.output
    for absent in ("unexpected", "Traceback", "loads and answers"):
        assert absent not in result.output
    # The operator sees which device is the XY stage, hence which cable; the
    # position row is the one that is missing.
    stage = re.search(r"^\s*xy stage\s+XY\s*$", result.output, re.M)
    assert stage is not None, result.output
    assert stage.start() < result.output.index("✗ core:"), result.output
    assert "xy position" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_config_releases_the_core_when_a_read_faults(
    tmp_path: Path, config_core: Callable[..., list[_FailingCore]]
) -> None:
    # A Nikon stand takes one connection at a time: the core is released
    # before the next command, or the next smc cannot connect. And before the
    # line is printed (design §9), so the diagnosis never waits on a release
    # that blocks on a dead serial line.
    opened = config_core(getXYPosition=RuntimeError("[COM3] Serial port timed out"))

    result = _doctor_config(tmp_path)

    assert result.exit_code == 1, result.output
    assert [core.unloads for core in opened] == [1]
    assert result.output.index(_UNLOADED) < result.output.index("✗ core:")


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
@pytest.mark.parametrize("failing_call", ["getFocusDevice", "getXYPosition"])
def test_doctor_config_an_unexpected_error_is_one_line(
    failing_call: str,
    tmp_path: Path,
    config_core: Callable[..., list[_FailingCore]],
) -> None:
    # Not a device fault, so the proxy lets it through: what reports it is
    # _Reported around the branch, like every other command. The position read
    # catches a HardwareError and nothing wider: a bug there is not turned into
    # a finding under the role table.
    config_core(**{failing_call: ValueError("boom")})

    result = _doctor_config(tmp_path)

    assert result.exit_code == 1, result.output
    assert "✗ unexpected ValueError: boom" in result.output
    assert "Traceback" not in result.output
    assert "Core roles" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
@pytest.mark.parametrize(
    "failing_call",
    [
        "getCameraDevice",
        "getXYStageDevice",
        "getFocusDevice",
        "getAutoFocusDevice",
        "getShutterDevice",
    ],
)
def test_doctor_config_a_registry_read_that_faults_is_one_line(
    failing_call: str,
    tmp_path: Path,
    config_core: Callable[..., list[_FailingCore]],
) -> None:
    # Each of the five reads goes through the proxy: left on the raw core, a
    # serial fault there would be "unexpected RuntimeError ... file an issue".
    config_core(**{failing_call: RuntimeError("[COM3] Serial port timed out")})

    result = _doctor_config(tmp_path)

    assert result.exit_code == 1, result.output
    assert (
        f"✗ core: {failing_call}() failed ([COM3] Serial port timed out)"
        in result.output
    )
    assert len(_fail_lines(result.output)) == 1, result.output
    assert "unexpected" not in result.output
    # The registry is read before the table: a fault there prints no table.
    assert "Core roles" not in result.output
    assert "xy stage" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_debug_shows_the_doctor_config_fault_chained_from_the_core_error(
    tmp_path: Path, config_core: Callable[..., list[_FailingCore]]
) -> None:
    config_core(getXYPosition=RuntimeError("[COM3] Serial port timed out"))

    result = _doctor_config(tmp_path, "--debug")

    assert type(result.exception) is HardwareError, result.output
    assert type(result.exception.__cause__) is RuntimeError


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_verbose_logs_each_command_sent() -> None:
    logged = runner.invoke(app, ["-v", "stage", "move", "10", "20"])
    quiet = runner.invoke(app, ["stage", "move", "10", "20"])

    assert logged.exit_code == 0, logged.output
    assert "xy_stage: move_to (10.0, 20.0) µm" in logged.output
    assert quiet.exit_code == 0, quiet.output
    assert "xy_stage: move_to" not in quiet.output


# --- snap ----------------------------------------------------------------------


@pytest.mark.parametrize("where", ["missing-folder", "png-suffix", "directory"])
def test_snap_bad_out_exits_2_before_opening_the_stand(
    where: str, tmp_path: Path, no_stand: None
) -> None:
    out = {
        "missing-folder": tmp_path / "nowhere" / "frame.tif",
        "png-suffix": tmp_path / "frame.png",
        "directory": tmp_path / "frames.tif",
    }[where]
    if where == "directory":
        out.mkdir()

    result = runner.invoke(app, ["snap", "--out", str(out)])

    assert result.exit_code == 2, result.output


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1", "60001"])
def test_snap_refuses_an_exposure_out_of_range(
    value: str, tmp_path: Path, no_stand: None
) -> None:
    out = tmp_path / "frame.tif"

    result = runner.invoke(app, ["snap", "--out", str(out), "--exposure-ms", value])

    assert result.exit_code == 2, result.output
    assert "at most 60000 ms" in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_snap_writes_a_16_bit_tiff_with_its_metadata(tmp_path: Path) -> None:
    out = tmp_path / "frame.tif"

    result = runner.invoke(app, ["snap", "--out", str(out), "--exposure-ms", "25"])

    assert result.exit_code == 0, result.output
    with tifffile.TiffFile(out) as tif:
        frame = tif.asarray()
        meta = tif.shaped_metadata[0]
    assert frame.dtype == np.uint16
    assert frame.shape == (512, 512)
    assert meta["exposure_ms"] == 25.0
    assert meta["pixel_size_um"] == 1.0
    assert meta["profile"] == "demo"
    assert meta["camera"] == "Camera"
    assert meta["xy_um"] == [0.0, 0.0]
    # No --channel: the key is there, null (m4 §13.5).
    assert "channel" in meta
    assert meta["channel"] is None
    assert "512x512 uint16, exposure 25 ms" in result.output
    assert "channel" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_snap_channel_selects_the_channel_before_the_exposure_and_records_it_in_the_tiff(
    tmp_path: Path,
) -> None:
    # ``demo-zeiss`` with a Channel group of the test's own: GFP also sets the
    # camera's exposure to 50 ms (the stand's own presets set none), BF sets none.
    stand = tmp_path / "stand"
    stand.mkdir()
    toml = channel_stand(stand, gfp_exposure_ms=50.0)
    chosen, wins, other = (tmp_path / f"{n}.tif" for n in ("gfp", "wins", "bf"))

    # A channel A and a channel B, each recorded as typed and each selected on
    # the stand: only GFP's preset changes the exposure.
    for name, out in (("GFP", chosen), ("BF", other)):
        result = runner.invoke(
            app, ["snap", "-p", str(toml), "--channel", name, "--out", str(out)]
        )
        assert result.exit_code == 0, result.output
        assert f"channel {name}, exposure" in result.output
    # The preset's exposure is set first, then --exposure-ms: the option wins.
    given = ["--channel", "GFP", "--exposure-ms", "25", "--out", str(wins)]
    result = runner.invoke(app, ["snap", "-p", str(toml), *given])
    assert result.exit_code == 0, result.output

    metadata = {}
    for name, out in (("GFP", chosen), ("BF", other), ("wins", wins)):
        with tifffile.TiffFile(out) as tif:
            assert tif.asarray().shape == (1200, 1200)
            metadata[name] = tif.shaped_metadata[0]
    assert metadata["GFP"]["channel"] == "GFP"
    assert metadata["GFP"]["exposure_ms"] == 50.0
    assert metadata["BF"]["channel"] == "BF"
    assert metadata["BF"]["exposure_ms"] != 50.0
    assert metadata["wins"]["channel"] == "GFP"
    assert metadata["wins"]["exposure_ms"] == 25.0


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_snap_channel_unknown_exits_2_and_lists_the_stands_channels(
    tmp_path: Path,
) -> None:
    stand = tmp_path / "stand"
    stand.mkdir()
    toml = channel_stand(stand)
    out = tmp_path / "frame.tif"

    result = runner.invoke(
        app, ["snap", "-p", str(toml), "--channel", "DAPI", "--out", str(out)]
    )

    assert result.exit_code == 2, result.output
    assert "'DAPI' is not a channel of this stand" in result.output
    assert "'BF', 'GFP'" in result.output
    assert not out.exists()


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_snap_channel_on_a_stand_without_channels_is_refused_like_a_missing_capability(
    tmp_path: Path,
) -> None:
    out = tmp_path / "frame.tif"

    # demo-zeiss has no Channel group (the timelapse contract is written for that).
    result = runner.invoke(
        app, ["snap", "-p", str(DEMO_ZEISS_TOML), "--channel", "BF", "--out", str(out)]
    )

    assert result.exit_code == 1, result.output
    assert "channels" in result.output.lower()
    assert not out.exists()


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_snap_write_failure_still_prints_the_frame_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(tifffile, "imwrite", denied)

    result = runner.invoke(app, ["snap", "--out", str(tmp_path / "frame.tif")])

    assert result.exit_code == 1, result.output
    assert "snapped (not written): 512x512 uint16" in result.output
    assert "✗ could not write" in result.output
    # FM-36: the bracketed errno is not eaten as markup.
    assert "[Errno 13]" in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_snap_overwrites_an_existing_file(tmp_path: Path) -> None:
    out = tmp_path / "frame.tif"
    out.write_bytes(b"an earlier capture")

    result = runner.invoke(app, ["snap", "--out", str(out)])

    assert result.exit_code == 0, result.output
    assert tifffile.imread(out).shape == (512, 512)
    assert [p.name for p in tmp_path.iterdir()] == ["frame.tif"]


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_an_interrupted_write_keeps_the_earlier_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # tifffile opens its target with "wb": a Ctrl-C half-way through the
    # write would otherwise leave a truncated file where a good one was.
    out = tmp_path / "frame.tif"
    out.write_bytes(b"an earlier capture")

    def interrupted(path: str | Path, *args: object, **kwargs: object) -> None:
        Path(path).write_bytes(b"\x00" * 8)
        raise KeyboardInterrupt

    monkeypatch.setattr(tifffile, "imwrite", interrupted)

    result = runner.invoke(app, ["snap", "--out", str(out)])

    assert result.exit_code == 130, result.output
    assert out.read_bytes() == b"an earlier capture"
    assert [p.name for p in tmp_path.iterdir()] == ["frame.tif"]


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_a_failed_replace_keeps_the_frame_and_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows refuses to replace a TIFF that Fiji holds open. The frame was
    # written in full next to it and must not be deleted with the error.
    out = tmp_path / "frame.tif"
    out.write_bytes(b"an earlier capture")

    def held_open(src: object, dst: object) -> None:
        # As os.replace raises it: str() names both files ('src' -> 'dst').
        raise PermissionError(13, "Permission denied", str(src), None, str(dst))

    monkeypatch.setattr(os, "replace", held_open)

    result = runner.invoke(app, ["snap", "--out", str(out)])

    assert result.exit_code == 1, result.output
    assert out.read_bytes() == b"an earlier capture"
    kept = [p for p in tmp_path.iterdir() if p != out]
    assert len(kept) == 1, kept
    assert tifffile.imread(kept[0]).shape == (512, 512)
    assert "✗ could not write" in result.output
    assert f"Permission denied; the new file is kept as {kept[0]}" in result.output
    assert result.output.count(kept[0].name) == 1, result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_ctrl_c_before_the_rename_removes_the_new_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nothing names a file left behind by an interrupt, so none is left.
    out = tmp_path / "frame.tif"
    out.write_bytes(b"an earlier capture")

    def interrupted(src: object, dst: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", interrupted)

    result = runner.invoke(app, ["snap", "--out", str(out)])

    assert result.exit_code == 130, result.output
    assert out.read_bytes() == b"an earlier capture"
    assert [p.name for p in tmp_path.iterdir()] == ["frame.tif"]


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
@pytest.mark.skipif(
    sys.platform == "win32", reason="a Windows file takes its ACLs from the folder"
)
def test_snap_gives_the_tiff_the_mode_of_a_plain_write(tmp_path: Path) -> None:
    # A temporary file is created 0600; replaced onto --out, it would leave
    # every capture readable by its owner only.
    out = tmp_path / "frame.tif"
    previous = os.umask(0o022)
    try:
        result = runner.invoke(app, ["snap", "--out", str(out)])
    finally:
        os.umask(previous)

    assert result.exit_code == 0, result.output
    assert stat.S_IMODE(out.stat().st_mode) == 0o644


# --- doctor on a Nikon stand (design m2 §7.4) ---------------------------------------
# No Nikon adapter is ever loaded (FM-40): the open is patched to fail the way
# MMCore does, the loader probe is canned, and every folder is under tmp_path.

TI2_ADAPTER = "mmgr_dal_NikonTi2.dll"
TI2_DRIVER = "Ti2_Mic_Driver.dll"
LOAD_ERROR = (
    "could not load {path}: Line 4: Device,Ti2-E__0,NikonTi2,Ti2-E__0\n"
    'Failed to load device adapter "NikonTi2" from {adapter}'
)


@pytest.fixture
def isolated_sdk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point both stands at an SDK folder under tmp_path: a Ti2 PC has the real one."""
    sdk = tmp_path / "sdk"
    for stand in nikon.STANDS:
        moved = dataclasses.replace(
            stand, driver=dataclasses.replace(stand.driver, sdk_dir=str(sdk))
        )
        monkeypatch.setitem(nikon._BY_ADAPTER, stand.adapter.casefold(), moved)
        monkeypatch.setitem(nikon._BY_KEY, stand.key, moved)
    return sdk


@pytest.fixture
def mm_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_sdk: Path
) -> Path:
    """An install folder holding the Ti2 adapter, as ``doctor`` finds the install."""
    install = tmp_path / "install"
    install.mkdir()
    (install / TI2_ADAPTER).write_bytes(b"MZ")
    status = core_mod.MicroManagerStatus(
        install_dir=install, api_version="test", core_version="test", adapters=()
    )
    monkeypatch.setattr(core_mod, "status", lambda: status)
    return install


@pytest.fixture
def ti2_profile(tmp_path: Path) -> Path:
    """A profile whose configuration loads a Ti2, and whose own folder holds the adapter."""
    own = tmp_path / "own"
    own.mkdir()
    (own / TI2_ADAPTER).write_bytes(b"MZ")
    (tmp_path / "ti2.cfg").write_text(
        "Device,Ti2-E__0,NikonTi2,Ti2-E__0\nDevice,ZDrive,NikonTi2,ZDrive\n",
        encoding="utf-8",
    )
    path = tmp_path / "ti2-test.toml"
    path.write_text(
        '[microscope]\nname = "ti2-test"\n\n[micromanager]\nconfig = "ti2.cfg"\n'
        'adapter_search_paths = ["own"]\n',
        encoding="utf-8",
    )
    return path


@pytest.fixture
def probes(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Replace the loader probe by a canned WinError 126; the list holds what was probed."""
    probed: list[Path] = []

    def canned(path: Path, **kwargs: object) -> DllProbe:
        probed.append(path)
        return DllProbe(path, False, 126, describe_winerror(126, "Module not found."))

    monkeypatch.setattr(dll_probe, "probe_dll", canned)
    return probed


def _fails_to_load(monkeypatch: pytest.MonkeyPatch, module: object) -> None:
    """Make ``module.open_core`` fail as MMCore does for an adapter that will not load."""

    def fail(config: object = None, **kwargs: object) -> object:
        raise CoreError(LOAD_ERROR.format(path=config, adapter=TI2_ADAPTER))

    monkeypatch.setattr(module, "open_core", fail)


def _positions(output: str, *markers: str) -> list[int]:
    """The line number of the first line holding each marker; each must be there."""
    lines = output.splitlines()
    found = []
    for marker in markers:
        hits = [i for i, line in enumerate(lines) if marker in line]
        assert hits, f"{marker!r} is not in the output:\n{output}"
        found.append(hits[0])
    return found


@pytest.mark.usefixtures("mm_install")
def test_doctor_prints_the_nikon_readiness_before_opening(
    ti2_profile: Path, probes: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _fails_to_load(monkeypatch, microscope_mod)

    result = runner.invoke(app, ["doctor", "-p", str(ti2_profile)])

    own = ti2_profile.parent / "own"
    heading, adapter, driver, failure = _positions(
        result.output, "Nikon Ti2-E (NikonTi2)", "  adapter  ", "  driver ", "✗"
    )
    assert heading < adapter < driver < failure
    # The profile's own folder comes first and wins, as MMCore searches it (FM-76).
    assert str(own / TI2_ADAPTER) in result.output.splitlines()[adapter]
    assert f"{TI2_DRIVER} not found" in result.output.splitlines()[driver]


@pytest.mark.usefixtures("mm_install")
def test_doctor_diagnoses_a_nikon_stand_that_would_not_open(
    ti2_profile: Path, probes: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _fails_to_load(monkeypatch, microscope_mod)

    result = runner.invoke(app, ["doctor", "-p", str(ti2_profile)])

    assert result.exit_code == 1, result.output
    (
        failure,
        heading,
        found,
        probe,
        likelihood,
        first,
    ) = _positions(
        result.output,
        "✗ could not load",
        "Nikon Ti2-E: what to check",
        "  found: ",
        "  probe: ",
        "in order of likelihood:",
        "1. another program holds the stand",
    )
    assert failure < heading < found < probe < likelihood < first
    assert first == likelihood + 1
    # MMCore's own message is kept whole, then the findings follow it.
    assert 'Failed to load device adapter "NikonTi2"' in result.output
    # What Windows said, and what it means.
    assert "will not load: WinError 126: Module not found." in result.output
    # The adapter is probed from its first folder, with the driver not found: one probe.
    assert probes == [ti2_profile.parent / "own" / TI2_ADAPTER]


def test_doctor_probes_with_the_adapter_folders_on_the_path(
    ti2_profile: Path, monkeypatch: pytest.MonkeyPatch, mm_install: Path
) -> None:
    _fails_to_load(monkeypatch, microscope_mod)
    seen: list[list[Path]] = []

    def record(
        path: Path, *, extra_path: Sequence[Path] = (), **kwargs: object
    ) -> DllProbe:
        seen.append(list(extra_path))
        return DllProbe(path, True, None, "loads")

    monkeypatch.setattr(dll_probe, "probe_dll", record)

    runner.invoke(app, ["doctor", "-p", str(ti2_profile)])

    # The profile's folder, then the install: the order MMCore searches them in.
    assert seen == [[ti2_profile.parent / "own", mm_install]]


@pytest.mark.usefixtures("mm_install")
def test_doctor_reports_another_error_without_a_diagnosis(
    ti2_profile: Path, probes: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(config: object = None, **kwargs: object) -> object:
        raise ValueError("boom")

    monkeypatch.setattr(microscope_mod, "open_core", boom)

    result = runner.invoke(app, ["doctor", "-p", str(ti2_profile)])

    assert result.exit_code == 1, result.output
    assert "✗ unexpected ValueError: boom" in result.output
    assert "Nikon Ti2-E (NikonTi2)" in result.output
    assert "what to check" not in result.output
    assert probes == []


@pytest.mark.usefixtures("mm_install")
def test_doctor_leaves_the_stand_alone_while_it_diagnoses(
    ti2_profile: Path, probes: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The probes run after the open has failed and everything is unloaded, never
    # while a core may still hold the stand.
    events: list[str] = []

    def fail(config: object = None, **kwargs: object) -> object:
        events.append("open")
        raise CoreError(LOAD_ERROR.format(path=config, adapter=TI2_ADAPTER))

    def canned(path: Path, **kwargs: object) -> DllProbe:
        events.append("probe")
        return DllProbe(path, True, None, "loads")

    monkeypatch.setattr(microscope_mod, "open_core", fail)
    monkeypatch.setattr(dll_probe, "probe_dll", canned)

    runner.invoke(app, ["doctor", "-p", str(ti2_profile)])

    assert events == ["open", "probe"]


@pytest.mark.usefixtures("mm_install")
def test_doctor_a_diagnosis_that_fails_does_not_hide_the_open_error(
    ti2_profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fails_to_load(monkeypatch, microscope_mod)

    def broken(path: Path, **kwargs: object) -> DllProbe:
        raise RuntimeError("probe bug")

    monkeypatch.setattr(dll_probe, "probe_dll", broken)

    result = runner.invoke(app, ["doctor", "-p", str(ti2_profile)])

    assert result.exit_code == 1, result.output
    assert "✗ could not load" in result.output
    assert "could not diagnose the stand: probe bug" in result.output


def test_doctor_config_diagnoses_a_nikon_cfg_that_would_not_open(
    tmp_path: Path,
    mm_install: Path,
    probes: list[Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = tmp_path / "stand.cfg"
    cfg.write_text("Device,Ti2-E__0,NikonTi2,Ti2-E__0\n", encoding="utf-8")
    _fails_to_load(monkeypatch, core_mod)

    result = runner.invoke(app, ["doctor", "--config", str(cfg)])

    assert result.exit_code == 1, result.output
    heading, adapter, failure, diagnosis = _positions(
        result.output, "Nikon Ti2-E (NikonTi2)", "  adapter  ", "✗", "what to check"
    )
    assert heading < adapter < failure < diagnosis
    # With --config the install alone is searched.
    assert str(mm_install / TI2_ADAPTER) in result.output.splitlines()[adapter]
    assert "in order of likelihood:" in result.output
    assert probes == [mm_install / TI2_ADAPTER]


@pytest.mark.usefixtures("mm_install")
def test_doctor_config_without_a_nikon_device_prints_no_nikon_block(
    tmp_path: Path, probes: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "other.cfg"
    cfg.write_text("Device,Camera,DemoCamera,DCam\n", encoding="utf-8")

    def fail(config: object = None, **kwargs: object) -> object:
        raise CoreError('Failed to load device adapter "DemoCamera"')

    monkeypatch.setattr(core_mod, "open_core", fail)

    result = runner.invoke(app, ["doctor", "--config", str(cfg)])

    assert result.exit_code == 1, result.output
    assert 'Failed to load device adapter "DemoCamera"' in result.output
    # The phrases the code prints, not a word that a path of the install or of
    # the checkout can hold (FM-45).
    for stand in nikon.STANDS:
        assert f"{stand.name} ({stand.adapter})" not in result.output
    assert "what to check" not in result.output
    assert probes == []


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_doctor_without_a_nikon_stand_prints_no_nikon_block() -> None:
    result = runner.invoke(app, ["doctor", "-p", "demo"])

    assert result.exit_code == 0, result.output
    # The phrases the code prints, not a word that a path of the install or of
    # the checkout can hold (FM-45).
    for stand in nikon.STANDS:
        assert f"{stand.name} ({stand.adapter})" not in result.output
    assert "what to check" not in result.output


@pytest.mark.demo
@pytest.mark.usefixtures("demo", "isolated_sdk")
def test_nikon_readiness_rows_never_change_the_exit_code(
    ti2_profile: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A stand that opens is a stand that opens, whatever the file checks said:
    # the open is replaced by the demo's, so no Nikon adapter is loaded (FM-40).
    real_open_core = core_mod.open_core
    monkeypatch.setattr(
        microscope_mod, "open_core", lambda config=None, **kw: real_open_core(None)
    )
    status = core_mod.status()
    monkeypatch.setattr(
        core_mod,
        "status",
        lambda: core_mod.MicroManagerStatus(
            install_dir=tmp_path / "no-adapter-here",
            api_version=status.api_version,
            core_version=status.core_version,
            adapters=status.adapters,
        ),
    )
    (tmp_path / "own" / TI2_ADAPTER).unlink()

    result = runner.invoke(app, ["doctor", "-p", str(ti2_profile)])

    assert result.exit_code == 0, result.output
    assert "adapter  not found in" in result.output
    assert "loads and answers" in result.output


# --- install-driver (design m2 §7.5) ---------------------------------------------------


@pytest.fixture
def no_install(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if the command looks for the Micro-Manager install."""

    def refuse() -> Path | None:
        pytest.fail("the command looked for the Micro-Manager install")

    monkeypatch.setattr(core_mod, "find_install", refuse)


def _driver(folder: Path, data: bytes = b"vendor driver") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / TI2_DRIVER
    path.write_bytes(data)
    return path


@pytest.mark.usefixtures("no_install")
def test_install_driver_copies_into_the_folder_given(tmp_path: Path) -> None:
    source = _driver(tmp_path / "sdk")
    to = tmp_path / "mm"
    to.mkdir()

    result = runner.invoke(
        app, ["install-driver", "ti2", "--from", str(source), "--to", str(to)]
    )

    assert result.exit_code == 0, result.output
    assert f"✓ copied {source} to {to / TI2_DRIVER}" in result.output
    assert (to / TI2_DRIVER).read_bytes() == b"vendor driver"
    # The vendor's own software still needs its copy.
    assert source.read_bytes() == b"vendor driver"


def test_install_driver_defaults_to_the_adapter_folder_of_the_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install = tmp_path / "install"
    install.mkdir()
    (install / TI2_ADAPTER).write_bytes(b"MZ")
    monkeypatch.setattr(core_mod, "find_install", lambda: install)
    source = _driver(tmp_path / "sdk")

    result = runner.invoke(app, ["install-driver", "ti2", "--from", str(source)])

    assert result.exit_code == 0, result.output
    assert (install / TI2_DRIVER).read_bytes() == b"vendor driver"


def test_install_driver_takes_the_sdk_folder_by_default(
    tmp_path: Path, isolated_sdk: Path
) -> None:
    _driver(isolated_sdk, b"from the sdk")
    to = tmp_path / "mm"
    to.mkdir()

    result = runner.invoke(app, ["install-driver", "ti2", "--to", str(to)])

    assert result.exit_code == 0, result.output
    assert (to / TI2_DRIVER).read_bytes() == b"from the sdk"


def test_install_driver_without_the_adapter_says_to_pass_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An empty folder, whatever OS the test runs on: macOS has no Nikon
    # adapter and the Windows runner has the full nightly (FM-43).
    install = tmp_path / "install"
    install.mkdir()
    monkeypatch.setattr(core_mod, "find_install", lambda: install)
    source = _driver(tmp_path / "sdk")

    result = runner.invoke(app, ["install-driver", "ti2", "--from", str(source)])

    assert result.exit_code == 1, result.output
    assert f"✗ {TI2_ADAPTER} is not in the Micro-Manager install" in result.output
    assert "pass --to" in result.output
    assert not (install / TI2_DRIVER).exists()


def test_install_driver_without_any_install_says_to_pass_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core_mod, "find_install", lambda: None)
    source = _driver(tmp_path / "sdk")

    result = runner.invoke(app, ["install-driver", "ti2", "--from", str(source)])

    assert result.exit_code == 1, result.output
    assert "no Micro-Manager install" in result.output
    assert "pass --to" in result.output


@pytest.mark.usefixtures("no_install")
def test_install_driver_tie_exits_1_naming_the_system_path(tmp_path: Path) -> None:
    # The Ti-E adapter finds NikonTi.dll on the system path: nothing to copy,
    # and no look at the install either.
    result = runner.invoke(app, ["install-driver", "tie"])

    assert result.exit_code == 1, result.output
    assert "system path" in result.output
    assert nikon.TIE.driver.installer in result.output


@pytest.mark.usefixtures("no_install")
def test_install_driver_never_overwrites_a_different_dll(tmp_path: Path) -> None:
    source = _driver(tmp_path / "sdk", b"the sdk version")
    to = tmp_path / "mm"
    there = _driver(to, b"another version")

    result = runner.invoke(
        app, ["install-driver", "ti2", "--from", str(source), "--to", str(to)]
    )

    assert result.exit_code == 1, result.output
    assert "differs" in result.output
    assert there.read_bytes() == b"another version"


@pytest.mark.usefixtures("no_install")
def test_install_driver_is_content_with_an_identical_copy(tmp_path: Path) -> None:
    source = _driver(tmp_path / "sdk", b"same")
    to = tmp_path / "mm"
    _driver(to, b"same")

    result = runner.invoke(
        app, ["install-driver", "ti2", "--from", str(source), "--to", str(to)]
    )

    assert result.exit_code == 0, result.output
    assert "already there" in result.output


@pytest.mark.usefixtures("no_install")
def test_install_driver_with_a_missing_source_names_the_installer_and_from(
    tmp_path: Path,
) -> None:
    to = tmp_path / "mm"
    to.mkdir()
    missing = tmp_path / "nowhere" / TI2_DRIVER

    result = runner.invoke(
        app, ["install-driver", "ti2", "--from", str(missing), "--to", str(to)]
    )

    assert result.exit_code == 1, result.output
    assert f"{missing} does not exist" in result.output
    assert nikon.TI2.driver.installer in result.output
    assert "--from" in result.output


@pytest.mark.usefixtures("no_install")
def test_install_driver_to_something_that_is_not_a_folder_exits_1(
    tmp_path: Path,
) -> None:
    source = _driver(tmp_path / "sdk")
    missing = tmp_path / "no-such-folder"

    result = runner.invoke(
        app, ["install-driver", "ti2", "--from", str(source), "--to", str(missing)]
    )

    assert result.exit_code == 1, result.output
    assert f"{missing} is not a folder" in result.output


@pytest.mark.usefixtures("no_install")
def test_install_driver_of_an_unknown_stand_is_a_usage_error_naming_the_stands() -> (
    None
):
    result = runner.invoke(app, ["install-driver", "zeiss"])

    assert result.exit_code == 2, result.output
    assert "unknown stand 'zeiss'" in result.output
    assert "ti2" in result.output
    assert "tie" in result.output


def test_install_driver_help_documents_from_and_to() -> None:
    result = runner.invoke(app, ["install-driver", "--help"])

    assert result.exit_code == 0, result.output
    plain = _ANSI.sub("", result.output)
    # One row per option carries the flag and its own help text (FM-72).
    for flag, text in (
        ("--from", "The driver DLL to copy"),
        ("--to", "The folder of the stand's adapter"),
    ):
        rows = [
            row
            for row in plain.splitlines()
            if re.search(rf"{flag}\s", row) and text in row
        ]
        assert rows, (flag, plain)


@pytest.mark.usefixtures("mm_install")
def test_doctor_ctrl_c_during_the_diagnosis_says_so_and_exits_130(
    ti2_profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The open error is already printed; the operator interrupts a hung probe.
    # The probe kills its child and re-raises; the command says what was left undone.
    _fails_to_load(monkeypatch, microscope_mod)

    def interrupted(path: Path, **kwargs: object) -> DllProbe:
        raise KeyboardInterrupt

    monkeypatch.setattr(dll_probe, "probe_dll", interrupted)

    result = runner.invoke(app, ["doctor", "-p", str(ti2_profile)])

    assert result.exit_code == 130, result.output
    failure, interrupt = _positions(
        result.output,
        "✗ could not load",
        "✗ interrupted while checking the stand; the remaining checks were not run",
    )
    assert failure < interrupt
