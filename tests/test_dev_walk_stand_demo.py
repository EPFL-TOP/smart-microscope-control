"""``scripts/dev/walk_stand.py`` on the demo devices: the walk and ``ui_snap.py`` prepare alike, and the served page takes the walk past the point where the owner's ended (#1215).

The last test needs a Chromium that launches: it installs none, and is skipped without one
(CI has none). It is ``wallclock``, so that it does not run beside the parallel suite of CI.
"""

from __future__ import annotations

import contextlib
import importlib.util
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.demo

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dev" / "walk_stand.py"
_SERVING = re.compile(r"operator's tool: http://localhost:(\d+)/")


@pytest.fixture(scope="module")
def walk() -> ModuleType:
    spec = importlib.util.spec_from_file_location("walk_stand_demo_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _need_the_demo_devices_and_the_page(mm_available: bool) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    if os.environ.get("SMC_REQUIRE_UI"):
        import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
    else:
        pytest.importorskip("panel")


@pytest.mark.parametrize(
    ("stand", "lapse", "state"),
    [
        ("demo-sample-rough", False, "tool-focus-enlarged"),
        ("demo-zeiss", True, "tool-lapse-focus"),
    ],
)
def test_the_walk_prepares_the_copy_and_keeps_the_calibrations_ui_snap_does(
    walk: ModuleType,
    mm_available: bool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stand: str,
    lapse: bool,
    state: str,
) -> None:
    _need_the_demo_devices_and_the_page(mm_available)
    snap = walk.snap
    out = tmp_path / "out"
    out.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    args = snap.build_parser().parse_args(["--stand", stand, "--out", str(out)])
    # ``_serve_tool`` as ``/ui-check`` runs it, its seed real; its server and its page faked.
    monkeypatch.setattr(
        snap, "server_command", lambda *a, **k: [sys.executable, "-c", ""]
    )
    monkeypatch.setattr(snap, "wait_for_serving", lambda child, log: None)
    monkeypatch.setattr(
        snap, "drive_tool", lambda pw, context, **kw: ([], [], Counter())
    )

    def ended(child: subprocess.Popen[bytes]) -> None:
        child.wait(timeout=60)

    monkeypatch.setattr(snap, "stop_server", ended)

    records, _, _, _ = snap._serve_tool(
        args,
        SimpleNamespace(),
        MagicMock(),
        snap.stand_profile(stand),
        out,
        work,
        [snap.StatePlan(state, True)],
        lapse=lapse,
    )
    walked = walk.prepare(stand, tmp_path / "walks", now=datetime.now())

    # A seed that failed would leave the state not reached, with the reason.
    assert records == [], (out / "chain.log").read_text(encoding="utf-8")
    theirs = work / ("tool-lapse" if lapse else "tool")
    assert walked.profile.read_bytes() == (theirs / walked.profile.name).read_bytes()
    for cfg in walked.folder.glob("*.cfg"):
        assert cfg.read_bytes() == (theirs / cfg.name).read_bytes()

    def kept(store: Path, kind: str) -> list[str]:
        return sorted(
            path.relative_to(store).as_posix() for path in store.rglob(f"{kind}@*")
        )

    ours = walked.folder / "stand-data"
    calibrations = kept(theirs / "stand-data", "camera-calibration")
    assert kept(ours, "camera-calibration") == calibrations
    assert len(calibrations) == (2 if stand in snap.DARK_STANDS else 1)
    # The times made up for the picture are the script's alone.
    assert kept(ours, "recipe-times") == []
    assert bool(kept(theirs / "stand-data", "recipe-times")) is (
        stand in snap.DARK_STANDS
    )
    # What the page will open on: a plate with no document and no file.
    assert not list(walked.run_doc.parent.iterdir())


@contextlib.contextmanager
def _served(
    stand: str, tmp_path: Path
) -> Iterator[tuple[subprocess.Popen[bytes], int, Path]]:
    """The command serving ``stand``, in a session of its own: the process, its port and the walk's folder.

    Whatever a test does, the whole group is killed at the end, so that a failing test leaves no
    server behind (FM-35).
    """
    output = tmp_path / "walk-output.txt"
    # No stand file of this PC's decides whether the actions are recorded (m5 §44 D9).
    env = {
        **os.environ,
        "SMC_STAND_DATA": str(tmp_path / "sentinel"),
        "SMC_STAND_FILE": str(tmp_path / "no-stand.toml"),
    }
    with output.open("wb") as log:
        command = subprocess.Popen(
            [sys.executable, str(SCRIPT), stand, "--out", str(tmp_path / "walks")],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        deadline = time.monotonic() + 120.0
        while (found := _SERVING.search(output.read_text(encoding="utf-8"))) is None:
            text = output.read_text(encoding="utf-8")
            assert command.poll() is None, text
            assert time.monotonic() < deadline, text
            time.sleep(0.2)
        (folder,) = (tmp_path / "walks" / stand).iterdir()
        yield command, int(found[1]), folder
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(command.pid, signal.SIGKILL)
        command.wait(timeout=10)


def _end_as_a_terminal_does(command: subprocess.Popen[bytes]) -> None:
    """Ctrl-C reaches the command and the server it started: the whole group."""
    os.killpg(command.pid, signal.SIGINT)
    assert command.wait(timeout=60) == 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: ended with SIGINT")
def test_the_command_serves_the_prepared_stand_until_ctrl_c(
    mm_available: bool, tmp_path: Path
) -> None:
    _need_the_demo_devices_and_the_page(mm_available)

    with _served("demo-sample-rough", tmp_path) as (command, port, folder):
        # A proxy of the machine must not answer for localhost.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://localhost:{port}/", timeout=30) as response:
            assert response.status == 200
        _end_as_a_terminal_does(command)

    sentinel = tmp_path / "sentinel"
    assert not sentinel.exists() or not list(sentinel.iterdir())
    # Nothing was pressed: the plate folder holds the journal of the page opened and no
    # run document, which a folder of its own may hold (m5 §44 D11).
    assert [path.name for path in (folder / "plate").iterdir()] == ["run.journal.jsonl"]
    # No server left: nothing answers on its port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        assert probe.connect_ex(("localhost", port)) != 0


@pytest.mark.wallclock
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: ended with SIGINT")
@pytest.mark.parametrize(
    ("stand", "goal"),
    [
        # Past `calibrate-map`, where the owner's walk ended: B3's plane question.
        ("demo-sample-rough", "tool-ask-plane"),
        ("demo-zeiss-rough", "tool-lapse-focus"),
    ],
)
def test_the_served_walk_passes_the_kept_calibrations_in_a_headless_browser(
    walk: ModuleType,
    mm_available: bool,
    tmp_path: Path,
    stand: str,
    goal: str,
) -> None:
    sync_api = pytest.importorskip("playwright.sync_api")
    _need_the_demo_devices_and_the_page(mm_available)
    snap = walk.snap
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"Chromium does not launch: {snap._first_line(str(exc))}")
        try:
            with _served(stand, tmp_path) as (command, port, folder):
                states = snap.with_needs((goal,), stand)
                plans = [
                    p
                    for p in snap.plan_states(stand, results=False)
                    if p.name in states
                ]
                driven = snap.Stand(
                    sys.executable,
                    folder / "unused.toml",
                    folder / "plate" / "run.json",
                    tmp_path / "chain.log",
                    {},
                    sample=snap.SAMPLES[stand],
                    holds_a_lock=stand not in snap.ONE_SHOT_STANDS,
                    first_lock_refused=stand in snap.FIRST_LOCK_REFUSED_STANDS,
                    focuses_the_forty=stand in snap.FORTY_SHALLOW_STANDS,
                    finds_plate=stand in snap.FINDS_PLATE_STANDS,
                )
                shots = tmp_path / "shots"
                shots.mkdir()
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                try:
                    records, errors, _ = snap.drive_tool(
                        sync_api,
                        context,
                        port=port,
                        plans=plans,
                        stand=driven,
                        out=shots,
                    )
                finally:
                    context.close()
                assert [r.name for r in records] == [p.name for p in plans]
                assert [r.reason for r in records if not r.reached] == []
                assert errors == []
                server = (folder / "server.log").read_text(
                    encoding="utf-8", errors="replace"
                )
                assert snap.server_errors(server) == []
                _end_as_a_terminal_does(command)
        finally:
            browser.close()
