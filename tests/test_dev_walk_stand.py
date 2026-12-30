"""``scripts/dev/walk_stand.py``, the command that serves a prepared demo stand for a person's walk (#1215).

No demo devices here: the seeds and the server are faked, or are a child that ends at once. The
tests reach ``ui_snap`` as ``walk.snap``: a second load would be another module, and a patch on it
would not be seen by the command.
"""

from __future__ import annotations

import importlib.util
import io
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from datetime import datetime
from importlib.metadata import EntryPoint
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 29, 10, 0, 0)


@pytest.fixture(scope="module")
def walk() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "walk_stand_script", ROOT / "scripts" / "dev" / "walk_stand.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def the_sigint_handler_is_put_back() -> Iterator[None]:
    """``main`` sets the handler for its own process, and the test run is that process."""
    before = signal.getsignal(signal.SIGINT)
    yield
    if before is not None:
        signal.signal(signal.SIGINT, before)


def _entry(
    group: str, name: str, value: str, distribution: str | None = None
) -> SimpleNamespace:
    dist = None if distribution is None else SimpleNamespace(name=distribution)
    return SimpleNamespace(group=group, name=name, value=value, dist=dist)


class _Child:
    """A server: ``poll`` gives ``returncode``, ``wait`` ends it when ``ends_by_itself``."""

    def __init__(
        self,
        returncode: int | None = None,
        *,
        interrupt_on_first_poll: bool = False,
        ends_by_itself: bool = True,
        interrupt_on_wait: bool = False,
    ) -> None:
        self.returncode = returncode
        self.interrupt = interrupt_on_first_poll
        self.ends_by_itself = ends_by_itself
        self.interrupt_wait = interrupt_on_wait
        self.waits: list[float | None] = []
        self.killed = False

    def poll(self) -> int | None:
        if self.interrupt:
            self.interrupt = False
            raise KeyboardInterrupt
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self.waits.append(timeout)
        if self.interrupt_wait:
            self.interrupt_wait = False
            raise KeyboardInterrupt
        if not self.ends_by_itself:
            raise subprocess.TimeoutExpired("server", timeout or 0.0)
        self.returncode = 0
        return 0

    def kill(self) -> None:
        self.killed = True


def _a_walk(walk: ModuleType, folder: Path) -> Any:
    (folder / "plate").mkdir()
    return walk.Walk(
        folder,
        folder / "p.toml",
        folder / "plate" / "run.json",
        dict(os.environ),
        False,
    )


def _servers(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    child: _Child,
    *,
    failure: str | None = None,
) -> tuple[list[list[str]], list[dict[str, Any]], list[_Child]]:
    """``Popen``, ``wait_for_serving`` and ``stop_server`` faked: the commands, their keywords and the children stopped."""
    commands: list[list[str]] = []
    keywords: list[dict[str, Any]] = []
    stopped: list[_Child] = []

    def popen(command: list[str], **kwargs: Any) -> _Child:
        commands.append(command)
        keywords.append(kwargs)
        return child

    def stop(server: _Child) -> Any:
        stopped.append(server)
        server.returncode = 0
        return SimpleNamespace(text="stopped by SIGINT, exit 0 in 0.1 s")

    monkeypatch.setattr(walk.subprocess, "Popen", popen)
    monkeypatch.setattr(walk.snap, "wait_for_serving", lambda child, log: failure)
    monkeypatch.setattr(walk.snap, "stop_server", stop)
    return commands, keywords, stopped


def _no_seed_and_no_server(walk: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a child was started")

    monkeypatch.setattr(walk.subprocess, "Popen", refuse)
    monkeypatch.setattr(walk.snap, "run_step", refuse)


# --- the interpreter --------------------------------------------------------


def test_a_plugin_this_environment_does_not_register_is_named(
    walk: ModuleType,
) -> None:
    declared = {"smc.plugins": {"scan": "a:Scan", "plate-walls": "a:Walls"}}
    registered = [EntryPoint("scan", "a:Scan", "smc.plugins")]

    assert walk.registration_differences(declared, registered) == [
        "smc.plugins: plate-walls is not registered"
    ]


def test_a_selector_that_points_elsewhere_and_a_stale_entry_of_smc_are_named_and_another_distributions_is_not(
    walk: ModuleType,
) -> None:
    declared = {"smc.selectors": {"most-cells": "smc.selection.builtin:MostCells"}}
    registered = [
        _entry("smc.selectors", "most-cells", "old:MostCells", walk.DISTRIBUTION),
        _entry("smc.selectors", "gone", "smc.x:Gone", "smart_microscope_control"),
        _entry("smc.selectors", "third", "lab.x:Third", "lab-plugins"),
        _entry("smc.selectors", "by-hand", "lab.x:Hand"),
    ]

    differences = walk.registration_differences(declared, registered)

    assert differences == [
        "smc.selectors: most-cells is registered as old:MostCells by "
        "smart-microscope-control, pyproject.toml declares "
        "smc.selection.builtin:MostCells",
        "smc.selectors: gone is still registered by smart-microscope-control, "
        "pyproject.toml declares it no longer",
    ]


def test_a_name_that_another_distribution_also_registers_elsewhere_is_named(
    walk: ModuleType,
) -> None:
    # The registry refuses two targets of one name, so the recipe would not find it either.
    declared = {"smc.plugins": {"scan": "a:Scan"}}
    registered = [
        _entry("smc.plugins", "scan", "a:Scan", walk.DISTRIBUTION),
        _entry("smc.plugins", "scan", "lab:Scan", "lab-plugins"),
    ]

    assert walk.registration_differences(declared, registered) == [
        "smc.plugins: scan is registered as lab:Scan by lab-plugins, "
        "pyproject.toml declares a:Scan"
    ]


def test_this_checkout_registers_what_pyproject_declares(walk: ModuleType) -> None:
    declared = walk.declared_entry_points(ROOT / "pyproject.toml")

    assert set(declared) >= {"smc.plugins", "smc.selectors", "smc.orderers"}
    assert walk.environment_problems(ROOT) == []


def test_an_install_older_than_the_checkout_is_named_by_the_check(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What ended the owner's second walk: ``plate-walls: PluginNotFoundError``.
    registered = walk.entry_points

    def older(group: str) -> list[EntryPoint]:
        return [e for e in registered(group=group) if e.name != "plate-walls"]

    monkeypatch.setattr(walk, "entry_points", older)

    assert walk.environment_problems(ROOT) == [
        "smc.plugins: plate-walls is not registered"
    ]


def test_smc_imported_from_another_checkout_is_named(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other = tmp_path / "src" / "smc" / "__init__.py"
    other.parent.mkdir(parents=True)
    other.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        walk.importlib.util, "find_spec", lambda name: SimpleNamespace(origin=other)
    )

    assert walk.environment_problems(ROOT) == [
        f"smc is imported from {other.parent}, not from {ROOT / 'src'}"
    ]

    monkeypatch.setattr(walk.importlib.util, "find_spec", lambda name: None)
    assert walk.environment_problems(ROOT) == [
        "smc is not importable by this interpreter"
    ]


def test_a_difference_refuses_with_the_refresh_command_before_anything_is_made(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        walk,
        "environment_problems",
        lambda root: ["smc.plugins: plate-walls is not registered"],
    )
    _no_seed_and_no_server(walk, monkeypatch)

    assert walk.main(["demo-sample", "--out", str(tmp_path / "walks")]) == 1

    err = capsys.readouterr().err
    assert "smc.plugins: plate-walls is not registered" in err
    assert f"refresh this interpreter, in {walk.snap.ROOT}:" in err
    assert f'"{sys.executable}" -m pip install -e ".[dev,ui]"' in err
    # PowerShell reads a line that starts with a quote as a string, not as a command (FM-175).
    assert ("in PowerShell, put & in front of that line" in err) is (
        sys.platform == "win32"
    )
    assert not (tmp_path / "walks").exists()


# --- the stands -------------------------------------------------------------


@pytest.mark.parametrize("name", ["demo", "nikon-ti2", "demo-sample-zeiss", ""])
def test_only_a_demo_stand_with_a_sample_is_walked(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    _no_seed_and_no_server(walk, monkeypatch)

    with pytest.raises(SystemExit) as caught:
        walk.main([name, "--out", str(tmp_path / "walks")])

    assert caught.value.code == 2
    assert not (tmp_path / "walks").exists()


def test_the_guard_of_ui_snap_is_asked_and_its_refusal_is_exit_2(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse(name: str) -> Path:
        raise walk.snap.RefusedStandError(f"{name} names a Micro-Manager configuration")

    monkeypatch.setattr(walk.snap, "stand_profile", refuse)
    _no_seed_and_no_server(walk, monkeypatch)

    assert walk.main(["demo-sample", "--out", str(tmp_path / "walks")]) == 2

    assert "refused: demo-sample names" in capsys.readouterr().err
    assert not (tmp_path / "walks").exists()


def test_every_stand_the_command_takes_has_a_preparation(walk: ModuleType) -> None:
    (stand,) = [a for a in walk.build_parser()._actions if a.dest == "stand"]

    dark, embryos = walk.snap.DARK_STANDS, walk.snap.ONE_SHOT_STANDS

    assert set(stand.choices) == dark | embryos
    assert len(stand.choices) == 4
    assert not dark & embryos


def test_an_empty_folder_option_is_refused_and_a_relative_one_is_made_absolute(
    walk: ModuleType,
) -> None:
    with pytest.raises(SystemExit):
        walk.build_parser().parse_args(["demo-sample", "--out", " "])

    args = walk.build_parser().parse_args(["demo-sample", "--out", "walks"])
    assert args.out == Path("walks").resolve()


# --- the walk's folder and what goes in it ----------------------------------


def test_each_launch_gets_its_own_folder_with_an_empty_plate_folder(
    walk: ModuleType, tmp_path: Path
) -> None:
    folders = [walk.new_walk_folder(tmp_path, "demo-sample", NOW) for _ in range(3)]

    assert [f.name for f in folders] == [
        "20261229-100000",
        "20261229-100000-2",
        "20261229-100000-3",
    ]
    assert {f.parent for f in folders} == {tmp_path / "demo-sample"}
    for folder in folders:
        assert (folder / "plate").is_dir()
        assert not list((folder / "plate").iterdir())


@pytest.mark.parametrize("stand", ["demo-sample-rough", "demo-zeiss"])
def test_the_seed_and_the_server_keep_in_the_walks_store_whatever_the_environment_says(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stand: str,
) -> None:
    sentinel = tmp_path / "sentinel"
    monkeypatch.setenv("SMC_STAND_DATA", str(sentinel))
    monkeypatch.setenv("SMC_PROFILE", "nikon-ti2")
    monkeypatch.setenv("SMC_MODEL_SERVER", "tcp://lab-pc:5555")
    seeds: list[tuple[list[str], dict[str, str]]] = []

    def run_step(command: list[str], **kwargs: Any) -> Any:
        seeds.append((list(command), dict(kwargs["env"])))
        return SimpleNamespace(failure=lambda: None)

    monkeypatch.setattr(walk.snap, "run_step", run_step)

    walked = walk.prepare(stand, tmp_path / "walks", now=NOW)

    commands, keywords, _ = _servers(walk, monkeypatch, _Child(0), failure="no")
    assert walk.serve(walked, 5006) == 1

    ((seed, seed_env),) = seeds
    for env in (seed_env, keywords[0]["env"]):
        assert env["SMC_STAND_DATA"] == str(walked.folder / "stand-data")
        assert "SMC_PROFILE" not in env
        assert "SMC_MODEL_SERVER" not in env
    assert not sentinel.exists()
    scratch = str(walked.folder / "scratch.json")
    if stand == "demo-sample-rough":
        assert seed[1:] == [
            str(walk.snap.DARK_SCRIPT),
            "seed",
            str(walked.profile),
            scratch,
            "--no-times",
        ]
        assert walked.profile.name == "demo-sample-rough-dark.toml"
    else:
        assert seed[3:5] == ["run", "camera-calibration"]
        assert seed[seed.index("--run-doc") + 1] == scratch
        assert walked.profile.name == "demo-zeiss-embryos.toml"
    assert walked.profile.parent == walked.folder
    server = commands[0]
    assert server[server.index("--run-doc") + 1] == str(walked.run_doc)
    assert walked.run_doc == walked.folder / "plate" / "run.json"
    assert server[server.index("-p") + 1] == str(walked.profile)
    assert "--dry-run" not in server
    # The dark copy is served over the glass its calibrations were seeded over, with the fake
    # model server (``ui_snap_dark.py serve``); the embryos' copy by ``smc`` itself.
    if stand == "demo-sample-rough":
        assert server[1:3] == [str(walk.snap.DARK_SCRIPT), "serve"]
    else:
        assert server[1:3] == ["-m", "smc.cli"]
    # The page refuses a plate folder that holds files: nothing was written in this one.
    assert not list(walked.run_doc.parent.iterdir())
    # A Windows child with no window of its own would not hear the console's Ctrl-C.
    assert "creationflags" not in keywords[0]


def test_a_seed_that_fails_is_exit_1_and_names_the_walks_folder(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(walk, "environment_problems", lambda root: [])
    monkeypatch.setattr(
        walk.snap,
        "run_step",
        lambda command, **kwargs: SimpleNamespace(failure=lambda: "it did not settle"),
    )

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a server was started after a failed seed")

    monkeypatch.setattr(walk.subprocess, "Popen", refuse)

    assert walk.main(["demo-sample", "--out", str(tmp_path / "walks")]) == 1

    (folder,) = (tmp_path / "walks" / "demo-sample").iterdir()
    err = capsys.readouterr().err
    assert "it did not settle" in err
    assert f"the walk's folder is {folder}" in err


def test_the_port_asked_for_is_the_servers_and_without_one_it_is_a_free_one(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(walk, "environment_problems", lambda root: [])
    monkeypatch.setattr(walk, "prepare", lambda *a, **k: walked)
    monkeypatch.setattr(walk.snap, "free_port", lambda: 4321)
    walked = _a_walk(walk, tmp_path)
    commands, _, _ = _servers(walk, monkeypatch, _Child(0), failure="no")

    assert walk.main(["demo-sample", "--port", "5123"]) == 1
    assert walk.main(["demo-sample"]) == 1

    ports = [command[command.index("--port") + 1] for command in commands]
    assert ports == ["5123", "4321"]


# --- serving ----------------------------------------------------------------


def test_the_address_and_the_walks_files_are_printed_once_it_serves(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    walked = _a_walk(walk, tmp_path)
    _servers(walk, monkeypatch, _Child(0))

    assert walk.serve(walked, 5123) == 0

    assert capsys.readouterr().out.splitlines() == [
        "operator's tool: http://localhost:5123/",
        f"walk folder: {tmp_path}",
        f"plate folder: {tmp_path / 'plate'}",
        f"server log: {tmp_path / 'server.log'}",
        "Ctrl-C ends it",
    ]


def test_a_server_that_ends_badly_after_it_served_is_exit_1(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    walked = _a_walk(walk, tmp_path)
    _servers(walk, monkeypatch, _Child(7))

    assert walk.serve(walked, 5006) == 1

    assert "the server ended with exit 7" in capsys.readouterr().err


@pytest.mark.parametrize("ends_by_itself", [True, False])
def test_ctrl_c_lets_the_server_end_by_itself_before_it_is_stopped(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ends_by_itself: bool,
) -> None:
    walked = _a_walk(walk, tmp_path)
    child = _Child(interrupt_on_first_poll=True, ends_by_itself=ends_by_itself)
    _, _, stopped = _servers(walk, monkeypatch, child)
    monkeypatch.setattr(walk, "INTERRUPT_GRACE_S", 0.2)

    assert walk.serve(walked, 5006) == 0

    assert child.waits, "the server was not waited for"
    # Slices, so that Python hears a second Ctrl-C (FM-83).
    assert all(w is not None and w <= walk.snap.WAIT_SLICE_S for w in child.waits)
    assert stopped == ([] if ends_by_itself else [child])


def test_a_shell_that_ignores_sigint_does_not_keep_ctrl_c_from_the_command_and_its_server(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A job in the background of a non-interactive shell inherits SIGINT ignored (FM-160): the
    # server would never hear the terminal's Ctrl-C.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    monkeypatch.setattr(walk, "environment_problems", lambda root: ["differs"])
    _no_seed_and_no_server(walk, monkeypatch)

    assert walk.main(["demo-sample"]) == 1

    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_a_second_ctrl_c_during_the_grace_wait_stops_the_server_at_once(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    walked = _a_walk(walk, tmp_path)
    child = _Child(interrupt_on_first_poll=True, interrupt_on_wait=True)
    _, _, stopped = _servers(walk, monkeypatch, child)

    try:
        code = walk.serve(walked, 5006)
    except KeyboardInterrupt:  # pytest would take it for its own Ctrl-C
        pytest.fail("a second Ctrl-C during the grace wait escaped serve")

    assert code == 0
    assert stopped == [child]


def test_a_redirected_cp1252_stream_takes_a_path_it_cannot_write(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A Windows log file is cp1252 and strict: a name outside it must not end the command (FM-20).
    name = "\N{LATIN CAPITAL LETTER L WITH STROKE}ukasz"
    streams = [io.TextIOWrapper(io.BytesIO(), encoding="cp1252") for _ in range(2)]
    monkeypatch.setattr(sys, "stdout", streams[0])
    monkeypatch.setattr(sys, "stderr", streams[1])
    monkeypatch.setattr(
        walk, "environment_problems", lambda root: [f"smc is imported from {name}"]
    )
    _no_seed_and_no_server(walk, monkeypatch)

    assert walk.main(["demo-sample"]) == 1

    streams[1].flush()
    assert b"smc is imported from ?ukasz" in streams[1].buffer.getvalue()


def test_ctrl_c_before_it_serves_is_exit_130_and_leaves_no_server(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    walked = _a_walk(walk, tmp_path)
    child = _Child(ends_by_itself=False)
    _, _, stopped = _servers(walk, monkeypatch, child)

    def interrupted(server: Any, log: Path) -> str | None:
        raise KeyboardInterrupt

    monkeypatch.setattr(walk.snap, "wait_for_serving", interrupted)
    monkeypatch.setattr(walk, "environment_problems", lambda root: [])
    monkeypatch.setattr(walk, "prepare", lambda *a, **k: walked)
    monkeypatch.setattr(walk, "INTERRUPT_GRACE_S", 0.2)

    assert walk.main(["demo-sample"]) == 130

    assert stopped == [child]


def test_a_second_ctrl_c_while_the_server_is_stopped_kills_it(
    walk: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    walked = _a_walk(walk, tmp_path)
    child = _Child(interrupt_on_first_poll=True, ends_by_itself=False)
    _servers(walk, monkeypatch, child)
    monkeypatch.setattr(walk, "INTERRUPT_GRACE_S", 0.1)

    def interrupted(server: Any) -> Any:
        raise KeyboardInterrupt

    monkeypatch.setattr(walk.snap, "stop_server", interrupted)

    with pytest.raises(KeyboardInterrupt):
        walk.serve(walked, 5006)

    assert child.killed


def test_a_server_that_does_not_serve_is_exit_1_with_the_end_of_its_log(
    walk: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    walked = _a_walk(walk, tmp_path)
    code = "print('port 5006 is in use; choose another'); raise SystemExit(3)"
    monkeypatch.setattr(
        walk.snap,
        "server_command",
        lambda *args, **kwargs: [sys.executable, "-c", code],
    )

    assert walk.serve(walked, 5006) == 1

    err = capsys.readouterr().err
    assert "exit 3" in err
    assert "port 5006 is in use" in err


# --- the skills -------------------------------------------------------------


@pytest.mark.parametrize("name", ["ui-check", "hardware-session"])
def test_both_skills_name_the_command(name: str) -> None:
    text = (ROOT / ".claude" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")

    assert "python scripts/dev/walk_stand.py <" in " ".join(text.split())
