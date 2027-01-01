"""scripts/dev/ui_snap.py looks at the plate page of a stand that can move a stage.

No browser and no ``smc ui`` here: the guard, the commands the script builds, the
waits and the stop are pinned on their own; the page itself is looked at by
running the script (``/ui-check``).
"""

import importlib.util
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
POSIX_ONLY = pytest.mark.skipif(
    os.name == "nt", reason="a child cannot be sent Ctrl-C on Windows"
)

#: A child that says it is ready and then waits, for at most a minute so that a
#: failing test cannot leave it behind for long (FM-86). It restores the default
#: SIGINT itself: a suite started from a background shell would otherwise hand it
#: SIGINT as ignored, which is the very failure FM-160 describes.
_WAITS_FOR_SIGINT = (
    "import signal, sys, time\n"
    "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)
_IGNORES_SIGINT = (
    "import signal, sys, time\n"
    "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)
_WAITS = "import time\nprint('ready', flush=True)\ntime.sleep(60)\n"
#: What `smc ui` does on Ctrl-C: the interrupt is caught, the page is closed, exit 0.
_EXITS_ZERO_ON_SIGINT = (
    "import signal, sys, time\n"
    "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
    "print('ready', flush=True)\n"
    "try:\n"
    "    time.sleep(60)\n"
    "except KeyboardInterrupt:\n"
    "    sys.exit(0)\n"
)
_IGNORES_SIGINT_AND_SIGTERM = (
    "import signal, time\n"
    "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)


@pytest.fixture(scope="module")
def snap():
    spec = importlib.util.spec_from_file_location(
        "ui_snap_script", ROOT / "scripts" / "dev" / "ui_snap.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def children():
    """Real children of a test; whatever is still alive at the end is killed."""
    started: list[subprocess.Popen[bytes]] = []
    yield started
    for child in started:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)


@pytest.fixture
def popen_log(snap, monkeypatch):
    """Every child the script starts, so that a test can ask whether it is dead.

    Whatever is still alive at the end is killed (FM-86: a failing test must not
    leave a plugin that sleeps for a minute behind).
    """
    started: list[subprocess.Popen[bytes]] = []
    real = subprocess.Popen

    class Recorded(real):  # type: ignore[valid-type, misc]
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            started.append(self)

    monkeypatch.setattr(snap.subprocess, "Popen", Recorded)
    yield started
    for child in started:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)


def _start(children, tmp_path: Path, code: str) -> subprocess.Popen[bytes]:
    """Start ``python -c code`` and return once it has printed ``ready``."""
    log = tmp_path / f"child-{len(children)}.log"
    with log.open("wb") as out:
        child = subprocess.Popen(
            [sys.executable, "-c", code], stdout=out, stderr=subprocess.STDOUT
        )
    children.append(child)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if "ready" in log.read_text(encoding="utf-8", errors="replace"):
            return child
        assert child.poll() is None, "the child ended before it was ready"
        time.sleep(0.05)
    raise AssertionError("the child was not ready within 30 s")


class _Untouchable:
    """A profiles directory that fails the test when anything is built from it."""

    def __truediv__(self, other: object) -> Path:
        raise AssertionError(f"the guard read a file ({other!r}) before it refused")


class _Clock:
    """The clock a module reads, owned by the test (FM-44): a wait moves it."""

    def __init__(self, limit: int = 200) -> None:
        self.now = 0.0
        self.calls = 0
        self.limit = limit

    def step(self, seconds: float) -> None:
        self.calls += 1
        assert self.calls <= self.limit, "the code under test never ends"
        self.now += seconds

    def namespace(self, sleeps: list[float] | None = None) -> SimpleNamespace:
        def sleep(seconds: float) -> None:
            if sleeps is not None:
                sleeps.append(seconds)
            self.step(seconds)

        return SimpleNamespace(monotonic=lambda: self.now, sleep=sleep)


class _SlicedProc:
    """A ``Popen`` whose ``wait`` blocks for its whole timeout, as Windows does."""

    def __init__(self, clock: _Clock, ends_after: int | None) -> None:
        self.clock = clock
        self.ends_after = ends_after
        self.timeouts: list[float | None] = []

    def wait(self, timeout: float | None = None) -> int:
        self.timeouts.append(timeout)
        assert timeout is not None, "a wait with no limit"
        if self.ends_after is not None and len(self.timeouts) > self.ends_after:
            return 0
        self.clock.step(timeout)
        raise subprocess.TimeoutExpired("child", timeout)


class _Child:
    """A child as ``poll`` sees it: ``None`` for each entry of ``states``, then an exit code."""

    def __init__(self, *polls: int | None) -> None:
        self.polls = list(polls)

    def poll(self) -> int | None:
        return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]


class _Immortal:
    """A child that no signal ends: ``wait`` always times out, on the test's clock."""

    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.sent: list[int] = []
        self.terminated = False
        self.killed = False

    def poll(self) -> None:
        return None

    def send_signal(self, number: int) -> None:
        self.sent.append(number)

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        assert timeout is not None, "a wait with no limit"
        self.clock.step(timeout)
        raise subprocess.TimeoutExpired("child", timeout)


class _FakeError(Exception):
    """Stands for ``playwright.sync_api.Error`` in the driver's own tests."""


def _fake_page(
    *, fails_on_button: str | None = None, fails_on_fill: bool = False
) -> MagicMock:
    """A page on which every control is there, and the button whose name is
    ``fails_on_button`` (a string, or a step's ``"3. Wells"``) times out when it is
    clicked (or the Wells box when it is filled, with ``fails_on_fill``), with the
    first line Playwright gives."""
    page = MagicMock()
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.all_inner_texts.return_value = ["a pane"]
    page.get_by_label.return_value.count.return_value = 0
    # The *Plate lies* select's two options (m5 §26 D3): the `turned` state takes the second,
    # and fails, naming the select, on a select that offers fewer.
    page.get_by_label.return_value.locator.return_value.all_inner_texts.return_value = [
        "A1 at the back left",
        "A1 at the front right",
    ]
    # What BokehJS answers `well-framed`'s probe (m5 §24.6): the map's ranges, the page point
    # of the frame and the image's title.
    page.evaluate.return_value = dict(MAP_PROBE)
    if fails_on_fill:
        page.get_by_label.return_value.fill.side_effect = _FakeError(
            "Locator.fill: Timeout 10000ms exceeded.\nCall log:\n  - waiting"
        )

    def get_by_role(role: str, name: object = None, **kwargs: object) -> MagicMock:
        found = MagicMock()
        text = getattr(name, "pattern", name)
        # A step's name is a regular expression, written ``^3\. Wells``: compared as
        # the name a user reads, ``3. Wells``.
        text = str(text).removeprefix("^").replace("\\.", ".")
        if fails_on_button is not None and text == fails_on_button:
            found.click.side_effect = _FakeError(
                "Locator.click: Timeout 10000ms exceeded.\nCall log:\n  - waiting"
            )
        return found

    page.get_by_role.side_effect = get_by_role
    return page


#: What a seed that was to fail says when it did (``Stand.run_failing``'s return).
FAILING_SEED = "camera-calibration exited 1: the frames barely correlate"

#: BokehJS's answer to ``well-framed``'s probe on the fake page: the map's ranges, the point.
MAP_PROBE = {
    "x0": -60000.0,
    "x1": 60000.0,
    "y0": -40000.0,
    "y1": 40000.0,
    "px": 300.0,
    "py": 400.0,
    "title": "B2 B2_0000; 3 cells",
}


#: The chain's first frame as ``Stand.first_frame`` gives it: the frame, its readback, its well's outline.
_FIRST_FRAME = SimpleNamespace(
    well="B2",
    name="B2_0000",
    x_um=9000.0,
    y_um=4500.0,
    outline=(6000.0, 1500.0, 12000.0, 7500.0),
)


def _fake_stand(run_chain=lambda steps: None, **kw: object) -> SimpleNamespace:
    """A stand that runs nothing: its chain is ``run_chain``, its failing seed fails as the tool does, its camera images ``demo-sample``'s plate (unless ``sample`` says another)."""
    fields: dict[str, object] = {
        "run_chain": run_chain,
        "run_failing": lambda step: FAILING_SEED,
        "images_sample": True,
        # The module is the `snap` fixture's, registered under this name when it loads.
        "sample": sys.modules["ui_snap_script"].DEMO_SAMPLE,
        "holds_a_lock": True,
        # Whether its first lock does not come (``Stand.first_lock_refused``, #1070).
        "first_lock_refused": False,
        # Whether the walk focuses the 40x and shows the plate (``Stand.focuses_the_forty`` and
        # ``finds_plate``, #1156). Its Z is set (``z_in_doubt``, #1233).
        "focuses_the_forty": False,
        "finds_plate": False,
        "z_in_doubt": False,
        # Where `tool-marks`' click placed each well's mark (``Stand.mark_taps``).
        "mark_taps": {},
        "viewport": (1280, 800),
        "first_frame": lambda: _FIRST_FRAME,
        "scanned_frame": None,
        "map_ranges": None,
    }
    fields.update(kw)
    return SimpleNamespace(**fields)


def _the_dark_profile_is_not_read(
    snap: Any, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[Path, Path]]:
    """``dark_profile`` replaced by a fake that reads nothing: the tests that serve a stand give ``/p``, which is no file.

    The fake returns ``<folder>/p-dark.toml`` and records ``(profile, folder)`` for each call.
    """
    calls: list[tuple[Path, Path]] = []

    def fake(profile: Path, folder: Path) -> Path:
        calls.append((profile, folder))
        return folder / "p-dark.toml"

    monkeypatch.setattr(snap, "dark_profile", fake)
    # The embryos' copy (timelapse §4.4 D54) reads the profile as well: the same stand-in, its
    # calls kept in `EMBRYO_CALLS` for the test that serves `demo-zeiss`.
    EMBRYO_CALLS.clear()

    def embryos(profile: Path, folder: Path) -> Path:
        EMBRYO_CALLS.append((profile, folder))
        return folder / "p-embryos.toml"

    monkeypatch.setattr(snap, "embryo_profile", embryos)
    return calls


EMBRYO_CALLS: list[tuple[Path, Path]] = []


def _drive(snap, tmp_path: Path, page: MagicMock, run_chain):
    """``drive`` on a fake page, with the chain replaced by ``run_chain``."""
    context = MagicMock()
    context.new_page.return_value = page
    return snap.drive(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=snap.plan_states("demo-sample", results=True),
        stand_name="demo-sample",
        results=True,
        stand=_fake_stand(run_chain),
        out=tmp_path,
    )


# --- the guard -------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "nikon-ti2",
        "nikon-tie",
        "Demo",
        "demo-sample.toml",
        "../profiles/nikon-ti2",
        "",
        str(ROOT / "profiles" / "nikon-ti2.toml"),
    ],
)
def test_the_guard_refuses_every_stand_but_the_five_demos(snap, name) -> None:
    with pytest.raises(snap.RefusedStandError, match="not one of the demo stands"):
        snap.stand_profile(name, profiles_dir=_Untouchable())


def test_the_guard_refuses_a_demo_named_profile_that_names_a_config(
    snap, tmp_path
) -> None:
    text = (ROOT / "profiles" / "demo.toml").read_text(encoding="utf-8")
    assert 'config = ""' in text
    # The file exists, so the loader accepts the profile and the guard's own
    # check is the one that refuses it.
    (tmp_path / "x.cfg").write_text("", encoding="utf-8")
    (tmp_path / "demo.toml").write_text(
        text.replace('config = ""', 'config = "x.cfg"'), encoding="utf-8"
    )
    with pytest.raises(snap.RefusedStandError, match="Micro-Manager configuration"):
        snap.stand_profile("demo", profiles_dir=tmp_path)


def test_the_guard_refuses_a_demo_file_whose_profile_has_another_name(
    snap, tmp_path
) -> None:
    text = (ROOT / "profiles" / "demo.toml").read_text(encoding="utf-8")
    assert 'name = "demo"' in text
    (tmp_path / "demo.toml").write_text(
        text.replace('name = "demo"', 'name = "nikon-ti2"'), encoding="utf-8"
    )
    with pytest.raises(snap.RefusedStandError, match="names itself 'nikon-ti2'"):
        snap.stand_profile("demo", profiles_dir=tmp_path)


def test_the_guard_refuses_a_stand_whose_file_is_missing_or_does_not_load(
    snap, tmp_path
) -> None:
    with pytest.raises(snap.RefusedStandError, match="does not exist"):
        snap.stand_profile("demo", profiles_dir=tmp_path)
    (tmp_path / "demo.toml").write_text("[microscope\n", encoding="utf-8")
    with pytest.raises(snap.RefusedStandError, match="does not load"):
        snap.stand_profile("demo", profiles_dir=tmp_path)


@pytest.mark.parametrize(
    "name",
    ["demo", "demo-sample", "demo-zeiss", "demo-sample-rough", "demo-zeiss-rough"],
)
def test_the_guard_returns_the_repos_own_file_by_absolute_path(snap, name) -> None:
    path = snap.stand_profile(name)
    assert path.is_absolute()
    assert path == snap.PROFILES_DIR / f"{name}.toml"
    assert snap.PROFILES_DIR.is_relative_to(ROOT)
    assert path.is_file()


def test_the_allowed_stands_are_the_five_demos_and_nothing_else(snap) -> None:
    # `demo-sample-rough` (#1066) is `demo-sample` over a FakeCore that misbehaves: no adapter.
    # `demo-zeiss-rough` (#1156) is `demo-zeiss` over a FakeMTB that misbehaves: no DLL.
    assert snap.ALLOWED_STANDS == (
        "demo-sample",
        "demo",
        "demo-zeiss",
        "demo-sample-rough",
        "demo-zeiss-rough",
    )


def _zeiss_like_copy(
    tmp_path: Path, *, config: str, drop: str | None = None, literal: bool = False
) -> Path:
    """A copy of ``demo-zeiss.toml`` in ``tmp_path/profiles`` with its ``config`` changed and, for ``drop`` (``[sample]``), one table left out; its own ``.cfg`` beside it.

    ``literal`` writes the ``config`` as a TOML literal string, the way a Windows PC writes a path
    with backslashes (a basic string would read them as escapes).
    """
    text = (ROOT / "profiles" / "demo-zeiss.toml").read_text(encoding="utf-8")
    assert 'config = "demo-zeiss.cfg"' in text
    quote = "'" if literal else '"'
    text = text.replace('config = "demo-zeiss.cfg"', f"config = {quote}{config}{quote}")
    if drop is not None:
        start = text.index(f"\n{drop}\n")
        end = text.index("\n# What this stand suggests", start)
        text = text[:start] + text[end:]
        assert drop not in text
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "demo-zeiss.toml").write_text(text, encoding="utf-8")
    (folder / "demo-zeiss.cfg").write_text("", encoding="utf-8")
    (tmp_path / "elsewhere.cfg").write_text("", encoding="utf-8")
    return folder


def test_the_guard_serves_a_cfg_only_with_a_fake_mtb_and_a_sample_beside_it(
    snap, tmp_path
) -> None:
    # The unchanged copy is the repository's own file: served by absolute path.
    folder = _zeiss_like_copy(tmp_path, config="demo-zeiss.cfg")
    assert (
        snap.stand_profile("demo-zeiss", profiles_dir=folder)
        == (folder / "demo-zeiss.toml").resolve()
    )


def test_the_guard_refuses_a_fake_mtb_stand_whose_camera_is_not_the_demos(
    snap, tmp_path
) -> None:
    # `[sample]` is what holds the camera to the demo's at open (m1 §8 rule 1): a `.cfg` with
    # a `[fake_mtb]` and no `[sample]` could name a real camera.
    folder = _zeiss_like_copy(tmp_path, config="demo-zeiss.cfg", drop="[sample]")
    from smc.hardware.profile import Profile

    loaded = Profile.load(folder / "demo-zeiss.toml")
    assert loaded.fake_mtb is not None
    assert loaded.sample is None
    with pytest.raises(snap.RefusedStandError, match="Micro-Manager configuration"):
        snap.stand_profile("demo-zeiss", profiles_dir=folder)


def test_the_guard_refuses_a_cfg_that_is_not_beside_the_profile(snap, tmp_path) -> None:
    # A `config` that climbs out of the profile's directory names a file the checkout does not
    # own (the loader accepts it: it only resolves the path).
    folder = _zeiss_like_copy(tmp_path, config="../elsewhere.cfg")
    with pytest.raises(snap.RefusedStandError, match="not a file beside the profile"):
        snap.stand_profile("demo-zeiss", profiles_dir=folder)


def test_the_guards_refusals_name_the_config_as_typed_with_its_backslashes(
    snap, tmp_path
) -> None:
    # FM-288: a path the operator wrote with backslashes (a TOML literal string, as a Windows PC
    # writes it) is named as typed, not as a repr that doubles each of them.
    def touch(folder: Path, typed: str) -> None:
        # The loader wants the file: a name with a backslash on POSIX, a path under `folder`
        # on Windows, so the parent is made either way.
        target = folder / typed
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    no_sample = _zeiss_like_copy(
        tmp_path / "a", config=r"dir\x.cfg", drop="[sample]", literal=True
    )
    touch(no_sample, r"dir\x.cfg")
    with pytest.raises(snap.RefusedStandError) as first:
        snap.stand_profile("demo-zeiss", profiles_dir=no_sample)
    assert r"configuration ('dir\x.cfg')" in str(first.value)
    climbing = _zeiss_like_copy(
        tmp_path / "b", config=r"../elsewhere\x.cfg", literal=True
    )
    touch(climbing, r"../elsewhere\x.cfg")
    with pytest.raises(snap.RefusedStandError) as second:
        snap.stand_profile("demo-zeiss", profiles_dir=climbing)
    assert r"configuration ('../elsewhere\x.cfg')" in str(second.value)
    assert "\\\\" not in str(first.value) + str(second.value)


# --- the commands ----------------------------------------------------------


def test_the_server_always_runs_dry_on_the_guarded_profile(snap) -> None:
    profile = snap.stand_profile("demo-sample")
    command = snap.server_command("py", profile, Path("/work/run.json"), 5555)
    assert command[:5] == ["py", "-m", "smc.cli", "ui", "plate"]
    assert "--dry-run" in command
    assert command[command.index("-p") + 1] == str(profile)
    assert command[command.index("--run-doc") + 1] == str(Path("/work/run.json"))
    assert command[command.index("--port") + 1] == "5555"


def test_the_tools_server_is_served_without_dry_run_on_the_guarded_profile(
    snap,
) -> None:
    # m5 §30.8 D22: a dry run's scan takes no frame and reports nothing, so the tool's two
    # states are served without `--dry-run`, on the repository's own demo profile only.
    profile = snap.stand_profile("demo-sample")
    command = snap.server_command(
        "py", profile, Path("/work/tool/run.json"), 5556, dry_run=False
    )
    assert command[:5] == ["py", "-m", "smc.cli", "ui", "plate"]
    assert "--dry-run" not in command
    assert command[command.index("-p") + 1] == str(profile)
    assert command[command.index("--run-doc") + 1] == str(Path("/work/tool/run.json"))
    assert command[command.index("--port") + 1] == "5556"
    # The default is still the dry run (the bench's states).
    assert "--dry-run" in snap.server_command("py", profile, Path("/r.json"), 1)


def test_the_tool_states_are_the_twenty_five_in_the_order_of_their_servers(
    snap,
) -> None:
    # m5 §30.8 D22 (#888): the scan states, on a server that is not in dry run, and §30.11 D49
    # (#927): the well's mosaic after the going screen, which the STOP of the going screen
    # interrupted; §30.2 D11 (#859): the five of the dry-run server, `tool-closed-short` second
    # (the stand is open after the next state's Connect); §30.9 D27 (#911): `tool-focus-short`
    # after `tool-focus`; §31 D12 (#745): `tool-focus-condenser` after `tool-focus-short` and
    # before the dry run's end, which presses the screen's button; §33 D13 (#950): the two
    # folder states on the plate screen, after `tool-wells` and before `tool-focus`, which
    # answers the plate's question and so fixes the folder; §34 D13 (#947): the two choice
    # states after the well's mosaic, on the same server: the recipe goes on by itself after
    # the map and stops at the choice of the fields; timelapse D36 (#861): `tool-recipe` on the
    # closed plate screen after `tool-closed-short`, and the time-lapse's `tool-marks` on a
    # server of its own, last; §30.15 D108 (#1042): `tool-ask-plane` between
    # `tool-focus-enlarged` and `tool-going-scan` (B3's plane question, photographed before it
    # is confirmed) and `tool-going-offline` between `tool-well-mosaic` and `tool-choice` (the
    # fields' going screen, which says the stand does not move); §35 D9 (#868): `tool-lacks`
    # after `tool-recipe`, before the states that need a press a stand that lacks no longer offers;
    # §37 D9 (#1056): the choice's second view, `tool-shift` and `tool-shift-620`, after
    # `tool-choice-band` on the same server, the second at the stand's height.
    # timelapse §4.3 D44 (#1067): `tool-mark-driven` after `tool-marks`, on the same server: a
    # click on a mark with Drive armed, which sends the stage there. §4.4 D54 (#1068):
    # `tool-mark-visited` between them: the proposals ticked and *Next* pressed. m5 §36 D15
    # (#1074): the field editor's after the shift's, on the same server: their edits change no
    # state before. m5 §41 D11 (#1075): `tool-edit-cells` after `tool-edit`, the cells' classes
    # corrected on the frame. timelapse §4.9 (#1233): `tool-lapse-plate`, the plate's card
    # while Z is in doubt, before anything answers it, and `tool-lapse-end` last, since
    # *Chosen: go on* leaves the marks screen. timelapse §4.10 D96 (#1073): before it
    # `tool-lapse-imaging`, which presses that button and reads the time-lapse's progress.
    assert snap.TOOL_SCAN_STATES == (
        "tool-focus-enlarged",
        "tool-lock-refused",
        "tool-ask-plane",
        "tool-going-scan",
        "tool-well-mosaic",
        "tool-going-offline",
        "tool-choice",
        "tool-choice-band",
        "tool-shift",
        "tool-shift-620",
        "tool-edit",
        "tool-edit-cells",
        "tool-edit-moved",
        "tool-edit-620",
    )
    assert snap.TOOL_CHOICE_STATES == ("tool-choice", "tool-choice-band")
    assert snap.TOOL_SHIFT_STATES == ("tool-shift", "tool-shift-620")
    assert snap.TOOL_EDIT_STATES == (
        "tool-edit",
        "tool-edit-cells",
        "tool-edit-moved",
        "tool-edit-620",
    )
    assert snap.TOOL_DRY_STATES == (
        "tool-closed",
        "tool-closed-short",
        "tool-recipe",
        "tool-lacks",
        "tool-wells",
        "tool-folder-refused",
        "tool-folder-used",
        "tool-focus",
        "tool-focus-short",
        "tool-focus-condenser",
        "tool-dry-end",
    )
    assert snap.TOOL_LAPSE_STATES == (
        "tool-lapse-plate",
        "tool-lapse-focus",
        "tool-lapse-going",
        "tool-halted",
        "tool-marks",
        "tool-marks-620",
        "tool-mark-visited",
        "tool-mark-keys",
        "tool-mark-driven",
        "tool-lapse-imaging",
        "tool-lapse-end",
    )
    assert (
        *snap.TOOL_SCAN_STATES,
        *snap.TOOL_DRY_STATES,
        *snap.TOOL_LAPSE_STATES,
    ) == snap.TOOL_STATES
    assert snap.STATE_NAMES[-36:] == snap.TOOL_STATES
    assert snap.STATE_NAMES[-37] == "stand-failed-620"
    assert len(snap.STATE_NAMES) == 53
    # The short ones put the viewport back: the condenser's state photographs the focus screen
    # at the stand's height, where the row, the line and the maps must all lie (§31 D6, D12),
    # the plane question's the card above them (§30.15 D107, D108) and the shift view's the
    # bar, the picture and the three lines under it (§37 D9).
    assert snap.TOOL_SHORT_STATES == (
        "tool-lock-refused",
        "tool-ask-plane",
        "tool-shift-620",
        "tool-edit-620",
        "tool-closed-short",
        "tool-focus-short",
        "tool-focus-condenser",
        "tool-lapse-plate",
        "tool-marks-620",
    )
    assert snap.TOOL_CLOSED_STATES == (
        "tool-closed",
        "tool-closed-short",
        "tool-recipe",
    )
    # A state goes on from the one it names; the closed ones and `tool-wells` start from the
    # page as it opens, so a failure of `tool-closed-short` blocks nothing, and a failed
    # `tool-focus-condenser` blocks nothing either: the dry run's end goes on from the focus.
    # The folder states are independent of each other (the refusal changes nothing, the use
    # keeps the wells) and each needs only the plate screen `tool-wells` reaches.
    assert snap.TOOL_NEEDS == {
        "tool-lock-refused": "tool-focus-enlarged",
        "tool-ask-plane": "tool-focus-enlarged",
        "tool-going-scan": "tool-ask-plane",
        "tool-well-mosaic": "tool-going-scan",
        "tool-going-offline": "tool-well-mosaic",
        "tool-choice": "tool-well-mosaic",
        "tool-choice-band": "tool-choice",
        "tool-shift": "tool-choice",
        "tool-shift-620": "tool-choice",
        "tool-edit": "tool-choice",
        "tool-edit-cells": "tool-edit",
        "tool-edit-moved": "tool-edit",
        "tool-edit-620": "tool-edit",
        "tool-folder-refused": "tool-wells",
        "tool-folder-used": "tool-wells",
        "tool-focus": "tool-wells",
        "tool-focus-short": "tool-focus",
        "tool-focus-condenser": "tool-focus",
        "tool-dry-end": "tool-focus",
        "tool-lapse-going": "tool-lapse-focus",
        "tool-halted": "tool-lapse-going",
        "tool-marks": "tool-halted",
        "tool-marks-620": "tool-marks",
        "tool-mark-visited": "tool-marks",
        "tool-mark-keys": "tool-mark-visited",
        "tool-mark-driven": "tool-marks",
        "tool-lapse-imaging": "tool-mark-visited",
        "tool-lapse-end": "tool-mark-visited",
    }


def test_the_tool_states_are_reached_on_demo_sample_but_tool_lacks_which_nothing_there_draws(
    snap,
) -> None:
    # m5 §35 D9 (#868): `demo-sample` gives the recipe everything it needs, so the card that
    # says what a stand lacks is never drawn there: `tool-lacks` is named with that reason, and
    # every other tool state is reached, but `tool-lock-refused` (#1169): its first lock comes,
    # so there is no refused lock to photograph, and `tool-lapse-plate` (#1233): its Z is set.
    sample = snap.plan_states("demo-sample", results=True)
    not_drawn = {
        "tool-lacks": snap.NOTHING_LACKS,
        "tool-lock-refused": snap.LOCK_COMES,
        "tool-lapse-plate": snap.Z_IS_SET,
    }
    assert [(p.name, p.reachable, p.reason) for p in sample[-36:]] == [
        (name, name not in not_drawn, not_drawn.get(name)) for name in snap.TOOL_STATES
    ]
    assert snap.NOTHING_LACKS == "demo-sample lacks nothing the recipe needs"
    # A chain that failed, and `--no-results`, leave the tool's states as they were: they read
    # none of it.
    failed = snap.plan_states(
        "demo-sample", results=True, chain_failure="cells exited 1: no detector"
    )
    skipped = snap.plan_states("demo-sample", results=False)
    for plans in (failed, skipped):
        assert [(p.name, p.reachable, p.reason) for p in plans[-36:]] == [
            (p.name, p.reachable, p.reason) for p in sample[-36:]
        ]


def test_every_state_after_the_stop_is_walked_on_the_rough_stand_now_that_its_xy_travels(
    snap,
) -> None:
    # #1156, m1 §8 D23: the rough stand's XY travels as the demo's does, so the STOP of
    # `tool-going-scan` catches the map's scan and `tool-well-mosaic` has its *Resume*: every
    # state is planned as on `demo-sample`. Before, its XY moved at once (#1066) and the nine
    # states after that STOP were named not reached.
    from smc.hardware.profile import RoughSection
    from smc.testing.rough_stand import rough_core

    assert rough_core(RoughSection(like="nikon-ti2")).hasProperty("XY", "Velocity")
    rough = snap.plan_states("demo-sample-rough", results=True)
    sample = snap.plan_states("demo-sample", results=True)
    # But `tool-lock-refused` (#1169), which only the rough stand's refused first lock draws.
    assert [(p.name, p.reachable, p.reason) for p in rough] == [
        (p.name, True, None)
        if p.name == "tool-lock-refused"
        else (p.name, p.reachable, p.reason)
        for p in sample
    ]
    after_the_stop = {"tool-well-mosaic", "tool-going-offline", "tool-edit-620"}
    assert all(p.reachable for p in rough if p.name in after_the_stop)


def test_the_rough_stands_dry_run_passes_the_maps_engage_so_tool_dry_end_is_reached(
    snap,
) -> None:
    # #1132, m2 §12.15 D35: the rough stand declares `engage_drives_z_to_offset`, as the Ti2-E
    # does, and a dry run locks nothing by hand, so the map's engage, which only repeats a lock,
    # is the commanded outcome there, with every misbehaviour on and with every entry off. The
    # walk reaches `tool-dry-end` again, so the stand names no state for it.
    from smc.hardware import Microscope
    from smc.hardware.capabilities import Autofocus
    from smc.hardware.profile import Profile
    from smc.testing.rough_stand import NIKON_TI2

    rough = Profile.load(snap.PROFILES_DIR / "demo-sample-rough.toml")
    assert rough.rough is not None
    assert rough.autofocus.engage_drives_z_to_offset is True
    every_entry_off = rough.model_copy(
        update={
            "rough": rough.rough.model_copy(
                update={"off": tuple(entry.name for entry in NIKON_TI2)}
            )
        }
    )
    for profile in (rough, every_entry_off):
        stand = Microscope.open(profile, dry_run=True)
        try:
            autofocus = stand.require(Autofocus)
            assert autofocus.engage(first_lock=False) is True
            assert autofocus.is_engaged() is False
        finally:
            stand.close()
    assert "demo-sample-rough" not in snap.STAND_CANNOT
    rough_states = snap.plan_states("demo-sample-rough", results=True)
    assert next(p for p in rough_states if p.name == "tool-dry-end").reachable


def test_the_plain_demo_reaches_tool_lacks_and_names_every_other_tool_state_with_its_reason(
    snap,
) -> None:
    # The plain demo has no sample to register the plate from, and its profile lacks what the
    # recipe reads, so the page opens on the card that says so, with no Connect button: its
    # three closed screens have none to show, `tool-lacks` photographs the page, and every
    # state that goes on from a press is named `NEEDS_REFUSED` (the condenser's and the two
    # folder states among them, never skipped). The scan and time-lapse servers register the
    # plate from a sample the demo has not: their reason is the older one.
    demo = snap.plan_states("demo", results=True)
    assert [(p.name, p.reachable, p.reason) for p in demo[-36:]] == [
        ("tool-focus-enlarged", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-lock-refused", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-ask-plane", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-going-scan", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-well-mosaic", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-going-offline", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-choice", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-choice-band", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-shift", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-shift-620", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-edit", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-edit-cells", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-edit-moved", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-edit-620", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-closed", False, snap.LACKS_AT_THE_START),
        ("tool-closed-short", False, snap.LACKS_AT_THE_START),
        ("tool-recipe", False, snap.LACKS_AT_THE_START),
        ("tool-lacks", True, None),
        ("tool-wells", False, snap.NEEDS_REFUSED),
        ("tool-folder-refused", False, snap.NEEDS_REFUSED),
        ("tool-folder-used", False, snap.NEEDS_REFUSED),
        ("tool-focus", False, snap.NEEDS_REFUSED),
        ("tool-focus-short", False, snap.NEEDS_REFUSED),
        ("tool-focus-condenser", False, snap.NEEDS_REFUSED),
        ("tool-dry-end", False, snap.NEEDS_REFUSED),
        ("tool-lapse-plate", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-lapse-focus", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-lapse-going", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-halted", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-marks", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-marks-620", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-mark-visited", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-mark-keys", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-mark-driven", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-lapse-imaging", False, snap.NO_SAMPLE_TO_REGISTER),
        ("tool-lapse-end", False, snap.NO_SAMPLE_TO_REGISTER),
    ]
    skipped = snap.plan_states("demo", results=False)
    assert [(p.name, p.reachable, p.reason) for p in skipped[-36:]] == [
        (p.name, p.reachable, p.reason) for p in demo[-36:]
    ]
    assert snap.NEEDS_REFUSED == (
        "the recipe is refused before its first step on this stand (#868)"
    )


def test_demo_zeiss_reaches_tool_lacks_the_two_time_lapse_states_and_nothing_else_that_needs_a_press(
    snap,
) -> None:
    # m5 §35 D9 (#868): the Zeiss-like stand's autofocus focuses one shot at a time, so the
    # default recipe (plate-to-nis) is refused on it once the stand is open: its closed screens
    # are as on `demo-sample` (nothing is judged on a closed stand's autofocus), `tool-lacks`
    # presses Connect and photographs the refusal, and every state of the first two servers that
    # goes on from a press is named `NEEDS_REFUSED`. The time-lapse recipe is not refused there
    # (timelapse §4.3 D44, #1067: the operator focuses by eye), so its three states, `tool-marks`
    # and the visit and the drive to a mark that go on from it, are reached on the third server.
    zeiss = snap.plan_states("demo-zeiss", results=True)
    assert [(p.name, p.reachable, p.reason) for p in zeiss[-36:]] == [
        ("tool-focus-enlarged", False, snap.NEEDS_REFUSED),
        ("tool-lock-refused", False, snap.NEEDS_REFUSED),
        ("tool-ask-plane", False, snap.NEEDS_REFUSED),
        ("tool-going-scan", False, snap.NEEDS_REFUSED),
        ("tool-well-mosaic", False, snap.NEEDS_REFUSED),
        ("tool-going-offline", False, snap.NEEDS_REFUSED),
        ("tool-choice", False, snap.NEEDS_REFUSED),
        ("tool-choice-band", False, snap.NEEDS_REFUSED),
        ("tool-shift", False, snap.NEEDS_REFUSED),
        ("tool-shift-620", False, snap.NEEDS_REFUSED),
        ("tool-edit", False, snap.NEEDS_REFUSED),
        ("tool-edit-cells", False, snap.NEEDS_REFUSED),
        ("tool-edit-moved", False, snap.NEEDS_REFUSED),
        ("tool-edit-620", False, snap.NEEDS_REFUSED),
        ("tool-closed", True, None),
        ("tool-closed-short", True, None),
        ("tool-recipe", True, None),
        ("tool-lacks", True, None),
        ("tool-wells", False, snap.NEEDS_REFUSED),
        ("tool-folder-refused", False, snap.NEEDS_REFUSED),
        ("tool-folder-used", False, snap.NEEDS_REFUSED),
        ("tool-focus", False, snap.NEEDS_REFUSED),
        ("tool-focus-short", False, snap.NEEDS_REFUSED),
        ("tool-focus-condenser", False, snap.NEEDS_REFUSED),
        ("tool-dry-end", False, snap.NEEDS_REFUSED),
        ("tool-lapse-plate", False, snap.Z_IS_SET),
        ("tool-lapse-focus", True, None),
        ("tool-lapse-going", True, None),
        ("tool-halted", True, None),
        ("tool-marks", True, None),
        ("tool-marks-620", True, None),
        ("tool-mark-visited", True, None),
        ("tool-mark-keys", True, None),
        ("tool-mark-driven", True, None),
        ("tool-lapse-imaging", True, None),
        ("tool-lapse-end", True, None),
    ]
    assert {"demo", "demo-zeiss", "demo-zeiss-rough"} == snap.REFUSED_STANDS
    assert {"demo"} == snap.LAPSE_REFUSED_STANDS
    # `demo-zeiss-rough` (#1156) is planned as `demo-zeiss`: `plate-to-nis` is refused there,
    # the time-lapse recipe is walked, and what the stand refuses the run names in the page's
    # words (none is listed here). Its Z alone is in doubt, so it alone has the card that asks
    # for the turn (#1233), and no time-lapse runs there to photograph (§4.10 D96).
    rough = snap.plan_states("demo-zeiss-rough", results=True)
    differs = {
        "tool-lapse-plate": (True, None),
        "tool-lapse-imaging": (False, snap.NO_LAPSE_IN_DOUBT),
    }
    assert [(p.name, p.reachable, p.reason) for p in rough] == [
        (p.name, *differs.get(p.name, (p.reachable, p.reason))) for p in zeiss
    ]


def test_the_stands_the_recipe_is_refused_on_are_the_ones_that_lack_something_and_the_sample_stand_lacks_nothing(
    snap, demo_zeiss_microscope
) -> None:
    # `REFUSED_STANDS`, `LAPSE_REFUSED_STANDS` and the reasons of `tool-lacks` are facts about the
    # profiles and about the autofocus of the stand (measured with `smc recipes check`, #868,
    # #1067): a profile that gains what it lacked, or an autofocus that gains a lock, must turn
    # this red, or `--stand demo` and `--stand demo-zeiss` would skip states with a false
    # reason, `demo-sample`, which lacks nothing, would no longer be the one that reaches them,
    # and the time-lapse states would be walked on a stand that refuses that recipe too.
    from smc.drive import recipe_stand_side
    from smc.hardware.profile import Profile
    from smc.recipes import (
        LACK_HOLDER_CENTRE,
        LACK_HOLDER_CENTRE_RESTARTS,
        LACK_MAP_OBJECTIVE,
        LACK_SCAN_OBJECTIVE,
        PLATE_TO_NIS,
        PLATE_TO_TIMELAPSE,
        lacks,
    )

    def on_a_closed_stand(name: str, needs: tuple[str, ...]) -> tuple[str, ...]:
        profile = Profile.load(snap.PROFILES_DIR / f"{name}.toml")
        return lacks(needs, recipe_stand_side(profile, None))

    assert on_a_closed_stand("demo", PLATE_TO_NIS.needs) == (
        LACK_MAP_OBJECTIVE,
        LACK_SCAN_OBJECTIVE,
        LACK_HOLDER_CENTRE,
    )
    assert on_a_closed_stand("demo-sample", PLATE_TO_NIS.needs) == ()
    assert on_a_closed_stand("demo-zeiss", PLATE_TO_NIS.needs) == ()
    # The rough Zeiss's XY restarts at each power-on, and this recipe asks for no well (#1153).
    assert on_a_closed_stand("demo-zeiss-rough", PLATE_TO_NIS.needs) == (
        LACK_HOLDER_CENTRE_RESTARTS,
    )
    from smc.hardware.capabilities import Autofocus

    # The Zeiss-like stand's lack is the one only an opened stand says.
    assert demo_zeiss_microscope.require(Autofocus).can_engage() is False
    assert {"demo", "demo-zeiss", "demo-zeiss-rough"} == snap.REFUSED_STANDS
    assert "demo-sample" not in snap.REFUSED_STANDS
    # The time-lapse recipe needs no autofocus lock (timelapse §4.3 D44): the plain demo lacks
    # its map objective and holder, and the other four lack nothing, opened or closed.
    assert on_a_closed_stand("demo", PLATE_TO_TIMELAPSE.needs) == (
        LACK_MAP_OBJECTIVE,
        LACK_HOLDER_CENTRE,
    )
    for name in (
        "demo-sample",
        "demo-zeiss",
        "demo-sample-rough",
        "demo-zeiss-rough",
    ):
        assert on_a_closed_stand(name, PLATE_TO_TIMELAPSE.needs) == ()
    assert {"demo"} == snap.LAPSE_REFUSED_STANDS
    assert "demo-zeiss" not in snap.LAPSE_REFUSED_STANDS


def test_the_tools_names_are_the_pages_own(snap) -> None:
    # The script imports nothing of smc at import: its copies are pinned here.
    import useq

    from smc.ui import guide, tool, tool_page

    assert snap.TOOL_CONNECT == tool.LABEL_CONNECT
    assert snap.TOOL_BEGIN == tool.LABEL_BEGIN
    assert snap.TOOL_PLATE_ON == tool.LABEL_PLATE_ON
    assert snap.TOOL_FOCUSED == tool.LABEL_FOCUSED
    assert snap.TOOL_TRY_AGAIN == tool.LABEL_TRY_AGAIN
    assert snap.TOOL_NEW_PLATE == tool.LABEL_NEW_PLATE
    # The question of B3's plane, as the recipe asks it on the walk's two wells (#926).
    from smc.recipes.plate_to_nis import CONFIRM_PLANE

    assert CONFIRM_PLANE.format(
        well="B3", map="10x", dz="+0.0", first="B2"
    ).headline.startswith(snap.TOOL_PLANE_ASKED)
    # The other-well button of that question (D89) and the two classes the state's parts are
    # found by (§30.15 D98, D103); the still line is the tool's own.
    assert tool_page.FOCUS_AGAIN_LABEL.format(first="B2") == snap.TOOL_FOCUS_AGAIN
    assert snap.TOOL_MODE_CHIP_CLASS == tool_page.MODE_CHIP_NAME
    assert snap.TOOL_STATE_PANEL_CLASS == tool_page.STATE_PANEL_NAME
    assert snap.TOOL_STILL_LINE == tool.STILL_LINE
    # The rail's two classes, the suggestion button's class and its verb, and how a card's why
    # starts (m5 §38, #1072): the facts `rail:` and `suggestion button:` find them by these.
    assert snap.TOOL_HEADER_CLASS == tool_page.HEADER_ROW_NAME
    assert snap.TOOL_RAIL_CLASS == tool_page.RAIL_NAME
    assert snap.TOOL_RAIL_WORDS_CLASS == tool_page.RAIL_WORDS_NAME
    assert snap.TOOL_RAIL_TIME_CLASS == tool_page.RAIL_TIME_NAME
    assert snap.TOOL_SUGGESTION_CLASS == tool_page.SUGGESTION_NAME
    assert tool_page.SUGGESTION_LABEL.format(name="x").startswith(
        snap.TOOL_SUGGESTION_VERB
    )
    assert tool.EDIT_CARD.why == ""
    assert tool.LACKS_WHY_CHOOSE
    assert tool.lacks_card("t", ["x"], stamped=False).why.startswith(
        snap.TOOL_WHY_START
    )
    assert frozenset(tool.MODE_WORDS.values()) == snap.TOOL_CHIP_WORDS
    # The going screen of the fields' step is found by the title the recipe gives that step: the
    # script reads the recipe's own words, so the source must still hold them.
    from smc.recipes import plate_to_nis

    nis_source = Path(plate_to_nis.__file__).read_text(encoding="utf-8")
    assert snap.TOOL_FIELDS_TITLE_PART in nis_source
    assert snap.TOOL_BUTTON_LABELS == (
        tool.LABEL_CONNECT,
        tool.LABEL_BEGIN,
        tool.LABEL_PLATE_ON,
        tool.LABEL_FOCUSED,
        tool.LABEL_TRY_AGAIN,
        tool.LABEL_NEW_PLATE,
    )
    assert snap.TOOL_NO_FRAME_YET == tool_page.NO_FRAME_YET
    assert snap.TOOL_BIG_MAP_NAME == tool_page.BIG_MAP_NAME
    assert snap.TOOL_WELL_MAP_NAME == tool_page.WELL_MAP_NAME
    # The plate list's label: the page writes it inline (no constant), so it is read there.
    source = Path(tool_page.__file__).read_text(encoding="utf-8")
    assert snap.TOOL_PLATE_LABEL == "Plate"
    assert re.search(
        rf'plate_select = pn\.widgets\.Select\(\s*label="{snap.TOOL_PLATE_LABEL}"',
        source,
    )
    assert snap.TOOL_SERVER_LOG == "tool-server.log"
    assert snap.TOOL_DRY_SERVER_LOG == "tool-dry-server.log"
    assert snap.TOOL_LAPSE_SERVER_LOG == "tool-lapse-server.log"
    # The second recipe (timelapse D34, D36): the select by its class, its two options by the
    # recipes' own titles, the marks screen's button by the page's label and its question by the
    # sentence the recipe asks.
    from smc.recipes import PLATE_TO_NIS, PLATE_TO_TIMELAPSE
    from smc.recipes.plate_to_timelapse import ASK_MARKS
    from smc.ui import field_editor, marks, session

    assert snap.TOOL_RECIPE_CLASS == tool_page.RECIPE_SELECT_NAME
    assert PLATE_TO_NIS.title == snap.TOOL_RECIPE_NIS
    assert PLATE_TO_TIMELAPSE.title == snap.TOOL_RECIPE_LAPSE
    assert snap.TOOL_MARKED == tool.LABEL_MARKED
    assert snap.TOOL_NEXT == field_editor.NEXT_LABEL
    assert snap.TOOL_NEXT_CLASS == tool_page.NEXT_NAME
    assert snap.TOOL_SHEET_CLASS == tool_page.SHEET_NAME
    assert snap.TOOL_CARD_CLASS == tool_page.CARD_NAME
    assert tool_page.CARD_TICK.format(name="B2_1") == f"B2_1:{snap.TOOL_CARD_TICK}"
    # The two lines the walk reads (D52, D53) are found by the page's own words.
    visit = marks.MARK_AT.format(name="B2_1", i=1, n=6, state=marks.MARK_TO_IMAGE)
    assert snap.TOOL_MARK_AT.search(visit)
    assert snap.TOOL_MARK_AT.search(
        marks.MARK_AT.format(name="B2_1", i=1, n=6, state=marks.MARK_NOT_TO_IMAGE)
    )
    missed = marks.NOT_REACHED_MARK.format(name="B2_1", why="X is outside")
    found = snap.TOOL_NOT_REACHED.search(missed)
    assert found is not None
    assert found.group(1) == "B2_1"
    assert snap.TOOL_FIRST_STEP == marks.FIRST_STEP
    assert f"{guide.tool_title('goto-point')} failed" == snap.TOOL_VISIT_FAILED
    # The lines of a tick by K and by D are the session's (``tick_mark``).
    source = Path(session.__file__).read_text(encoding="utf-8")
    assert (
        'f"{name} will be imaged" if ticked else f"{name} will not be imaged"' in source
    )
    assert snap.TOOL_KEPT.format(name="B2_1") == "B2_1 will be imaged"
    assert snap.TOOL_DROPPED.format(name="B2_1") == "B2_1 will not be imaged"
    assert snap.TOOL_TICKED_LINE.search(tool_page.TICKED_LINE.format(k=2, n=6))
    assert ASK_MARKS.headline.startswith(snap.TOOL_MARKS_ASKED)
    # The card of a stand that lacks something the recipe needs (m5 §35 D4, D6, #868): found by
    # the words its headline ends with, after the recipe's title.
    from smc.recipes import LACKS_HEADLINE

    assert LACKS_HEADLINE.format(title=PLATE_TO_NIS.title).endswith(
        snap.TOOL_LACKS_PART
    )
    assert tool.lacks_card(PLATE_TO_NIS.title, ("a lack",), stamped=False).headline == (
        LACKS_HEADLINE.format(title=PLATE_TO_NIS.title)
    )
    # The plate screen's folder row (m5 §33 D13, #950): the input and the line by their class
    # names, the button by its label, and the words the states wait for by the sentences the
    # page says (the refusal's phrase is in the one the check gives, the success begins with
    # the sentence the row says, the done screen's line begins as the page's does).
    from smc.ui import plate_folder

    assert snap.TOOL_USE_FOLDER == tool_page.LABEL_USE_FOLDER
    assert snap.TOOL_FOLDER_CLASS == tool_page.FOLDER_INPUT_NAME
    assert snap.TOOL_FOLDER_LINE_CLASS == tool_page.FOLDER_LINE_NAME
    assert snap.TOOL_FOLDER_REFUSED_PART in plate_folder.FOLDER_HOLDS_FILES
    assert plate_folder.FOLDER_USED_BARE.startswith(snap.TOOL_FOLDER_USED_START)
    assert snap.TOOL_FOLDER_USED_START.endswith(" ")
    assert tool_page.WRITTEN_TO.startswith(snap.TOOL_WRITTEN_TO)
    assert plate_folder.FOLDER_USED.startswith(plate_folder.FOLDER_USED_BARE)
    # The condenser row (m5 §31 D12): the tool's select by its class, the bench's by its label,
    # the button by its words, and the line by what every outcome of the action begins with.
    assert snap.TOOL_CONDENSER_CLASS == tool_page.CONDENSER_SELECT_NAME
    # The tool's warning line, which `tool-halted` reads (m5 §45 D3, #1204).
    assert snap.TOOL_WARNING_CLASS == tool_page.WARNING_LINE_NAME
    assert snap.TOOL_SET_CONDENSER == guide.SET_CONDENSER
    assert snap.BENCH_CONDENSER_LABEL == guide.CONDENSER_TITLE
    assert f"{guide.CONDENSER_ACTIVITY}: " == snap.TOOL_CONDENSER_OUTCOME
    assert guide.condenser_outcome(f"{snap.TOOL_CONDENSER_OUTCOME}x") != ""
    # The done line of a dry run is the recipe's own words with a capital (`_sentence`).
    assert guide.RECIPE_DRY_RUN_END.startswith(
        snap.TOOL_DRY_END[0].lower() + snap.TOOL_DRY_END[1:]
    )
    assert snap.TOOL_DRY_END[0].isupper()
    # The wells the tool states tap are wells of the plate each stand has them choose.
    for sample in snap.SAMPLES.values():
        plate = useq.WellPlate.from_str(sample.plate)
        wells = {
            f"{chr(65 + r)}{c + 1}"
            for r in range(plate.rows)
            for c in range(plate.columns)
        }
        assert set(snap.TOOL_DRY_WELLS) <= wells, sample.plate
        assert set(snap.TOOL_WELLS) <= wells, sample.plate
    assert snap.TOOL_DRY_WELLS == ("B5", "C5")
    assert snap.TOOL_WELLS == ("B2", "B3")


def test_the_begin_label_is_the_tools(snap) -> None:
    # A page served on a held stand with a fresh document says *Begin* (m5 §30.10 D29): the
    # script reads it as the tool's one button, so that its summary says it and does not say
    # `none` for a page that has one.
    from smc.ui import tool

    assert snap.TOOL_BEGIN == tool.LABEL_BEGIN
    assert snap.TOOL_BEGIN in snap.TOOL_BUTTON_LABELS


def test_the_tool_focus_facts_say_the_canvas_the_controls_in_view_and_the_pixels_per_camera_pixel(
    snap,
) -> None:
    # A 512 px frame sent whole over 332.8 µm (0.65 µm a pixel), 1280 px of canvas over a range
    # of 166.4 µm: half the frame, 256 sent pixels on 1280 screen pixels, 5 a pixel.
    found = {
        "inner_width": 1280.0,
        "x0": 10.0,
        "x1": 176.4,
        "sent_width": 512,
        "dw": 332.8,
    }
    assert snap.screen_px_per_camera_px(found) == pytest.approx(5.0)
    # A range drawn backwards is the same width.
    assert snap.screen_px_per_camera_px({**found, "x0": 176.4, "x1": 10.0}) == (
        pytest.approx(5.0)
    )
    # A strided frame (256 sent for the same 332.8 µm) has half as many pixels to show.
    assert snap.screen_px_per_camera_px({**found, "sent_width": 256}) == (
        pytest.approx(10.0)
    )
    # A part missing, or one that makes no sense, is no number: never a guess.
    for broken in (
        {k: v for k, v in found.items() if k != "sent_width"},
        {**found, "dw": 0.0},
        {**found, "x1": 10.0},
        {**found, "inner_width": "wide"},
        {**found, "inner_width": True},
    ):
        assert snap.screen_px_per_camera_px(broken) is None
    assert snap._ppc_text(found).startswith("5.00 (x 10.0 to 176.4")
    assert "512 px wide" in snap._ppc_text(found)
    assert snap._ppc_text({}) == "?"
    readings = [
        ("canvas enlarged", "x 0 to 1280, y 40 to 760 (1280 x 720)"),
        ("Z +1 in the window", "yes (x 100 to 150, y 770 to 795 (50 x 25))"),
        ("Lock the autofocus in the window", "yes"),
        ("screen px per camera px after the wheel", "5.00"),
        ("wheel zoom kept across two new frames", "yes"),
    ]
    facts = snap.state_facts("tool-focus-enlarged", [], readings)
    assert facts == [f"{label}: {text}" for label, text in readings]
    going = snap.state_facts(
        "tool-going-scan", [], [("note", "12 of 72: B3_0011 (0:20 so far)")]
    )
    assert going == ["note: 12 of 72: B3_0011 (0:20 so far)"]


def test_the_child_does_not_inherit_the_operators_profile(snap) -> None:
    base = {
        "SMC_PROFILE": "nikon-ti2",
        "SMC_PROFILES": "/site/profiles",
        "PATH": "/bin",
        "PYTHONIOENCODING": "cp1252",
    }
    env = snap.child_env(base, Path("/work/stand-data"))
    assert "SMC_PROFILE" not in env
    assert "SMC_PROFILES" not in env
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PYTHONUTF8"] == "1"
    assert env["PYTHONUNBUFFERED"] == "1"
    assert env["PATH"] == "/bin"
    assert base["SMC_PROFILE"] == "nikon-ti2"  # the caller's mapping is left alone


def test_the_child_does_not_inherit_the_operators_model_server(snap) -> None:
    # m5 §41 D11: a lab PC's ``SMC_MODEL_SERVER`` must not answer for a demo's frames, and the
    # dark stands' server sets its own. Windows variables are not case-sensitive.
    base = {
        "SMC_MODEL_SERVER": "http://gpu:8765",
        "smc_model_timeout_s": "60",
        "PATH": "/bin",
    }

    env = snap.child_env(base, Path("/work/stand-data"))

    assert not [key for key in env if key.upper().startswith("SMC_MODEL_")]
    assert env["PATH"] == "/bin"


@pytest.mark.parametrize("key", ["SMC_STAND_DATA", "smc_stand_data"])
def test_the_child_keeps_its_stand_data_in_the_work_folder_whatever_the_environment_says(
    snap, tmp_path, key
) -> None:
    base = {key: "/real/store", "PATH": "/bin"}
    work_store = tmp_path / "stand-data"
    env = snap.child_env(base, work_store)
    # One key, whatever its case in the caller's mapping (Windows folds it), and it is
    # the work folder's: a seeded calibration is never kept in the developer's store.
    assert [k for k in env if k.upper() == "SMC_STAND_DATA"] == ["SMC_STAND_DATA"]
    assert env["SMC_STAND_DATA"] == str(work_store)
    assert env["PATH"] == "/bin"
    assert base == {
        key: "/real/store",
        "PATH": "/bin",
    }  # the caller's mapping is left alone


def test_the_chain_is_the_documented_workflow_on_the_demo_sample_stand(snap) -> None:
    profile = snap.stand_profile("demo-sample")
    run_doc = Path("/work/run.json")
    assert [step.plugin for step in snap.CHAIN] == [
        "plate-registration",
        "scan-plan",
        "scan",
        "cells",
        "density",
    ]
    assert snap.ROUTE_STEP.plugin == "route"
    # `wells-timed` runs a `timing` of one repeat the same way (a real run on the simulated
    # stage: `timing` refuses a dry run, so it cannot be a click of the page).
    assert snap.TIMING_STEP.plugin == "timing"
    for step in [*snap.CHAIN, snap.ROUTE_STEP, snap.TIMING_STEP]:
        command = snap.run_command("py", step, profile, run_doc)
        assert command[:5] == ["py", "-m", "smc.cli", "run", step.plugin]
        assert "--dry-run" not in command  # the chain writes what a real run writes
        assert command[command.index("-p") + 1] == str(profile)
        assert command[command.index("--run-doc") + 1] == str(run_doc)
    registration = snap.run_command("py", snap.CHAIN[0], profile, run_doc)
    refs = [c for c in registration if c.startswith("refs=")]
    assert len(refs) == 1
    corners = {
        ref["well"]: (ref["x_um"], ref["y_um"])
        for ref in json.loads(refs[0].removeprefix("refs="))
    }
    assert corners == {"A1": (-49500, 31500), "H12": (49500, -31500)}
    cells = snap.run_command("py", snap.CHAIN[3], profile, run_doc)
    assert "detector=blobs" in cells
    route = snap.run_command("py", snap.ROUTE_STEP, profile, run_doc)
    labels = [c for c in route if c.startswith("labels=")]
    assert len(labels) == 1
    assert json.loads(labels[0].removeprefix("labels=")) == ["single", "doublet"]


def test_the_demo_sample_profile_still_fits_the_chains_refs(snap) -> None:
    from smc.hardware.profile import Profile

    sample = Profile.load(snap.stand_profile("demo-sample")).sample
    assert sample is not None
    assert sample.plate == "96-well"
    assert sample.a1_center_xy_um is None
    assert sample.rotation_deg == 0


def test_the_stands_with_a_sample_are_the_four_whose_camera_images_one(snap) -> None:
    assert set(snap.SAMPLES) == {
        "demo-sample",
        "demo-zeiss",
        "demo-sample-rough",
        "demo-zeiss-rough",
    }
    assert snap.SAMPLES["demo-sample"] is snap.DEMO_SAMPLE
    assert snap.SAMPLES["demo-zeiss"] is snap.DEMO_ZEISS_SAMPLE
    # The rough stand's plate is `demo-sample`'s, the very object (#1066).
    assert snap.SAMPLES["demo-sample-rough"] is snap.DEMO_SAMPLE
    assert snap.SAMPLES["demo-zeiss-rough"] is snap.DEMO_ZEISS_ROUGH_SAMPLE
    assert "demo" not in snap.SAMPLES


def test_demo_zeiss_roughs_sample_is_demo_zeiss_moved_by_the_restart_shift(
    snap,
) -> None:
    # m1 §8 D18, D24: the rough Zeiss's XY restarts at each power-on, so its camera images
    # `demo-zeiss`'s plate where the stage now reads it. The sample's refs are those of
    # `demo-zeiss` moved by the catalogue's shift, its profile says the same place for A1, and
    # its plate and wells are `demo-zeiss`'s.
    from smc.hardware.profile import Profile
    from smc.testing.rough_stand import XY_RESTART_SHIFT_UM

    rough = snap.SAMPLES["demo-zeiss-rough"]
    plain = snap.SAMPLES["demo-zeiss"]
    assert (rough.plate, rough.wells) == (plain.plate, plain.wells)
    assert [well for well, _x, _y in rough.refs] == [w for w, _x, _y in plain.refs]
    for (_well, x_um, y_um), (_again, x0_um, y0_um) in zip(
        rough.refs, plain.refs, strict=True
    ):
        assert x_um == pytest.approx(x0_um + XY_RESTART_SHIFT_UM[0])
        assert y_um == pytest.approx(y0_um + XY_RESTART_SHIFT_UM[1])
    section = Profile.load(snap.stand_profile("demo-zeiss-rough")).sample
    assert section is not None
    assert section.plate == rough.plate
    a1 = next((x, y) for well, x, y in rough.refs if well == "A1")
    assert section.a1_center_xy_um == pytest.approx(a1)


@pytest.mark.parametrize("name", ["demo-sample", "demo-zeiss", "demo-sample-rough"])
def test_a_stands_sample_is_its_profiles_plate_centred_with_wells_it_has(
    snap, name
) -> None:
    # The refs, the wells and the plate's name are facts about the stand's `[sample]`: a profile
    # that changes its plate, or puts the plate off the origin, turns this red instead of
    # failing the chain with `the measured well spacing is off the 96-well definition`.
    import useq

    from smc.hardware.profile import Profile
    from smc.plugins.plate_registration.algorithm import calibrate
    from smc.plugins.slots import WellRef
    from smc.testing.sample_stand import centred_a1_um

    profile = Profile.load(snap.stand_profile(name))
    section = profile.sample
    assert section is not None
    sample = snap.SAMPLES[name]
    assert sample.plate == section.plate
    assert section.a1_center_xy_um is None
    assert section.rotation_deg == 0
    plate = useq.WellPlate.from_str(section.plate)
    pitch_x_um, pitch_y_um = (v * 1000.0 for v in plate.well_spacing)
    # The stand draws its plate with its own layout: demo-zeiss's rows run toward +Y (#1037).
    mirrored = profile.holder.stage_mirrored is True
    assert mirrored is (name == "demo-zeiss")
    a1_x_um, a1_y_um = centred_a1_um(section.plate, mirrored=mirrored)
    row_sign = 1.0 if mirrored else -1.0
    last = f"{chr(64 + plate.rows)}{plate.columns}"
    assert {well: (x, y) for well, x, y in sample.refs} == {
        "A1": (a1_x_um, a1_y_um),
        last: (
            a1_x_um + (plate.columns - 1) * pitch_x_um,
            a1_y_um + row_sign * (plate.rows - 1) * pitch_y_um,
        ),
    }
    # ... and the chain's registration fits them as the stand's tools do.
    fitted = calibrate(
        section.plate,
        [WellRef(well=w, x_um=x, y_um=y) for w, x, y in sample.refs],
        mirrored=profile.holder.stage_mirrored,
    )
    assert fitted.rotation_deg == pytest.approx(0.0, abs=1e-6)
    names = {
        f"{chr(65 + r)}{c + 1}" for r in range(plate.rows) for c in range(plate.columns)
    }
    assert set(sample.wells) <= names
    assert len(set(sample.wells)) == 2


def test_the_scan_screens_title_names_the_stands_two_wells_as_the_guide_draws_it(
    snap,
) -> None:
    from smc.ui.guide import scan_title

    for sample in (snap.DEMO_SAMPLE, snap.DEMO_ZEISS_SAMPLE):
        assert sample.scan_title == scan_title(list(reversed(sample.wells)), [])
        assert sample.wells_text == ",".join(sample.wells)
    assert snap.DEMO_SAMPLE.scan_title == snap.SCREEN_TITLE_OF["scanned"]
    assert snap.DEMO_ZEISS_SAMPLE.scan_title == "Scan B2 and B5"


def test_the_chain_registers_and_scans_the_plate_of_the_stand_it_runs_on(snap) -> None:
    # `plate-registration` takes its plate by name (96-well by default: its refs on the 24-well
    # plate were refused as `off the 96-well definition by +111.1%`, measured), and `scan-plan`
    # the wells that plate has.
    steps = snap.chain_steps(snap.DEMO_ZEISS_SAMPLE)
    assert [step.plugin for step in steps] == [s.plugin for s in snap.CHAIN]
    registration = dict(steps[0].params)
    assert registration["plate"] == "24-well"
    assert {
        r["well"]: (r["x_um"], r["y_um"]) for r in json.loads(registration["refs"])
    } == {
        "A1": (-47500, -28500),
        "D6": (47500, 28500),
    }
    assert dict(steps[1].params)["wells"] == "B2,B5"
    assert dict(snap.CHAIN[0].params)["plate"] == "96-well"
    assert dict(snap.CHAIN[1].params)["wells"] == "B2,B11"
    assert snap.chain_steps(snap.DEMO_SAMPLE) == snap.CHAIN


# --- the states ------------------------------------------------------------


def test_demo_zeiss_reaches_the_bench_states_demo_sample_reaches_and_names_wells_timed(
    snap,
) -> None:
    # #893: the Zeiss-like stand's camera images a sample, so the chain and the guided screens
    # are taken as on `demo-sample`; the one state of the bench it cannot give is named with its
    # measured reason, never dropped. The tool's states are not: the default recipe is refused
    # there before its first step (#868), which the test of `tool-lacks` on `demo-zeiss` above
    # pins state by state, and the time-lapse recipe is walked (timelapse §4.3 D44, #1067).
    zeiss = snap.plan_states("demo-zeiss", results=True)
    sample = snap.plan_states("demo-sample", results=True)
    assert [p.name for p in zeiss] == list(snap.STATE_NAMES)
    assert [p.name for p in zeiss] == [p.name for p in sample]
    bench = [p for p in zeiss if p.name not in snap.TOOL_STATES]
    assert [(p.name, p.reason) for p in bench if not p.reachable] == [
        ("wells-timed", snap.ONE_SHOT_NO_TIME_LINE)
    ]
    assert sum(p.reachable for p in bench) == len(bench) - 1
    assert [p.name for p in zeiss if p.name in snap.TOOL_STATES and p.reachable] == [
        "tool-closed",
        "tool-closed-short",
        "tool-recipe",
        "tool-lacks",
        "tool-lapse-focus",
        "tool-lapse-going",
        "tool-halted",
        "tool-marks",
        "tool-marks-620",
        "tool-mark-visited",
        "tool-mark-keys",
        "tool-mark-driven",
        "tool-lapse-imaging",
        "tool-lapse-end",
    ]
    assert snap.STAND_CANNOT == {
        "demo-zeiss": {"wells-timed": snap.ONE_SHOT_NO_TIME_LINE},
        "demo-zeiss-rough": {"wells-timed": snap.ONE_SHOT_NO_TIME_LINE},
    }
    # Without the chain, and after a chain that failed, the rest is as on `demo-sample`.
    for results, failure in ((False, None), (True, "cells exited 1: no detector")):
        again = snap.plan_states("demo-zeiss", results=results, chain_failure=failure)
        sample = snap.plan_states("demo-sample", results=results, chain_failure=failure)
        outside = [p for p in again if p.name not in snap.TOOL_STATES]
        assert [(p.name, p.reachable) for p in outside if p.name != "wells-timed"] == [
            (p.name, p.reachable)
            for p in sample
            if p.name not in snap.TOOL_STATES and p.name != "wells-timed"
        ]
        assert [p.reason for p in outside if p.name != "wells-timed"] == [
            p.reason
            for p in sample
            if p.name not in snap.TOOL_STATES and p.name != "wells-timed"
        ]
        wells_timed = next(p for p in again if p.name == "wells-timed")
        assert (wells_timed.reachable, wells_timed.reason) == (
            False,
            snap.ONE_SHOT_NO_TIME_LINE,
        )
        # The tool's states do not read the chain: as with its results.
        assert [
            (p.name, p.reachable, p.reason) for p in again if p.name in snap.TOOL_STATES
        ] == [
            (p.name, p.reachable, p.reason) for p in zeiss if p.name in snap.TOOL_STATES
        ]
    # No other stand is affected: `demo-sample` reaches everything but `tool-lacks`, which
    # nothing there draws, `tool-lock-refused`, since its first lock comes (#1169), and
    # `tool-lapse-plate`, since its Z is set (#1233).
    assert [
        (p.name, p.reason)
        for p in snap.plan_states("demo-sample", results=True)
        if not p.reachable
    ] == [
        ("tool-lock-refused", snap.LOCK_COMES),
        ("tool-lacks", snap.NOTHING_LACKS),
        ("tool-lapse-plate", snap.Z_IS_SET),
    ]
    plain = snap.plan_states("demo", results=True)
    assert next(p for p in plain if p.name == "wells-timed").reason == (
        snap.NO_SAMPLE_TO_REGISTER
    )


def test_the_reason_wells_timed_is_not_taken_on_demo_zeiss_holds(
    snap, demo_zeiss_microscope
) -> None:
    # The state waits for the Time line to change after each autofocus mode typed. The line is
    # the same in all three when the plan has no lock time (`guide.time_line`), which a stand
    # whose autofocus holds focus one shot at a time never gives: a stand that gains an
    # autofocus that locks turns this red, and the skip with it.
    from smc.hardware.capabilities import Autofocus

    assert demo_zeiss_microscope.require(Autofocus).can_engage() is False
    assert "one shot at a time" in snap.ONE_SHOT_NO_TIME_LINE


def test_a_state_that_cannot_be_reached_is_named_with_its_reason(snap) -> None:
    names = [
        "empty",
        "wells-selected",
        "snap",
        # The image's *Enlarge* (m5 §24.6, #631): after the snap, reached on both stands.
        "enlarged",
        "expert",
        "after-density",
        "with-route",
        # The Results screen's chain (m5 §17.11.4): between the route and the turn.
        "results-all",
        # A well of the chain's scan framed by a double-click, a field's frame clicked, then
        # *Whole plate* (m5 §24.6, #680): before the turn, which renames the wells.
        "well-framed",
        "turned",
        # The short-page shots of D12 (m5 §17.8): after them, and reached with no chain.
        "stand-620",
        "plate-620",
        # The Wells and Scan screens by their own buttons (m5 §17.10.4, #445): last, with
        # the Wells screen's `Time` line read between the two (m5 §17.12.12 D42, #592).
        "wells-laid-out",
        "wells-timed",
        "scanned",
        # The Scan screen with `map` typed in `cell_focus` (m5 §25, #634): after `scanned`, which
        # it leaves the field to, since nothing after it scans.
        "scan-focus-map",
        # The Stand screen after a calibration that failed (m5 §22.2, #625, #658): the last of
        # the bench's, since its failed record replaces the calibration `stand-620` seeded.
        "stand-failed-620",
        # The operator's tool (m5 §30.8 D22, #888): on a server of their own, after the bench's,
        # then its five states of m5 §30.2 D11 (#859) on a third, in dry run, and the focus
        # screen at the stand's height after `tool-focus` (m5 §30.9 D27, #911).
        "tool-focus-enlarged",
        # The focus screen after a lock that did not come, on the rough stand only (#1169).
        "tool-lock-refused",
        # B3's plane question as a request card, photographed before it is confirmed (m5
        # §30.15 D98 to D100, D108, #1042).
        "tool-ask-plane",
        "tool-going-scan",
        # The well's mosaic after the going screen's STOP, resumed (m5 §30.11 D49, #927).
        "tool-well-mosaic",
        # The fields' going screen: a step that moves nothing says so (m5 §30.15 D103, #1042).
        "tool-going-offline",
        # The choice of the fields, at the stand's band and at another (m5 §34 D13, #947).
        "tool-choice",
        "tool-choice-band",
        # The choice's second view, the shift's two frames overlaid, at the stand's two heights
        # (m5 §37 D9, #1056).
        "tool-shift",
        "tool-shift-620",
        # The field editor at the 40x: opened, its cells' classes corrected (m5 §41 D11, #1075),
        # edited, and at the stand's height (m5 §36 D15, #1074).
        "tool-edit",
        "tool-edit-cells",
        "tool-edit-moved",
        "tool-edit-620",
        "tool-closed",
        "tool-closed-short",
        # The closed plate screen with the second recipe chosen in its select (timelapse D36).
        "tool-recipe",
        # The card that says what a stand lacks, with no button (m5 §35 D6, D9, #868).
        "tool-lacks",
        "tool-wells",
        # A folder typed in the plate screen's row and used: refused for holding files, then a
        # new one (m5 §33 D13, #950); before `tool-focus`, which answers the plate's question.
        "tool-folder-refused",
        "tool-folder-used",
        "tool-focus",
        "tool-focus-short",
        # The condenser's select picked and pressed at the stand's height (m5 §31 D12, #745).
        "tool-focus-condenser",
        "tool-dry-end",
        # The time-lapse recipe's walk to its marks screen, on a server of its own, last (timelapse
        # D36, §4.6 D72): the focus question, the scan going, the marks, the same at 620 px, a
        # visit, the keys, and a click on a mark with Drive armed (timelapse §4.3 D44); before
        # them the plate's card while Z is in doubt, after them the time-lapse while it runs
        # (§4.10 D96) and its end (§4.9, #1233).
        "tool-lapse-plate",
        "tool-lapse-focus",
        "tool-lapse-going",
        "tool-halted",
        "tool-marks",
        "tool-marks-620",
        "tool-mark-visited",
        "tool-mark-keys",
        "tool-mark-driven",
        "tool-lapse-imaging",
        "tool-lapse-end",
    ]
    assert list(snap.STATE_NAMES) == names
    assert snap.GUIDED_STATES == (
        "wells-laid-out",
        "wells-timed",
        "scanned",
        "scan-focus-map",
    )
    assert snap.FAILED_STATES == ("stand-failed-620",)
    assert snap.CHAIN_STATES == (
        "after-density",
        "with-route",
        "results-all",
        "well-framed",
        "turned",
    )
    # `enlarged` and `expert` are among the first five, so that both stands reach them (m5
    # §17.8, §24.6).
    assert snap.ALONE_STATES == (
        "empty",
        "wells-selected",
        "snap",
        "enlarged",
        "expert",
    )
    alone = [True, True, True, True, True]
    chained = [False, False, False, False, False]
    short = [True, True]
    # The guided states register the plate from the sample themselves and need no chain
    # (`wells-timed` runs its own `timing`, and no result of the chain).
    guided = [True, True, True, True]
    no_sample = [False, False, False, False]
    # The failed calibration is seeded by a step that fails on both stands and reads no result
    # of the chain: reached on both, with the chain, without it and after one that failed.
    # The tool's fourteen scan states register the plate through the recipe: `demo-sample` only (the
    # refused lock's, #1169, on the rough stand only, the two of the choice, m5 §34 D13, the two of
    # its second view, §37 D9, and the editor's four,
    # §36 D15, §41 D11, among them, and the
    # plane question and the fields' going screen of m5 §30.15 D108). Its dry-run states (#859): the two closed screens
    # and the one with the second recipe chosen (timelapse D36) need no sample and no objectives,
    # so a stand whose profile lacks nothing reaches them; `tool-lacks` (§35 D9, #868) is the
    # card of a stand that lacks something, which `demo-sample` never draws, and the plain demo,
    # whose profile lacks, reaches it instead of the closed ones; the seven that go on from
    # Connect (the condenser's among them, #745, and the two folder states, #950) need a recipe
    # that is not refused, `demo-sample` only; the time-lapse's walk to its marks screen, on its
    # own server, needs the sample to register too.
    # `tool-lock-refused` (#1169) is the second of the scan states: not on `demo-sample`.
    # `tool-lapse-plate` (#1233) is the first of the time-lapse states: nor is it.
    failed_seed = [True, True, False, *[True] * 15, False, *[True] * 7]
    failed_seed += [False, *[True] * 10]
    failed_seed_demo = [
        *[True],
        *[False] * 14,
        *[False] * 3,
        *[True],
        *[False] * 7,
        *[False] * 11,
    ]
    assert len(failed_seed) == len(failed_seed_demo) == 37

    full = snap.plan_states("demo-sample", results=True)
    assert [p.name for p in full] == names
    assert [p.name for p in full if not p.reachable] == [
        "tool-lock-refused",
        "tool-lacks",
        "tool-lapse-plate",
    ]
    assert all(p.reason is None for p in full if p.reachable)

    demo = snap.plan_states("demo", results=True)
    assert [p.name for p in demo] == names
    # `turned` needs the chain's registered plate (m5 §16.4): with the results. The two
    # short-page states need none: both stands reach them. The guided ones need a sample.
    assert [p.reachable for p in demo] == [
        *alone,
        *chained,
        *short,
        *no_sample,
        *failed_seed_demo,
    ]
    for plan in demo[5:10]:
        assert plan.reason == (
            "the demo camera images no sample: no cells, no density; "
            "use --stand demo-sample"
        )
    assert [p.reason for p in demo[12:16]] == [
        "the demo has no sample to register from"
    ] * 4
    assert demo[16].reason is None
    assert snap.NO_SAMPLE_TO_REGISTER == "the demo has no sample to register from"

    # With no chain, or after a chain that failed, the guided states are still reached:
    # they do not read the chain's results.
    skipped = snap.plan_states("demo-sample", results=False)
    assert [p.reachable for p in skipped] == [
        *alone,
        *chained,
        *short,
        *guided,
        *failed_seed,
    ]
    assert {p.reason for p in skipped[5:10]} == {"skipped by --no-results"}
    assert [p.reason for p in skipped[12:]] == [
        *[None] * 6,
        snap.LOCK_COMES,
        *[None] * 15,
        snap.NOTHING_LACKS,
        *[None] * 7,
        snap.Z_IS_SET,
        *[None] * 10,
    ]

    failed = snap.plan_states(
        "demo-sample", results=True, chain_failure="cells exited 1: no detector"
    )
    assert [p.reachable for p in failed] == [
        *alone,
        *chained,
        *short,
        *guided,
        *failed_seed,
    ]
    assert [p.name for p in failed[5:10]] == [
        "after-density",
        "with-route",
        "results-all",
        "well-framed",
        "turned",
    ]
    assert failed[5].reason == "cells exited 1: no detector"
    assert failed[6].reason is not None
    assert "cells exited 1: no detector" in failed[6].reason
    assert failed[7].reason == failed[6].reason
    assert failed[8].reason == failed[6].reason
    assert failed[9].reason == failed[6].reason
    # `wells-timed` (D42) is the fourteenth state: reached on `demo-sample` with the chain,
    # without it and after a chain that failed (it runs its own `timing`, and reads no
    # result of the chain), and named with the guided states' reason on the plain demo.
    for plans in (full, skipped, failed):
        assert (plans[13].name, plans[13].reachable) == ("wells-timed", True)
    assert (demo[13].name, demo[13].reachable) == ("wells-timed", False)
    assert demo[13].reason == "the demo has no sample to register from"
    # None is silent: every state that is not reached says why.
    for plans in (demo, skipped, failed):
        assert all(p.reachable or p.reason for p in plans)


def test_the_exit_code_is_3_for_anything_the_session_must_read(snap) -> None:
    reached = snap.StateRecord(name="empty", reached=True)
    missed = snap.StateRecord(name="snap", reached=False, reason="boom")
    clean = snap.StopOutcome("sigint", 0, 0.1, "stopped by SIGINT, exit 0", True)
    dirty = snap.StopOutcome("sigint", -2, 0.1, "stopped by SIGINT, exit -2", False)
    assert snap.exit_code([reached], clean, [], []) == 0
    assert snap.exit_code([reached, missed], clean, [], []) == 3
    assert snap.exit_code([reached], dirty, [], []) == 3
    assert snap.exit_code([reached], clean, ["ERROR x"], []) == 3
    assert snap.exit_code([reached], clean, [], ["TypeError: y"]) == 3


# --- the processes ---------------------------------------------------------


def test_wait_for_serving_finds_the_line_in_the_log(snap, tmp_path) -> None:
    log = tmp_path / "server.log"
    log.write_text(
        "booting\nserving the plate page on http://localhost:5006/ - Ctrl-C stops it\n",
        encoding="utf-8",
    )
    assert snap.wait_for_serving(_Child(None), log, timeout_s=2.0) is None


def test_wait_for_serving_reports_a_child_that_ended_at_once(
    snap, tmp_path, monkeypatch
) -> None:
    log = tmp_path / "server.log"
    log.write_text(
        "\n".join(f"line {n}" for n in range(30))
        + "\nNo profile named 'demo-sample'\n",
        encoding="utf-8",
    )
    clock = _Clock()
    sleeps: list[float] = []
    monkeypatch.setattr(snap, "time", clock.namespace(sleeps))
    why = snap.wait_for_serving(_Child(None, None, 1), log, timeout_s=2.0)
    assert why is not None
    assert "exit 1" in why
    assert "No profile named 'demo-sample'" in why
    assert "line 9" not in why  # the last 20 lines, not the whole log
    assert "line 29" in why
    # It looked twice more, and not for the 2 s the timeout allowed.
    assert sleeps == [0.1, 0.1]


def test_wait_for_serving_gives_up_at_its_timeout(snap, tmp_path, monkeypatch) -> None:
    log = tmp_path / "server.log"
    log.write_text("starting\n", encoding="utf-8")
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    why = snap.wait_for_serving(_Child(None), log, timeout_s=2.0)
    assert why is not None
    assert "within 2 s" in why
    assert "starting" in why


def test_waits_are_sliced_so_that_ctrl_c_gets_through(snap, monkeypatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    proc = _SlicedProc(clock, ends_after=2)
    assert snap.wait_in_slices(proc, 60.0) == 0
    assert len(proc.timeouts) == 3
    assert all(t is not None and t <= 0.5 for t in proc.timeouts)


def test_a_wait_in_slices_ends_at_its_deadline(snap, monkeypatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    proc = _SlicedProc(clock, ends_after=None)
    assert snap.wait_in_slices(proc, 1.0) is None
    assert proc.timeouts == pytest.approx([0.25, 0.25, 0.25, 0.25])


def test_a_ctrl_c_during_the_wait_is_not_swallowed(snap) -> None:
    class Interrupted:
        def wait(self, timeout: float | None = None) -> int:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        snap.wait_in_slices(Interrupted(), 60.0)


@POSIX_ONLY
def test_stop_server_sends_sigint_and_reports_how_it_ended(
    snap, children, tmp_path
) -> None:
    child = _start(children, tmp_path, _WAITS_FOR_SIGINT)
    outcome = snap.stop_server(child, windows=False, grace_s=20.0)
    assert outcome.how == "sigint"
    # Killed by the interrupt, its `finally` never run: an end, but not a clean one.
    assert outcome.returncode in (-2, 130)
    assert not outcome.clean
    assert outcome.text.startswith("stopped by SIGINT, exit ")
    assert child.poll() is not None


@POSIX_ONLY
def test_a_server_that_exits_0_on_sigint_is_a_clean_stop(
    snap, children, tmp_path
) -> None:
    child = _start(children, tmp_path, _EXITS_ZERO_ON_SIGINT)
    outcome = snap.stop_server(child, windows=False, grace_s=20.0)
    assert outcome.how == "sigint"
    assert outcome.returncode == 0
    assert outcome.clean
    assert outcome.text.startswith("stopped by SIGINT, exit 0 in ")
    assert child.poll() == 0


@POSIX_ONLY
def test_stop_server_terminates_a_child_that_ignores_sigint(
    snap, children, tmp_path
) -> None:
    child = _start(children, tmp_path, _IGNORES_SIGINT)
    outcome = snap.stop_server(child, windows=False, grace_s=0.5)
    assert outcome.how == "terminated"
    assert outcome.returncode == -signal.SIGTERM
    assert not outcome.clean
    assert "did not end on SIGINT within 0.5 s; terminated" in outcome.text
    assert child.poll() is not None


@POSIX_ONLY
def test_stop_server_kills_a_child_that_ignores_sigint_and_sigterm(
    snap, children, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(snap, "TERMINATE_GRACE_S", 0.5)
    child = _start(children, tmp_path, _IGNORES_SIGINT_AND_SIGTERM)
    outcome = snap.stop_server(child, windows=False, grace_s=0.5)
    assert outcome.how == "killed"
    assert outcome.returncode == -signal.SIGKILL
    assert not outcome.clean
    assert outcome.text == (
        "did not end on SIGINT within 0.5 s; "
        "did not end on terminate() within 0.5 s; killed, exit -9"
    )
    assert child.poll() is not None


def test_stop_server_says_when_a_child_cannot_be_killed_and_does_not_wait_for_it(
    snap, monkeypatch
) -> None:
    """FM-35: ``kill()`` is sent, the wait after it ends, and the text says the child may be there."""
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    child = _Immortal(clock)
    outcome = snap.stop_server(child, windows=False, grace_s=1.0)
    assert outcome.how == "unkillable"
    assert child.sent == [signal.SIGINT]
    assert child.terminated
    assert child.killed
    assert not outcome.clean
    assert "may still be running" in outcome.text


def test_stop_server_on_windows_terminates_and_says_that_ctrl_c_was_not_tried(
    snap, children, tmp_path
) -> None:
    child = _start(children, tmp_path, _WAITS)
    outcome = snap.stop_server(child, windows=True, grace_s=0.5)
    assert outcome.how == "terminated-windows"
    assert "Ctrl-C path was not exercised" in outcome.text
    assert outcome.clean
    assert child.poll() is not None


def test_stop_server_says_when_the_server_had_already_ended(snap, tmp_path) -> None:
    done = subprocess.Popen([sys.executable, "-c", "raise SystemExit(7)"])
    done.wait(timeout=30)
    outcome = snap.stop_server(done, windows=False)
    assert outcome.how == "ended"
    assert outcome.text == "had already ended with exit 7"
    assert not outcome.clean


def test_a_step_that_fails_is_a_finding_with_its_last_line(snap, tmp_path) -> None:
    log = tmp_path / "chain.log"
    code = "print('first'); print('boom: no frame'); raise SystemExit(3)"
    outcome = snap.run_step(
        [sys.executable, "-c", code],
        label="cells",
        log=log,
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_s=60.0,
    )
    assert outcome.exit_code == 3
    assert not outcome.ok
    assert outcome.last_line == "boom: no frame"
    assert outcome.failure() == "cells exited 3: boom: no frame"
    text = log.read_text(encoding="utf-8")
    assert text.startswith("$ cells exit 3 in ")
    assert "boom: no frame" in text


def test_a_step_that_passes_is_appended_to_the_chain_log(snap, tmp_path) -> None:
    log = tmp_path / "chain.log"
    for label in ("scan", "density"):
        outcome = snap.run_step(
            [sys.executable, "-c", "print('ok')"],
            label=label,
            log=log,
            cwd=tmp_path,
            env=dict(os.environ),
            timeout_s=60.0,
        )
        assert outcome.ok
        assert outcome.failure() is None
    text = log.read_text(encoding="utf-8")
    assert "$ scan exit 0" in text
    assert "$ density exit 0" in text
    assert text.index("$ scan") < text.index("$ density")


def test_a_step_that_hangs_is_killed_and_named(snap, tmp_path, popen_log) -> None:
    outcome = snap.run_step(
        [sys.executable, "-c", _WAITS],
        label="scan",
        log=tmp_path / "chain.log",
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_s=1.0,
    )
    assert outcome.timed_out
    assert not outcome.ok
    failure = outcome.failure()
    assert failure is not None
    assert failure.startswith("scan did not end within 1 s")
    # A hung `scan` left running would go on driving the stage and rewriting the
    # run document while the script moves on to the next state.
    assert len(popen_log) == 1
    assert popen_log[0].poll() is not None


def test_a_ctrl_c_during_a_step_leaves_no_child_behind(
    snap, tmp_path, popen_log, monkeypatch
) -> None:
    """FM-83: the interrupt arrives from the first wait, against a real child."""
    real_wait = snap.wait_in_slices
    waits: list[float] = []

    def interrupted_once(child, timeout_s, slice_s=snap.WAIT_SLICE_S):
        waits.append(timeout_s)
        if len(waits) == 1:
            raise KeyboardInterrupt
        return real_wait(child, timeout_s, slice_s)

    monkeypatch.setattr(snap, "wait_in_slices", interrupted_once)
    with pytest.raises(KeyboardInterrupt):
        snap.run_step(
            [sys.executable, "-c", _WAITS],
            label="scan",
            log=tmp_path / "chain.log",
            cwd=tmp_path,
            env=dict(os.environ),
            timeout_s=60.0,
        )
    assert len(popen_log) == 1
    assert popen_log[0].poll() is not None


def test_a_child_that_writes_crlf_leaves_single_line_ends_in_the_chain_log(
    snap, tmp_path
) -> None:
    """A Windows child writes CRLF; a text-mode append would double the CR (`\\r\\r\\n`)."""
    log = tmp_path / "chain.log"
    code = "import sys; sys.stdout.buffer.write(b'a\\r\\nb\\r\\n')"
    outcome = snap.run_step(
        [sys.executable, "-c", code],
        label="cells",
        log=log,
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_s=60.0,
    )
    assert outcome.last_line == "b"
    data = log.read_bytes()
    assert b"\r" not in data
    assert data.endswith(b"a\nb\n")


# --- what is read back -----------------------------------------------------

# What typing `A1:B2` in the Wells box wrote to the server's log (#277), copied from
# the server.log of the script's first run, with the frames between cut out. Four
# lines name the failure, two from Panel's callback and two from Bokeh's.
_WELLS_LOG = (
    "serving the plate page on http://localhost:62757/ - Ctrl-C stops it\n"
    "2026-10-29 20:59:27,112 ERROR: panel.reactive - Callback failed for object "
    "named 'Wells' changing properties {'value': 'A1:B2', 'value_input': 'A1:B2'} \n"
    "Traceback (most recent call last):\n"
    '  File "panel/reactive.py", line 491, in _process_events\n'
    "    self.param.update(**self_params)\n"
    "RuntimeError: _pending_writes should be non-None when we have a document lock, "
    "and we should have the lock when the document changes\n"
    "ERROR:bokeh.util.asyncio:Error thrown from callback:\n"
    "ERROR:bokeh.util.asyncio:Traceback (most recent call last):\n"
    '  File "bokeh/server/session.py", line 297, in unlocked_callback\n'
    "RuntimeError: _pending_writes should be non-None when we have a document lock, "
    "and we should have the lock when the document changes\n"
)


def test_server_errors_finds_the_wells_traceback_and_ignores_a_clean_log(snap) -> None:
    found = snap.server_errors(_WELLS_LOG)
    assert len(found) == 4
    assert "Callback failed for object named 'Wells'" in found[0]
    assert found[1] == "Traceback (most recent call last):"
    assert found[2] == "ERROR:bokeh.util.asyncio:Error thrown from callback:"
    assert found[3].startswith("ERROR:bokeh.util.asyncio:Traceback")
    clean = "serving the plate page on http://localhost:5006/ - Ctrl-C stops it\n"
    assert snap.server_errors(clean) == []
    # A word that only contains the letters is not a log level.
    assert snap.server_errors("TERRORIST mentioned\nNo ERRORS here\n") == []


def test_a_missing_browser_says_what_to_run(snap) -> None:
    message = (
        "BrowserType.launch: Executable doesn't exist at "
        "/home/u/.cache/ms-playwright/chromium_headless_shell-1248/headless_shell\n"
        "Looks like Playwright was just installed or updated.\n"
        "Please run the following command to download new browsers:\n"
        "    playwright install\n"
    )
    hint = snap.browser_hint(message)
    assert hint is not None
    assert "python -m playwright install chromium" in hint
    assert "--with-deps" in hint
    # An install from a worktree into the shared cache removes the build the others use (#1155).
    assert "PLAYWRIGHT_BROWSERS_PATH" in hint
    assert snap.browser_hint("BrowserType.launch: Target closed") is None


def test_a_missing_playwright_says_to_install_the_dev_extra(
    snap, monkeypatch, capsys
) -> None:
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    with pytest.raises(SystemExit) as raised:
        snap.load_playwright()
    assert raised.value.code == 1
    assert 'pip install -e ".[dev]"' in capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (
            "[Bokeh] could not set initial ranges for figure p1234",
            "[Bokeh] could not set initial ranges for figure pN",
        ),
        ("Slow 1.5 s over 40 frames\n    at foo.js:3", "Slow N s over N frames"),
        (
            "\n\n  first line that says something 7  \nsecond",
            "first line that says something N",
        ),
        ("", ""),
    ],
)
def test_a_browser_warning_is_a_kind_by_its_first_line_with_its_numbers_folded(
    snap, text: str, kind: str
) -> None:
    assert snap.warning_kind(text) == kind


def test_two_warnings_of_one_kind_on_two_ids_are_one_kind_and_a_long_one_is_cut(
    snap,
) -> None:
    assert snap.warning_kind("could not set ranges on p101") == snap.warning_kind(
        "could not set ranges on p202"
    )
    long = "a" * 400
    cut = snap.warning_kind(long)
    assert len(cut) == snap.WARNING_KIND_CHARS
    assert cut.endswith("...")
    # A line of exactly the bound is kept whole.
    exact = "b" * snap.WARNING_KIND_CHARS
    assert snap.warning_kind(exact) == exact


def _console_page(messages: list[tuple[str, str]]) -> MagicMock:
    """A fake page whose first navigation emits ``messages`` to the console handler the driver registered."""
    page = _fake_page()

    def goto(url: str) -> None:
        handler = next(
            c.args[1] for c in page.on.call_args_list if c.args[0] == "console"
        )
        for kind, text in messages:
            handler(SimpleNamespace(type=kind, text=text))

    page.goto.side_effect = goto
    return page


_CONSOLE = [
    ("warning", "[Bokeh] could not set initial ranges for figure p101"),
    ("warning", "[Bokeh] could not set initial ranges for figure p202"),
    ("warning", "something else 3 times"),
    ("error", "boom\n    at x.js:1"),
    ("log", "not a warning"),
]


def test_the_benchs_browser_warnings_are_counted_by_kind_and_errors_stay_errors(
    snap, tmp_path
) -> None:
    _, errors, warnings = _drive(
        snap, tmp_path, _console_page(_CONSOLE), lambda steps: None
    )
    assert warnings == Counter(
        {
            "[Bokeh] could not set initial ranges for figure pN": 2,
            "something else N times": 1,
        }
    )
    assert errors == ["console: boom"]


def test_the_tools_browser_warnings_are_counted_by_kind_too(snap, tmp_path) -> None:
    context = MagicMock()
    context.new_page.return_value = _console_page(_CONSOLE)
    _, errors, warnings = snap.drive_tool(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[],
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert sum(warnings.values()) == 3
    assert warnings["[Bokeh] could not set initial ranges for figure pN"] == 2
    assert errors == ["console: boom"]


@pytest.mark.parametrize(
    ("kinds", "left_out"),
    [(8, []), (9, ["  and 1 other kinds"]), (3, [])],
)
def test_the_summary_says_how_many_kinds_it_leaves_out_at_the_boundary_and_never_hides_one(
    snap, kinds: int, left_out: list[str]
) -> None:
    warnings = Counter({f"kind {i}": 50 - i for i in range(kinds)})
    text = snap.format_summary(
        [],
        server="s",
        server_errors=[],
        browser_errors=[],
        browser_warnings=warnings,
    )
    lines = text.splitlines()
    start = lines.index(f"browser warnings: {sum(warnings.values())}")
    shown = min(kinds, 8)
    assert lines[start + 1 : start + 1 + shown] == [
        f"  {50 - i} x kind {i}" for i in range(shown)
    ]
    assert lines[start + 1 + shown :] == left_out


def test_the_summary_names_the_most_frequent_kinds_with_their_counts_and_counts_the_rest(
    snap,
) -> None:
    kinds = Counter({f"kind {i}": 100 - i for i in range(10)})
    text = snap.format_summary(
        [],
        server="stopped by SIGINT, exit 0",
        server_errors=[],
        browser_errors=[],
        browser_warnings=kinds,
    )
    lines = text.splitlines()
    start = lines.index(f"browser warnings: {sum(kinds.values())}")
    # The eight most frequent, most frequent first, then how many kinds are left out; the
    # total counts them all (a filter that hid a kind would hide a real warning, FM-308).
    assert lines[start + 1 : start + 10] == [
        *[f"  {100 - i} x kind {i}" for i in range(8)],
        "  and 2 other kinds",
    ]
    clean = snap.format_summary(
        [], server="s", server_errors=[], browser_errors=[], browser_warnings=Counter()
    )
    assert clean.endswith("browser warnings: 0\n")
    default = snap.format_summary([], server="s", server_errors=[], browser_errors=[])
    assert default == clean


def test_the_summary_has_one_block_per_state_and_names_what_it_could_not_read(
    snap,
) -> None:
    reached = snap.StateRecord(
        name="empty",
        reached=True,
        step="3. Wells",
        wells="",
        texts=["idle", "no run yet"],
        on_screen=["STOP: yes (y 8 to 40 of 800, x 1100 to 1160 of 1280)"],
    )
    unread = snap.StateRecord(name="snap", reached=True, texts=[])
    missed = snap.StateRecord(
        name="after-density", reached=False, reason="cells exited 1: no frame"
    )
    text = snap.format_summary(
        [reached, unread, missed],
        server="stopped by SIGINT, exit 0 in 0.1 s",
        server_errors=["ERROR a", "Traceback (most recent call last):", "x", "y"],
        browser_errors=[],
        browser_warnings=Counter({"Bokeh: could not set initial ranges N": 3}),
    )
    assert [line for line in text.splitlines() if line.startswith("== ")] == [
        "== empty ==",
        "== snap ==",
        "== after-density ==",
    ]
    assert (
        "== empty ==\nreached\nstep: 3. Wells\n"
        "on screen: STOP: yes (y 8 to 40 of 800, x 1100 to 1160 of 1280)\n"
        "Wells: ''\n"
    ) in text
    assert "idle\n\nno run yet" in text
    assert "== snap ==\nreached\nstep: ?\n" in text
    assert "active tab" not in text
    assert "Wells:" not in text.split("== snap ==")[1].split("== after")[0]
    assert "== after-density ==\nnot reached: cells exited 1: no frame" in text
    assert "server: stopped by SIGINT, exit 0 in 0.1 s" in text
    assert (
        "server errors: 4\n  ERROR a\n  Traceback (most recent call last):\n  x\n"
        in text
    )
    assert "  y" not in text  # the first three lines only
    assert "browser errors: 0" in text
    assert "browser warnings: 3\n  3 x Bokeh: could not set initial ranges N\n" in text
    assert text.endswith("\n")


# --- the script as a command ----------------------------------------------


def test_help_needs_no_playwright(tmp_path) -> None:
    """``--help`` runs in a process where importing playwright is an error."""
    script = ROOT / "scripts" / "dev" / "ui_snap.py"
    code = (
        "import runpy, sys\n"
        "sys.modules['playwright'] = None\n"
        "sys.modules['playwright.sync_api'] = None\n"
        f"sys.argv = ['ui_snap.py', '--help']\n"
        f"runpy.run_path({str(script)!r}, run_name='__main__')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--stand" in proc.stdout
    assert "--no-results" in proc.stdout


def test_a_stand_that_is_not_a_demo_is_refused_by_the_command_line(snap) -> None:
    with pytest.raises(SystemExit) as raised:
        snap.main(["--stand", "nikon-ti2"])
    assert raised.value.code == 2
    with pytest.raises(SystemExit) as raised:
        snap.main(["--profile", "nikon-ti2"])
    assert raised.value.code == 2


def test_a_refused_profile_file_ends_the_run_with_exit_2_and_writes_nothing(
    snap, tmp_path, monkeypatch, capsys
) -> None:
    """The guard's refusal reaches the exit code, and SIGINT is made a default again.

    ``main`` sets the default handler for itself before anything else (FM-160):
    the test starts it as a background shell would, with SIGINT ignored.
    """

    def refuse(name: str) -> Path:
        raise snap.RefusedStandError(
            "demo.toml names a Micro-Manager configuration ('x.cfg')"
        )

    monkeypatch.setattr(snap, "stand_profile", refuse)
    out = tmp_path / "out"
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        code = snap.main(["--stand", "demo", "--out", str(out)])
        handler = signal.getsignal(signal.SIGINT)
    finally:
        signal.signal(signal.SIGINT, before)
    assert code == 2
    assert handler is signal.default_int_handler
    assert (
        "refused: demo.toml names a Micro-Manager configuration"
        in capsys.readouterr().err
    )
    assert not out.exists()


# --- what an earlier run leaves ---------------------------------------------


def _output_names(snap) -> list[str]:
    names = [
        f"{state}{suffix}"
        for state in snap.STATE_NAMES
        for suffix in (".png", "-full.png", "-FAILED.png")
    ]
    logs = ["server.log", "tool-server.log", "tool-dry-server.log", "chain.log"]
    return [*names, "summary.txt", "progress.log", "tool-lapse-server.log", *logs]


def test_clear_outputs_removes_every_fixed_name_and_nothing_else(
    snap, tmp_path
) -> None:
    names = _output_names(snap)
    for name in [*names, "notes.txt"]:
        (tmp_path / name).write_text("old", encoding="utf-8")
    snap.clear_outputs(tmp_path)
    assert [name for name in names if (tmp_path / name).exists()] == []
    assert (tmp_path / "notes.txt").exists()


def test_a_file_that_cannot_be_removed_is_a_note_and_the_rest_are_removed(
    snap, tmp_path, monkeypatch, capsys
) -> None:
    """Windows refuses to delete a file that a viewer holds open (FM-24)."""
    names = _output_names(snap)
    for name in names:
        (tmp_path / name).write_text("old", encoding="utf-8")
    real_unlink = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "empty.png":
            raise PermissionError(13, "in use")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    snap.clear_outputs(tmp_path)
    said = capsys.readouterr().out
    assert "note: could not remove" in said
    assert "empty.png" in said
    assert [name for name in names if (tmp_path / name).exists()] == ["empty.png"]


# --- the driver, on a fake page ---------------------------------------------


def test_a_failed_chain_names_the_states_that_needed_it(snap, tmp_path) -> None:
    def run_chain(steps) -> None:
        # The calibration `stand-620` seeds is its own run and passes: only the chain's steps
        # and the `timing` fail, as in the sentence of the issue (a real `cells` that exits 1).
        if steps[0].plugin != "camera-calibration":
            raise snap.ChainFailedError("cells exited 1: x")

    records, errors, warnings = _drive(snap, tmp_path, _fake_page(), run_chain)
    assert [(r.name, r.reached) for r in records] == [
        ("empty", True),
        ("wells-selected", True),
        ("snap", True),
        ("enlarged", True),
        ("expert", True),
        ("after-density", False),
        ("with-route", False),
        ("results-all", False),
        ("well-framed", False),
        ("turned", False),
        # The short-page shots need no chain, and nor do the guided states; `wells-timed`
        # runs a `timing` of its own, and a `timing` that fails is named as every chain
        # failure is (D42).
        ("stand-620", True),
        ("plate-620", True),
        ("wells-laid-out", True),
        ("wells-timed", False),
        ("scanned", True),
        ("scan-focus-map", True),
        # The failed calibration is seeded by its own step, which fails on purpose.
        ("stand-failed-620", True),
    ]
    assert records[5].reason == "cells exited 1: x"
    assert records[6].reason == "needs the chain: cells exited 1: x"
    assert records[7].reason == "needs the chain: cells exited 1: x"
    assert records[8].reason == "needs the chain: cells exited 1: x"
    assert records[9].reason == "needs the chain: cells exited 1: x"
    assert records[13].reason == "cells exited 1: x"
    assert (errors, warnings) == ([], Counter())


def test_a_state_whose_control_times_out_is_named_and_the_next_state_runs(
    snap, tmp_path
) -> None:
    page = _fake_page(fails_on_button="Snap")
    records, _, _ = _drive(snap, tmp_path, page, lambda steps: None)
    # `after-density` takes a Snap too (the page reads the run document again at its
    # end, #297), so it fails on the same control; `enlarged`, `expert`, `with-route`,
    # `results-all` and `well-framed` run.
    assert [r.reached for r in records] == [
        True,
        True,
        False,
        True,
        True,
        False,
        *([True] * 11),
    ]
    assert records[2].reason == "Locator.click: Timeout 10000ms exceeded."
    assert records[5].reason == records[2].reason
    page.screenshot.assert_any_call(path=str(tmp_path / "snap-FAILED.png"))
    page.screenshot.assert_any_call(path=str(tmp_path / "after-density-FAILED.png"))


def test_a_step_button_that_times_out_names_the_state_and_the_next_one_runs(
    snap, tmp_path
) -> None:
    # The Wells step is clicked before the box is filled (m5 §17.8): a button that is
    # not there fails `wells-selected` alone, named.
    page = _fake_page(fails_on_button="3. Wells")
    records, _, _ = _drive(snap, tmp_path, page, lambda steps: None)
    # `wells-laid-out` clicks the same step, so it fails on the same control, named; the
    # states around them run (`wells-timed` clicks no step: it goes on from the Wells
    # screen the state before it leaves).
    assert [r.reached for r in records] == [
        True,
        False,
        *([True] * 10),
        False,
        True,
        True,
        True,
        True,
    ]
    assert records[1].reason == "Locator.click: Timeout 10000ms exceeded."
    assert records[12].reason == records[1].reason
    page.screenshot.assert_any_call(path=str(tmp_path / "wells-selected-FAILED.png"))
    page.screenshot.assert_any_call(path=str(tmp_path / "wells-laid-out-FAILED.png"))


def test_a_state_whose_control_times_out_alone_is_the_only_one_named(
    snap, tmp_path
) -> None:
    page = _fake_page(fails_on_fill=True)
    records, _, _ = _drive(snap, tmp_path, page, lambda steps: None)
    # `wells-laid-out` types the wells in the same box: the same control, named. `wells-timed`
    # types in the autofocus field, and the fake page answers every label with one box.
    # `scan-focus-map` types in the `cell_focus` field, so it fails on the same control.
    assert [r.reached for r in records] == [
        True,
        False,
        *([True] * 10),
        False,
        False,
        True,
        False,
        True,
    ]
    assert records[1].reason == "Locator.fill: Timeout 10000ms exceeded."
    assert records[12].reason == records[1].reason
    page.screenshot.assert_any_call(path=str(tmp_path / "wells-selected-FAILED.png"))


def _no_chain() -> SimpleNamespace:
    return _fake_stand()


def test_the_turned_state_picks_the_selects_second_option_and_waits_for_the_outcome(
    snap,
) -> None:
    # The option is the second, whatever its words: the choices are A1's corner alone on
    # every stand (m5 §26 D3), the usual pose first, so no word tells them apart; the
    # state ends on the strip's outcome line, never on a delay (FM-162, m5 §16.4).
    page = MagicMock()
    select = page.get_by_label.return_value
    select.locator.return_value.all_inner_texts.return_value = [
        " A1 at the back left ",
        "A1 at the front right",
    ]
    assert snap.ACTIONS["turned"] is snap._act_turned
    # The select waits to be drawn before its options are read: the click on the Plate
    # step is answered by the server, and `all_inner_texts` does not wait (an empty read
    # gave the default label and a timeout, seen at the first run of #443).
    seen: list[str] = []
    select.wait_for.side_effect = lambda **kw: seen.append("wait")
    select.locator.return_value.all_inner_texts.side_effect = lambda: (
        seen.append("read")
        or [
            " A1 at the back left ",
            "A1 at the front right",
        ]
    )
    snap._act_turned(page, _no_chain())
    assert seen == ["wait", "read"]
    assert _step_names(page) == [r"^2\. Plate"]
    page.get_by_label.assert_called_once_with("Plate lies", exact=True)
    select.select_option.assert_called_once_with(label="A1 at the front right")
    page.locator.assert_any_call("pre")
    page.locator.return_value.filter.assert_any_call(has_text="Plate orientation done")
    page.locator.return_value.filter.return_value.first.wait_for.assert_called_once_with()
    page.wait_for_timeout.assert_not_called()


def test_the_turned_state_takes_the_second_option_on_a_stand_whose_usual_pose_is_turned(
    snap,
) -> None:
    # The Ti2-E lists the usual pose first (m5 §26 D4): the word-based pick this replaces
    # would have looked for *Turned* and found neither option. Empty options are not options.
    page = MagicMock()
    select = page.get_by_label.return_value
    select.locator.return_value.all_inner_texts.return_value = [
        "",
        " A1 at the back left ",
        "A1 at the front right",
    ]
    snap._act_turned(page, _no_chain())
    select.select_option.assert_called_once_with(label="A1 at the front right")


@pytest.mark.parametrize("options", [[], ["A1 at the back left"], ["", "  "]])
def test_the_turned_state_names_the_select_when_it_offers_fewer_than_two_options(
    snap, options: list[str]
) -> None:
    page = MagicMock()
    select = page.get_by_label.return_value
    select.locator.return_value.all_inner_texts.return_value = options
    with pytest.raises(snap.ChainFailedError, match='"Plate lies" select offers'):
        snap._act_turned(page, _no_chain())
    select.select_option.assert_not_called()


def _step_names(page: MagicMock) -> list[str]:
    """The pattern of each ``get_by_role("button", name=<regex>)`` the action made."""
    return [
        c.kwargs["name"].pattern
        for c in page.mock_calls
        if c[0] == "get_by_role" and hasattr(c.kwargs.get("name"), "pattern")
    ]


def test_after_density_takes_a_snap_and_then_reads_the_results_step(snap) -> None:
    """#297: the page reads the run document again at the end of a snap, with no Refresh
    (a Refresh would redraw the map and say nothing of the redraw a snap made). Then the
    Results step, whose density row says it is done: the second of the state lines that
    start ``Done <date>`` (``cells`` is the first). The wait comes after the click, since the
    rows are on that screen only, and a wait that is dropped reads the page before it has
    redrawn. The checklist's ``✓ density`` is the expert view's now."""
    page = MagicMock()
    chains: list[list[object]] = []
    snap._act_after_density(
        page, SimpleNamespace(run_chain=chains.append, sample=snap.DEMO_SAMPLE)
    )
    assert chains == [snap.CHAIN]
    calls = page.mock_calls
    assert [call[0] for call in calls] == [
        "get_by_role",
        "get_by_role().click",
        "get_by_role",
        "get_by_role().click",
        "locator",
        "locator().filter",
        "locator().filter().nth",
        "locator().filter().nth().wait_for",
    ]
    first_role = next(c for c in calls if c[0] == "get_by_role")
    assert first_role.kwargs == {"name": "Snap"}
    assert _step_names(page) == [r"^5\. Results"]
    assert [c.kwargs for c in calls if c[0] == "locator().filter"] == [
        {"has_text": snap.DONE_ROW}
    ]
    assert [c.args for c in calls if c[0] == "locator().filter().nth"] == [(1,)]
    # No tab to click, and no Refresh.
    assert not [c for c in calls if c[0] == "get_by_text"]
    assert not [c for c in calls if c.kwargs.get("name") == "Refresh"]


def test_after_density_runs_the_chain_of_the_stands_own_plate(snap) -> None:
    """The chain registers the plate the stand's camera images and scans two wells it has: on
    ``demo-zeiss`` the 24-well plate's, not ``demo-sample``'s 96 wells (B11 is not a well there)."""
    chains: list[list[object]] = []
    snap._act_after_density(
        MagicMock(),
        SimpleNamespace(run_chain=chains.append, sample=snap.DEMO_ZEISS_SAMPLE),
    )
    assert chains == [snap.chain_steps(snap.DEMO_ZEISS_SAMPLE)]
    assert chains != [snap.CHAIN]


def test_with_route_presses_the_refresh_in_the_maps_header(snap) -> None:
    """Refresh is in the map's header row, always in view: no screen is shown first."""
    page = MagicMock()
    chains: list[list[object]] = []
    snap._act_with_route(page, SimpleNamespace(run_chain=chains.append))
    assert chains == [[snap.ROUTE_STEP]]
    roots = [
        (c[0], c.args, c.kwargs)
        for c in page.mock_calls
        if c[0] in ("get_by_text", "get_by_role")
    ]
    assert roots == [("get_by_role", ("button",), {"name": "Refresh"})]


def test_the_step_locators_match_a_steps_name_from_its_number(snap) -> None:
    """A step's name is ``3. Wells`` and gains ``✓`` when done: it is matched from its
    start, so that the box's label *Wells* and the map's *Plate* are never one."""
    page = MagicMock()
    snap._step_button(page, 3, "Wells")
    (pattern,) = _step_names(page)
    assert pattern == r"^3\. Wells"
    name = re.compile(pattern)
    for found in ("3. Wells", "3. Wells ✓"):
        assert name.search(found)
    for other in ("Wells", "13. Wells", "2. Wells", "Plate", "3. Plate"):
        assert not name.search(other)


def test_wells_selected_opens_the_wells_step_before_it_fills_the_box(snap) -> None:
    page = MagicMock()
    order: list[str] = []

    def role(*args: object, **kwargs: object) -> MagicMock:
        name = kwargs.get("name")
        found = MagicMock()
        found.click.side_effect = lambda: order.append(
            f"click:{getattr(name, 'pattern', name)}"
        )
        return found

    page.get_by_role.side_effect = role
    box = page.get_by_label.return_value
    box.fill.side_effect = lambda text: order.append(f"fill:{text}")
    box.press.side_effect = lambda key: order.append(f"press:{key}")
    snap._act_wells_selected(page, _no_chain())
    # Connect is clicked only when enabled (FM-162); then the step, then the box.
    assert order[-3:] == [r"click:^3\. Wells", "fill:A1:B2", "press:Enter"]
    # The box is found by its exact label: *Wells* is the step's name too, with a number.
    page.get_by_label.assert_called_once_with("Wells", exact=True)


def test_snap_clicks_the_image_without_a_tab(snap) -> None:
    page = MagicMock()
    snap._act_snap(page, _no_chain())
    assert [c.kwargs.get("name") for c in page.mock_calls if c[0] == "get_by_role"] == [
        "Snap"
    ]
    assert not [c for c in page.mock_calls if c[0] == "get_by_text"]


def test_expert_waits_for_the_pressed_class_and_the_switch_goes_off_after_the_photograph(
    snap, tmp_path
) -> None:
    # A pressed Toggle's button has `bk-active` (measured, Panel 1.10.0): the state waits
    # for it, and puts the switch off again after the photograph (m5 §17.8).
    page = MagicMock()
    snap._act_expert(page, _no_chain())
    page.get_by_role.assert_called_once_with("button", name="Expert view")
    page.get_by_role.return_value.click.assert_called_once_with()
    page.locator.assert_called_once_with("button.bk-active")
    page.locator.return_value.filter.assert_called_once_with(has_text="Expert view")
    page.locator.return_value.filter.return_value.wait_for.assert_called_once_with()

    off = MagicMock()
    snap._after_expert(off, _no_chain())
    off.get_by_role.return_value.click.assert_called_once_with()
    off.locator.return_value.filter.return_value.wait_for.assert_called_once_with(
        state="detached"
    )
    assert {
        "snap": snap._after_snap,
        "enlarged": snap._after_enlarged,
        "expert": snap._after_expert,
        "well-framed": snap._after_well_framed,
        "stand-620": snap._after_short,
        "plate-620": snap._after_short,
        "stand-failed-620": snap._after_short,
    } == snap.AFTER_ACTIONS

    # In the driver: the photograph is taken before the switch goes off.
    order: list[str] = []
    drive_page = _fake_page()
    drive_page.screenshot.side_effect = lambda **kw: order.append(Path(kw["path"]).name)
    real_role = drive_page.get_by_role.side_effect

    def role(*args: object, **kwargs: object) -> MagicMock:
        found = real_role(*args, **kwargs)
        if kwargs.get("name") == "Expert view":
            found.click.side_effect = lambda: order.append("click:Expert view")
        return found

    drive_page.get_by_role.side_effect = role
    _drive(snap, tmp_path, drive_page, lambda steps: None)
    first = order.index("click:Expert view")
    assert order[first : first + 4] == [
        "click:Expert view",
        "expert.png",
        "expert-full.png",
        "click:Expert view",
    ]


# --- `well-framed`: a well framed by a double-click, a field's frame, Whole plate (m5 §24.6, #680)


def test_the_figures_names_and_whole_plate_are_the_components_own(snap) -> None:
    # The script imports nothing of smc at import: its copies are pinned here (FM-45).
    from smc.ui.image_view import IMAGE_FIGURE_NAME
    from smc.ui.plate_map import MAP_FIGURE_NAME, WHOLE_PLATE_LABEL

    assert snap.MAP_FIGURE_NAME == MAP_FIGURE_NAME
    assert snap.IMAGE_FIGURE_NAME == IMAGE_FIGURE_NAME
    assert snap.WHOLE_PLATE_LABEL == WHOLE_PLATE_LABEL
    assert snap.ACTIONS["well-framed"] is snap._act_well_framed
    assert snap.AFTER_ACTIONS["well-framed"] is snap._after_well_framed


def _probes(*answers: dict[str, Any]) -> MagicMock:
    """A page whose BokehJS probe answers each of ``answers`` in turn."""
    page = MagicMock()
    page.evaluate.side_effect = list(answers)
    return page


def _at(x0: float, x1: float, y0: float, y1: float, **more: Any) -> dict[str, Any]:
    return {"x0": x0, "x1": x1, "y0": y0, "y1": y1, "px": 300.0, "py": 400.0, **more}


def test_well_framed_double_clicks_the_frames_readback_and_waits_for_the_map_to_narrow(
    snap,
) -> None:
    page = _probes(_at(-60000, 60000, -40000, 40000), _at(-60000, 60000, -40000, 40000))
    stand = _fake_stand()
    snap._act_well_framed(page, stand)
    # The point is the frame's readback, placed by BokehJS: both probes ask for it.
    for call in page.evaluate.call_args_list:
        assert call.args[1] == [
            snap.MAP_FIGURE_NAME,
            snap.IMAGE_FIGURE_NAME,
            _FIRST_FRAME.x_um,
            _FIRST_FRAME.y_um,
        ]
    page.mouse.dblclick.assert_called_once_with(300.0, 400.0)
    # The wait is for the map to narrow to under half its width, never a delay (FM-162).
    page.wait_for_function.assert_called_once()
    assert page.wait_for_function.call_args.kwargs["arg"] == [
        snap.MAP_FIGURE_NAME,
        60000.0,
        False,
    ]
    assert stand.scanned_frame is _FIRST_FRAME
    assert stand.map_ranges == (-60000.0, 60000.0, -40000.0, 40000.0)


def test_well_framed_clicks_the_field_then_whole_plate_and_says_the_ranges(
    snap,
) -> None:
    stand = _fake_stand(
        scanned_frame=_FIRST_FRAME, map_ranges=(-60000.0, 60000.0, -40000.0, 40000.0)
    )
    page = _probes(
        _at(5000, 13000, 1000, 8000),  # framed
        _at(5000, 13000, 1000, 8000),  # the point, placed again on the zoomed map
        {"title": "B2 B2_0000; 3 cells"},
        _at(-60000, 60000, -40000, 40000),  # after Whole plate
    )
    readings = snap._after_well_framed(page, stand)
    page.mouse.click.assert_called_once_with(300.0, 400.0)
    waits = [call.kwargs["arg"] for call in page.wait_for_function.call_args_list]
    # The image's title names the frame, then the map widens back past the framed width.
    assert waits == [
        [snap.IMAGE_FIGURE_NAME, "B2_0000"],
        [snap.MAP_FIGURE_NAME, 12000.0, True],
    ]
    page.get_by_role.assert_any_call("button", name="Whole plate", exact=True)
    assert snap.well_framed_facts(readings) == [
        "frame clicked: B2 B2_0000 at (9000.0, 4500.0)",
        "map before: x -60000 to 60000, y -40000 to 40000",
        "map framed: x 5000 to 13000, y 1000 to 8000; holds the well: yes",
        "image title after the click: B2 B2_0000; 3 cells",
        "map after Whole plate: x -60000 to 60000, y -40000 to 40000; "
        "same ranges as before: yes",
    ]


def test_well_framed_says_no_when_the_frame_misses_the_well_or_the_plate_is_not_given_back(
    snap,
) -> None:
    stand = _fake_stand(
        scanned_frame=_FIRST_FRAME, map_ranges=(-60000.0, 60000.0, -40000.0, 40000.0)
    )
    page = _probes(
        _at(7000, 13000, 1000, 8000),  # misses the well's left edge (6000)
        _at(7000, 13000, 1000, 8000),
        {},  # no title read
        _at(-60000, 60010, -40000, 40000),  # 10 µm off
    )
    facts = snap.well_framed_facts(snap._after_well_framed(page, stand))
    assert facts[2].endswith("holds the well: NO")
    assert facts[3] == "image title after the click: ?"
    assert facts[4].endswith("same ranges as before: NO")
    # Ranges that cannot be read are `?`, never a guess.
    assert snap._holds(None, _FIRST_FRAME.outline) == "?"
    assert snap._same_ranges(None, (0.0, 1.0, 0.0, 1.0)) == "?"
    assert snap._ranges({"x0": 1.0, "x1": float("nan"), "y0": 0.0, "y1": 1.0}) is None
    assert snap._ranges({"x0": True, "x1": 1.0, "y0": 0.0, "y1": 1.0}) is None


def test_a_page_where_bokehjs_finds_no_map_fails_the_state_named(snap) -> None:
    page = _probes({}, {})
    with pytest.raises(snap.ChainFailedError, match="not found through BokehJS"):
        snap._act_well_framed(page, _fake_stand())
    page.mouse.dblclick.assert_not_called()


def test_first_frame_reads_the_chains_first_frame_and_its_wells_outline(
    snap, tmp_path
) -> None:
    from select_fields_seed import CENTRES, RADIUS_UM, seed_run

    seed = seed_run(tmp_path, cells=[], wells=("B2", "A1"))
    frame = snap.first_frame(seed.path)
    first = seed.scan.frames[0]
    assert (frame.well, frame.name) == (first.well, first.name) == ("B2", first.name)
    assert (frame.x_um, frame.y_um) == (first.x_um, first.y_um)
    x, y = CENTRES["B2"]
    assert frame.outline == pytest.approx(
        (x - RADIUS_UM, y - RADIUS_UM, x + RADIUS_UM, y + RADIUS_UM)
    )
    # A document with no usable scan is the state's failure, in the loader's words.
    (tmp_path / "other").mkdir()
    with pytest.raises(snap.ChainFailedError, match="no scan to frame a well of"):
        snap.first_frame(tmp_path / "other" / "run.json")


# --- `enlarged`: the image over the window and back (m5 §24.6, #631) ---------------------

_BEFORE_BOX = {"x": 840.0, "y": 195.0, "width": 440.0, "height": 360.0}
_ENLARGED_BOX = {"x": 0.0, "y": 41.0, "width": 1280.0, "height": 433.0}


def _boxes_page(*boxes: object, viewport: object = None) -> MagicMock:
    """A page whose image figure has each of ``boxes`` in turn: before, enlarged, after *Reduce*."""
    page = MagicMock()
    page.locator.return_value.last.bounding_box.side_effect = list(boxes)
    page.viewport_size = (
        {"width": 1280, "height": 800} if viewport is None else viewport
    )
    return page


def test_the_enlarged_state_presses_enlarge_waits_for_the_pressed_class_and_gives_the_box_back(
    snap, tmp_path
) -> None:
    stand = _no_chain()
    page = _boxes_page(_BEFORE_BOX)
    snap._act_enlarged(page, stand)
    # The box before is kept for the reading after *Reduce*; the toggle is found by its
    # exact name, and the state waits for the pressed class on the button that now reads
    # *Reduce* (never a delay: FM-162).
    assert stand.image_box == _BEFORE_BOX
    page.get_by_role.assert_called_once_with("button", name="Enlarge", exact=True)
    page.get_by_role.return_value.click.assert_called_once_with()
    page.locator.return_value.filter.assert_called_once_with(has_text="Reduce")
    page.locator.return_value.filter.return_value.wait_for.assert_called_once_with()

    # In the driver: the photograph is taken while the view is enlarged, then *Reduce*.
    order: list[str] = []
    drive_page = _fake_page()
    drive_page.screenshot.side_effect = lambda **kw: order.append(Path(kw["path"]).name)
    real_role = drive_page.get_by_role.side_effect

    def role(*args: object, **kwargs: object) -> MagicMock:
        found = real_role(*args, **kwargs)
        if kwargs.get("name") in ("Enlarge", "Reduce"):
            name = kwargs["name"]
            found.click.side_effect = lambda: order.append(f"click:{name}")
        return found

    drive_page.get_by_role.side_effect = role
    _drive(snap, tmp_path, drive_page, lambda steps: None)
    first = order.index("click:Enlarge")
    assert order[first : first + 4] == [
        "click:Enlarge",
        "enlarged.png",
        "enlarged-full.png",
        "click:Reduce",
    ]


def test_the_enlarged_state_says_the_canvas_spans_the_page_and_that_reduce_gave_the_box_back(
    snap,
) -> None:
    stand = _no_chain()
    page = _boxes_page(_BEFORE_BOX, _ENLARGED_BOX, dict(_BEFORE_BOX))
    snap._act_enlarged(page, stand)
    readings = snap._after_enlarged(page, stand)
    assert readings == [
        ("canvas before Enlarge", "x 840 to 1280, y 195 to 555 (440 x 360)"),
        (
            "canvas enlarged",
            "x 0 to 1280, y 41 to 474 (1280 x 433); spans the page's width: yes; "
            "at least 400 px high: yes",
        ),
        (
            "canvas after Reduce",
            "x 840 to 1280, y 195 to 555 (440 x 360); same box as before: yes",
        ),
    ]
    assert snap.enlarged_facts(readings) == [
        f"{label}: {text}" for label, text in readings
    ]
    # *Reduce* is pressed, the pressed class is awaited gone, and the page settles for a tick
    # before the box is read again: a canvas read at once would be the enlarged one still.
    page.get_by_role.assert_called_with("button", name="Reduce", exact=True)
    page.locator.return_value.filter.return_value.wait_for.assert_called_with(
        state="detached"
    )
    page.wait_for_timeout.assert_called_once_with(snap.SETTLE_MS)


@pytest.mark.parametrize(
    ("enlarged", "viewport_width", "words"),
    [
        # Narrower than the page (the overlay did not take the width): said, never asserted.
        (
            {**_ENLARGED_BOX, "width": 900.0},
            1280,
            "spans the page's width: NO; at least 400 px high: yes",
        ),
        # Too low to be worth enlarging.
        (
            {**_ENLARGED_BOX, "height": 300.0},
            1280,
            "spans the page's width: yes; at least 400 px high: NO",
        ),
        # A page at 1600 px (`--width`): 1280 is not its width.
        (_ENLARGED_BOX, 1600, "spans the page's width: NO; at least 400 px high: yes"),
        # Ten pixels short of the page still spans it (a scroll bar); eleven do not.
        (
            {**_ENLARGED_BOX, "width": 1270.0},
            1280,
            "spans the page's width: yes; at least 400 px high: yes",
        ),
        (
            {**_ENLARGED_BOX, "width": 1269.0},
            1280,
            "spans the page's width: NO; at least 400 px high: yes",
        ),
    ],
)
def test_the_enlarged_state_says_no_where_the_canvas_misses(
    snap, enlarged: dict[str, float], viewport_width: int, words: str
) -> None:
    stand = _no_chain()
    page = _boxes_page(
        _BEFORE_BOX,
        enlarged,
        _BEFORE_BOX,
        viewport={"width": viewport_width, "height": 800},
    )
    snap._act_enlarged(page, stand)
    readings = dict(snap._after_enlarged(page, stand))
    assert readings["canvas enlarged"].endswith("; " + words)


def test_the_enlarged_state_says_no_when_reduce_did_not_give_the_box_back(
    snap,
) -> None:
    stand = _no_chain()
    moved = {**_BEFORE_BOX, "height": 380.0}
    page = _boxes_page(_BEFORE_BOX, _ENLARGED_BOX, moved)
    snap._act_enlarged(page, stand)
    readings = dict(snap._after_enlarged(page, stand))
    assert readings["canvas after Reduce"].endswith("same box as before: NO")
    # A pixel of difference is the same box.
    near = {**_BEFORE_BOX, "x": 840.6}
    page = _boxes_page(_BEFORE_BOX, _ENLARGED_BOX, near)
    snap._act_enlarged(page, stand)
    readings = dict(snap._after_enlarged(page, stand))
    assert readings["canvas after Reduce"].endswith("same box as before: yes")


def test_the_enlarged_state_says_a_box_the_browser_did_not_give_as_unknown(
    snap,
) -> None:
    # A browser that refuses the read, or a figure not drawn: `?`, never the enlarged box in
    # its place and never a yes.
    stand = _no_chain()
    page = _boxes_page(None, _ENLARGED_BOX, _BEFORE_BOX)
    snap._act_enlarged(page, stand)
    assert stand.image_box is None
    readings = dict(snap._after_enlarged(page, stand))
    assert readings["canvas before Enlarge"] == "?"
    assert readings["canvas after Reduce"].endswith("same box as before: ?")
    failing = _boxes_page(_BEFORE_BOX)
    failing.locator.return_value.last.bounding_box.side_effect = RuntimeError("gone")
    assert snap._image_box(failing) is None


def test_a_state_that_failed_while_enlarged_leaves_the_page_reduced(
    snap, tmp_path
) -> None:
    # The pressed class never came: the view may cover the window, and every state after it
    # would read a page it is not about, so the driver presses *Reduce* (as `_after_short`
    # puts the 620 px viewport back) and goes on.
    pressed: list[str] = []
    page = _fake_page()
    real_role = page.get_by_role.side_effect

    def role(*args: object, **kwargs: object) -> MagicMock:
        found = real_role(*args, **kwargs)
        if kwargs.get("name") == "Reduce":
            found.count.return_value = 1
            found.click.side_effect = lambda: pressed.append("click:Reduce")
        return found

    page.get_by_role.side_effect = role
    # The wait for the pressed class (the button that reads *Reduce*) times out the first time,
    # the action's; the driver's own put-back then waits for it to go and gets it.
    reduce_wait = MagicMock()
    reduce_wait.wait_for.side_effect = [
        _FakeError("Locator.wait_for: Timeout 10000ms exceeded."),
        None,
    ]

    def filtered(*args: object, **kwargs: object) -> MagicMock:
        return reduce_wait if kwargs.get("has_text") == "Reduce" else MagicMock()

    page.locator.return_value.filter.side_effect = filtered
    records, _, _ = _drive(snap, tmp_path, page, lambda steps: None)
    enlarged = next(r for r in records if r.name == "enlarged")
    assert not enlarged.reached
    assert enlarged.reason is not None
    assert "wait_for" in enlarged.reason
    assert pressed == ["click:Reduce"]
    assert next(r for r in records if r.name == "expert").reached


def test_the_enlarged_labels_are_the_image_views(snap) -> None:
    # This script imports nothing of smc at import, so its copies are pinned here.
    if os.environ.get("SMC_REQUIRE_UI"):
        import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
    else:
        pytest.importorskip("panel")
    from smc.ui.image_view import ENLARGE_LABEL, REDUCE_LABEL

    assert (snap.ENLARGE_LABEL, snap.REDUCE_LABEL) == (ENLARGE_LABEL, REDUCE_LABEL)


def test_the_viewport_defaults_to_1280_by_800_and_the_options_stay(snap) -> None:
    args = snap.build_parser().parse_args([])
    assert (args.width, args.height) == (1280, 800)
    args = snap.build_parser().parse_args(["--width", "1600", "--height", "1000"])
    assert (args.width, args.height) == (1600, 1000)


def _located(boxes: dict[str, dict[str, float] | None]) -> list[tuple[str, MagicMock]]:
    """The frame parts as ``_frame_parts`` gives them, with a box for each name in ``boxes``.

    ``None`` is a part the browser draws no box for; a name left out is not on the page.
    """
    parts = []
    for name in ("STOP", "step bar", "map", "image", "drive bar"):
        found = MagicMock()
        found.count.return_value = 1 if name in boxes else 0
        found.first.bounding_box.return_value = boxes.get(name)
        parts.append((name, found))
    return parts


def _box(x: float, y: float, width: float, height: float) -> dict[str, float]:
    return {"x": x, "y": y, "width": width, "height": height}


def test_on_screen_says_where_each_part_is_and_never_guesses(snap, monkeypatch) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    # No *Measure the offsets* anywhere: the last line is the block's, said as such (D23).
    page.get_by_role.return_value.count.return_value = 0
    parts = _located(
        {
            "STOP": _box(1200, 5, 60, 30),
            "step bar": _box(10, 70, 170, 30),
            "map": _box(400, 195, 440, 400),
            "image": _box(840, 178, 440, 460),
            # Below the fold: its bottom is past the viewport's.
            "drive bar": _box(850, 760, 100, 50),
        }
    )
    monkeypatch.setattr(snap, "_frame_parts", lambda page: parts)
    assert snap._on_screen(page) == [
        "STOP: yes (y 5 to 35 of 800, x 1200 to 1260 of 1280)",
        "step bar: yes (y 70 to 100 of 800, x 10 to 180 of 1280)",
        "map: yes (y 195 to 595 of 800, x 400 to 840 of 1280)",
        "image: yes (y 178 to 638 of 800, x 840 to 1280 of 1280)",
        "drive bar: NO (y 760 to 810 of 800, x 850 to 950 of 1280)",
        "offsets block: not on this screen",
    ]
    # A part the browser draws no box for, and one that is not on the page, are said so,
    # never guessed to be in view.
    parts = _located({"STOP": None})
    assert snap._on_screen(page)[:2] == [
        "STOP: not drawn",
        "step bar: not on the page",
    ]
    # A part wider than the viewport is not on screen either (a drive bar that runs past
    # the window was the first finding of #443).
    parts = _located({"STOP": _box(1200, 5, 100, 30)})
    assert snap._on_screen(page)[0].startswith("STOP: NO (")
    # A page with no viewport (a fake) says nothing.
    assert snap._on_screen(MagicMock()) == []


# --- the offsets block's line (m5 §18.6 D23, #557) -------------------------------------


def _offsets_page(*, count: int, visible: bool = False) -> MagicMock:
    """A page that finds ``count`` *Measure the offsets* buttons, the first one visible or not."""
    page = MagicMock()
    found = page.get_by_role.return_value
    found.count.return_value = count
    found.first.is_visible.return_value = visible
    return page


def test_the_offsets_block_line_says_shown_hidden_not_on_this_screen_or_unknown(
    snap,
) -> None:
    # Panel draws only the screen shown, so a button that is not found at all is another fact
    # than one found and not visible: the default role query counts 0 for both (§18.6.1).
    assert snap._offsets_block_line(_offsets_page(count=0)) == (
        "offsets block: not on this screen"
    )
    assert snap._offsets_block_line(_offsets_page(count=1, visible=False)) == (
        "offsets block: hidden"
    )
    assert snap._offsets_block_line(_offsets_page(count=1, visible=True)) == (
        "offsets block: shown"
    )

    # The query names the button whole and asks for the hidden ones too: without that a hidden
    # block would count 0 and read as *not on this screen*.
    page = _offsets_page(count=1, visible=True)
    snap._offsets_block_line(page)
    page.get_by_role.assert_called_once_with(
        "button", name="Measure the offsets", exact=True, include_hidden=True
    )

    # A browser that refuses the read, in the query or in the answer, is `?` and never a guess.
    refusing = _offsets_page(count=1)
    refusing.get_by_role.side_effect = _FakeError("Locator: the page is closed")
    assert snap._offsets_block_line(refusing) == "offsets block: ?"
    broken = _offsets_page(count=1)
    broken.get_by_role.return_value.first.is_visible.side_effect = _FakeError("closed")
    assert snap._offsets_block_line(broken) == "offsets block: ?"
    counting = _offsets_page(count=1)
    counting.get_by_role.return_value.count.side_effect = _FakeError("closed")
    assert snap._offsets_block_line(counting) == "offsets block: ?"


def test_on_screen_ends_with_the_offsets_block_line_and_a_page_without_a_viewport_gives_nothing(
    snap, monkeypatch
) -> None:
    # For every kind of state: the frame's, a short page's, a guided state's, the Results screen's.
    parts = _located({"STOP": _box(1200, 5, 60, 30)})
    monkeypatch.setattr(snap, "_frame_parts", lambda page: parts)
    monkeypatch.setattr(snap, "_short_parts", lambda page, state: parts)
    monkeypatch.setattr(snap, "_guided_parts", lambda page, state, sample: parts)
    monkeypatch.setattr(snap, "_results_parts", lambda page: parts)
    for state in (
        None,
        "snap",
        "stand-620",
        "plate-620",
        "stand-failed-620",
        "scanned",
        "results-all",
    ):
        for count, visible, line in (
            (0, False, "offsets block: not on this screen"),
            (1, False, "offsets block: hidden"),
            (1, True, "offsets block: shown"),
        ):
            page = _offsets_page(count=count, visible=visible)
            page.viewport_size = {"width": 1280, "height": 800}
            page.evaluate.return_value = 137.4
            lines = snap._on_screen(page, state)
            # After the header's line, which stays where it was.
            assert lines[-2:] == ["header: 137 px", line], state
            assert lines[0].startswith("STOP: yes ("), state

    # A page with no viewport size (a fake) gives nothing, the block's line included, and does
    # not ask the browser for the button.
    fake = MagicMock()
    assert snap._on_screen(fake) == []
    fake.get_by_role.assert_not_called()


def test_the_offsets_measure_words_are_the_guides_and_the_widgets(
    snap, fake_microscope, tmp_path
) -> None:
    from smc.ui.guide import OFFSETS_MEASURE_LABEL

    # The script imports nothing of smc at import, so its copy of the label is pinned (FM-45)
    # to the guide's and to the button the page draws: a label changed in one place and not in
    # the others would make every state say `not on this screen`.
    assert snap.OFFSETS_MEASURE == OFFSETS_MEASURE_LABEL == "Measure the offsets"
    if os.environ.get("SMC_REQUIRE_UI"):
        import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
    else:
        pytest.importorskip("panel")
    from smc.ui.controller import PlatePage
    from smc.ui.plate_page import PlatePageView

    page = PlatePage(fake_microscope, tmp_path / "run.json")
    try:
        view = PlatePageView(page)
        assert view.offsets_measure_button.label == snap.OFFSETS_MEASURE
    finally:
        page.close()


# --- the short-page states of D12 (m5 §17.2, §17.8, #444) -----------------------------


def test_the_short_page_states_name_the_screens_titles_the_guide_draws(snap) -> None:
    from smc.ui.guide import SCREEN_TITLES, scan_title

    # The script imports nothing of smc at import, so its copy of the titles is pinned: the
    # two short-page screens' and, for the guided states, the Wells screen's and the Scan
    # screen's, which names the two wells the state types, in plate order.
    assert {
        "stand-620": SCREEN_TITLES["stand"],
        # The Stand screen again, after a calibration that failed (#658).
        "stand-failed-620": SCREEN_TITLES["stand"],
        "plate-620": SCREEN_TITLES["plate"],
        "wells-laid-out": SCREEN_TITLES["wells"],
        # `wells-timed` stays on the Wells screen (m5 §17.12.12 D42).
        "wells-timed": SCREEN_TITLES["wells"],
        "scanned": scan_title(["B11", "B2"], []),
        # `scan-focus-map` is on the Scan screen, over the same plan (m5 §25 D2).
        "scan-focus-map": scan_title(["B11", "B2"], []),
        # The Results screen's, which `results-all` reads (m5 §17.11.4).
        "results-all": SCREEN_TITLES["results"],
    } == snap.SCREEN_TITLE_OF
    assert snap.SHORT_VIEWPORT_HEIGHT_PX == 620


@pytest.mark.parametrize(
    ("action", "number", "title", "heading", "then_waits_for"),
    [
        # The Stand screen after a seeded calibration waits for its numbers' first line.
        (
            "_act_stand_620",
            1,
            "Stand",
            "Which stand, and which preset?",
            "wait:^Camera calibration (at |\\()",
        ),
        ("_act_plate_620", 2, "Plate", "Where is the plate?", None),
        # ... and after one that failed, for the failed line.
        (
            "_act_stand_failed_620",
            1,
            "Stand",
            "Which stand, and which preset?",
            "wait:^The last calibration failed",
        ),
    ],
)
def test_a_short_page_state_connects_forgets_the_outcome_shrinks_then_opens_its_screen(
    snap, action: str, number: int, title: str, heading: str, then_waits_for: str | None
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    order: list[str] = []
    page.set_viewport_size.side_effect = lambda size: order.append(f"resize:{size}")

    def role(*args: object, **kwargs: object) -> MagicMock:
        name = kwargs.get("name")
        found = MagicMock()
        found.is_enabled.return_value = False  # connected already: no click, FM-162
        found.click.side_effect = lambda: order.append(
            f"click:{getattr(name, 'pattern', name)}"
        )
        return found

    page.get_by_role.side_effect = role

    def filtered(*, has_text: object) -> MagicMock:
        label = getattr(has_text, "pattern", None)
        found = MagicMock()
        found.first.wait_for.side_effect = lambda: order.append(
            "wait:title" if label is None else f"wait:{label}"
        )
        return found

    page.locator.return_value.filter.side_effect = filtered
    getattr(snap, action)(page, _no_chain())
    # The outcome the earlier states left is forgotten with *Refresh* (D12 measures the
    # header with its outcome lines empty); the page shrinks before the screen opens, so
    # that it is laid out at 620 px and never resized under the photograph; the state ends
    # on the screen's own title (FM-162), never on a delay.
    assert order == [
        "click:Refresh",
        "resize:{'width': 1280, 'height': 620}",
        f"click:^{number}\\. {title}",
        "wait:title",
        *([then_waits_for] if then_waits_for else []),
    ]
    page.locator.return_value.filter.assert_any_call(has_text=heading)
    page.wait_for_timeout.assert_not_called()


def test_a_short_page_state_puts_the_runs_viewport_back_after_its_photograph(
    snap,
    tmp_path,
) -> None:
    page = MagicMock()
    snap._after_short(page, SimpleNamespace(viewport=(1600, 1000)))
    page.set_viewport_size.assert_called_once_with({"width": 1600, "height": 1000})
    # In the driver the photograph is taken at 620 and the viewport is put back after it,
    # and the states after them see the run's size again.
    order: list[str] = []
    drive_page = _fake_page()
    drive_page.set_viewport_size.side_effect = lambda size: order.append(
        f"resize:{size['height']}"
    )
    drive_page.screenshot.side_effect = lambda **kw: order.append(Path(kw["path"]).name)
    _drive(snap, tmp_path, drive_page, lambda steps: None)
    first = order.index("stand-620.png")
    assert order[first - 1] == "resize:620"
    assert order[first : first + 3] == [
        "stand-620.png",
        "stand-620-full.png",
        "resize:800",
    ]
    second = order.index("plate-620.png")
    assert order[second - 1] == "resize:620"
    assert order[second + 2] == "resize:800"
    # The short states are the last two: nothing is photographed at a short height before.
    assert order.index("turned.png") < first < second


def test_on_screen_reports_the_title_and_the_first_action_of_a_short_page(
    snap, monkeypatch
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 620}
    page.get_by_role.return_value.count.return_value = 0
    seen: list[tuple[str, object]] = []

    def part(name: str, box: dict[str, float] | None) -> tuple[str, MagicMock]:
        found = MagicMock()
        found.count.return_value = 1
        found.first.bounding_box.return_value = box
        seen.append((name, found))
        return name, found

    parts = [
        part("STOP", _box(1200, 5, 60, 30)),
        part("step bar", _box(10, 73, 170, 31)),
        part("title", _box(10, 142, 370, 17)),
        # The Plate screen's first action, past the window's bottom: the finding of the
        # first run, when the header held a stale outcome line.
        part("first action", _box(10, 592, 73, 31)),
    ]
    monkeypatch.setattr(snap, "_short_parts", lambda page, state: parts)
    assert snap._on_screen(page, "plate-620") == [
        "STOP: yes (y 5 to 35 of 620, x 1200 to 1260 of 1280)",
        "step bar: yes (y 73 to 104 of 620, x 10 to 180 of 1280)",
        "title: yes (y 142 to 159 of 620, x 10 to 380 of 1280)",
        "first action: NO (y 592 to 623 of 620, x 10 to 83 of 1280)",
        "offsets block: not on this screen",
    ]


def test_the_short_parts_are_the_strip_the_step_bar_the_title_and_the_first_action(
    snap,
) -> None:
    page = MagicMock()
    stand = {n: c for n, c in snap._short_parts(page, "stand-620")}
    # The Stand states add the calibration pane they are about, read by its first line (#658).
    assert list(stand) == [
        "STOP",
        "step bar",
        "title",
        "first action",
        "calibration numbers, first line",
    ]
    page.get_by_role.assert_any_call("button", name="Load", exact=True)
    page.locator.return_value.filter.assert_any_call(
        has_text="Which stand, and which preset?"
    )
    page.locator.return_value.filter.assert_any_call(has_text=snap.CALIBRATION_NUMBERS)
    failed = MagicMock()
    parts = [n for n, _ in snap._short_parts(failed, "stand-failed-620")]
    assert parts == [
        "STOP",
        "step bar",
        "title",
        "first action",
        "calibration failed, first line",
    ]
    failed.get_by_role.assert_any_call("button", name="Load", exact=True)
    failed.locator.return_value.filter.assert_any_call(has_text=snap.CALIBRATION_FAILED)
    page = MagicMock()
    snap._short_parts(page, "plate-620")
    names = [
        c.kwargs["name"].pattern
        for c in page.get_by_role.mock_calls
        if hasattr(c.kwargs.get("name"), "pattern")
    ]
    # The first *Go to* of the rows, and the Stand step's button for the step bar.
    assert r"^Go to " in names
    assert r"^1\. Stand" in names
    page.locator.return_value.filter.assert_any_call(has_text="Where is the plate?")
    # The Plate screen has no calibration pane to read.
    assert [n for n, _ in snap._short_parts(MagicMock(), "plate-620")] == [
        "STOP",
        "step bar",
        "title",
        "first action",
    ]


# --- the Stand screen after a seeded and a failed calibration (m5 §23.2, §22.2, #658) ---------


def test_the_calibration_words_are_the_guides(snap) -> None:
    from smc.ui.guide import (
        CalibrationNote,
        CalibrationNumbers,
        calibration_numbers_text,
        stand_calibration_failed,
    )

    # The script imports nothing of smc at import, so its copies of what the two panes start
    # with are pinned (FM-45): a reworded pane would make both states wait ten seconds for a
    # text that never comes and say `not reached`.
    numbers = CalibrationNumbers(1.0, 0.0, False, 0.0, 128.0)
    for objective in ("Nikon 10X S Fluor", None):
        note = CalibrationNote(
            objective, "2026-11-25 16:35:00", "2026-11-25 16:35", numbers
        )
        first = calibration_numbers_text(note).splitlines()[0]
        assert snap.CALIBRATION_NUMBERS.search(first), first
    assert snap.CALIBRATION_FAILED.search(stand_calibration_failed("the frames barely"))
    # Not the known block's `Camera: calibrated at ...` line, nor the tool's command line.
    assert not snap.CALIBRATION_NUMBERS.search(
        "Camera: calibrated at Nikon 10X S Fluor on 2026-11-25 16:35"
    )
    assert not snap.CALIBRATION_NUMBERS.search("smc run camera-calibration -p x")
    assert not snap.CALIBRATION_FAILED.search("Camera: not calibrated (the arrows ...)")


def test_the_calibration_seeds_are_real_runs_that_the_plugins_params_accept(
    snap,
) -> None:
    from smc.plugins.params import parse_params
    from smc.plugins.registry import load

    profile = snap.stand_profile("demo-sample")
    params = load("camera-calibration").plugin.Params
    for step in (snap.CALIBRATION_STEP, snap.FAILING_CALIBRATION_STEP):
        assert step.plugin == "camera-calibration"
        parse_params(params, [f"{key}={value}" for key, value in step.params])
        # Real runs beside the page: the tool refuses a dry run, which is what the page is in.
        command = snap.run_command("py", step, profile, Path("/work/run.json"))
        assert "--dry-run" not in command
    assert snap.CALIBRATION_STEP.params == ()
    # The failing seed's probe is the tool's own largest, which no frame of the demo follows.
    assert dict(snap.FAILING_CALIBRATION_STEP.params) == {"step_um": "2000"}


def test_stand_620_seeds_a_calibration_beside_the_page_before_it_opens_the_screen(
    snap,
) -> None:
    page, order = _recording_page()
    seeded: list[object] = []
    stand = _fake_stand(
        lambda steps: (seeded.append(list(steps)), order.append("seed"))[1]
    )
    readings = snap._act_stand_620(page, stand)
    # The good calibration, and not the failing one (same plugin, other parameters).
    assert seeded == [[snap.CALIBRATION_STEP]]
    # The run comes first (the page reads the run document again at the *Refresh* that
    # `_open_screen` clicks), and the state ends on the numbers' first line, never a delay.
    assert order[0] == "seed"
    assert order[1] == r"wait-detached:\| not connected\b"
    assert order[2] == "click:Refresh"
    assert order[-2:] == [
        "wait:Which stand, and which preset?",
        r"wait:^Camera calibration (at |\()",
    ]
    assert readings == [
        (
            "calibration seed",
            "seeded by a real camera-calibration on the simulated stage",
        )
    ]
    page.wait_for_timeout.assert_not_called()


def test_stand_620_seeds_nothing_on_a_stand_whose_camera_images_no_sample(snap) -> None:
    # On the plain demo the same run fails (`the two moves gave parallel shifts`): nothing is
    # seeded, nothing is waited for, and the summary says so with the pane `not on the page`.
    page, order = _recording_page()
    stand = _fake_stand(
        lambda steps: order.append("seed"),
        images_sample=False,
    )
    readings = snap._act_stand_620(page, stand)
    assert "seed" not in order
    assert not any("Camera calibration" in line for line in order)
    assert readings == [("calibration seed", snap.NOT_SEEDED)]
    assert snap.state_facts("stand-620", [], readings) == [
        f"calibration seed: {snap.NOT_SEEDED}"
    ]
    assert "demo camera images no sample" in snap.NOT_SEEDED


def test_a_seed_that_fails_on_a_stand_with_a_sample_is_a_state_not_reached(
    snap, tmp_path
) -> None:
    # A regression of `camera-calibration` on `demo-sample` must be a finding (exit 3), not a
    # state that is reached with a quiet `not seeded`.
    def chain(steps) -> None:
        raise snap.ChainFailedError("camera-calibration exited 1: no texture")

    records, _, _ = _drive(snap, tmp_path, _fake_page(), chain)
    by_name = {r.name: r for r in records}
    assert by_name["stand-620"].reached is False
    assert by_name["stand-620"].reason == "camera-calibration exited 1: no texture"


def test_stand_failed_620_runs_a_calibration_that_must_fail_then_waits_for_the_failed_line(
    snap,
) -> None:
    page, order = _recording_page()
    stand = _fake_stand(
        lambda steps: order.append("chain"),
        run_failing=lambda step: (
            order.append(f"failing:{dict(step.params)}") or FAILING_SEED
        ),
    )
    readings = snap._act_stand_failed_620(page, stand)
    assert snap.ACTIONS["stand-failed-620"] is snap._act_stand_failed_620
    assert order[0] == "failing:{'step_um': '2000'}"
    assert (
        "chain" not in order
    )  # the passing seed is not run: the record must be the failure's
    assert order[-1] == "wait:^The last calibration failed"
    assert readings == [("failing calibration seed", FAILING_SEED)]
    assert snap.state_facts("stand-failed-620", [], readings) == [
        f"failing calibration seed: {FAILING_SEED}"
    ]
    page.wait_for_timeout.assert_not_called()


def _stand_with_outcome(snap, monkeypatch, outcome) -> Any:
    """A real ``Stand`` whose one ``smc run`` ends as ``outcome`` says (no child is started)."""
    monkeypatch.setattr(snap, "run_step", lambda command, **kw: outcome)
    return snap.Stand("py", Path("/p.toml"), Path("/work/run.json"), Path("/c.log"), {})


@pytest.mark.parametrize(
    ("outcome", "wanted"),
    [
        pytest.param(
            ("camera-calibration", 0, 0.2, "done", False, 120.0),
            "was to fail and passed",
            id="the tool passed",
        ),
        pytest.param(
            ("camera-calibration", None, 120.0, "", True, 120.0),
            "did not end within 120 s",
            id="the tool hung",
        ),
        pytest.param(
            ("camera-calibration", 2, 0.1, "no such parameter", False, 120.0),
            "exited 2: no such parameter (wanted a failed record, exit 1)",
            id="a usage error is no failed record",
        ),
        # Exit 1 is also the code of a run document that cannot be read or written (a lock
        # that Windows held for the five tries of `retry_on_permission_error`): its line starts
        # with the path where a tool's own starts with its name, and no failed record is written.
        pytest.param(
            (
                "camera-calibration",
                1,
                0.1,
                "\N{BALLOT X} /work/run.json: is not valid JSON",
                False,
                120.0,
            ),
            "not camera-calibration's own failure",
            id="a run document that cannot be written is no failed record",
        ),
    ],
)
def test_a_seed_that_was_to_fail_and_did_not_is_a_state_not_reached(
    snap, monkeypatch, outcome, wanted: str
) -> None:
    stand = _stand_with_outcome(snap, monkeypatch, snap.StepOutcome(*outcome))
    with pytest.raises(snap.ChainFailedError, match=re.escape(wanted)):
        stand.run_failing(snap.FAILING_CALIBRATION_STEP)


def test_a_seed_that_fails_as_a_tool_does_gives_the_sentence_the_summary_says(
    snap, monkeypatch
) -> None:
    # The line `smc run` prints for a tool that failed: a mark, the tool's name, its words.
    words = "\N{BALLOT X} camera-calibration: the frames barely correlate"
    done = snap.StepOutcome("camera-calibration", 1, 0.3, words)
    stand = _stand_with_outcome(snap, monkeypatch, done)
    assert (
        stand.run_failing(snap.FAILING_CALIBRATION_STEP)
        == f"camera-calibration exited 1: {words}"
    )
    # `run_chain` still raises on any failure, as it did.
    with pytest.raises(snap.ChainFailedError, match="exited 1"):
        stand.run_chain([snap.CALIBRATION_STEP])


@pytest.mark.parametrize("state", ["stand-620", "stand-failed-620", "plate-620"])
def test_a_short_page_state_that_fails_after_the_shrink_puts_the_viewport_back(
    snap, tmp_path, state: str
) -> None:
    # The wait for the state's own text times out after `_open_screen` shrank the page: the
    # state is named, and the states after it (the guided ones follow `stand-620` and
    # `plate-620`) must not be photographed at 620 px.
    page = _fake_page()
    sizes: list[int] = []
    page.set_viewport_size.side_effect = lambda size: sizes.append(size["height"])
    shots: list[str] = []
    page.screenshot.side_effect = lambda **kw: shots.append(Path(kw["path"]).name)

    def filtered(*, has_text: object) -> MagicMock:
        found = MagicMock()
        if has_text in (snap.CALIBRATION_NUMBERS, snap.CALIBRATION_FAILED) or (
            state == "plate-620" and has_text == snap.SCREEN_TITLE_OF["plate-620"]
        ):
            found.first.wait_for.side_effect = _FakeError(
                "Locator.wait_for: Timeout 10000ms exceeded."
            )
        return found

    page.locator.return_value.filter.side_effect = filtered
    context = MagicMock()
    context.new_page.return_value = page
    records, _, _ = snap.drive(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[snap.StatePlan(state, True)],
        stand_name="demo-sample",
        results=True,
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert [(r.name, r.reached) for r in records] == [(state, False)]
    assert records[0].reason == "Locator.wait_for: Timeout 10000ms exceeded."
    assert f"{state}-FAILED.png" in shots
    # Shrunk by the state's own screen, and put back to the run's height by the driver.
    assert sizes == [620, 800]


def test_the_stand_knows_whether_its_camera_images_a_sample(
    snap, monkeypatch, tmp_path
) -> None:
    seen: dict[str, bool] = {}

    def drive(pw, context, **kw: Any) -> tuple[list, list, Counter]:
        seen[kw["stand_name"]] = kw["stand"].images_sample
        return [], [], Counter()

    monkeypatch.setattr(snap, "drive", drive)
    # The tool's walks are not this test's: the plain demo serves the dry-run server for the
    # two closed screens (no seed), which no page here could be driven on.
    monkeypatch.setattr(snap, "drive_tool", lambda *a, **kw: ([], [], Counter()))
    monkeypatch.setattr(snap, "free_port", lambda: 1)
    monkeypatch.setattr(snap, "wait_for_serving", lambda server, log: None)
    monkeypatch.setattr(snap.subprocess, "Popen", lambda *a, **kw: MagicMock())
    outcome = snap.StopOutcome("sigint", 0, 0.1, "stopped by SIGINT, exit 0", True)
    monkeypatch.setattr(snap, "stop_server", lambda server: outcome)
    monkeypatch.setattr(snap, "_say", lambda text="": None)
    _the_dark_profile_is_not_read(snap, monkeypatch)
    for name in ("demo-sample", "demo"):
        out = tmp_path / name
        out.mkdir()
        args = snap.build_parser().parse_args(["--stand", name, "--out", str(out)])
        snap._serve_and_drive(
            args, SimpleNamespace(), MagicMock(), Path("/p"), out, out
        )
    # The sample stand's camera images one; the plain demo's does not, so a seed there is a
    # run that fails and the Stand screen has nothing to say about it.
    assert seen == {"demo-sample": True, "demo": False}


def test_the_check_serves_and_runs_its_chain_with_a_store_in_its_work_folder(
    snap, monkeypatch, tmp_path
) -> None:
    # A machine-wide setting, as a stand's PC has (docs/hardware/microscope-pc-setup.md).
    monkeypatch.setenv("SMC_STAND_DATA", "/real/store")
    work = tmp_path / "work"
    work.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    served: list[dict[str, str]] = []
    handed: list[dict[str, str]] = []

    def drive(pw, context, **kw: Any) -> tuple[list, list, Counter]:
        handed.append(dict(kw["stand"].env))
        return [], [], Counter()

    def drive_tool(pw, context, **kw: Any) -> tuple[list, list, Counter]:
        handed.append(dict(kw["stand"].env))
        return [], [], Counter()

    commands: list[list[str]] = []
    logs: list[str] = []
    said: list[str] = []

    def popen(*args: Any, **kwargs: Any) -> MagicMock:
        commands.append(list(args[0]))
        served.append(dict(kwargs["env"]))
        # The file a server's output goes to: the bench's, the scan server's and the dry-run
        # server's each have their own, or one would truncate the other's (FM-161).
        logs.append(Path(str(getattr(kwargs.get("stdout"), "name", ""))).name)
        child = MagicMock()
        child.wait.return_value = 0  # the tool's calibration seed passes
        return child

    monkeypatch.setattr(snap, "drive", drive)
    monkeypatch.setattr(snap, "drive_tool", drive_tool)
    monkeypatch.setattr(snap, "free_port", lambda: 1)
    monkeypatch.setattr(snap, "wait_for_serving", lambda server, log: None)
    monkeypatch.setattr(snap.subprocess, "Popen", popen)
    outcome = snap.StopOutcome("sigint", 0, 0.1, "stopped by SIGINT, exit 0", True)
    monkeypatch.setattr(snap, "stop_server", lambda server: outcome)
    monkeypatch.setattr(snap, "_say", lambda text="": said.append(text))
    dark_calls = _the_dark_profile_is_not_read(snap, monkeypatch)
    args = snap.build_parser().parse_args(["--stand", "demo-sample", "--out", str(out)])
    snap._serve_and_drive(args, SimpleNamespace(), MagicMock(), Path("/p"), out, work)
    assert [logs[i] for i in (0, 2, 4, 6)] == [
        "server.log",
        "tool-server.log",
        "tool-dry-server.log",
        "tool-lapse-server.log",
    ]
    # The files the run says it wrote: the dry-run and time-lapse servers' logs are among them.
    assert str(out / "tool-dry-server.log") in said
    assert str(out / "tool-lapse-server.log") in said
    assert str(out / "tool-server.log") in said
    # The server and every step of the chain (they share the Stand's environment) keep
    # the stand's store in the work folder, which goes with it; none is the real one. The
    # tool's seed and server (m5 §30.8 D22) keep theirs in the tool's own folder in it, and the
    # dry-run server of its five states (§30.2 D11, #859) in a folder of its own too.
    expected = str(work / "stand-data")
    tool = str(work / "tool" / "stand-data")
    dry = str(work / "tool-dry" / "stand-data")
    lapse = str(work / "tool-lapse" / "stand-data")
    assert [env["SMC_STAND_DATA"] for env in served] == [
        expected,
        tool,
        tool,
        dry,
        dry,
        lapse,
        lapse,
    ]
    assert [env["SMC_STAND_DATA"] for env in handed] == [expected, tool, dry, lapse]
    # The bench's server in dry run, the scan states' seed (the dark cells' glass and the two
    # calibrations, ``ui_snap_dark.py seed``) and their server not dry, through the same script
    # (m5 §34 D13), then a real calibration and the server for the dry-run server, which is dry.
    assert "--dry-run" in commands[0]
    assert commands[1][1:3] == [str(snap.DARK_SCRIPT), "seed"]
    assert commands[1][4] == str(work / "tool" / "scratch.json")
    assert commands[2][1:3] == [str(snap.DARK_SCRIPT), "serve"]
    assert commands[2][3:5] == ["ui", "plate"]
    assert "--dry-run" not in commands[2]
    assert commands[2][commands[2].index("--run-doc") + 1] == str(
        work / "tool" / "run.json"
    )
    assert commands[3][3:5] == ["run", "camera-calibration"]
    assert commands[3][commands[3].index("--run-doc") + 1] == str(
        work / "tool-dry" / "run.json"
    )
    # The scan states' profile is the dark copy, in the tool's own folder; the dry-run
    # server's is the guarded profile itself.
    dark = str(work / "tool" / "p-dark.toml")
    assert commands[1][3] == dark
    assert commands[2][commands[2].index("-p") + 1] == dark
    assert commands[3][commands[3].index("-p") + 1] == str(Path("/p"))
    assert commands[4][commands[4].index("-p") + 1] == str(Path("/p"))
    assert dark_calls == [(Path("/p"), work / "tool")]
    assert commands[4][3:5] == ["ui", "plate"]
    assert "--dry-run" in commands[4]
    assert commands[4][commands[4].index("--run-doc") + 1] == str(
        work / "tool-dry" / "run.json"
    )
    # The time-lapse's states: a real calibration and a server that is not in dry run, on the
    # guarded profile itself (no dark cells: its marks are placed on the demo's own sample).
    assert commands[5][3:5] == ["run", "camera-calibration"]
    assert commands[6][3:5] == ["ui", "plate"]
    assert "--dry-run" not in commands[6]
    assert commands[6][commands[6].index("-p") + 1] == str(Path("/p"))
    assert commands[6][commands[6].index("--run-doc") + 1] == str(
        work / "tool-lapse" / "run.json"
    )
    assert len(commands) == 7
    assert not (
        work / "stand-data"
    ).exists()  # made by the first keep, not by the script


#: What ``_what`` says of the scan states' seed: ``ui_snap_dark.py seed <profile> <scratch>``.
DARK_SEED = ["dark", "seed"]


def _what(command: list[str]) -> list[str]:
    """What a started command is: its two words after ``smc.cli`` (``["ui", "plate"]``, ``["run", "camera-calibration"]``), or ``DARK_SEED``."""
    return DARK_SEED if command[2:3] == ["seed"] else command[3:5]


def _serve_all(
    snap: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    stand: str = "demo-sample",
    seed_exit: int = 0,
    tool_failure: str | None = None,
    tool_clean: bool = True,
    tool_log: str = "",
    dry_seed_exit: int = 0,
    dry_failure: str | None = None,
    dry_clean: bool = True,
    dry_log: str = "",
    lapse_seed_exit: int = 0,
    lapse_failure: str | None = None,
    lapse_clean: bool = True,
    lapse_log: str = "",
    options: tuple[str, ...] = (),
    bench_plans: list[str] | None = None,
) -> tuple[int, str, list[list[str]]]:
    """``_serve_and_drive`` with the bench's states reached and the tool's three walks faked: the exit code, ``summary.txt`` and the commands started.

    A command is told by the folder of its run document: the bench's is the work folder itself,
    the scan states' ``tool``, the dry-run states' ``tool-dry`` (m5 §30.2 D11, §30.8 D22) and the
    time-lapse's ``tool-lapse`` (timelapse D36).
    The scan states' seed is ``ui_snap_dark.py seed <profile> <scratch>`` (§34 D13), whose
    scratch run document lies in the ``tool`` folder.
    """
    out = tmp_path / "out"
    out.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    commands: list[list[str]] = []
    _the_dark_profile_is_not_read(snap, monkeypatch)

    def popen(*args: Any, **kwargs: Any) -> MagicMock:
        command = list(args[0])
        child = MagicMock()
        dark_seed = command[2:3] == ["seed"]
        document = command[-1] if dark_seed else command[command.index("--run-doc") + 1]
        child.role = Path(document).parent.name
        seed = dark_seed or command[3:5] == ["run", "camera-calibration"]
        exits = {
            "tool": seed_exit,
            "tool-dry": dry_seed_exit,
            "tool-lapse": lapse_seed_exit,
        }
        child.wait.return_value = exits.get(child.role, 0) if seed else 0
        commands.append(command)
        return child

    def drive(pw, context, **kw: Any) -> tuple[list, list, Counter]:
        if bench_plans is not None:
            bench_plans.extend(p.name for p in kw["plans"])
        return [snap.StateRecord("empty", True, None)], [], Counter(bench=1)

    def drive_tool(pw, context, **kw: Any) -> tuple[list, list, Counter]:
        role = kw["stand"].run_doc.parent.name
        name, text, warnings = {
            "tool-dry": (snap.TOOL_DRY_SERVER_LOG, dry_log, Counter(dry=4)),
            "tool-lapse": (snap.TOOL_LAPSE_SERVER_LOG, lapse_log, Counter(lapse=1)),
        }.get(role, (snap.TOOL_SERVER_LOG, tool_log, Counter(scan=2)))
        (out / name).write_text(text, encoding="utf-8")
        records = [snap.StateRecord(p.name, p.reachable, p.reason) for p in kw["plans"]]
        return records, ["page: boom"] if text else [], warnings

    def stopped(clean: bool) -> Any:
        return snap.StopOutcome(
            "sigint" if clean else "kill",
            0 if clean else -9,
            0.1,
            "stopped by SIGINT, exit 0" if clean else "killed after 10 s",
            clean,
        )

    failures = {
        "work": None,
        "tool": tool_failure,
        "tool-dry": dry_failure,
        "tool-lapse": lapse_failure,
    }
    outcomes = {
        "work": stopped(True),
        "tool": stopped(tool_clean),
        "tool-dry": stopped(dry_clean),
        "tool-lapse": stopped(lapse_clean),
    }
    monkeypatch.setattr(snap, "drive", drive)
    monkeypatch.setattr(snap, "drive_tool", drive_tool)
    monkeypatch.setattr(snap, "free_port", lambda: 1)
    monkeypatch.setattr(
        snap, "wait_for_serving", lambda server, log: failures[server.role]
    )
    monkeypatch.setattr(snap.subprocess, "Popen", popen)
    monkeypatch.setattr(snap, "stop_server", lambda server: outcomes[server.role])
    monkeypatch.setattr(snap, "_say", lambda text="": None)
    args = snap.build_parser().parse_args(
        ["--stand", stand, "--out", str(out), *options]
    )
    code = snap._serve_and_drive(
        args, SimpleNamespace(), MagicMock(), Path("/p"), out, work
    )
    return code, (out / "summary.txt").read_text(encoding="utf-8"), commands


def test_the_tools_states_and_its_servers_stop_are_in_the_summary_of_a_clean_run(
    snap, monkeypatch, tmp_path
) -> None:
    code, summary, _ = _serve_all(snap, monkeypatch, tmp_path)
    _assert_reached_on_demo_sample(snap, summary, snap.TOOL_STATES)
    # In the order of the servers: the scan states' first, the dry-run states' after.
    where = [summary.index(f"== {name} ==") for name in snap.TOOL_STATES]
    assert where == sorted(where)
    assert (
        "server: stopped by SIGINT, exit 0; the tool's server: stopped by SIGINT, "
        "exit 0; the tool's dry-run server: stopped by SIGINT, exit 0; the tool's "
        "time-lapse server: stopped by SIGINT, exit 0" in summary
    )
    # The bench's one warning, the scan server's two, the dry-run server's four and the
    # time-lapse server's one.
    assert "browser warnings: 8" in summary
    # A run that names a state not reached ends exit 3, whatever the reason (the skill says
    # so): `tool-lacks`, `tool-lock-refused` and `tool-lapse-plate` are the three
    # `demo-sample` names, and nothing else there needs reading.
    assert summary.count("\nnot reached: ") == 3
    assert code == 3


def test_a_traceback_a_browser_error_or_an_unclean_stop_of_either_tool_server_is_to_read(
    snap, monkeypatch, tmp_path
) -> None:
    # FM-161: the tool's states are the session-driven ones; a handler that fails there
    # shows in its server's log only. Each server has its own prefix, so that the line says
    # which one.
    first = tmp_path / "scan"
    first.mkdir()
    code, summary, _ = _serve_all(
        snap, monkeypatch, first, tool_log="Traceback (most recent call last):\n"
    )
    assert "tool: Traceback (most recent call last):" in summary
    assert "tool: page: boom" in summary
    assert "tool dry run:" not in summary
    assert code == 3

    second = tmp_path / "dry"
    second.mkdir()
    code, summary, _ = _serve_all(
        snap, monkeypatch, second, dry_log="Traceback (most recent call last):\n"
    )
    assert "tool dry run: Traceback (most recent call last):" in summary
    assert "tool dry run: page: boom" in summary
    assert "\n  tool: " not in summary
    assert code == 3

    third = tmp_path / "lapse"
    third.mkdir()
    code, summary, _ = _serve_all(
        snap, monkeypatch, third, lapse_log="Traceback (most recent call last):\n"
    )
    assert "tool time-lapse: Traceback (most recent call last):" in summary
    assert "tool time-lapse: page: boom" in summary
    assert code == 3

    for index, (clean, label) in enumerate(
        (
            ({"tool_clean": False}, "the tool's server: killed after 10 s"),
            ({"dry_clean": False}, "the tool's dry-run server: killed after 10 s"),
            (
                {"lapse_clean": False},
                "the tool's time-lapse server: killed after 10 s",
            ),
        )
    ):
        unclean = tmp_path / f"unclean-{index}"
        unclean.mkdir()
        code, summary, _ = _serve_all(snap, monkeypatch, unclean, **clean)
        assert label in summary
        assert code == 3


def _never_on_demo_sample(snap: Any) -> dict[str, str]:
    """The states `demo-sample` draws nothing for, with their reason: it lacks nothing (m5 §35 D9, #868) and its first lock comes (#1169), its Z is set (#1233)."""
    return {
        "tool-lacks": snap.NOTHING_LACKS,
        "tool-lock-refused": snap.LOCK_COMES,
        "tool-lapse-plate": snap.Z_IS_SET,
    }


def _assert_reached_on_demo_sample(snap: Any, summary: str, names: Any) -> None:
    """Every state of ``names`` is in the summary as reached, but those ``_never_on_demo_sample`` names, which say so."""
    never = _never_on_demo_sample(snap)
    for name in names:
        if name in never:
            assert f"== {name} ==\nnot reached: {never[name]}" in summary
        else:
            assert f"== {name} ==\nreached" in summary


def test_a_scan_seed_or_server_that_fails_names_the_scan_states_not_reached(
    snap, monkeypatch, tmp_path
) -> None:
    seed = tmp_path / "seed"
    seed.mkdir()
    code, summary, commands = _serve_all(snap, monkeypatch, seed, seed_exit=1)
    # The bench's server, the scan seed (which fails: no scan server), the dry-run server's
    # seed and server, the time-lapse server's seed and server.
    assert [_what(command) for command in commands] == [
        ["ui", "plate"],
        DARK_SEED,
        ["run", "camera-calibration"],
        ["ui", "plate"],
        ["run", "camera-calibration"],
        ["ui", "plate"],
    ]
    for name in snap.TOOL_SCAN_STATES:
        reason = _never_on_demo_sample(snap).get(
            name, "the tool's calibration seed failed"
        )
        assert f"== {name} ==\nnot reached: {reason}" in summary
    _assert_reached_on_demo_sample(snap, summary, snap.TOOL_DRY_STATES)
    _assert_reached_on_demo_sample(snap, summary, snap.TOOL_LAPSE_STATES)
    assert code == 3

    serving = tmp_path / "serving"
    serving.mkdir()
    code, summary, _ = _serve_all(
        snap, monkeypatch, serving, tool_failure="the server exited 1\nTraceback"
    )
    for name in snap.TOOL_SCAN_STATES:
        reason = _never_on_demo_sample(snap).get(name, "the server exited 1\n")
        assert f"== {name} ==\nnot reached: {reason}" in summary
    _assert_reached_on_demo_sample(snap, summary, snap.TOOL_DRY_STATES)
    _assert_reached_on_demo_sample(snap, summary, snap.TOOL_LAPSE_STATES)
    assert code == 3


def test_a_dry_run_seed_or_server_that_fails_names_the_five_states_not_reached(
    snap, monkeypatch, tmp_path
) -> None:
    seed = tmp_path / "seed"
    seed.mkdir()
    code, summary, commands = _serve_all(snap, monkeypatch, seed, dry_seed_exit=1)
    # The bench's server, the scan states' seed and server, the dry-run server's seed (which
    # fails: no dry-run server), then the time-lapse server's seed and server.
    assert [_what(command) for command in commands] == [
        ["ui", "plate"],
        DARK_SEED,
        ["ui", "plate"],
        ["run", "camera-calibration"],
        ["run", "camera-calibration"],
        ["ui", "plate"],
    ]
    # `tool-lacks` keeps the reason it is not planned with: nothing there lacks (§35 D9).
    for name in snap.TOOL_DRY_STATES:
        if name == "tool-lacks":
            assert f"== {name} ==\nnot reached: {snap.NOTHING_LACKS}" in summary
        else:
            assert (
                f"== {name} ==\nnot reached: the tool's calibration seed failed"
                in summary
            )
    _assert_reached_on_demo_sample(snap, summary, snap.TOOL_SCAN_STATES)
    _assert_reached_on_demo_sample(snap, summary, snap.TOOL_LAPSE_STATES)
    assert code == 3

    serving = tmp_path / "serving"
    serving.mkdir()
    code, summary, _ = _serve_all(
        snap, monkeypatch, serving, dry_failure="the server exited 1\nTraceback"
    )
    for name in snap.TOOL_DRY_STATES:
        if name == "tool-lacks":
            assert f"== {name} ==\nnot reached: {snap.NOTHING_LACKS}" in summary
        else:
            assert f"== {name} ==\nnot reached: the server exited 1\n" in summary
    assert code == 3


def test_the_plain_demo_serves_the_dry_run_server_for_its_lacks_card_with_no_seed(
    snap, monkeypatch, tmp_path
) -> None:
    code, summary, commands = _serve_all(snap, monkeypatch, tmp_path, stand="demo")
    # The bench's server and the dry-run server, nothing else: no seed (the same run fails on
    # a camera that images no sample), no scan server (its states need the sample).
    assert [(c[3:5], "--dry-run" in c) for c in commands] == [
        (["ui", "plate"], True),
        (["ui", "plate"], True),
    ]
    assert commands[1][commands[1].index("--run-doc") + 1] == str(
        tmp_path / "work" / "tool-dry" / "run.json"
    )
    # The page opens on the card that says what its profile lacks (m5 §35 D9, #868): that is the
    # state the server is for; the closed screens have no Connect button to show, and the states
    # that go on from a press are named.
    assert "== tool-lacks ==\nreached" in summary
    for name in snap.TOOL_CLOSED_STATES:
        assert f"== {name} ==\nnot reached: {snap.LACKS_AT_THE_START}" in summary
    for name in ("tool-wells", "tool-focus", "tool-dry-end"):
        assert f"== {name} ==\nnot reached: {snap.NEEDS_REFUSED}" in summary
    for name in snap.TOOL_SCAN_STATES:
        assert f"== {name} ==\nnot reached: {snap.NO_SAMPLE_TO_REGISTER}" in summary
    assert code == 3


def test_the_zeiss_like_demo_serves_the_bench_the_dry_run_and_the_time_lapse_server_with_its_own_plate(
    snap, monkeypatch, tmp_path
) -> None:
    # #893, #868, #1067: the bench's server, the tool's dry-run one and the time-lapse one are
    # served on `demo-zeiss` as on `demo-sample` (its camera images a sample: the seed runs), and
    # each server's `Stand` carries the 24-well plate the states register and choose their wells
    # on, and does not hold a lock (the time-lapse walk then presses none). The scan server is
    # not served: every state it takes needs a press the page no longer offers, since the
    # default recipe is refused on this stand before its first step, and a server for states
    # that are all named not reached would start for nothing.
    real = snap.Stand
    made: list[Any] = []

    def stand(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        made.append(found)
        return found

    monkeypatch.setattr(snap, "Stand", stand)
    code, summary, commands = _serve_all(
        snap, monkeypatch, tmp_path, stand="demo-zeiss"
    )
    assert [(c[3:5], "--dry-run" in c) for c in commands] == [
        (["ui", "plate"], True),
        (["run", "camera-calibration"], False),
        (["ui", "plate"], True),
        (["run", "camera-calibration"], False),
        (["ui", "plate"], False),
    ]
    assert [s.run_doc.parent.name for s in made] == ["work", "tool-dry", "tool-lapse"]
    assert all(s.sample is snap.DEMO_ZEISS_SAMPLE for s in made)
    assert all(s.images_sample for s in made)
    assert [s.holds_a_lock for s in made] == [False] * 3
    # Only the time-lapse server's profile carries the embryos' pair: the tool has no preset
    # control, so the walk serves a copy (the deviation from D54 the Report names).
    assert [(call[0], call[1].name) for call in EMBRYO_CALLS] == [
        (Path("/p"), "tool-lapse")
    ]
    reached = (
        "tool-closed",
        "tool-closed-short",
        "tool-recipe",
        "tool-lacks",
        "tool-lapse-focus",
        "tool-lapse-going",
        "tool-halted",
        "tool-marks",
        "tool-marks-620",
        "tool-mark-visited",
        "tool-mark-keys",
        "tool-mark-driven",
        "tool-lapse-imaging",
        "tool-lapse-end",
    )
    for name in snap.TOOL_STATES:
        if name in reached:
            assert f"== {name} ==\nreached" in summary
        else:
            why = snap.Z_IS_SET if name == "tool-lapse-plate" else snap.NEEDS_REFUSED
            assert f"== {name} ==\nnot reached: {why}" in summary
    assert code == 3


def test_drive_and_drive_tool_read_each_state_for_the_plate_of_their_stand(
    snap, monkeypatch, tmp_path
) -> None:
    # The Scan screen's title is read for the stand's two wells (`Scan B2 and B5` on `demo-zeiss`):
    # both walks hand the stand's sample to the read of the page.
    seen: list[Any] = []

    def read(page: Any, state: Any = None, sample: Any = None) -> tuple:
        seen.append((state, sample))
        return None, None, [], []

    monkeypatch.setattr(snap, "_read_page", read)
    stand = _fake_stand(sample=snap.DEMO_ZEISS_SAMPLE)
    for walk, plans in (
        (snap.drive, [snap.StatePlan("empty", True)]),
        (snap.drive_tool, [snap.StatePlan("tool-closed", True)]),
    ):
        context = MagicMock()
        context.new_page.return_value = _fake_page()
        kwargs: dict[str, Any] = {"stand_name": "demo-zeiss", "results": True}
        if walk is snap.drive_tool:
            kwargs = {}
        walk(
            SimpleNamespace(Error=_FakeError),
            context,
            port=1,
            plans=plans,
            stand=stand,
            out=tmp_path,
            **kwargs,
        )
    assert seen == [
        ("empty", snap.DEMO_ZEISS_SAMPLE),
        ("tool-closed", snap.DEMO_ZEISS_SAMPLE),
    ]


def test_the_demo_sample_stands_carry_the_96_well_plate_and_the_plain_demo_the_default(
    snap, monkeypatch, tmp_path
) -> None:
    real = snap.Stand
    made: list[Any] = []

    def stand(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        made.append(found)
        return found

    monkeypatch.setattr(snap, "Stand", stand)
    first = tmp_path / "sample"
    first.mkdir()
    _serve_all(snap, monkeypatch, first)
    assert [s.sample for s in made] == [snap.DEMO_SAMPLE] * 4
    made.clear()
    second = tmp_path / "plain"
    second.mkdir()
    _serve_all(snap, monkeypatch, second, stand="demo")
    assert [s.images_sample for s in made] == [False, False]
    assert [s.sample for s in made] == [snap.DEMO_SAMPLE] * 2


def test_a_tool_state_that_fails_leaves_the_next_one_needing_it(
    snap, monkeypatch, tmp_path
) -> None:
    page = _fake_page()
    context = MagicMock()
    context.new_page.return_value = page

    def fails(page: Any, stand: Any) -> list:
        raise snap.ChainFailedError("the plate list was not found")

    monkeypatch.setattr(
        snap,
        "TOOL_ACTIONS",
        {"tool-focus-enlarged": fails, "tool-going-scan": fails},
    )
    records, _, _ = snap.drive_tool(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[snap.StatePlan(name, True) for name in snap.TOOL_SCAN_STATES],
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert [(r.name, r.reached, r.reason) for r in records] == [
        ("tool-focus-enlarged", False, "the plate list was not found"),
        # The refused lock goes on from the enlarged focus screen (#1169).
        ("tool-lock-refused", False, "needs tool-focus-enlarged"),
        # B3's question goes on from the enlarged focus screen, the going screen from the
        # question (it answers it, §30.15 D108).
        ("tool-ask-plane", False, "needs tool-focus-enlarged"),
        ("tool-going-scan", False, "needs tool-ask-plane"),
        # The well's mosaic goes on from the going screen, which was not reached.
        ("tool-well-mosaic", False, "needs tool-going-scan"),
        # The fields' going screen goes on from the mosaic, which was not reached.
        ("tool-going-offline", False, "needs tool-well-mosaic"),
        # The choice goes on from the well's mosaic (it stops the scan, and photographs the
        # choice), and the band's state from the choice.
        ("tool-choice", False, "needs tool-well-mosaic"),
        ("tool-choice-band", False, "needs tool-choice"),
        # The shift view's two go on from the choice, each by itself (m5 §37 D9).
        ("tool-shift", False, "needs tool-choice"),
        ("tool-shift-620", False, "needs tool-choice"),
        # The editor goes on from the choice, and its two others from the editor (m5 §36 D15).
        ("tool-edit", False, "needs tool-choice"),
        ("tool-edit-cells", False, "needs tool-edit"),
        ("tool-edit-moved", False, "needs tool-edit"),
        ("tool-edit-620", False, "needs tool-edit"),
    ]


_DRY_STATES_SPELLED_OUT = (
    "tool-closed",
    "tool-closed-short",
    "tool-recipe",
    "tool-lacks",
    "tool-wells",
    "tool-folder-refused",
    "tool-folder-used",
    "tool-focus",
    "tool-focus-short",
    "tool-focus-condenser",
    "tool-dry-end",
)


def _dry_records(
    changes: dict[str, tuple[bool, str | None]],
) -> list[tuple[str, bool, str | None]]:
    """What the dry-run server's eleven states give back when each is reached except those named in ``changes`` (``(reached, reason)``)."""
    return [
        (name, *changes.get(name, (True, None))) for name in _DRY_STATES_SPELLED_OUT
    ]


@pytest.mark.parametrize(
    ("fails", "expected"),
    [
        # The short state is independent: `tool-wells` connects by itself.
        (
            "tool-closed-short",
            _dry_records({"tool-closed-short": (False, "boom")}),
        ),
        # The card of a stand that lacks goes on from nothing, and nothing goes on from it: a
        # stand that is refused reaches no state after it (they are named in the plan), and one
        # that is not never plans it.
        (
            "tool-lacks",
            _dry_records({"tool-lacks": (False, "boom")}),
        ),
        (
            "tool-wells",
            _dry_records(
                {
                    "tool-wells": (False, "boom"),
                    "tool-folder-refused": (False, "needs tool-wells"),
                    "tool-folder-used": (False, "needs tool-wells"),
                    "tool-focus": (False, "needs tool-wells"),
                    "tool-focus-short": (False, "needs tool-focus"),
                    "tool-focus-condenser": (False, "needs tool-focus"),
                    "tool-dry-end": (False, "needs tool-focus"),
                }
            ),
        ),
        # The two folder states go on from the plate screen and from nothing else (m5 §33 D13):
        # the refusal changes nothing and the use keeps the wells, so a failed one of them
        # blocks neither the other nor the focus screen.
        (
            "tool-folder-refused",
            _dry_records({"tool-folder-refused": (False, "boom")}),
        ),
        (
            "tool-folder-used",
            _dry_records({"tool-folder-used": (False, "boom")}),
        ),
        (
            "tool-focus",
            _dry_records(
                {
                    "tool-focus": (False, "boom"),
                    "tool-focus-short": (False, "needs tool-focus"),
                    "tool-focus-condenser": (False, "needs tool-focus"),
                    "tool-dry-end": (False, "needs tool-focus"),
                }
            ),
        ),
        # The focus screen at 620 px is a look: the condenser's press and the end of the dry run
        # go on from `tool-focus`, not from it.
        (
            "tool-focus-short",
            _dry_records({"tool-focus-short": (False, "boom")}),
        ),
        # The condenser's press changes nothing the dry run's end reads: it goes on from the
        # focus screen too (§31 D12).
        (
            "tool-focus-condenser",
            _dry_records({"tool-focus-condenser": (False, "boom")}),
        ),
    ],
)
def test_a_dry_run_tool_state_that_fails_blocks_only_the_states_that_go_on_from_it(
    snap, monkeypatch, tmp_path, fails: str, expected: list
) -> None:
    def fine(page: Any, stand: Any) -> list:
        return []

    def boom(page: Any, stand: Any) -> list:
        raise snap.ChainFailedError("boom")

    monkeypatch.setattr(
        snap,
        "TOOL_ACTIONS",
        {name: boom if name == fails else fine for name in snap.TOOL_DRY_STATES},
    )
    # No after-action at all: a state with none is read as it is (`.get`, not an index).
    monkeypatch.setattr(snap, "TOOL_AFTER_ACTIONS", {})
    context = MagicMock()
    context.new_page.return_value = _fake_page()
    records, _, _ = snap.drive_tool(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[snap.StatePlan(name, True) for name in snap.TOOL_DRY_STATES],
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert [(r.name, r.reached, r.reason) for r in records] == expected


class _ToolPage:
    """The operator's tool as the actions of the dry-run states see it: what they do, in order, and what the server draws.

    ``shown`` is the set of button names drawn now (a click may draw more, ``on_click``),
    ``panes`` the texts of the ``pre`` elements by poll (the last one stays), ``order`` every
    click, wait, select, tap and mouse move (a wait with its bound). A rest is no entry of
    ``order``: it is in ``waits`` (milliseconds) and moves the test's clock, so that the order
    says what the walk does and the waits how long it polled (FM-44).
    """

    def __init__(
        self,
        *,
        shown: tuple[str, ...] | set[str] = (),
        panes: list[list[str]] | None = None,
        clock: _Clock | None = None,
        frame_title: str = "512x512 uint16, exposure 10 ms, min 649, max 950",
    ) -> None:
        self.order: list[str] = []
        self.waits: list[float] = []
        self.shown = set(shown)
        self.disabled: set[str] = set()
        self.on_click: dict[str, Any] = {}
        self.on_wait: Any = None
        self.script = [list(p) for p in (panes or [["strip"]])]
        self.polls = 0
        self.clock = clock
        self.frame_title = frame_title
        self.viewport_size = {"width": 1280, "height": 800}
        self.mouse = SimpleNamespace(
            move=lambda x, y: self.order.append(f"move:{x:g},{y:g}"),
            click=lambda x, y: self.order.append(f"tap:{x:g},{y:g}"),
        )
        self.keyboard = SimpleNamespace(
            press=lambda key: self.order.append(f"key:{key}")
        )

    def reload(self) -> None:
        self.order.append("reload")

    def wait_for_load_state(self, state: str) -> None:
        self.order.append(f"load:{state}")

    def _click(self, name: str) -> None:
        self.order.append(f"click:{name}")
        if name in self.on_click:
            self.on_click[name]()

    def get_by_role(self, role: str, *, name: str, exact: bool = False) -> MagicMock:
        button = MagicMock()
        button.click.side_effect = lambda **kw: self._click(name)
        button.wait_for.side_effect = lambda **kw: self.order.append(
            f"wait:{name}@{kw.get('timeout'):g}"
        )
        button.first.is_visible.side_effect = lambda: name in self.shown
        button.first.click.side_effect = lambda **kw: self._click(name)
        # A button the page does not draw is not in its accessibility tree: none is found.
        button.count.side_effect = lambda: 1 if name in self.shown else 0
        button.first.is_enabled.side_effect = lambda: name not in self.disabled
        return button

    def get_by_label(self, control: str, *, exact: bool = False) -> MagicMock:
        found = MagicMock()
        found.select_option.side_effect = lambda label: self.order.append(
            f"select:{control}={label}"
        )
        return found

    def get_by_text(self, text: str, *, exact: bool = False) -> MagicMock:
        return MagicMock()

    def locator(self, selector: str) -> MagicMock:
        found = MagicMock()

        def texts() -> list[str]:
            texts = self.script[min(self.polls, len(self.script) - 1)]
            self.polls += 1
            return list(texts)

        def filtered(*, has_text: object) -> MagicMock:
            pane = MagicMock()
            pane.first.wait_for.side_effect = lambda **kw: self.order.append(
                f"wait-text:{getattr(has_text, 'pattern', has_text)}"
            )
            return pane

        found.all_inner_texts.side_effect = texts
        found.filter.side_effect = filtered
        # A text typed in a box: ``fill`` sends the input's own event and no Enter (m5 §33 D13).
        found.first.fill.side_effect = lambda text, **kw: self.order.append(
            f"fill:{selector}={text}"
        )
        return found

    def evaluate(self, script: str, arg: list[Any]) -> dict[str, Any]:
        if arg[0] == "smc-tool-big-map":
            points = {"B5": [500.0, 150.0], "C5": [500.0, 190.0]}
            return {well: points[well] for well in arg[1]}
        return {"title": self.frame_title}

    def wait_for_function(self, script: str, *, arg: Any, timeout: float) -> None:
        self.order.append(f"wait-frame@{timeout:g}")

    def wait_for_timeout(self, milliseconds: float) -> None:
        self.waits.append(milliseconds)
        if self.on_wait is not None:
            self.on_wait(len(self.waits))
        if self.clock is not None:
            self.clock.step(milliseconds / 1000.0)

    def set_viewport_size(self, size: dict[str, int]) -> None:
        self.order.append(f"viewport:{size['width']}x{size['height']}")


def test_the_tool_wells_state_connects_picks_the_plate_taps_both_wells_and_moves_the_mouse_off_the_map(
    snap,
) -> None:
    page = _ToolPage()
    assert snap._act_tool_wells(page, _fake_stand()) is None
    # Every wait is for what the server draws (FM-162), bounded by the dry run's 30 s and not
    # the scan states' 240 s: the stage does not move. The second tap comes only after the
    # first well is named (two quick taps are a double-tap, which frames the well). The mouse
    # ends by the corner: the hover tooltip of the last well hides its ring (measured).
    assert snap.TOOL_DRY_WELLS == ("B5", "C5")
    assert page.order == [
        "click:Connect the stand",
        "wait:The plate is on: go on@30000",
        "select:Plate=96-well",
        "tap:500,150",
        r"wait-text:Wells chosen:.*\bB5\b",
        "tap:500,190",
        r"wait-text:Wells chosen:.*\bC5\b",
        "move:1270,790",
    ]


def test_the_tool_wells_state_picks_the_plate_of_the_stand_it_serves(snap) -> None:
    # `demo-zeiss` images a 24-well plate: the list's option is its `24-well` (#893), and the two
    # wells tapped are wells of it (B5 and C5 are in columns 1 to 6 and rows A to D).
    page = _ToolPage()
    snap._act_tool_wells(page, _fake_stand(sample=snap.DEMO_ZEISS_SAMPLE))
    assert "select:Plate=24-well" in page.order
    assert "select:Plate=96-well" not in page.order


FOLDER_BOX = f".{'smc-tool-folder'} input"


def test_the_folder_refused_state_types_the_stands_data_folder_with_no_enter_and_waits_for_the_red_line(
    snap, tmp_path
) -> None:
    # m5 §33 D13 (#950): the folder that holds the seed's kept calibration, typed with `fill`
    # (the input's own event, no Enter) and then *Use this folder* pressed: what the server reads
    # is the text as typed. The wait is for what every such refusal says, never a fixed delay.
    kept = tmp_path / "stand-data"
    kept.mkdir()
    (kept / "camera-calibration.json").write_text("{}", encoding="utf-8")
    line = (
        f"{kept} already holds files: a plate is written in a folder of its own. "
        f"Type a new folder, for example {kept / 'plate-2026-12-11-1'}."
    )
    page = _ToolPage(panes=[["strip"], ["strip", line]])
    stand = _fake_stand(
        env={"SMC_STAND_DATA": str(kept)}, run_doc=tmp_path / "run.json"
    )

    readings = snap._act_tool_folder_refused(page, stand)

    assert page.order == [
        f"fill:{FOLDER_BOX}={kept}",
        "click:Use this folder",
        "move:1270,790",
    ]
    assert readings == [
        ("typed", str(kept)),
        ("folder line", line),
        ("run.json made in it", "no"),
    ]


def test_the_folder_refused_state_says_when_the_refused_folder_got_a_document_anyway(
    snap, tmp_path
) -> None:
    # The reading is of the disk, not of the line: a refusal that wrote the plate's document in
    # the folder it refused (the check must touch nothing) says `yes` and is read as a finding.
    kept = tmp_path / "stand-data"
    kept.mkdir()
    (kept / "run.json").write_text("{}", encoding="utf-8")
    page = _ToolPage(panes=[[f"{kept} already holds files: x"]])
    stand = _fake_stand(
        env={"SMC_STAND_DATA": str(kept)}, run_doc=tmp_path / "run.json"
    )

    readings = snap._act_tool_folder_refused(page, stand)

    assert ("run.json made in it", "yes") in readings


def test_the_folder_used_state_types_a_new_folder_in_the_run_folder_and_waits_for_the_line_and_the_document(
    snap, tmp_path
) -> None:
    # The folder is new and inside the run folder, which exists: the tool makes it (one level).
    # The line says where the files go and how much room there is; the plate's question is
    # stamped on the new document by a worker a moment later, which the state waits for.
    run_doc = tmp_path / "tool-dry" / "run.json"
    folder = run_doc.parent / snap.TOOL_FOLDER_NEW
    line = f"This plate's files go to {folder}. 412.0 GB free."
    page = _ToolPage(panes=[["strip"], ["strip", line]])

    def the_tool_makes_the_folder() -> None:
        folder.mkdir(parents=True)
        (folder / "run.json").write_text("{}", encoding="utf-8")

    page.on_click["Use this folder"] = the_tool_makes_the_folder
    stand = _fake_stand(env={"SMC_STAND_DATA": str(tmp_path)}, run_doc=run_doc)

    readings = snap._act_tool_folder_used(page, stand)

    assert page.order == [
        f"fill:{FOLDER_BOX}={folder}",
        "click:Use this folder",
        "move:1270,790",
    ]
    assert readings == [
        ("typed", str(folder)),
        ("folder line", line),
        ("run.json made in it", "yes"),
    ]


def test_the_folder_used_state_fails_when_the_new_document_never_appears(
    snap, tmp_path, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    run_doc = tmp_path / "tool-dry" / "run.json"
    folder = run_doc.parent / snap.TOOL_FOLDER_NEW
    page = _ToolPage(
        panes=[[f"This plate's files go to {folder}. 1.0 GB free."]], clock=clock
    )
    stand = _fake_stand(env={"SMC_STAND_DATA": str(tmp_path)}, run_doc=run_doc)

    with pytest.raises(snap.ChainFailedError, match="was not written within"):
        snap._act_tool_folder_used(page, stand)

    # Bounded by the dry run's own timeout, polled at its own pace (FM-44, FM-162).
    assert sum(page.waits) / 1000.0 >= snap.TOOL_DRY_TIMEOUT_S


def test_the_folder_states_read_the_row_and_the_button_after_their_photograph(
    snap,
) -> None:
    # The row's text as the browser shows it, and whether *Use this folder* can be pressed:
    # after a refusal the text typed is still in the row and the button is enabled again.
    page = _ToolPage(shown={snap.TOOL_CONNECT, snap.TOOL_USE_FOLDER})
    found = MagicMock()
    found.count.return_value = 1
    found.first.input_value.return_value = "/work/tool-dry/stand-data"
    nothing = MagicMock()
    nothing.count.return_value = 0
    page.locator = lambda selector: found if selector == FOLDER_BOX else nothing  # type: ignore[method-assign]
    readings = snap.TOOL_AFTER_ACTIONS["tool-folder-used"](page, _fake_stand())
    assert readings[-3:] == [
        ("folder row", "/work/tool-dry/stand-data"),
        ("Use this folder button", "enabled"),
        # The page draws no suggestion after a folder used (it would be a stale one).
        ("suggestion button", "not on the page"),
    ]
    page.disabled.add(snap.TOOL_USE_FOLDER)
    assert snap._tool_button_state(page, snap.TOOL_USE_FOLDER) == "disabled"
    assert snap._tool_button_state(page, snap.TOOL_NEW_PLATE) == "not on the page"


def _page_with_suggestion(
    snap, page: _ToolPage, label: str | None, press: Any = None
) -> MagicMock:
    """``page`` draws the suggestion button with ``label`` (none when ``None``); its press runs ``press``."""
    original = page.locator
    button = MagicMock()
    button.count.return_value = 0 if label is None else 1
    button.first.is_visible.return_value = label is not None
    button.first.inner_text.return_value = label or ""

    def click(**kwargs: Any) -> None:
        page.order.append("click:suggestion")
        if press is not None:
            press()

    button.first.click.side_effect = click
    box = MagicMock()
    box.count.return_value = 1
    box.first.input_value.return_value = "/work/tool-dry/stand-data"

    def locator(selector: str) -> MagicMock:
        if selector == f".{snap.TOOL_SUGGESTION_CLASS} button":
            return button
        if selector == FOLDER_BOX:
            return box
        return original(selector)

    page.locator = locator  # type: ignore[method-assign]
    return button


def test_the_suggestion_button_is_read_by_its_words_and_by_its_absence(snap) -> None:
    # m5 §38 D3.3 (#1072, F4): the state's fact is the button's label, whitespace of the browser's
    # inner text folded, or the words `not on the page` (a hidden button is not on it).
    page = _ToolPage()
    _page_with_suggestion(snap, page, "Use  plate-2026-12-22-1")
    assert snap._suggestion_label(page) == "Use plate-2026-12-22-1"
    assert snap._suggestion_state(page) == "Use plate-2026-12-22-1"
    _page_with_suggestion(snap, page, None)
    assert snap._suggestion_label(page) is None
    assert snap._suggestion_state(page) == "not on the page"


def test_a_suggestion_button_that_is_in_the_page_but_hidden_is_not_on_the_page(
    snap,
) -> None:
    # Panel keeps a widget with `visible=False` in the document, hidden: the button goes with the
    # next outcome of the folder row that way, so the reading is of what is drawn, not of what is in
    # the DOM (a stale `Use plate-...` after a success would be a lie about FM-161's press).
    page = _ToolPage()
    button = _page_with_suggestion(snap, page, "Use plate-2026-12-22-1")
    button.first.is_visible.return_value = False

    assert button.count() == 1
    assert snap._suggestion_label(page) is None
    assert snap._suggestion_state(page) == "not on the page"


def test_the_suggestion_state_says_a_question_mark_when_the_browser_refuses_the_read(
    snap,
) -> None:
    page = _ToolPage()
    button = _page_with_suggestion(snap, page, "Use x")
    button.count.side_effect = RuntimeError("the page is gone")
    assert snap._suggestion_state(page) == "?"


def test_a_used_line_names_its_own_folder_and_not_the_one_the_state_before_left(
    snap, tmp_path
) -> None:
    # `tool-folder-used` follows `tool-folder-refused`, which leaves the suggested folder in use:
    # that state must wait for the line of its own folder, never read the stale one (D3.3).
    mine = tmp_path / snap.TOOL_FOLDER_NEW
    stale = tmp_path / "plate-2026-12-22-1"
    assert snap._is_used_line(f"This plate's files go to {mine}. 1.0 GB free.", mine)
    assert not snap._is_used_line(
        f"This plate's files go to {stale}. 1.0 GB free.", mine
    )
    assert not snap._is_used_line(f"{mine} already holds files: x", mine)


def test_the_folder_refused_state_is_the_one_that_presses_the_suggestion(snap) -> None:
    assert (
        snap.TOOL_AFTER_ACTIONS["tool-folder-refused"]
        is snap._after_tool_folder_refused
    )
    assert snap.TOOL_AFTER_ACTIONS["tool-folder-used"] is snap._after_tool_folder


def test_the_folder_refused_state_presses_the_suggestion_button_and_waits_for_the_folder_it_names(
    snap, tmp_path
) -> None:
    # FM-161: the press is proved through the browser. It uses the suggested folder: the line of
    # a folder used names it, the plate's document is made there (a worker, a moment later), and
    # the button is gone.
    kept = tmp_path / "stand-data"
    kept.mkdir()
    name = "plate-2026-12-22-1"
    line = f"This plate's files go to {kept / name}. 412.0 GB free."
    page = _ToolPage(
        shown={snap.TOOL_CONNECT, snap.TOOL_USE_FOLDER},
        panes=[["strip", "the refusal"], ["strip", line]],
    )

    def the_tool_uses_it() -> None:
        (kept / name).mkdir()
        (kept / name / "run.json").write_text("{}", encoding="utf-8")
        # The folder is in use: the page takes the button away.
        button.count.return_value = 0
        button.first.is_visible.return_value = False

    button = _page_with_suggestion(snap, page, f"Use {name}", press=the_tool_uses_it)
    stand = _fake_stand(
        env={"SMC_STAND_DATA": str(kept)}, run_doc=tmp_path / "run.json"
    )

    readings = snap._after_tool_folder_refused(page, stand)

    assert "click:suggestion" in page.order
    assert page.order[-1] == "move:1270,790"
    assert readings[-3:] == [
        ("suggestion button", f"Use {name}"),
        ("suggestion pressed", f"{name} is in use, and its run.json is made"),
        ("suggestion button after", "not on the page"),
    ]


def test_the_folder_refused_state_is_not_reached_when_the_refusal_offers_no_button(
    snap, tmp_path
) -> None:
    # A refusal with no suggestion is a finding, not a state to photograph: the walk cannot press
    # what the page does not draw.
    page = _ToolPage(shown={snap.TOOL_CONNECT, snap.TOOL_USE_FOLDER})
    _page_with_suggestion(snap, page, None)
    stand = _fake_stand(
        env={"SMC_STAND_DATA": str(tmp_path)}, run_doc=tmp_path / "run.json"
    )

    with pytest.raises(snap.ChainFailedError, match="offered no suggestion button"):
        snap._after_tool_folder_refused(page, stand)

    assert "click:suggestion" not in page.order


LACKS_HEADLINE = "From the plate to the NIS list cannot run on this stand"
LACKS_STEP = "1. No autofocus that holds focus: this recipe keeps the autofocus locked"
LACKS_WHY = (
    "Why: Choose another recipe in the list, or ask an expert to complete the stand"
)


def test_the_tool_lacks_state_presses_connect_when_the_page_offers_it_and_reads_the_card(
    snap,
) -> None:
    # m5 §35 D6, D9 (#868), `demo-zeiss`: the page opens on *Connect the stand*; its press opens
    # the stand and judges the recipe on it, and the card follows. The refused press leaves a
    # line of its own that holds the same words with a colon after them: the state waits for the
    # card's headline, which ends with them, and reads the card from there (headline, the lacks
    # and the why), never the outcome line.
    outcome = f"{LACKS_HEADLINE}: no autofocus that holds focus"
    page = _ToolPage(
        shown={snap.TOOL_CONNECT},
        panes=[
            ["strip"],
            ["strip", outcome],
            ["strip", outcome, LACKS_HEADLINE, LACKS_STEP, LACKS_WHY],
        ],
    )

    readings = snap._act_tool_lacks(page, _fake_stand())

    assert page.order == ["click:Connect the stand", "move:1270,790"]
    assert readings == [
        ("lacks card", f"{LACKS_HEADLINE} | {LACKS_STEP} | {LACKS_WHY}")
    ]
    # A wait for the card's own words, polled at the dry run's pace.
    assert page.waits == [snap.TOOL_DRY_POLL_MS] * 2


def test_the_tool_lacks_state_reads_the_closing_step_that_names_the_recipe_to_choose(
    snap,
) -> None:
    # m5 §38 D3.5 (#1072, F5): the card of a stand that can run another recipe has a closing
    # step between its lacks and its why; the reading holds it, and nothing the page draws
    # after the why (the note under the button).
    closing = '2. Choose "From the plate to a tracked time-lapse" in the Recipe list'
    page = _ToolPage(
        panes=[["strip", LACKS_HEADLINE, LACKS_STEP, closing, LACKS_WHY, "a note"]]
    )

    [(label, text)] = snap._act_tool_lacks(page, _fake_stand())

    assert label == "lacks card"
    assert text == f"{LACKS_HEADLINE} | {LACKS_STEP} | {closing} | {LACKS_WHY}"


def test_the_tool_lacks_state_presses_nothing_on_a_page_that_opened_on_the_card(
    snap,
) -> None:
    # The plain demo's profile lacks what the recipe reads, so there is no button to press.
    page = _ToolPage(panes=[["strip", LACKS_HEADLINE, LACKS_STEP, LACKS_WHY]])

    readings = snap._act_tool_lacks(page, _fake_stand())

    assert page.order == ["move:1270,790"]
    assert readings == [
        ("lacks card", f"{LACKS_HEADLINE} | {LACKS_STEP} | {LACKS_WHY}")
    ]


def test_the_tool_lacks_state_joins_the_lines_of_a_card_that_lists_several_lacks(
    snap,
) -> None:
    # The steps' pane holds one line for each lack: its lines are joined by ` / `.
    steps = "1. No map objective: x\n2. No scan objective: y"
    page = _ToolPage(panes=[["strip", LACKS_HEADLINE, steps, LACKS_WHY]])

    [(label, text)] = snap._act_tool_lacks(page, _fake_stand())

    assert label == "lacks card"
    assert text == (
        f"{LACKS_HEADLINE} | 1. No map objective: x / 2. No scan objective: y | {LACKS_WHY}"
    )


def test_the_tool_lacks_state_does_not_take_the_outcome_line_for_the_card(
    snap, monkeypatch
) -> None:
    # The outcome line says the headline's words and a colon after them: a page that drew it and
    # no card (a stand that lacked nothing the recipe checks, a card that did not come) is not
    # the state, and the wait is bounded (FM-44).
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(
        shown={snap.TOOL_CONNECT},
        panes=[["strip", f"{LACKS_HEADLINE}: no autofocus that holds focus"]],
        clock=clock,
    )

    with pytest.raises(snap.ChainFailedError, match="did not appear within"):
        snap._act_tool_lacks(page, _fake_stand())

    assert sum(page.waits) / 1000.0 >= snap.TOOL_DRY_TIMEOUT_S


def test_the_tool_lacks_state_says_the_ended_screen_instead_of_waiting_for_the_card(
    snap,
) -> None:
    # A stand that did not open ends the page on its ended screen (*Try again*): said at once,
    # with the panes the page draws, never a wait of the whole bound.
    page = _ToolPage(
        shown={snap.TOOL_CONNECT, snap.TOOL_TRY_AGAIN},
        panes=[["strip", "connect: RuntimeError: the server does not answer"]],
    )

    with pytest.raises(snap.ChainFailedError, match="ended on its ended screen"):
        snap._act_tool_lacks(page, _fake_stand())

    assert page.waits == []


def test_the_tool_lacks_state_reads_the_buttons_drawn_and_whether_the_recipe_select_is_still_there(
    snap,
) -> None:
    # No button: nothing the operator could press changes what the stand lacks; the select
    # still offers choosing, since nothing was stamped (m5 §35 D5, D6).
    page = _ToolPage()
    found = MagicMock()
    found.count.return_value = 1
    found.first.is_visible.return_value = True
    page.locator = lambda selector: found  # type: ignore[method-assign]
    readings = snap.TOOL_AFTER_ACTIONS["tool-lacks"](page, _fake_stand())
    assert readings == [("button", "none"), ("recipe select", "shown")]
    found.first.is_visible.return_value = False
    assert snap._tool_widget_state(page, ".x") == "hidden"
    found.count.return_value = 0
    assert snap._tool_widget_state(page, ".x") == "not on the page"
    # A page that draws *Connect the stand* here is a finding the summary says.
    page.shown.add(snap.TOOL_CONNECT)
    assert snap.TOOL_AFTER_ACTIONS["tool-lacks"](page, _fake_stand())[0] == (
        "button",
        "Connect the stand (enabled)",
    )


def test_the_tool_focus_enlarged_state_picks_the_plate_of_the_stand_it_serves(
    snap,
) -> None:
    # The walk ends at the first tap (no well is found on a bare page), after the plate was chosen.
    page = MagicMock()
    page.evaluate.return_value = {}
    with pytest.raises(snap.ChainFailedError, match="well B2 was not found"):
        snap._act_tool_focus_enlarged(page, _fake_stand(sample=snap.DEMO_ZEISS_SAMPLE))
    page.get_by_label.assert_any_call(snap.TOOL_PLATE_LABEL, exact=True)
    page.get_by_label.return_value.select_option.assert_called_once_with(
        label="24-well"
    )


def test_the_tool_focus_state_goes_on_from_the_plate_and_waits_for_the_screen_and_a_frame_within_the_dry_bound(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(shown={snap.TOOL_PLATE_ON}, clock=clock)

    # The focus screen is drawn some time after the click: the button of the next screen
    # appears when the server answers (here at the second rest of the poll), and *Live* is
    # pressed only then, never before it (FM-162).
    def server_answers(rests: int) -> None:
        if rests == 2:
            page.shown.add(snap.TOOL_FOCUSED)

    page.on_wait = server_answers
    readings = snap._act_tool_focus(page, _fake_stand())
    # A quarter of a second a poll (plan step 3): a longer rest would make a screen that is
    # drawn after a few seconds a state not reached for the bound it is given.
    assert snap.TOOL_DRY_POLL_MS == 250
    assert page.waits == [250] * 2
    assert page.order == [
        "click:The plate is on: go on",
        "click:Live",
        "wait-frame@30000",
        "move:1270,790",
    ]
    assert readings == [("image title", page.frame_title)]


def test_the_tool_dry_end_state_waits_for_the_recipes_own_done_line_and_says_it(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    done = f"{snap.TOOL_DRY_END}: it takes no frame,\nso the map needs the stand"
    page = _ToolPage(
        clock=clock, panes=[["strip", "In focus"], ["strip", "going"], ["strip", done]]
    )
    readings = snap._act_tool_dry_end(page, _fake_stand())
    assert page.order == ["click:In focus: go on"]
    # Polled twice before the line was drawn, never a fixed delay (FM-162).
    assert page.waits == [250] * 2
    assert readings == [
        (
            "done line",
            f"{snap.TOOL_DRY_END}: it takes no frame, | so the map needs the stand",
        )
    ]


class _CondenserToolPage(_ToolPage):
    """The focus screen of the tool with a condenser select: the options it offers and the one it shows (``picked``), which a ``select_option`` changes as the browser does.

    ``options=()`` is a screen that draws no select. The panes are ``_ToolPage``'s: the strip
    first, as the real page's first ``pre`` is.
    """

    def __init__(
        self,
        *,
        options: tuple[str, ...] = ("1-OPEN", "2-Ph1", "7-N2"),
        picked: str = "1-OPEN",
        hidden: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.options = options
        self.picked = picked
        self.hidden = hidden

    def locator(self, selector: str) -> MagicMock:
        if selector != "." + "smc-tool-condenser" + " select":
            return super().locator(selector)
        found = MagicMock()
        found.count.return_value = 1 if self.options else 0
        found.first.is_visible.side_effect = lambda: not self.hidden
        found.first.locator.return_value.all_inner_texts.side_effect = lambda: list(
            self.options
        )
        found.first.evaluate.side_effect = lambda script: self.picked

        def select_option(*, label: str) -> None:
            self.order.append(f"select:{label}")
            self.picked = label

        found.first.select_option.side_effect = select_option
        return found


_BEFORE = "demo-sample | XY (0.0, 0.0) µm | Nikon 10X S Fluor | condenser 1-OPEN | autofocus off"


def test_the_tool_focus_condenser_state_picks_another_position_presses_and_waits_for_the_lines_own_words(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    line = (
        "condenser set: [dry-run] would set the condenser to '2-Ph1'; it is at '1-OPEN'"
    )
    page = _CondenserToolPage(
        clock=clock,
        panes=[
            [_BEFORE],
            [_BEFORE],
            [_BEFORE, line],
        ],
    )
    readings = snap._act_tool_focus_condenser(page, _fake_stand())
    # The viewport is the stand's height before anything is drawn, the pick is the first position
    # other than the one shown, and the press is the button's own (FM-162: it waits for the words
    # the line is to hold, polled a quarter of a second at a time, never a fixed delay).
    assert page.order == [
        "viewport:1280x620",
        "select:2-Ph1",
        f"click:{snap.TOOL_SET_CONDENSER}",
    ]
    assert page.waits == [250]
    assert readings == [
        (
            "condenser pick",
            "'2-Ph1' over '1-OPEN'; the select shows '2-Ph1' after",
        ),
        ("condenser line", line),
        (
            "strip condenser",
            "condenser 1-OPEN before, condenser 1-OPEN after; unchanged: yes",
        ),
    ]


def test_the_tool_focus_condenser_state_picks_the_first_position_when_the_select_shows_the_second(
    snap,
) -> None:
    # `others[0]` is the first position other than the shown one, whichever it is: a state that
    # always picked the second would press the shown one here and wait for another's words.
    line = (
        "condenser set: [dry-run] would set the condenser to '1-OPEN'; it is at '2-Ph1'"
    )
    strip = _BEFORE.replace("condenser 1-OPEN", "condenser 2-Ph1")
    page = _CondenserToolPage(picked="2-Ph1", panes=[[strip], [strip, line]])
    readings = snap._act_tool_focus_condenser(page, _fake_stand())
    assert "select:1-OPEN" in page.order
    assert dict(readings)["condenser pick"].startswith("'1-OPEN' over '2-Ph1'")


def test_the_tool_focus_condenser_state_says_a_strip_that_changed_in_a_dry_run(
    snap,
) -> None:
    # The fact exists to show a dry run that set something: the strip's part differs.
    line = (
        "condenser set: [dry-run] would set the condenser to '2-Ph1'; it is at '1-OPEN'"
    )
    after = _BEFORE.replace("condenser 1-OPEN", "condenser 2-Ph1")
    page = _CondenserToolPage(panes=[[_BEFORE], [after, line]])
    readings = dict(snap._act_tool_focus_condenser(page, _fake_stand()))
    assert readings["strip condenser"] == (
        "condenser 1-OPEN before, condenser 2-Ph1 after; unchanged: no"
    )


def test_the_tool_focus_condenser_state_is_not_reached_on_a_screen_with_no_select_or_one_choice(
    snap,
) -> None:
    for page in (
        _CondenserToolPage(options=()),
        _CondenserToolPage(hidden=True),
    ):
        with pytest.raises(snap.ChainFailedError, match="draws no condenser select"):
            snap._act_tool_focus_condenser(page, _fake_stand())
        # Nothing was pressed: a select that is not there is no press on a wrong control.
        assert not [item for item in page.order if item.startswith("click:")]
    only = _CondenserToolPage(options=("1-OPEN",))
    with pytest.raises(
        snap.ChainFailedError, match=r"no position but the one it shows"
    ):
        snap._act_tool_focus_condenser(only, _fake_stand())
    assert not [item for item in only.order if item.startswith("click:")]


def test_the_tool_focus_condenser_state_says_the_ended_screen_instead_of_waiting_for_the_line(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _CondenserToolPage(
        shown={snap.TOOL_TRY_AGAIN}, clock=clock, panes=[[_BEFORE]]
    )
    with pytest.raises(snap.ChainFailedError, match="ended on its ended screen"):
        snap._act_tool_focus_condenser(page, _fake_stand())


def test_the_strips_condenser_part_is_read_between_the_strips_own_bars_and_never_from_the_outcome_line(
    snap,
) -> None:
    assert snap.strip_condenser_part([_BEFORE]) == "condenser 1-OPEN"
    # The outcome's line begins with the words and has no bar before them; a label with a space
    # in it is read whole.
    outcome = "condenser set: condenser '2-Ph1' | not a strip"
    assert snap.strip_condenser_part([outcome]) is None
    spaced = "demo | Nikon 10X | condenser 3- dark field | autofocus off"
    assert snap.strip_condenser_part([outcome, spaced]) == "condenser 3- dark field"
    # A stand with no condenser has no part, which is not a part that failed to read.
    assert snap.strip_condenser_part(["demo | Nikon 10X | autofocus off"]) is None
    assert snap.strip_condenser_part([]) is None


def test_the_strips_condenser_fact_says_yes_or_no_only_when_both_were_read(
    snap,
) -> None:
    same = snap.strip_condenser_fact("condenser 1-OPEN", "condenser 1-OPEN")
    assert same == "condenser 1-OPEN before, condenser 1-OPEN after; unchanged: yes"
    moved = snap.strip_condenser_fact("condenser 1-OPEN", "condenser 7-N2")
    assert moved == "condenser 1-OPEN before, condenser 7-N2 after; unchanged: no"
    # A part that was not drawn is `none`, and the comparison is not guessed.
    assert snap.strip_condenser_fact(None, "condenser 7-N2") == (
        "none before, condenser 7-N2 after; unchanged: ?"
    )
    assert snap.strip_condenser_fact("condenser 1-OPEN", None) == (
        "condenser 1-OPEN before, none after; unchanged: ?"
    )
    assert snap.strip_condenser_fact(None, None) == (
        "none before, none after; unchanged: ?"
    )


def test_a_select_is_said_by_what_it_shows_and_offers_and_never_guessed(snap) -> None:
    select = MagicMock()
    select.count.return_value = 1
    select.first.is_visible.return_value = True
    select.first.locator.return_value.all_inner_texts.return_value = [
        " 1-OPEN ",
        "",
        "2-Ph1",
    ]
    select.first.evaluate.return_value = " 2-Ph1 "
    assert snap._select_state(select) == "shows '2-Ph1' of 1-OPEN, 2-Ph1"
    select.first.locator.assert_called_once_with("option")
    assert select.first.evaluate.call_args.args == (snap._SELECTED_OPTION_JS,)

    select.first.is_visible.return_value = False
    assert snap._select_state(select) == "not drawn"
    select.count.return_value = 0
    assert snap._select_state(select) == "not on the page"
    select.count.return_value = 1
    select.first.is_visible.side_effect = RuntimeError("the browser refused")
    assert snap._select_state(select) == "?"


def test_the_bench_snap_state_says_the_condenser_row_found_by_its_label(snap) -> None:
    page = MagicMock()
    page.get_by_label.return_value.count.return_value = 1
    page.get_by_label.return_value.first.is_visible.return_value = True
    page.get_by_label.return_value.first.locator.return_value.all_inner_texts.return_value = [
        "1-OPEN",
        "7-N2",
    ]
    page.get_by_label.return_value.first.evaluate.return_value = "1-OPEN"
    assert snap._after_snap(page, _fake_stand()) == [
        ("condenser row", "shows '1-OPEN' of 1-OPEN, 7-N2")
    ]
    page.get_by_label.assert_called_once_with("Condenser", exact=True)
    # The summary says it as a fact of the state.
    assert snap.state_facts(
        "snap", [], [("condenser row", "shows '1-OPEN' of 1-OPEN")]
    ) == ["condenser row: shows '1-OPEN' of 1-OPEN"]
    # A stand with no condenser: the select is not on the page, and the fact says that.
    bare = MagicMock()
    bare.get_by_label.return_value.count.return_value = 0
    assert snap._after_snap(bare, _fake_stand()) == [
        ("condenser row", "not on the page")
    ]


def test_the_dry_wait_says_the_words_of_an_ended_screen_at_once(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    # The recipe ended (a calibration that was not kept): its one button is *Try again* and the
    # panes hold its words. The wait must not rest for the whole bound for a text that will not come.
    page = _ToolPage(
        shown={snap.TOOL_TRY_AGAIN},
        clock=clock,
        panes=[["strip", "No camera calibration is kept\nfor demo-sample"]],
    )
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._wait_dry(page, "the focus screen", lambda panes: False)
    words = str(caught.value)
    assert "ended on its ended screen" in words
    assert "the focus screen" in words
    assert "No camera calibration is kept / for demo-sample" in words
    assert page.waits == []


def test_the_dry_wait_is_bounded_by_the_dry_runs_own_bound_and_says_what_the_panes_held(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(clock=clock, panes=[["strip", "still going"]])
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._wait_dry(page, "the dry run's end", lambda panes: False)
    words = str(caught.value)
    assert "the dry run's end did not appear within 30 s" in words
    assert "still going" in words
    assert snap.TOOL_DRY_TIMEOUT_S == 30
    assert clock.now == pytest.approx(30.0, abs=0.25)


def test_the_plane_of_b3_is_confirmed_once_its_question_is_drawn_and_never_before(
    snap, monkeypatch
) -> None:
    # #926: the press after the lock ends at the question of B3's plane; the walk presses *In
    # focus: go on* once it is drawn, not while the registration and the sweep still go.
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    # The question is the card's headline, a pane of its own that *starts* with these words
    # (m5 §30.15 D99); the card's other lines and an earlier pane that merely mentions B3 are
    # not it.
    asked = "Check the focus in B3 at Nikon 10X S Fluor"
    page = _ToolPage(
        clock=clock,
        shown={snap.TOOL_FOCUSED},
        panes=[
            ["strip", "plate-walls: going", "Focus B3: the plane of B3 is measured"],
            ["strip", "well-planes: going"],
            ["strip", asked],
        ],
    )
    snap._confirm_the_plane(page)
    assert page.order == [f"click:{snap.TOOL_FOCUSED}"]
    assert page.polls == 3
    # A recipe that ended before (demo-zeiss's lock refused) is left to the next state's words.
    ended = _ToolPage(
        clock=clock, shown={snap.TOOL_TRY_AGAIN}, panes=[["strip", "stopped"]]
    )
    snap._confirm_the_plane(ended)
    assert ended.order == []
    # And a question that never comes is said, with what the panes held, at the scan's bound
    # (polled every 250 ms: about 960 rests).
    slow = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", slow.namespace())
    stuck = _ToolPage(
        clock=slow, shown={snap.TOOL_FOCUSED}, panes=[["strip", "still going"]]
    )
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._confirm_the_plane(stuck)
    assert "B3's plane did not appear within 240 s" in str(caught.value)
    assert "still going" in str(caught.value)
    assert stuck.order == []
    assert slow.now == pytest.approx(240.0, abs=0.5)


class _CardPage(_ToolPage):
    """A tool page that also draws the header's state chip and the state panel's lines (m5 §30.15 D98, D99), found by their class names as the script finds them."""

    def __init__(
        self,
        *,
        chip: str = "Waiting for you",
        card: tuple[str, ...] = (),
        **kw: Any,
    ) -> None:
        super().__init__(**kw)
        self.chip = chip
        self.card = list(card)

    def locator(self, selector: str) -> Any:
        if selector == ".smc-tool-mode":
            # The words are in the pane's ``pre``; the host's own ``inner_text`` reads nothing
            # of its shadow root (the first ``/ui-check`` of #1042 printed ``chip:`` empty).
            host = SimpleNamespace(
                locator=lambda inner: SimpleNamespace(
                    all_inner_texts=lambda: [self.chip] if inner == "pre" else []
                ),
                inner_text=lambda: "",
            )
            return SimpleNamespace(count=lambda: 1, first=host)
        if selector == ".smc-tool-state-panel:visible":
            panel = SimpleNamespace(
                locator=lambda inner: SimpleNamespace(
                    all_inner_texts=lambda: [*self.card, "   "]
                )
            )
            return SimpleNamespace(count=lambda: 1, first=panel)
        return super().locator(selector)


_PLANE_CARD = (
    "Check the focus in B3 at Nikon 10X S Fluor",
    "1. look at the cells with Live",
    "2. if they are not sharp, lock the autofocus and turn the focus knob until they are",
    'Press "In focus: go on" when the cells are sharp.',
    "Why: smc focused B3 at Nikon 10X S Fluor, +0.0 µm from B2's plane.",
)


def test_b3s_plane_question_is_read_at_620_as_a_chip_a_card_and_two_buttons_and_answered_after(
    snap,
) -> None:
    # m5 §30.15 D108 (#1042): the question is photographed before it is answered, at the stand's
    # height, with the card's lines, the chip's words and both buttons read as the page draws them.
    page = _CardPage(
        shown={snap.TOOL_FOCUSED, snap.TOOL_FOCUS_AGAIN},
        panes=[["strip", _PLANE_CARD[0]]],
        card=_PLANE_CARD,
    )
    readings = snap._act_tool_ask_plane(page, _fake_stand())
    assert readings == [
        ("chip", "Waiting for you"),
        ("card", " | ".join(_PLANE_CARD)),
        ("In focus: go on", "enabled"),
        ("Focus B2 again", "enabled"),
    ]
    # Nothing is pressed, the page is only made short and the mouse rests by the corner.
    assert page.order == ["viewport:1280x620", "move:1270,790"]
    assert page.waits == [snap.TOOL_SHORT_SETTLE_MS]
    # Only the after-hook answers: the run's viewport comes back, then *In focus: go on*, and the
    # map's scan follows (`tool-going-scan` waits for it).
    assert snap._after_tool_ask_plane(page, _fake_stand()) == []
    assert page.order[2:] == ["viewport:1280x800", f"click:{snap.TOOL_FOCUSED}"]


def test_b3s_plane_question_says_a_recipe_that_ended_before_it_and_presses_nothing(
    snap,
) -> None:
    # demo-zeiss: the focus map's lock is refused and the recipe ends: the state is not reached,
    # with the ended screen's words, and the page is left as it was.
    page = _CardPage(
        shown={snap.TOOL_TRY_AGAIN},
        panes=[["strip", "This step did not finish.", "The focus map\nlock refused"]],
    )
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_ask_plane(page, _fake_stand())
    assert "ended on its ended screen before B3's plane question" in str(caught.value)
    assert "This step did not finish. | The focus map / lock refused" in str(
        caught.value
    )
    assert page.order == []


def test_b3s_plane_question_is_confirmed_all_the_same_when_its_reading_fails(
    snap, monkeypatch
) -> None:
    # The next state waits for the scan this answer starts: a reading that failed must not leave
    # the question open, or the failure would be a second one (D108).
    page = _CardPage(
        shown={snap.TOOL_FOCUSED, snap.TOOL_FOCUS_AGAIN},
        panes=[["strip", _PLANE_CARD[0]]],
        card=_PLANE_CARD,
    )

    def refused() -> str:
        raise RuntimeError("the chip is gone")

    monkeypatch.setattr(snap, "_chip_words", lambda page: refused())
    with pytest.raises(RuntimeError, match="the chip is gone"):
        snap._act_tool_ask_plane(page, _fake_stand())
    assert page.order == [
        "viewport:1280x620",
        "move:1270,790",
        "viewport:1280x800",
        f"click:{snap.TOOL_FOCUSED}",
    ]


def test_the_chip_and_the_card_read_as_not_on_the_page_when_the_page_draws_neither(
    snap,
) -> None:
    page = MagicMock()
    page.locator.return_value.count.return_value = 0
    assert snap._chip_words(page) == "not on the page"
    assert snap._card_lines(page) == []
    drawn = _CardPage(chip="  Working \n", card=("A", "  ", "B"))
    assert snap._chip_words(drawn) == "Working"
    assert snap._card_lines(drawn) == ["A", "B"]


def test_the_plane_question_comes_between_the_enlarged_focus_screen_and_the_going_screen(
    snap,
) -> None:
    assert snap.TOOL_ACTIONS["tool-ask-plane"] is snap._act_tool_ask_plane
    assert snap.TOOL_AFTER_ACTIONS["tool-ask-plane"] is snap._after_tool_ask_plane
    assert snap.TOOL_NEEDS["tool-ask-plane"] == "tool-focus-enlarged"
    assert snap.TOOL_NEEDS["tool-going-scan"] == "tool-ask-plane"
    assert "tool-ask-plane" in snap.TOOL_SHORT_STATES
    # The enlarged state's after-hook waited for the question and answered it: it only waits now.
    source = Path(snap.__file__).read_text(encoding="utf-8")
    start = source.index("def _lock_and_go_on")
    body = source[start : source.index("\ndef ", start + 1)]
    assert "_wait_for_the_plane(page)" in body
    assert "_confirm_the_plane" not in body


def test_the_header_chip_is_no_pane_so_the_strip_stays_the_first_one_and_the_lock_is_read_in_it(
    snap, monkeypatch
) -> None:
    # #1042's first /ui-check: the chip is a `pre` before the strip, `_wait_for_the_lock` read it
    # as the strip and waited the whole 240 s for `autofocus locked` in `smc is waiting for you`.
    page = _ToolPage(
        panes=[
            ["smc is waiting for you", "XY (0, 0) µm | Z 0 µm | autofocus locked", " "]
        ]
    )
    assert snap._panes(page) == ["XY (0, 0) µm | Z 0 µm | autofocus locked"]
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    snap._wait_for_the_lock(page, _fake_stand())
    assert page.waits == []
    # The words of an ended screen are those after the strip, whatever the chip says.
    ended = _ToolPage(
        panes=[["smc stopped", "strip", "This step did not finish.", "route: no field"]]
    )
    assert snap._ended_words(snap._panes(ended)) == (
        "This step did not finish. | route: no field"
    )
    # Only the chip's four words are left out: a card that says one of them in a longer line stays.
    other = _ToolPage(panes=[["strip", "smc is done with the map", "smc is done"]])
    assert snap._panes(other) == ["strip", "smc is done with the map"]


def test_the_walk_goes_on_only_once_the_lock_was_run_never_while_it_is_handed_to_live(
    snap, monkeypatch
) -> None:
    # #1045's review: during Live the lock is handed to the live worker and the button is not
    # disabled, so a press of *In focus: go on* at once ended Live and dropped the engage. The
    # walk waits for the strip to read the lock; "on, not locked" is not the lock.
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(
        clock=clock,
        shown={snap.TOOL_FOCUSED},
        panes=[
            ["XY (0, 0) µm | Z 0 µm | autofocus off", "Turn the focus knob"],
            ["XY (0, 0) µm | Z 0 µm | autofocus on, not locked", "Turn the focus knob"],
            ["XY (0, 0) µm | Z 0 µm | autofocus locked", "Turn the focus knob"],
        ],
    )
    snap._wait_for_the_lock(page, _fake_stand())
    assert page.polls == 3
    assert page.order == []
    # A one-shot autofocus (demo-zeiss) never reads locked: the walk does not wait there, and
    # the recipe's end is the next state's words.
    one_shot = _ToolPage(clock=clock, panes=[["Z 0 µm | autofocus off"]])
    snap._wait_for_the_lock(one_shot, _fake_stand(holds_a_lock=False))
    assert one_shot.polls == 0
    assert {"demo-zeiss", "demo-zeiss-rough"} == snap.ONE_SHOT_STANDS
    # A recipe that ended (Try again drawn) is not waited for either.
    ended = _ToolPage(
        clock=clock, shown={snap.TOOL_TRY_AGAIN}, panes=[["Z 0 µm | autofocus off"]]
    )
    snap._wait_for_the_lock(ended, _fake_stand())
    assert ended.waits == []
    # A lock that never comes is said with the strip, at the scan's bound.
    slow = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", slow.namespace())
    stuck = _ToolPage(clock=slow, panes=[["Z 0 µm | autofocus on, not locked"]])
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._wait_for_the_lock(stuck, _fake_stand())
    assert "did not read 'autofocus locked' within 240 s" in str(caught.value)
    assert "autofocus on, not locked" in str(caught.value)
    assert slow.now == pytest.approx(240.0, abs=0.5)


LOCK_CLICK = "click:Lock the autofocus"
OFF_STRIP = "XY (0, 0) µm | Z 0 µm | autofocus off"
LOCKED_STRIP = "XY (0, 0) µm | Z 0 µm | autofocus locked"


#: The tool's warning line of a lock that did not come (``drive.engage_autofocus``'s words).
REFUSED_LINE = "autofocus did not lock; it is off"


def test_the_walk_presses_the_rough_stands_lock_again_at_the_warning_line(
    snap, monkeypatch
) -> None:
    # m1 §8 D12, #1045 F19, #1070: the first lock of the rough stand does not come, and the
    # tool says so on its warning line (#1134), which the walk reads (#1169): it presses *Lock
    # the autofocus* once more when the line is there, never before, and goes on when the strip
    # reads locked.
    assert {"demo-sample-rough"} == snap.FIRST_LOCK_REFUSED_STANDS
    assert REFUSED_LINE.startswith(snap.TOOL_LOCK_REFUSED_LINE)
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(
        clock=clock, panes=[[OFF_STRIP], [OFF_STRIP], [OFF_STRIP, REFUSED_LINE]]
    )
    page.on_click[snap.TOOL_LOCK] = lambda: page.script.__setitem__(
        slice(None), [[LOCKED_STRIP, "Turn the focus knob"]]
    )

    snap._wait_for_the_lock(page, _fake_stand(first_lock_refused=True))

    assert page.order == [LOCK_CLICK]
    assert len(page.waits) == 3

    # A stand whose first lock comes (demo-sample) is not pressed again, the line or not: it
    # ends at the scan's bound with the strip said, and no second press.
    slow = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", slow.namespace())
    kind = _ToolPage(clock=slow, panes=[[OFF_STRIP, REFUSED_LINE]])
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._wait_for_the_lock(kind, _fake_stand())
    assert "autofocus off" in str(caught.value)
    assert kind.order == []
    assert "demo-sample" not in snap.FIRST_LOCK_REFUSED_STANDS

    # ``press_again=False``: the line left of the press already made is not a new refusal.
    again = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", again.namespace())
    left = _ToolPage(clock=again, panes=[[OFF_STRIP, REFUSED_LINE]])
    with pytest.raises(snap.ChainFailedError):
        snap._wait_for_the_lock(
            left, _fake_stand(first_lock_refused=True), press_again=False
        )
    assert left.order == []


def test_wait_for_the_lock_presses_the_rough_stands_lock_once_more_never_a_third_time(
    snap, monkeypatch
) -> None:
    # The second press is the operator's, once: a lock that still does not come is the walk's
    # failure at the scan's bound, said with the strip, and is not pressed a third time.
    slow = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", slow.namespace())
    stuck = _ToolPage(clock=slow, panes=[[OFF_STRIP, REFUSED_LINE]])

    with pytest.raises(snap.ChainFailedError) as caught:
        snap._wait_for_the_lock(stuck, _fake_stand(first_lock_refused=True))

    assert stuck.order == [LOCK_CLICK]
    assert "did not read 'autofocus locked' within 240 s" in str(caught.value)
    assert slow.now == pytest.approx(240.0, abs=0.5)

    # A strip that reads the autofocus searching (on, not locked) is the refusal still running:
    # nothing is pressed over it; and a lock that came by itself is not pressed again.
    searching = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", searching.namespace())
    running = _ToolPage(clock=searching, panes=[["Z 0 µm | autofocus on, not locked"]])
    with pytest.raises(snap.ChainFailedError):
        snap._wait_for_the_lock(running, _fake_stand(first_lock_refused=True))
    assert running.order == []
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    came = _ToolPage(
        clock=clock,
        panes=[[OFF_STRIP], [OFF_STRIP], [LOCKED_STRIP]],
    )
    snap._wait_for_the_lock(came, _fake_stand(first_lock_refused=True))
    assert came.order == []


class _RowPage(_ToolPage):
    """A tool page whose buttons lie in the window at 800 px and 11 px under it at 620 px."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.sizes: list[int] = []

    def set_viewport_size(self, size: dict[str, int]) -> None:
        self.viewport_size = size
        self.sizes.append(size["height"])

    def get_by_role(self, role: str, *, name: str, exact: bool = False) -> MagicMock:
        button = super().get_by_role(role, name=name, exact=exact)
        button.count.side_effect = lambda: 1
        button.first.bounding_box.side_effect = lambda: {
            "x": 100.0,
            "y": 572.0 if self.viewport_size["height"] == 800 else 600.0,
            "width": 60.0,
            "height": 31.0,
        }
        return button


def test_the_refused_lock_state_reads_the_row_at_both_heights_on_the_rough_stand_only(
    snap, monkeypatch
) -> None:
    # #1169: the state that photographs the focus screen after a lock that did not come.
    rough = {p.name: p for p in snap.plan_states("demo-sample-rough", results=True)}
    plain = {p.name: p for p in snap.plan_states("demo-sample", results=True)}
    assert rough["tool-lock-refused"].reachable
    assert not plain["tool-lock-refused"].reachable
    assert plain["tool-lock-refused"].reason == snap.LOCK_COMES
    assert snap.TOOL_ACTIONS["tool-lock-refused"] is snap._act_tool_lock_refused
    assert snap.TOOL_AFTER_ACTIONS["tool-lock-refused"] is snap._after_tool_lock_refused
    assert snap.TOOL_SCAN_STATES.index("tool-lock-refused") == 1

    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _RowPage(clock=clock, panes=[["strip"], ["strip", REFUSED_LINE]])
    stand = _fake_stand(first_lock_refused=True)

    readings = dict(snap._act_tool_lock_refused(page, stand))

    assert page.order == [LOCK_CLICK]
    assert readings["warning line"] == REFUSED_LINE
    for label in ("Live", "Z +1", "Lock the autofocus"):
        assert readings[f"{label} in the window at 1280 x 800"].startswith("yes")
        assert readings[f"{label} in the window at 1280 x 620"].startswith("NO")
    # The shorter height last: the one that is photographed.
    assert page.sizes == [800, 620]

    # After the photograph: the viewport back, then the press that takes and the answer.
    waited: list[bool] = []
    monkeypatch.setattr(
        snap,
        "_wait_for_the_lock",
        lambda page_, stand_, *, press_again=True: waited.append(press_again),
    )
    monkeypatch.setattr(snap, "_wait_for_the_plane", lambda page_: True)
    page.order.clear()

    assert snap._after_tool_lock_refused(page, stand) == []

    assert page.order == [LOCK_CLICK, "click:In focus: go on"]
    assert page.sizes == [800, 620, 800]
    assert waited == [False]


@pytest.mark.parametrize(("refused", "locks"), [(False, 1), (True, 0)])
def test_the_enlarged_focus_screen_locks_itself_only_where_the_first_lock_comes(
    snap, monkeypatch, refused: bool, locks: int
) -> None:
    # #1169: where the first lock does not come, the press is left to ``tool-lock-refused``, which
    # then has a refused lock to photograph; elsewhere the walk locks and goes on from here.
    went_on: list[object] = []
    monkeypatch.setattr(
        snap, "_lock_and_go_on", lambda page_, stand_: went_on.append(stand_)
    )
    monkeypatch.setattr(snap, "_in_view", lambda page_, locator: "yes")
    monkeypatch.setattr(snap, "_wait_new_frame", lambda page_, title: "frame")
    monkeypatch.setattr(snap, "_tool_image", lambda page_: None)
    monkeypatch.setattr(snap, "_ppc_text", lambda image: "1.0")
    stand = _fake_stand(first_lock_refused=refused, tool_image=None)

    snap._after_tool_focus_enlarged(MagicMock(), stand)

    assert len(went_on) == locks


def test_the_walks_lock_line_is_the_one_the_layer_says(
    snap, fake_core, fake_microscope
) -> None:
    # The walk presses again, and photographs the row, at these words: reworded in the layer
    # alone, it would wait 240 s for a line that never comes.
    from smc import drive

    fake_core.refuse_locks(1)

    result = drive.engage_autofocus(fake_microscope)

    assert not result.reached
    assert result.text == REFUSED_LINE
    assert result.text.startswith(snap.TOOL_LOCK_REFUSED_LINE)


def test_the_refused_lock_state_fails_when_the_page_never_says_the_line(
    snap, monkeypatch
) -> None:
    slow = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", slow.namespace())
    page = _RowPage(clock=slow, panes=[["strip", "another line"]])

    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_lock_refused(page, _fake_stand(first_lock_refused=True))

    assert "no warning line beginning 'autofocus did not lock'" in str(caught.value)


def test_the_stand_gets_first_lock_refused_from_the_stands_name(snap) -> None:
    # `Stand` is built at two places from the name of the stand served; a stand of the set has it.
    source = Path(snap.__file__).read_text(encoding="utf-8")
    assert (
        source.count("first_lock_refused=args.stand in FIRST_LOCK_REFUSED_STANDS") == 2
    )
    assert snap.Stand.__dataclass_fields__["first_lock_refused"].default is False


def test_the_rough_stands_first_lock_is_refused_once_which_is_why_the_walk_presses_twice(
    snap,
) -> None:
    # `FIRST_LOCK_REFUSED_STANDS` is a fact about the rough stand's catalogue (m1 §8 D12): the
    # entry is on in the profile the stand is served from. A stand whose first lock comes turns
    # this red, and the walk's second press is then a press too many.
    from smc.hardware.profile import Profile

    profile = Profile.load(snap.PROFILES_DIR / "demo-sample-rough.toml")
    assert profile.rough is not None
    assert "lock-refused-once" not in profile.rough.off
    assert "demo-sample-rough" in snap.FIRST_LOCK_REFUSED_STANDS


# --- the 40x's focus and the plate to find (#1156) -------------------------

#: The ten presses of *Z +1*, then the answer of the 40x's question.
FORTY_ORDER = [*["click:Z +1"] * 10, "click:In focus: go on"]


def _going_offline_page(snap: Any, clock: _Clock) -> _CardPage:
    return _CardPage(
        shown={snap.TOOL_FOCUSED},
        clock=clock,
        chip="Working",
        card=(FIELDS_TITLE, STILL, "12 s so far"),
        panes=[["strip", FIELDS_TITLE, STILL, "12 s so far"]],
    )


def test_the_40x_is_focused_by_ten_presses_of_z_before_it_is_answered(
    snap, monkeypatch
) -> None:
    # m1 §8 D23: the lock at the map objective ends `below_um` under the cells' plane and the
    # rough stand's 40x shows that plane over a few um only, so the walk focuses first, at both
    # places that answer the question: the going screen's state and the choice's fallback.
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    going = _going_offline_page(snap, clock)

    snap._act_tool_going_offline(going, _fake_stand(focuses_the_forty=True))

    assert going.order[: len(FORTY_ORDER)] == FORTY_ORDER
    assert going.waits[:10] == [snap.SETTLE_MS] * 10
    choice = _ChoicePage(
        snap,
        shown={snap.TOOL_FOCUSED, snap.TOOL_SAVE_LIST, snap.TOOL_CHOOSE_AGAIN},
        panes=[["strip", COUNTS_800, BAND_LINE_800, SHIFT_LINE]],
    )

    snap._act_tool_choice(choice, _fake_stand(focuses_the_forty=True))

    assert choice.order == FORTY_ORDER
    assert choice.waits[:10] == [snap.SETTLE_MS] * 10
    # The question already answered: no Z is pressed for it.
    answered = _ChoicePage(
        snap, panes=[["strip", COUNTS_800, BAND_LINE_800, SHIFT_LINE]]
    )
    snap._act_tool_choice(answered, _fake_stand(focuses_the_forty=True))
    assert answered.order == []


def test_no_z_is_pressed_before_the_40x_is_answered_on_a_stand_with_one_plane(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    going = _going_offline_page(snap, clock)

    snap._act_tool_going_offline(going, _fake_stand())

    assert going.order[:1] == [f"click:{snap.TOOL_FOCUSED}"]
    assert "click:Z +1" not in going.order
    choice = _ChoicePage(
        snap,
        shown={snap.TOOL_FOCUSED, snap.TOOL_SAVE_LIST, snap.TOOL_CHOOSE_AGAIN},
        panes=[["strip", COUNTS_800, BAND_LINE_800, SHIFT_LINE]],
    )
    snap._act_tool_choice(choice, _fake_stand())
    assert choice.order == [f"click:{snap.TOOL_FOCUSED}"]


def test_the_stands_that_focus_the_40x_are_those_whose_40x_field_is_shallow(
    snap,
) -> None:
    # A stand whose camera shows the 40x's plane over a few um only (the rough profile's
    # `[sample] depth_of_field_um`) needs the presses, and no other stand may get them: a 40x
    # pushed off a plane it had would read an empty field. The presses are one for each um the
    # lock ends under the plane (`below_um`).
    from smc.hardware.profile import Profile
    from smc.testing.rough_stand import rough_profile

    below = set()
    shallow = set()
    for name in snap.ALLOWED_STANDS:
        profile = rough_profile(Profile.load(snap.PROFILES_DIR / f"{name}.toml"))
        if profile.sample is None or profile.recipe is None:
            continue
        if profile.recipe.scan_objective in (profile.sample.depth_of_field_um or {}):
            shallow.add(name)
            law = profile.autofocus.offset_law[profile.recipe.map_objective]
            below.add(law.below_um)
    assert shallow == snap.FORTY_SHALLOW_STANDS
    assert below == {float(snap.FORTY_FOCUS_PRESSES)}
    assert snap.TOOL_Z_UP_1 == "Z +1"
    assert snap.Stand.__dataclass_fields__["focuses_the_forty"].default is False
    source = Path(snap.__file__).read_text(encoding="utf-8")
    assert source.count("focuses_the_forty=args.stand in FORTY_SHALLOW_STANDS") == 2


def test_the_stands_whose_plate_is_to_be_found_are_those_whose_xy_restarts(
    snap,
) -> None:
    # `find-plate` is asked, and the walk must answer it with the arrows, where the profile's
    # `[holder] xy_restarts_at_power_on` says the XY forgets where the plate is (timelapse §4.5).
    from smc.hardware.profile import Profile

    restart = set()
    for name in snap.ALLOWED_STANDS:
        profile = Profile.load(snap.PROFILES_DIR / f"{name}.toml")
        if profile.holder is not None and profile.holder.xy_restarts_at_power_on:
            restart.add(name)
    assert restart == snap.FINDS_PLATE_STANDS
    assert snap.Stand.__dataclass_fields__["finds_plate"].default is False
    source = Path(snap.__file__).read_text(encoding="utf-8")
    assert source.count("finds_plate=args.stand in FINDS_PLATE_STANDS") == 2


def test_the_plate_is_found_with_the_arrows_before_the_marks(snap, monkeypatch) -> None:
    # Timelapse §4.5 D62: *The plate is on: go on*, then the arrows are waited for, the longest
    # step chosen and pressed to B2, the question answered, and only then the focus question.
    page, stand = _marks_walk(snap, monkeypatch, finds_plate=True, holds_a_lock=False)

    def locator(selector: str) -> Any:
        found = MagicMock()
        found.select_option.side_effect = lambda label: page.order.append(
            f"select:{selector}={label}"
        )
        return found

    monkeypatch.setattr(page, "locator", locator)

    snap._act_tool_lapse_focus(page, stand)

    assert page.order == [
        "recipe",
        "click:Connect the stand",
        "wait:The plate is on: go on@240000",
        "select:Plate=96-well",
        "wells",
        "click:The plate is on: go on",
        "wait:Back@240000",
        "select:.smc-tool-arrow-step select=5000 µm",
        *["click:Left"] * 4,
        *["click:Back"] * 3,
        "click:The well is there: go on",
        "wait:In focus: go on@240000",
    ]
    # A rest after the step and one after each of the seven presses.
    assert page.waits.count(snap.TOOL_ARROW_REST_MS) == 7
    # A stand whose XY keeps its origin presses no arrow.
    page, stand = _marks_walk(snap, monkeypatch, holds_a_lock=False)
    snap._act_tool_lapse_focus(page, stand)
    assert "click:Left" not in page.order
    assert "click:The well is there: go on" not in page.order


def test_the_jogs_that_find_the_plate_end_within_2000_um_of_b2(snap) -> None:
    # The question takes the middle of B2 "to about 2 mm". The served stand opens at XY (0, 0),
    # and each press of an arrow moves the longest step along the way `[holder]` gives it.
    from smc.hardware.profile import Profile
    from smc.ui.tool import xy_arrows

    holder = Profile.load(snap.stand_profile("demo-zeiss-rough")).holder
    assert holder is not None
    ways = dict(xy_arrows(holder.right, holder.back))
    step_um = float(snap.TOOL_ARROW_STEP.split()[0])
    x_um = sum(ways[name][0] * n for name, n in snap.TOOL_ARROW_JOGS) * step_um
    y_um = sum(ways[name][1] * n for name, n in snap.TOOL_ARROW_JOGS) * step_um
    refs = {well: (x, y) for well, x, y in snap.DEMO_ZEISS_ROUGH_SAMPLE.refs}
    a1_x, a1_y = refs["A1"]
    # B2 is one pitch of the 24-well plate from A1 along each axis, rows toward +Y.
    b2 = (a1_x + 19000.0, a1_y + 19000.0)
    assert math.dist((x_um, y_um), b2) < 2000.0


def test_the_find_plate_labels_are_the_pages_own(snap) -> None:
    from smc.hardware.profile import Profile
    from smc.ui import tool, tool_page

    assert snap.TOOL_PLATE_SHOWN == tool.LABEL_PLATE_SHOWN
    assert snap.TOOL_ARROW_STEP_CLASS == tool_page.ARROW_STEP_NAME
    assert f"{max(tool_page.ARROW_STEPS_UM):g} µm" == snap.TOOL_ARROW_STEP
    holder = Profile.load(snap.stand_profile("demo-zeiss-rough")).holder
    assert holder is not None
    names = [name for name, _way in tool.xy_arrows(holder.right, holder.back)]
    assert {name for name, _n in snap.TOOL_ARROW_JOGS} <= set(names)
    profile = Profile.load(snap.stand_profile("demo-zeiss-rough"))
    assert profile.safety.max_jog_um >= max(tool_page.ARROW_STEPS_UM)


def test_the_tool_button_line_names_the_button_drawn_and_whether_it_is_enabled(
    snap,
) -> None:
    page = _ToolPage(shown={snap.TOOL_FOCUSED})
    assert snap._tool_button_line(page) == "In focus: go on (enabled)"
    page.disabled.add(snap.TOOL_FOCUSED)
    assert snap._tool_button_line(page) == "In focus: go on (disabled)"
    page.shown.clear()
    assert snap._tool_button_line(page) == "none"
    page.shown.add(snap.TOOL_TRY_AGAIN)
    assert snap._tool_button_line(page) == "Try again (enabled)"
    # A browser that refuses the read is a `?`, never a guess (and never an exception).
    page.get_by_role = MagicMock(side_effect=_FakeError("Target closed"))
    assert snap._tool_button_line(page) == "?"


def test_the_done_screens_own_button_is_read_and_said_not_to_be_the_recipes(
    snap,
) -> None:
    # #910: the dry run's end draws *Start a new plate* and no recipe button, and its summary
    # said `button: none` while the PNG showed it. The line names it, whether it can be
    # pressed, and that it is the done screen's own, so that it is not read as the recipe's.
    page = _ToolPage(shown={snap.TOOL_NEW_PLATE})
    assert snap._tool_button_line(page) == (
        "Start a new plate (enabled), the done screen's own button, not the recipe's"
    )
    page.disabled.add(snap.TOOL_NEW_PLATE)
    assert snap._tool_button_line(page) == (
        "Start a new plate (disabled), the done screen's own button, not the recipe's"
    )
    # The recipe's buttons say nothing of the kind: the note is for this one only.
    for label in snap.TOOL_BUTTON_LABELS[:-1]:
        assert "own button" not in snap._tool_button_line(_ToolPage(shown={label}))
    # The summary of the dry run's end is this line and the line of where the plate was
    # written, whole (m5 §33 D13: "not on the page" when the page draws none).
    assert snap.TOOL_AFTER_ACTIONS["tool-dry-end"](page, _fake_stand()) == [
        (
            "button",
            "Start a new plate (disabled), the done screen's own button, not the recipe's",
        ),
        ("written line", "not on the page"),
    ]
    written = _ToolPage(
        shown={snap.TOOL_NEW_PLATE},
        panes=[["strip", f"{snap.TOOL_WRITTEN_TO}/work/tool-dry/plate-folder-used"]],
    )
    assert snap.TOOL_AFTER_ACTIONS["tool-dry-end"](written, _fake_stand())[1] == (
        "written line",
        f"{snap.TOOL_WRITTEN_TO}/work/tool-dry/plate-folder-used",
    )


def test_the_mouse_rests_by_the_corner_of_the_pages_viewport_and_never_clicks(
    snap,
) -> None:
    page = _ToolPage()
    snap._mouse_away(page)
    page.viewport_size = {"width": 1280, "height": 620}
    snap._mouse_away(page)
    assert page.order == ["move:1270,790", "move:1270,610"]


def _parts_page() -> MagicMock:
    """A page whose locators say which selector, which one of its matches, and which filter they are."""
    page = MagicMock()

    def locator(selector: str) -> MagicMock:
        found = MagicMock()
        found.first = SimpleNamespace(selector=selector, which="first")
        found.last = SimpleNamespace(selector=selector, which="last")
        found.nth.side_effect = lambda index: SimpleNamespace(
            selector=selector, which=index
        )
        found.filter.side_effect = lambda has_text: SimpleNamespace(
            selector=selector, which="filter", has_text=has_text
        )
        return found

    page.locator.side_effect = locator
    page.get_by_role.side_effect = lambda role, name=None, exact=False: SimpleNamespace(
        role=role, name=name, exact=exact
    )
    return page


#: The focus screen's parts, in the order of the screen: the one *Whole plate* above the two
#: maps and the image's *Enlarge* are in the window too (#911), and the condenser's select and
#: button between them (m5 §31 D12, #745), under the header's state chip and the request card or
#: working panel that follows it (m5 §30.15 D98, D99).
FOCUS_PARTS = [
    "STOP",
    "state chip",
    "state panel",
    "In focus: go on",
    "Whole plate button",
    "condenser select",
    "Set condenser",
    "Enlarge",
    "whole plate",
    "zoom",
    "image",
    "Z +1",
    "Lock the autofocus",
]


#: The plate screen's parts when the folder row is in use, in the order of the screen: the row,
#: its button and its line above the plate's own button and the map (m5 §33 D13, #950).
FOLDER_PARTS = [
    "STOP",
    "folder row",
    "Use this folder",
    "folder line",
    "The plate is on: go on",
    "map",
]


def test_the_dry_run_states_name_the_parts_that_must_be_in_the_window_on_the_figures_drawn(
    snap,
) -> None:
    page = _parts_page()
    parts = {state: snap._tool_parts(page, state) for state in snap.TOOL_DRY_STATES}
    names = {state: [name for name, _ in found] for state, found in parts.items()}
    assert names == {
        "tool-closed": [
            "STOP",
            "state chip",
            "state panel",
            "Connect the stand",
            "map",
        ],
        "tool-closed-short": [
            "STOP",
            "state chip",
            "state panel",
            "Connect the stand",
            "map",
        ],
        # The recipe's select over the closed screen's button and map (timelapse D35).
        "tool-recipe": ["STOP", "recipe select", "Connect the stand", "map"],
        # The card of a stand that lacks something, which has no button (m5 §35 D6): its
        # headline, the select that still offers choosing, and the plate's map.
        "tool-lacks": [
            "STOP",
            "state chip",
            "state panel",
            "lacks headline",
            "recipe select",
            "map",
        ],
        "tool-wells": [
            "STOP",
            "state chip",
            "state panel",
            "The plate is on: go on",
            "map",
        ],
        # The folder row, its button and its line over the plate screen's own button and map
        # (m5 §33 D13): the row must not push the button or the map out of the window.
        "tool-folder-refused": FOLDER_PARTS,
        "tool-folder-used": FOLDER_PARTS,
        "tool-focus": FOCUS_PARTS,
        "tool-focus-short": FOCUS_PARTS,
        # The row, the button, the line a press makes and the left column's two maps: they must
        # lie in the stand's window together (m5 §31 D6, D12).
        "tool-focus-condenser": [
            "STOP",
            "state chip",
            "state panel",
            "condenser select",
            "Set condenser",
            "condenser line",
            "whole plate",
            "zoom",
        ],
        # The line of where the plate was written, whole, between the done line and the button.
        "tool-dry-end": ["STOP", "done line", "written line", "Start a new plate"],
    }
    # The page holds the plate screen's big map hidden on the focus screen: the figures that
    # count are the drawn ones, in the order of the screen (measured: four, three visible).
    by_name = {state: dict(found) for state, found in parts.items()}
    for state in ("tool-closed", "tool-closed-short", "tool-recipe", "tool-wells"):
        assert by_name[state]["map"].selector == ".bk-Figure:visible"
        assert by_name[state]["map"].which == "first"
    # The one button of each screen is the screen's own (a button of another screen is another page).
    assert [
        (state, by_name[state][label].name)
        for state, label in (
            ("tool-closed", "Connect the stand"),
            ("tool-closed-short", "Connect the stand"),
            ("tool-wells", "The plate is on: go on"),
            ("tool-focus", "In focus: go on"),
        )
    ] == [
        ("tool-closed", "Connect the stand"),
        ("tool-closed-short", "Connect the stand"),
        ("tool-wells", "The plate is on: go on"),
        ("tool-focus", "In focus: go on"),
    ]
    focus = by_name["tool-focus"]
    assert [
        (focus[name].selector, focus[name].which)
        for name in ("whole plate", "zoom", "image")
    ] == [
        (".bk-Figure:visible", 0),
        (".bk-Figure:visible", 1),
        (".bk-Figure:visible", 2),
    ]
    # Buttons by their role and exact name, so that *Whole plate* is never one of them.
    assert focus["Z +1"].name == "Z +1"
    assert focus["Z +1"].exact is True
    # The one *Whole plate* and *Enlarge* are the page's own buttons, found by their exact names.
    assert (focus["Whole plate button"].name, focus["Whole plate button"].exact) == (
        "Whole plate",
        True,
    )
    assert (focus["Enlarge"].name, focus["Enlarge"].exact) == ("Enlarge", True)
    # The short state reads the same parts: it is the same screen at the stand's height.
    assert [
        (n, getattr(f, "selector", None)) for n, f in parts["tool-focus-short"]
    ] == [(n, getattr(f, "selector", None)) for n, f in parts["tool-focus"]]
    done = by_name["tool-dry-end"]["done line"]
    assert (done.selector, done.which, done.has_text) == (
        "pre",
        "filter",
        snap.TOOL_DRY_END,
    )
    # The card's headline is the pane that *ends* with the lacks' words: the outcome line of a
    # refused press holds them too, with the first lack after, and is not the card (m5 §35 D6).
    headline = by_name["tool-lacks"]["lacks headline"]
    assert (headline.selector, headline.which) == ("pre", "filter")
    assert headline.has_text.search(
        "From the plate to the NIS list cannot run on this stand"
    )
    assert not headline.has_text.search(
        "From the plate to the NIS list cannot run on this stand: no autofocus that holds focus"
    )
    assert snap._is_lacks_headline(
        "From the plate to the NIS list cannot run on this stand"
    )
    assert not snap._is_lacks_headline(
        "From the plate to the NIS list cannot run on this stand: no autofocus that holds focus"
    )
    # The condenser's select is found by the page's class, its button by the page's words (and
    # exactly, so that no other button is it), and its line by what every outcome begins with.
    for state in ("tool-focus", "tool-focus-short", "tool-focus-condenser"):
        select = by_name[state]["condenser select"]
        assert (select.selector, select.which) == (
            f".{snap.TOOL_CONDENSER_CLASS}",
            "first",
        )
        button = by_name[state]["Set condenser"]
        assert (button.name, button.exact) == ("Set condenser", True)
    line = by_name["tool-focus-condenser"]["condenser line"]
    assert (line.selector, line.which) == ("pre", "filter")
    assert line.has_text.pattern == "^condenser\\ set:\\ "
    assert line.has_text.search("condenser set: condenser '2-Ph1'")
    # Not the strip's own condenser part, nor a text that only holds the words.
    assert not line.has_text.search("demo | Nikon 10X | condenser 1-OPEN | light ?")
    assert not line.has_text.search("the condenser set: x")


def test_the_scan_states_name_their_parts_as_before_the_dry_run_states(snap) -> None:
    page = _parts_page()
    enlarged = snap._tool_parts(page, "tool-focus-enlarged")
    assert [name for name, _ in enlarged] == [
        "STOP",
        "image",
        "Z +1",
        "Lock the autofocus",
    ]
    image = dict(enlarged)["image"]
    assert (image.selector, image.which) == (".bk-Figure", "last")
    going = snap._tool_parts(page, "tool-going-scan")
    # The going screen's two maps, its one *Whole plate* and the image's *Enlarge* are read at
    # the stand's height too (#911): the parts of the screen that went under the fold.
    assert [name for name, _ in going] == [
        "STOP",
        "state chip",
        "state panel",
        "Whole plate button",
        "Enlarge",
        "whole plate",
        "zoom",
        "image",
    ]
    # B3's question at the stand's height: the chip and the card over both buttons and the two
    # maps and the frame, with the Z row and the lock beside it (m5 §30.15 D107, D108).
    asked = snap._tool_parts(page, "tool-ask-plane")
    assert [name for name, _ in asked] == [
        "STOP",
        "state chip",
        "state panel",
        "In focus: go on",
        "Focus B2 again",
        "whole plate",
        "zoom",
        "image",
        "Z +1",
        "Lock the autofocus",
    ]
    by_name = dict(asked)
    assert by_name["state chip"].selector == f".{snap.TOOL_MODE_CHIP_CLASS}"
    # The panel counted is the one drawn: the page holds the others hidden (FM-174).
    assert by_name["state panel"].selector == f".{snap.TOOL_STATE_PANEL_CLASS}:visible"
    assert (by_name["Focus B2 again"].name, by_name["Focus B2 again"].exact) == (
        "Focus B2 again",
        True,
    )
    # The fields' going screen (the stand does not move) reads the panel and the three figures.
    offline = snap._tool_parts(page, "tool-going-offline")
    assert [name for name, _ in offline] == [
        "STOP",
        "state chip",
        "state panel",
        "whole plate",
        "zoom",
        "image",
    ]


def test_a_short_tool_state_shrinks_the_page_and_puts_the_runs_viewport_back_after_its_photograph(
    snap,
) -> None:
    page = _ToolPage(shown={snap.TOOL_CONNECT})
    assert snap._act_tool_closed(page, _fake_stand()) is None
    assert page.order == []
    snap._act_tool_closed_short(page, _fake_stand())
    assert page.order == ["viewport:1280x620"]
    readings = snap._after_tool_closed_short(page, _fake_stand())
    assert readings == [("button", "Connect the stand (enabled)")]
    assert page.order == ["viewport:1280x620", "viewport:1280x800"]


def test_the_focus_screen_at_620_is_the_same_screen_shrunk_and_the_runs_viewport_comes_back(
    snap,
) -> None:
    # m5 §30.9 D27 (#911): the stand's height is a photograph of the focus screen too, with the
    # Live that goes on, and the number of *Whole plate* buttons the screen draws is a fact.
    page = _ToolPage(shown={snap.TOOL_FOCUSED, snap.WHOLE_PLATE_LABEL})
    assert snap._act_tool_focus_short(page, _fake_stand()) is None
    assert page.order == ["viewport:1280x620"]
    readings = snap._after_tool_focus_short(page, _fake_stand())
    assert readings == [
        ("button", "In focus: go on (enabled)"),
        ("Whole plate buttons", "1"),
    ]
    assert page.order == ["viewport:1280x620", "viewport:1280x800"]


def test_a_screen_that_draws_no_whole_plate_or_two_says_the_count_not_a_guess(
    snap,
) -> None:
    assert snap._whole_plate_drawn(_ToolPage(shown={snap.TOOL_FOCUSED})) == "0"
    page = _ToolPage(shown={snap.WHOLE_PLATE_LABEL})
    assert snap._whole_plate_drawn(page) == "1"
    page.get_by_role = MagicMock(side_effect=_FakeError("closed"))  # type: ignore[method-assign]
    assert snap._whole_plate_drawn(page) == "?"
    # The tool's focus states, and only they, take the reading.
    assert snap.TOOL_AFTER_ACTIONS["tool-focus"] is snap._after_tool_focus
    assert snap.TOOL_AFTER_ACTIONS["tool-focus-short"] is snap._after_tool_focus_short


def _going_page(snap) -> tuple[_ToolPage, list[str]]:
    """A going screen with its scan note, one *Whole plate* and a STOP that records its click."""
    page = _ToolPage(
        shown={snap.WHOLE_PLATE_LABEL},
        panes=[["strip", "12 of 72: B3_0011 (0:20 so far)"]],
    )
    events: list[str] = []
    by_role = page.get_by_role

    def get_by_role(role: str, *, name: str, exact: bool = False) -> MagicMock:
        button = by_role(role, name=name, exact=exact)
        button.first.click.side_effect = lambda **kw: events.append(f"click:{name}")
        return button

    page.get_by_role = get_by_role  # type: ignore[method-assign]
    page.set_viewport_size = lambda size: events.append(f"viewport:{size['height']}")  # type: ignore[method-assign]
    return page, events


def test_the_going_scan_says_the_words_of_an_ended_screen_at_once_and_does_not_wait_240_s(
    snap, monkeypatch
) -> None:
    # #893: on `demo-zeiss` the recipe ends at the focus map (the lock is refused) and no scan
    # ever starts: the poll waited its whole bound, 240 s, before it said so. The ended screen's
    # words are the reason, as in the dry run's waits.
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(
        shown={snap.TOOL_TRY_AGAIN},
        clock=clock,
        panes=[
            [
                "strip",
                "This step did not finish.",
                "The focus map at Fluar 10x/0.50\nautofocus engage: AutofocusUnsupportedError",
            ]
        ],
        frame_title="The frames appear here as the stand takes them",
    )
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_going_scan(page, _fake_stand())
    words = str(caught.value)
    assert "ended on its ended screen while the page waited for the map's scan" in words
    assert "This step did not finish." in words
    assert (
        "The focus map at Fluar 10x/0.50 / autofocus engage: AutofocusUnsupportedError"
        in words
    )
    assert "240 s" not in words
    # The header's strip is the stand's line, not the recipe's words; the panes after it are
    # joined by ` | `, the lines of each by ` / `.
    assert "strip" not in words
    assert words.endswith(
        "map's scan: This step did not finish. | "
        "The focus map at Fluar 10x/0.50 / autofocus engage: AutofocusUnsupportedError"
    )
    assert page.waits == []
    assert clock.now == 0.0


def test_the_going_scan_still_waits_for_a_scan_that_has_not_started_yet(
    snap, monkeypatch
) -> None:
    # The ended screen is the only early exit: a page that draws neither a scan note nor *Try
    # again* is polled until the bound, which says what the note and the image held.
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(clock=clock, panes=[["strip", "waiting for the stage"]])
    with pytest.raises(snap.ChainFailedError, match="did not reach 10 fields"):
        snap._act_tool_going_scan(page, _fake_stand())
    assert clock.now == pytest.approx(snap.TOOL_SCAN_TIMEOUT_S, abs=1.0)


def test_the_going_scan_reads_its_note_and_title_from_the_poll_and_rests_before_it_reads_the_zoom(
    snap,
) -> None:
    # #911: the note and the zoom's reframing come from one tick of the server and the browser
    # applies the reframing after it has drawn the note: the ranges are read after a rest.
    order: list[str] = []
    page = SimpleNamespace()
    page.locator = lambda selector: SimpleNamespace(
        all_inner_texts=lambda: [
            "strip",
            "The map's scan",
            "12 of 72: B3_0011 (0:20 so far)",
        ]
    )

    def evaluate(script: str, arg: list[Any]) -> dict[str, Any]:
        if len(arg) == 1:
            order.append("evaluate:image")
            return {"title": "scan B3_0011: 512x512 uint16"}
        order.append("evaluate:zoom")
        return dict(MAP_PROBE)

    page.evaluate = evaluate
    page.wait_for_timeout = lambda ms: order.append(f"wait:{ms:g}")

    readings = snap._act_tool_going_scan(page, _fake_stand())

    assert order == [
        "evaluate:image",
        f"wait:{snap.TOOL_SHORT_SETTLE_MS:g}",
        "evaluate:zoom",
    ]
    assert readings[:2] == [
        ("note", "12 of 72: B3_0011 (0:20 so far)"),
        ("image title", "scan B3_0011: 512x512 uint16"),
    ]
    assert readings[2][0] == "zoom map ranges"
    assert readings[2][1].startswith("x -60000 to 60000")


def test_the_going_screen_is_read_at_620_while_the_scan_goes_then_the_viewport_and_stop_come_back(
    snap, monkeypatch
) -> None:
    # The scan lasts about seven seconds on the demo: two photographs of it cannot be taken, so
    # the screen at the stand's height is read, part by part, while it goes (#911).
    page, events = _going_page(snap)
    monkeypatch.setattr(
        snap,
        "_part_lines",
        lambda page, parts: [f"{name}: yes" for name, _ in parts],
    )

    readings = snap._after_tool_going_scan(page, _fake_stand())

    assert readings[:2] == [
        ("Whole plate buttons", "1"),
        ("at 1280 x 620 the note", "12 of 72: B3_0011 (0:20 so far)"),
    ]
    assert readings[2:] == [
        ("at 1280 x 620", f"{name}: yes")
        for name in (
            "STOP",
            "state chip",
            "state panel",
            "Whole plate button",
            "Enlarge",
            "whole plate",
            "zoom",
            "image",
        )
    ]
    # The reading is made at the short height; then the run's, then the STOP that ends the scan.
    assert events == ["viewport:620", "viewport:800", "click:STOP"]
    assert page.waits == [snap.TOOL_SHORT_SETTLE_MS, snap.SETTLE_MS]


def test_the_going_screens_stop_is_pressed_and_the_viewport_put_back_when_a_reading_fails(
    snap, monkeypatch
) -> None:
    page, events = _going_page(snap)

    def fails(page: Any, parts: Any) -> list:
        raise snap.ChainFailedError("the zoom was not found")

    monkeypatch.setattr(snap, "_part_lines", fails)

    with pytest.raises(snap.ChainFailedError, match="the zoom was not found"):
        snap._after_tool_going_scan(page, _fake_stand())

    assert events == ["viewport:620", "viewport:800", "click:STOP"]


def test_a_scan_that_ended_before_the_short_reading_says_so_in_the_going_screens_facts(
    snap, monkeypatch
) -> None:
    page, _ = _going_page(snap)
    page.script = [["strip"]]
    monkeypatch.setattr(snap, "_part_lines", lambda page, parts: [])
    readings = snap._after_tool_going_scan(page, _fake_stand())
    assert ("at 1280 x 620 the note", "none (the scan had ended)") in readings


# --- `tool-well-mosaic`: the well on the tool's right half (m5 §30.11 D49, #927) ---------------

WELL_TITLE = "B2: 36 of 36 fields; click a field to open its frame"
FIELD_TITLE = "B2_0007 at full resolution: 512 x 512 uint16; Back to the well returns"
NO_FIELD_TITLE = f"{WELL_TITLE}; no field under the click"


class _MosaicPage(_ToolPage):
    """The tool as ``tool-well-mosaic`` sees it: the radio's text by poll, the well select's options, and an image whose title a click and *Back to the well* change.

    ``titles`` are the image's title after each click on it, in order (the last stays); a click
    on a button of ``on_click`` does what the test says. ``taps`` are the clicks on the image;
    the STOP's click is in ``order`` like the others.
    """

    def __init__(
        self,
        snap: Any,
        *,
        views: tuple[str, ...] = ("Frames", "Frames", "Well"),
        options: tuple[str, ...] = ("B3", "B2 (imaging)"),
        titles: tuple[str, ...] = (),
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.snap = snap
        self.views = list(views)
        self.options = list(options)
        self.titles = list(titles)
        self.title = WELL_TITLE
        self.view_reads = 0
        self.taps = 0
        self.image_found = True
        #: The figure's ranges (x0, x1, y0, y1) and the picture's extent (dw, dh), in µm.
        self.ranges = (-326.0, 6854.0, -326.0, 6854.0)
        self.extent = (6528.0, 6528.0)
        self.mouse = SimpleNamespace(
            move=lambda x, y: self.order.append(f"move:{x:g},{y:g}"), click=self._tap
        )

    def _tap(self, x: float, y: float) -> None:
        self.order.append(f"tap:{x:g},{y:g}")
        if self.titles:
            self.title = self.titles[min(self.taps, len(self.titles) - 1)]
        self.taps += 1

    def get_by_role(self, role: str, *, name: str, exact: bool = False) -> MagicMock:
        button = super().get_by_role(role, name=name, exact=exact)
        button.first.click.side_effect = lambda **kw: self._click(name)
        return button

    def locator(self, selector: str) -> MagicMock:
        if selector == f".{self.snap.TOOL_RIGHT_VIEW_CLASS} button.bk-active":
            found = MagicMock()

            def text() -> str:
                shown = self.views[min(self.view_reads, len(self.views) - 1)]
                self.view_reads += 1
                return f" {shown} "

            found.count.side_effect = lambda: 1 if self.views else 0
            found.first.inner_text.side_effect = text
            return found
        if selector == f".{self.snap.TOOL_MOSAIC_WELL_CLASS} option":
            found = MagicMock()
            found.all_inner_texts.return_value = list(self.options)
            return found
        return super().locator(selector)

    def evaluate(self, script: str, arg: list[Any]) -> dict[str, Any]:
        if arg == [self.snap.IMAGE_FIGURE_NAME]:
            if not self.image_found:
                return {}
            return {
                "title": self.title,
                "left": 640.0,
                "top": 100.0,
                "width": 600.0,
                "height": 400.0,
                "sent_width": 2000,
                "x0": self.ranges[0],
                "x1": self.ranges[1],
                "y0": self.ranges[2],
                "y1": self.ranges[3],
                "dw": self.extent[0],
                "dh": self.extent[1],
            }
        return super().evaluate(script, arg)


@pytest.mark.parametrize(
    ("views", "polls"),
    [
        # The radio reads *Frames* twice: the poll rests twice, then the picture's rest.
        (("Frames", "Frames", "Well"), 2),
        # The radio reads *Well* at the second look.
        (("Frames", "Well"), 1),
        # At the first look: no rest of the poll, the picture's alone.
        (("Well",), 0),
    ],
)
def test_the_well_mosaic_state_resumes_tries_again_and_polls_for_the_well_on_the_radio(
    snap, monkeypatch, views: tuple[str, ...], polls: int
) -> None:
    # The STOP that ended `tool-going-scan` halted the stand: *Try again* is refused until *Resume*
    # (SCAN_HALTED). The scan then ends done, the page switches its right half to the well and
    # asks the focus at the scan objective (version 9's `focus-scan`, #988): the state waits for
    # *In focus: go on* and the radio (FM-162), and the picture is read after a rest.
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _MosaicPage(
        snap,
        views=views,
        shown={snap.TOOL_RESUME, snap.TOOL_TRY_AGAIN, snap.TOOL_FOCUSED},
        clock=clock,
    )
    page.on_click = {
        snap.TOOL_RESUME: lambda: page.shown.discard(snap.TOOL_RESUME),
        snap.TOOL_TRY_AGAIN: lambda: page.shown.discard(snap.TOOL_TRY_AGAIN),
    }

    readings = snap._act_tool_well_mosaic(page, _fake_stand())

    bound = snap.TOOL_SCAN_TIMEOUT_S * 1000
    assert page.order == [
        "click:Resume",
        f"wait:Resume@{bound}",
        "click:Try again",
        f"wait:Try again@{bound}",
    ]
    assert page.waits == [500] * polls + [snap.TOOL_SHORT_SETTLE_MS]
    assert readings == [
        ("right view", "Well"),
        ("well select", "B3, B2 (imaging)"),
        ("image title", WELL_TITLE),
        ("picture sent", "2000 px wide"),
        ("picture in view", "yes (x -326 to 6854 of 6528, y -326 to 6854 of 6528)"),
    ]


def test_the_well_mosaic_state_says_so_when_the_zoom_of_the_frames_is_still_on_the_well(
    snap, monkeypatch
) -> None:
    # What the first run of the state photographed (#927): the 10x frames' wheel zoom (x 179 to
    # 350) over a picture 6528 um wide, the figure showing its top left corner.
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _MosaicPage(snap, clock=clock, shown={snap.TOOL_FOCUSED})
    page.ranges = (179.5, 349.6, 35.0, 205.0)

    readings = snap._act_tool_well_mosaic(page, _fake_stand())

    assert readings[-1] == (
        "picture in view",
        "NO (x 180 to 350 of 6528, y 35 to 205 of 6528)",
    )


@pytest.mark.parametrize(
    ("found", "expected"),
    [
        # The picture whole, the figure padded on both axes.
        (
            {"x0": -10, "x1": 110, "y0": -10, "y1": 60, "dw": 100, "dh": 50},
            "yes (x -10 to 110 of 100, y -10 to 60 of 50)",
        ),
        # The y range is flipped by the figure (row 0 on top): the ends are read as a span.
        (
            {"x0": 0, "x1": 100, "y0": 50, "y1": 0, "dw": 100, "dh": 50},
            "yes (x 0 to 100 of 100, y 0 to 50 of 50)",
        ),
        # A zoom into the picture: part of it only.
        (
            {"x0": 20, "x1": 60, "y0": 10, "y1": 30, "dw": 100, "dh": 50},
            "NO (x 20 to 60 of 100, y 10 to 30 of 50)",
        ),
        # One axis out is enough.
        (
            {"x0": 0, "x1": 100, "y0": 0, "y1": 25, "dw": 100, "dh": 50},
            "NO (x 0 to 100 of 100, y 0 to 25 of 50)",
        ),
        # A part the browser did not give is not guessed.
        ({"x0": 0, "x1": 100, "y0": 0, "y1": 50, "dw": 100}, "?"),
        ({}, "?"),
    ],
)
def test_the_picture_is_in_view_only_when_both_ranges_hold_it_whole(
    snap, found: dict[str, float], expected: str
) -> None:
    assert snap.picture_in_view(found) == expected


def test_the_well_mosaic_state_says_the_words_of_the_ended_screen_when_the_resumed_scan_fails(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _MosaicPage(
        snap,
        shown={snap.TOOL_TRY_AGAIN},
        clock=clock,
        panes=[["strip", "This step did not finish.", "scan: StopRequested"]],
    )

    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_well_mosaic(page, _fake_stand())

    assert str(caught.value).endswith(
        "while the page waited for the resumed map scan's well: "
        "This step did not finish. | scan: StopRequested"
    )
    assert "240 s" not in str(caught.value)
    assert page.waits == []


def test_the_well_mosaic_state_that_never_sees_the_well_says_what_the_radio_held(
    snap, monkeypatch
) -> None:
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _MosaicPage(snap, views=("Frames",), clock=clock)

    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_well_mosaic(page, _fake_stand())

    assert str(caught.value) == (
        f"the well did not appear on the right half within {snap.TOOL_SCAN_TIMEOUT_S} s "
        "(the radio reads 'Frames', 'In focus: go on' is not drawn)"
    )
    assert clock.now == pytest.approx(snap.TOOL_SCAN_TIMEOUT_S, abs=1.0)


def test_the_well_mosaic_state_waits_for_the_focus_button_when_the_radio_already_reads_the_well(
    snap, monkeypatch
) -> None:
    # The recipe switches the right half to the well, then turns to the scan objective and
    # asks its focus (#988): a reading taken at the radio alone would photograph the turn.
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _MosaicPage(snap, views=("Well",), clock=clock)
    page.on_wait = lambda count: (
        page.shown.add(snap.TOOL_FOCUSED) if count == 2 else None
    )

    readings = snap._act_tool_well_mosaic(page, _fake_stand())

    assert page.waits == [500, 500, snap.TOOL_SHORT_SETTLE_MS]
    assert readings[0] == ("right view", "Well")


def test_the_well_mosaic_state_that_sees_the_focus_button_with_no_well_says_so(
    snap, monkeypatch
) -> None:
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _MosaicPage(snap, views=("Frames",), shown={snap.TOOL_FOCUSED}, clock=clock)

    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_well_mosaic(page, _fake_stand())

    assert str(caught.value).endswith(
        "(the radio reads 'Frames', 'In focus: go on' is drawn)"
    )


def test_the_well_mosaic_after_action_clicks_the_picture_until_a_field_opens_then_presses_back_and_leaves_the_stop_to_the_drive(
    snap,
) -> None:
    page = _MosaicPage(
        snap,
        titles=(NO_FIELD_TITLE, FIELD_TITLE),
        shown={snap.TOOL_MOSAIC_BACK},
    )
    page.on_click = {snap.TOOL_MOSAIC_BACK: lambda: setattr(page, "title", WELL_TITLE)}

    readings = snap._after_tool_well_mosaic(page, _fake_stand())

    # The middle of the image's canvas (640 + 600 / 2, 100 + 400 / 2), then a tenth of its width
    # to the right, a settle after each (two quick clicks are a double tap).
    assert page.order == [
        "tap:940,300",
        "tap:1000,300",
        "click:Back to the well",
        f"wait-frame@{snap.TOOL_SCAN_TIMEOUT_S * 1000}",
    ]
    assert readings == [
        ("click 2 opened", FIELD_TITLE),
        (
            "the field's frame in view",
            "yes (x -326 to 6854 of 6528, y -326 to 6854 of 6528)",
        ),
        ("after Back to the well", WELL_TITLE),
        (
            "the well in view after Back to the well",
            "yes (x -326 to 6854 of 6528, y -326 to 6854 of 6528)",
        ),
    ]
    # A settle after each click and a short one before each of the two readings of the ranges
    # (the browser applies a reframing after it has drawn the title). No STOP: the recipe goes
    # on to the choice, which the next state photographs.
    assert "click:STOP" not in page.order
    assert page.waits == [
        snap.SETTLE_MS,
        snap.SETTLE_MS,
        snap.TOOL_SHORT_SETTLE_MS,
        snap.TOOL_SHORT_SETTLE_MS,
    ]


def test_a_well_picture_with_no_field_under_any_click_is_said_and_back_is_not_pressed(
    snap,
) -> None:
    page = _MosaicPage(snap, titles=(NO_FIELD_TITLE,))

    readings = snap._after_tool_well_mosaic(page, _fake_stand())

    assert page.taps == len(snap.TOOL_TAP_OFFSETS) == 9
    assert readings == [
        (
            "no field opened by 9 clicks",
            f"the last title was {NO_FIELD_TITLE!r}",
        )
    ]
    assert "click:Back to the well" not in page.order
    # The recipe goes on to the choice: the state does not stop it (the drive does, last).
    assert "click:STOP" not in page.order


def test_the_well_mosaic_after_action_says_so_when_the_image_is_not_found(
    snap,
) -> None:
    page = _MosaicPage(snap)
    page.image_found = False

    with pytest.raises(
        snap.ChainFailedError, match="image was not found through BokehJS"
    ):
        snap._after_tool_well_mosaic(page, _fake_stand())

    assert page.order == []


def test_the_well_mosaic_state_is_read_by_its_parts_and_its_names_are_the_pages_own(
    snap,
) -> None:
    from smc.ui import tool_page

    parts = snap._tool_parts(_ToolPage(), "tool-well-mosaic")
    assert [name for name, _ in parts] == [
        "STOP",
        "Frames / Well",
        "well select",
        "whole plate",
        "zoom",
        "image",
    ]
    assert snap.TOOL_RIGHT_VIEW_CLASS == tool_page.RIGHT_VIEW_NAME
    assert snap.TOOL_MOSAIC_WELL_CLASS == tool_page.MOSAIC_WELL_NAME
    assert snap.TOOL_MOSAIC_BACK == tool_page.MOSAIC_BACK_LABEL
    assert snap.TOOL_WELL_VIEW == tool_page.WELL_VIEW
    assert snap.TOOL_NO_FIELD_PART == tool_page.MOSAIC_NO_FIELD
    # The click's answers: a field's frame whole says so, and the page's words have the part.
    assert snap.TOOL_FIELD_TITLE_PART in tool_page.MOSAIC_FIELD_TITLE
    assert (
        tool_page.MOSAIC_FIELD_TITLE.format(
            name="B2_0007", width=512, height=512, dtype="uint16"
        )
        == FIELD_TITLE
    )
    # The header's button that clears the halt: the page writes its label inline (no constant).
    source = Path(tool_page.__file__).read_text(encoding="utf-8")
    assert snap.TOOL_RESUME == "Resume"
    assert re.search(
        rf'resume_button = pn\.widgets\.Button\(label="{snap.TOOL_RESUME}"', source
    )


def _recipe_page(snap: Any) -> tuple[_ToolPage, list[str]]:
    """A tool page whose recipe select shows the last label chosen in it (``?`` before any), and the labels chosen."""
    page = _ToolPage()
    chosen = ["?"]
    labels: list[str] = []

    def choose(label: str) -> None:
        chosen[0] = label
        labels.append(label)

    select = MagicMock()
    select.select_option.side_effect = choose
    select.evaluate.side_effect = lambda script: chosen[0]
    real = page.locator
    page.locator = lambda selector: (  # type: ignore[method-assign]
        select if selector == f".{snap.TOOL_RECIPE_CLASS} select" else real(selector)
    )
    return page, labels


def test_the_recipe_is_chosen_in_the_select_and_read_back_after_a_rest_for_the_server(
    snap,
) -> None:
    # The select lives in a shadow root: `document.querySelector` finds nothing there, so the
    # wait is not a `wait_for_function` on the document (the first run of #861 timed out on
    # that), and the read after the rest says what the server holds, since a choice it refuses
    # puts the select back.
    page, labels = _recipe_page(snap)
    snap._choose_the_recipe(page, snap.TOOL_RECIPE_LAPSE)
    assert labels == [snap.TOOL_RECIPE_LAPSE]
    assert page.waits == [snap.SETTLE_MS]
    assert snap._recipe_shown(page) == snap.TOOL_RECIPE_LAPSE


def test_a_recipe_choice_the_select_does_not_keep_is_a_failure_with_both_names(
    snap,
) -> None:
    page = _ToolPage()
    select = MagicMock()
    select.evaluate.return_value = snap.TOOL_RECIPE_NIS
    page.locator = lambda selector: select  # type: ignore[method-assign]
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._choose_the_recipe(page, snap.TOOL_RECIPE_LAPSE)
    assert snap.TOOL_RECIPE_NIS in str(raised.value)
    assert snap.TOOL_RECIPE_LAPSE in str(raised.value)


def test_the_recipe_state_chooses_the_time_lapse_and_gives_the_first_recipe_back_after_its_photograph(
    snap,
) -> None:
    page, labels = _recipe_page(snap)
    page.shown.add(snap.TOOL_CONNECT)
    snap._act_tool_recipe(page, _fake_stand())
    assert labels == [snap.TOOL_RECIPE_LAPSE]
    readings = snap._after_tool_recipe(page, _fake_stand())
    assert dict(readings)["recipe shown"] == snap.TOOL_RECIPE_LAPSE
    assert labels == [snap.TOOL_RECIPE_LAPSE, snap.TOOL_RECIPE_NIS]


def test_the_marks_state_is_read_by_the_button_the_well_select_the_plate_and_the_picture(
    snap,
) -> None:
    # The time-lapse recipe's marks screen (timelapse D27, D28): the page's own button and the
    # well select of the mosaic over the whole plate and the picture the clicks land on.
    parts = snap._tool_parts(_parts_page(), "tool-marks")
    assert [name for name, _ in parts] == [
        "STOP",
        snap.TOOL_MARKED,
        "well select",
        "whole plate",
        "picture",
        "first card",
    ]
    found = dict(parts)
    assert found[snap.TOOL_MARKED].name == snap.TOOL_MARKED
    assert found["first card"].selector == ".smc-tool-sheet .smc-card"
    assert found["first card"].which == "first"
    assert found["well select"].which == "first"
    assert found["well select"].selector == f".{snap.TOOL_MOSAIC_WELL_CLASS}"
    # The whole plate is the first drawn figure and the picture the last one.
    assert (found["whole plate"].selector, found["whole plate"].which) == (
        ".bk-Figure:visible",
        0,
    )
    assert (found["picture"].selector, found["picture"].which) == (
        ".bk-Figure:visible",
        "last",
    )


# --- `tool-marks` on a stand that holds no lock and `tool-mark-driven` (timelapse §4.3 D44, #1067) ---

#: Where BokehJS says the mosaic's picture is (the page's pixels): the middle is at 300, 200.
MARKS_PICTURE = {"left": 100.0, "top": 50.0, "width": 400.0, "height": 300.0}


def _marks_walk(
    snap: Any, monkeypatch: pytest.MonkeyPatch, **stand_kw: Any
) -> tuple[_ToolPage, Any]:
    """``_act_tool_marks`` on a fake page whose long waits and clicks on the mosaic are entries of ``order``: the lock's wait, the plane's confirmation, the marks wait and each mark."""
    page = _ToolPage()
    stand = _fake_stand(**stand_kw)

    def recorder(name: str) -> Any:
        return lambda *args, **kwargs: page.order.append(name)

    def mark(page_: Any, well: str, taps: Any = None) -> str:
        page.order.append(f"mark:{well}")
        if taps is not None:
            taps[well] = (0.1, 0.0)
        return f"{well}: {well}_1"

    monkeypatch.setattr(snap, "_choose_the_recipe", recorder("recipe"))
    monkeypatch.setattr(snap, "_tool_tap_wells", recorder("wells"))
    monkeypatch.setattr(snap, "_wait_for_the_lock", recorder("lock waited"))
    monkeypatch.setattr(snap, "_confirm_the_plane", recorder("plane confirmed"))
    monkeypatch.setattr(snap, "_wait_for_the_marks", recorder("marks waited"))

    def scanned(page_: Any) -> list[tuple[str, str]]:
        page.order.append("scan waited")
        return [("note", "3 of 72: B2_0002")]

    monkeypatch.setattr(snap, "_wait_for_the_scan", scanned)
    monkeypatch.setattr(snap, "_mark_a_well", mark)

    def proposals(page_: Any) -> int:
        page.order.append("proposals waited")
        return 6

    monkeypatch.setattr(snap, "_wait_for_the_proposals", proposals)
    monkeypatch.setattr(snap, "_ticked_line", lambda page_: "0 of 6 ticked")
    return page, stand


def test_the_marks_walk_where_the_autofocus_holds_focus_locks_it_and_confirms_the_second_wells_plane(
    snap, monkeypatch
) -> None:
    page, stand = _marks_walk(snap, monkeypatch)
    snap._act_tool_lapse_focus(page, stand)
    going = snap._act_tool_lapse_going(page, stand)
    readings = snap._act_tool_marks(page, stand)
    assert page.order == [
        "recipe",
        "click:Connect the stand",
        "wait:The plate is on: go on@240000",
        "select:Plate=96-well",
        "wells",
        "click:The plate is on: go on",
        "wait:In focus: go on@240000",
        "click:Lock the autofocus",
        "lock waited",
        "click:In focus: go on",
        "plane confirmed",
        "scan waited",
        "marks waited",
        "mark:B2",
        "mark:B3",
    ]
    assert going == [("note", "3 of 72: B2_0002")]
    assert readings == [("marks of B2", "B2: B2_1"), ("marks of B3", "B3: B3_1")]
    assert stand.mark_taps == {"B2": (0.1, 0.0), "B3": (0.1, 0.0)}


def test_the_marks_walk_on_a_stand_that_holds_no_lock_presses_none_and_answers_the_focus_question_once(
    snap, monkeypatch
) -> None:
    # Timelapse §4.3 D44: the focus is the operator's, by eye, so the question has no *Lock the
    # autofocus* beside it and no second plane follows: a press of the lock would be refused,
    # and the wait for a plane that is never asked would run to its bound.
    page, stand = _marks_walk(snap, monkeypatch, holds_a_lock=False)
    snap._act_tool_lapse_focus(page, stand)
    snap._act_tool_lapse_going(page, stand)
    readings = snap._act_tool_marks(page, stand)
    assert page.order == [
        "recipe",
        "click:Connect the stand",
        "wait:The plate is on: go on@240000",
        "select:Plate=96-well",
        "wells",
        "click:The plate is on: go on",
        "wait:In focus: go on@240000",
        "click:In focus: go on",
        "scan waited",
        "marks waited",
        "proposals waited",
    ]
    # Timelapse §4.4 D54, #1068: where the wells hold embryos the recipe proposes them, so the
    # walk waits for the sheet and clicks nothing (a click on a circle would remove it).
    assert readings == [
        ("proposals (cards in the sheet)", "6"),
        ("line over the sheet", "0 of 6 ticked"),
    ]
    assert stand.mark_taps == {}


def test_a_mark_keeps_the_click_that_placed_it_so_that_the_drive_state_clicks_the_same_point(
    snap, monkeypatch
) -> None:
    # A field is not under every point (the map's coverage), so the click is the first of
    # `TOOL_TAP_OFFSETS` that places a mark; the offset is kept per well, and a call with no
    # dictionary to keep it in is as before.
    monkeypatch.setattr(snap, "_tool_image", lambda page: dict(MARKS_PICTURE))
    page = _ToolPage(
        panes=[["strip"], ["strip"], ["B2_1 marked at (4210, 0) µm, Z 1.0 µm"]]
    )
    taps: dict[str, tuple[float, float]] = {}
    line = snap._mark_a_well(page, "B2", taps)
    assert line == "B2_1 marked at (4210, 0) µm, Z 1.0 µm"
    assert taps == {"B2": snap.TOOL_TAP_OFFSETS[2]} == {"B2": (-0.1, 0.0)}
    assert [entry for entry in page.order if entry.startswith("tap:")] == [
        "tap:300,200",
        "tap:340,200",
        "tap:260,200",
    ]
    again = _ToolPage(panes=[["B2_1 marked at (1, 2) µm, Z 3.0 µm"]])
    assert snap._mark_a_well(again, "B2") == "B2_1 marked at (1, 2) µm, Z 3.0 µm"


def test_the_stands_do_not_share_their_kept_clicks(snap) -> None:
    first = snap.Stand("py", Path("/p.toml"), Path("/w/run.json"), Path("/c.log"), {})
    second = snap.Stand("py", Path("/p.toml"), Path("/w/run.json"), Path("/c.log"), {})
    first.mark_taps["B2"] = (0.1, 0.0)
    assert second.mark_taps == {}


def _drive_page(
    snap: Any,
    monkeypatch: pytest.MonkeyPatch,
    panes: list[list[str]],
    armed: list[bool],
    clock: _Clock | None = None,
) -> _ToolPage:
    """A marks screen whose lines come by poll (``panes``, after the line of the ``Escape`` that leaves the review) and whose *Drive* toggle reads ``armed`` in turn: after the press, at each poll of the wait, after the wait."""
    monkeypatch.setattr(snap, "_tool_image", lambda page: dict(MARKS_PICTURE))
    reads = iter(armed)
    monkeypatch.setattr(snap, "_drive_armed", lambda page: next(reads))
    if clock is not None:
        monkeypatch.setattr(snap, "time", clock.namespace())
    return _ToolPage(panes=[[snap.TOOL_FIRST_STEP], *panes], clock=clock)


def test_the_drive_state_arms_drive_clicks_the_mark_it_placed_and_reads_the_drive_to_its_end(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    page = _drive_page(
        snap,
        monkeypatch,
        [["Going to B2_1"], ["B2_1: 1 of 2, to image"]],
        [True, False, False],
        clock,
    )
    stand = _fake_stand(mark_taps={"B2": (0.1, 0.0), "B3": (-0.1, 0.0)})
    page.on_wait = lambda n: page.order.append(f"rest:{page.waits[-1]:g}")
    readings = snap._act_tool_mark_driven(page, stand)
    # The press arms Drive, a rest of the server's (the page says nothing when Drive is armed, and
    # a click that gets there first marks or unmarks as with Drive off: measured, `B2_1 removed`)
    # and the click is where the mark of the first well was placed: 0.1 of the picture's width
    # right of its middle, not the second well's. Then one poll's rest between the two it takes.
    assert page.order == [
        "key:Escape",
        f"rest:{snap.TOOL_SHORT_SETTLE_MS:g}",
        f"click:{snap.TOOL_DRIVE}",
        f"rest:{snap.SETTLE_MS:g}",
        "tap:340,200",
        "rest:500",
        f"rest:{snap.TOOL_SHORT_SETTLE_MS:g}",
    ]
    assert readings == [
        ("Drive after the press", "armed"),
        ("Drive after the click", "disarmed"),
        ("line after the click on B2's mark", "B2_1: 1 of 2, to image"),
    ]
    # One poll saw the line of Escape, one the drive going, the next its end: the wait polls, it
    # never rests a fixed time.
    assert page.polls == 3
    assert snap._after_tool_mark_driven(page, stand)[1][0] == "right view"


def test_the_drive_wait_goes_on_while_drive_still_reads_armed_beside_the_line_that_says_it_ended(
    snap, monkeypatch
) -> None:
    # The server disarms Drive at the click and says the outcome at a later tick, but the
    # browser's `bk-active` can lag: a state that took the line alone would record `armed`
    # beside a drive that is done and photograph a toggle still lit (found by the review of
    # #1067: the mutant that dropped the second condition passed every test).
    clock = _Clock()
    done = "B2_1: 1 of 2, to image"
    page = _drive_page(
        snap,
        monkeypatch,
        [[done], [done]],
        # After the press; at the first poll (the line is there, Drive still reads on); at the
        # second (off); after the wait.
        [True, True, False, False],
        clock,
    )
    readings = snap._act_tool_mark_driven(
        page, _fake_stand(mark_taps={"B2": (0.0, 0.0)})
    )
    assert page.polls == 3
    assert dict(readings)["Drive after the click"] == "disarmed"


def test_the_drive_state_without_a_kept_click_clicks_the_first_circle_the_mosaic_draws(
    snap, monkeypatch
) -> None:
    # Timelapse §4.4 D54: on `demo-zeiss` the proposals are not a click's, so the state clicks
    # where BokehJS draws the first circle: 0.2 of the picture's width right of its middle and
    # 0.1 of its height above it.
    clock = _Clock()
    page = _drive_page(
        snap,
        monkeypatch,
        [["Going to B2_1"], ["B2_1: 1 of 2, to image"]],
        [True, False, False],
        clock,
    )
    monkeypatch.setattr(snap, "_first_spot_offset", lambda page_: (0.2, -0.1))

    snap._act_tool_mark_driven(page, _fake_stand())

    assert "tap:380,170" in page.order


def test_the_drive_state_with_no_kept_click_and_no_circle_fails_at_once_and_says_so(
    snap, monkeypatch
) -> None:
    page = _drive_page(snap, monkeypatch, [["strip"]], [])
    page.evaluate = lambda script, args=None: {"spots": []}
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._act_tool_mark_driven(page, _fake_stand())
    assert "draws no circle to drive to" in str(raised.value)
    assert not any(entry.startswith(("click:", "tap:")) for entry in page.order)


def test_a_click_that_missed_every_mark_fails_the_drive_state_at_once_not_after_the_bound(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    page = _drive_page(snap, monkeypatch, [[snap.TOOL_DRIVE_ON]], [True, False], clock)
    stand = _fake_stand(mark_taps={"B2": (0.0, 0.0)})
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._act_tool_mark_driven(page, stand)
    assert "did not land on a mark" in str(raised.value)
    # Only the settle before the press and the server's rest after it passed: the wait never rested.
    assert clock.now == (snap.TOOL_SHORT_SETTLE_MS + snap.SETTLE_MS) / 1000.0


def test_a_click_that_reached_the_server_before_drive_removed_a_mark_and_fails_the_state_at_once(
    snap, monkeypatch
) -> None:
    # Measured on the first ui-check of #1067 on `demo-zeiss`: the click was made at once after
    # the press, the page unmarked B2_1 as with Drive off, and the state waited out the whole bound
    # for a drive that never started.
    clock = _Clock()
    page = _drive_page(snap, monkeypatch, [["B2_1 removed"]], [True, False], clock)
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._act_tool_mark_driven(page, _fake_stand(mark_taps={"B2": (0.0, 0.0)}))
    assert "removed a mark instead of driving to it (B2_1 removed)" in str(raised.value)
    assert clock.now == (snap.TOOL_SHORT_SETTLE_MS + snap.SETTLE_MS) / 1000.0


def test_a_drive_that_ended_stopped_or_failed_is_a_failure_said_with_the_pages_words(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    words = "B2_1 was not reached: Z is above its soft limit"
    page = _drive_page(snap, monkeypatch, [[words]], [True, False], clock)
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._act_tool_mark_driven(page, _fake_stand(mark_taps={"B2": (0.0, 0.0)}))
    assert words in str(raised.value)


def test_a_drive_that_never_ends_fails_at_the_bound_and_says_whether_it_started(
    snap, monkeypatch
) -> None:
    for panes, said in (
        (["strip"], "it never started"),
        (["Going to B2_1"], "it started"),
    ):
        clock = _Clock(limit=2000)
        # Armed once after the press, then still armed at every poll: the wait runs to its bound.
        page = _drive_page(snap, monkeypatch, [panes], [True] + [True] * 1000, clock)
        with pytest.raises(snap.ChainFailedError) as raised:
            snap._act_tool_mark_driven(page, _fake_stand(mark_taps={"B2": (0.0, 0.0)}))
        text = str(raised.value)
        assert f"within {snap.TOOL_SCAN_TIMEOUT_S} s" in text
        assert said in text
        assert panes[0] in text
        assert clock.now >= snap.TOOL_SCAN_TIMEOUT_S


def test_the_drive_state_is_read_by_the_toggle_the_well_select_the_plate_and_the_picture(
    snap,
) -> None:
    parts = snap._tool_parts(_parts_page(), "tool-mark-driven")
    assert [name for name, _ in parts] == [
        "STOP",
        snap.TOOL_DRIVE,
        "well select",
        "whole plate",
        "picture",
    ]
    found = dict(parts)
    assert found[snap.TOOL_DRIVE].name == snap.TOOL_DRIVE
    assert found["well select"].selector == f".{snap.TOOL_MOSAIC_WELL_CLASS}"
    assert (found["picture"].selector, found["picture"].which) == (
        ".bk-Figure:visible",
        "last",
    )


def test_the_drive_names_are_the_pages_own(snap) -> None:
    # The script imports nothing of smc at import: its copies of the marks screen's words are
    # pinned to the page's here, so that a rewording turns this red, not the walk after it.
    from smc.ui import tool_page

    assert snap.TOOL_DRIVE == tool_page.DRIVE_LABEL
    assert snap.TOOL_DRIVE_ON == tool_page.DRIVE_ON
    assert tool_page.GOING_TO_MARK.format(name="B2_1").startswith(
        snap.TOOL_GOING_TO_MARK
    )
    # The line of a click on a mark with Drive off is the session's (``remove_mark``): the page
    # draws it as the marks line, and a drive that did not start is told by it.
    from smc.ui import session

    source = Path(session.__file__).read_text(encoding="utf-8")
    assert 'return kept, f"{name} removed"' in source
    assert snap.TOOL_MARK_REMOVED.fullmatch("B2_1 removed")
    assert not snap.TOOL_MARK_REMOVED.fullmatch("B2_1 marked at (-1, 2) um")


# --- `tool-choice` and `tool-choice-band`: the choice of the fields (m5 §34 D13, #947) -----------

COUNTS_800 = "At 800 um: 15 fields holding 15 objects in 2 wells"
COUNTS_1500 = "At 1500 um: 14 fields holding 14 objects in 2 wells"
BAND_LINE_800 = "In use: 800 um, measured on the Ti2-E's 10x frames of 2026-11-24"
SHIFT_LINE = "The fields are chosen on the Nikon 10X S Fluor frames; the list adds the shift measured"
#: What ``_TOOL_IMAGE_JS`` answers for a picture that fills its frame's height: 100 units
#: drawn over 612 px, in a frame 780 px wide that shows 127.45 units across.
FILLS_HEIGHT = {
    "title": "B3: the choice at 800 um",
    "inner_width": 780.0,
    "inner_height": 612.0,
    "x0": -13.7254902,
    "x1": 113.7254902,
    "y0": 0.0,
    "y1": 100.0,
    "dw": 100.0,
    "dh": 100.0,
}
CHOOSE_AGAIN_BOX = {"x": 20.0, "y": 240.0, "width": 330.0, "height": 30.0}


class _ChoicePage(_ToolPage):
    """The tool at the choice's question: the counts' and the band's lines by poll (the ``pre`` panes), the band's input, the well select, the picture's size and the mouse's press.

    ``typed`` is what the band's input holds: ``fill`` writes it. ``box`` is the *Choose again*
    button's box (``None``: the page draws none).
    """

    def __init__(self, snap: Any, **kwargs: Any) -> None:
        shown = kwargs.pop("shown", {snap.TOOL_SAVE_LIST, snap.TOOL_CHOOSE_AGAIN})
        super().__init__(shown=shown, **kwargs)
        self.snap = snap
        self.typed = "800"
        self.options = ["B3: 10 fields, 10 objects", "B2: 5 fields, 5 objects"]
        self.image: dict[str, Any] = dict(FILLS_HEIGHT)
        self.box: dict[str, float] | None = dict(CHOOSE_AGAIN_BOX)
        self.mouse = SimpleNamespace(
            move=lambda x, y: self.order.append(f"move:{x:g},{y:g}"),
            down=lambda: self.order.append("down"),
            up=lambda: self.order.append("up"),
            click=lambda x, y: self.order.append(f"tap:{x:g},{y:g}"),
        )

    def get_by_role(self, role: str, *, name: str, exact: bool = False) -> MagicMock:
        button = super().get_by_role(role, name=name, exact=exact)
        button.bounding_box.side_effect = lambda: self.box
        button.first.click.side_effect = lambda **kw: self._click(name)
        return button

    def _fill(self, text: str) -> None:
        self.order.append(f"fill:{text}")
        self.typed = text

    def locator(self, selector: str) -> MagicMock:
        if selector == f".{self.snap.TOOL_BAND_CLASS} input":
            found = MagicMock()
            found.count.return_value = 1
            found.first.input_value.side_effect = lambda: self.typed
            found.first.fill.side_effect = lambda text, **kw: self._fill(text)
            return found
        if selector == f".{self.snap.TOOL_CHOICE_WELL_CLASS} option":
            found = MagicMock()
            found.all_inner_texts.return_value = [f" {text} " for text in self.options]
            return found
        return super().locator(selector)

    def evaluate(self, script: str, arg: list[Any]) -> dict[str, Any]:
        if arg == [self.snap.IMAGE_FIGURE_NAME]:
            return dict(self.image)
        return super().evaluate(script, arg)


def test_the_choice_states_say_the_names_and_the_lines_the_page_does(snap) -> None:
    from smc.ui import tool, tool_page

    assert snap.TOOL_SAVE_LIST == tool.LABEL_SAVE_LIST
    assert snap.TOOL_CHOOSE_AGAIN == tool_page.CHOOSE_AGAIN_LABEL
    assert snap.TOOL_BAND_CLASS == tool_page.BAND_INPUT_NAME
    assert snap.TOOL_CHOICE_WELL_CLASS == tool_page.CHOICE_WELL_NAME
    # The three lines the readings find by what each begins with.
    counts = tool_page.CHOICE_COUNTS.format(
        band=1500.0, fields="3 fields", objects="3 objects", wells="1 well"
    )
    found = snap.TOOL_COUNTS_LINE.search(counts)
    assert found is not None
    assert found.group(1) == "1500"
    assert snap.TOOL_COUNTS_LINE.search(f"{counts}\nmore") is not None
    assert snap.TOOL_COUNTS_LINE.search("A line that says At 800 um: no") is None
    for line in (
        tool_page.BAND_IN_USE_MEASURED.format(band=800.0),
        tool_page.BAND_IN_USE_CHANGED.format(band=600.0, stand=800.0),
    ):
        assert snap.TOOL_BAND_LINE.search(line) is not None
    for line in (
        tool_page.SHIFT_ADDED.format(map="10x", scan="40x", dx=1.0, dy=-2.0),
        tool_page.SHIFT_NOT_ADDED.format(map="10x", line="not measured"),
    ):
        assert snap.TOOL_SHIFT_LINE.search(line) is not None
    # The band the second state types is one the page accepts and is not the stand's own.
    assert 0 < snap.TOOL_BAND_UM <= tool_page.MAX_BAND_UM
    assert snap.TOOL_BAND_UM != tool_page.WALL_MARGIN_UM
    # The choice states follow the mosaic on the scan server's, each goes on from the one before,
    # and the shift view's two (m5 §37 D9) come after them, each from the choice, then the
    # editor's four (m5 §36 D15, §41 D11).
    assert snap.TOOL_SCAN_STATES[-8:-6] == snap.TOOL_CHOICE_STATES
    assert snap.TOOL_SCAN_STATES[-6:-4] == snap.TOOL_SHIFT_STATES
    assert snap.TOOL_SCAN_STATES[-4:] == snap.TOOL_EDIT_STATES
    assert snap.TOOL_NEEDS["tool-choice"] == "tool-well-mosaic"
    assert snap.TOOL_NEEDS["tool-choice-band"] == "tool-choice"


def test_the_shift_states_say_the_names_and_the_lines_the_page_does(snap) -> None:
    # The script imports nothing of smc at import: its copies of the second view's names, labels
    # and lines are pinned here (m5 §37 D1, D9).
    from smc.ui import shift_overlay, tool_page

    assert snap.TOOL_SHIFT_SWITCH_CLASS == shift_overlay.SHIFT_SWITCH_NAME
    assert snap.TOOL_SHIFT_EDGE_CLASS == shift_overlay.SHIFT_EDGE_NAME
    assert snap.TOOL_SHIFT_APPLIED_CLASS == shift_overlay.SHIFT_APPLIED_NAME
    assert (snap.TOOL_THE_FIELDS, snap.TOOL_THE_SHIFT) == shift_overlay.SHIFT_SWITCH
    assert (
        snap.TOOL_WITH_THE_SHIFT,
        snap.TOOL_WITHOUT_THE_SHIFT,
    ) == shift_overlay.SHIFT_APPLIED
    # The three lines the readings find by what each says: the legend, the edge's words (with and
    # without the match it came from) and the hint; the fields' own lines are not taken for them.
    legend = shift_overlay.SHIFT_LEGEND.format(origin="10x", target="40x")
    assert snap.TOOL_SHIFT_LEGEND.search(legend) is not None
    assert snap.TOOL_SHIFT_LEGEND.search(tool_page.LAYERS_LEGEND) is None
    for words in (
        shift_overlay.SHIFT_WORDS.format(
            target="40x",
            origin="10x",
            dx=16.4,
            dy=-40.0,
            ratio=2.7,
            asked=1.5,
            peak=0.7,
        ),
        shift_overlay.SHIFT_WORDS_BARE.format(
            target="40x", origin="10x", dx=16.4, dy=-40.0
        ),
    ):
        assert snap.TOOL_SHIFT_WORDS.search(words) is not None
    assert snap.TOOL_SHIFT_WORDS.search(legend) is None
    hint = shift_overlay.SHIFT_ZOOM_HINT.format(um=0.5)
    assert snap.TOOL_SHIFT_HINT.search(hint) is not None
    assert snap.TOOL_SHIFT_HINT.search(tool_page.ZOOM_HINT.format(um=0.5)) is None
    # The states are read by their parts: the left column, the bar's three controls, the picture
    # and the three lines under it (the list's own line stays in the left column, read by
    # ``TOOL_SHIFT_LINE`` as on the choice).
    for state in snap.TOOL_SHIFT_STATES:
        parts = snap._tool_parts(_ToolPage(), state)
        assert [name for name, _ in parts] == [
            "STOP",
            snap.TOOL_SAVE_LIST,
            "band input",
            snap.TOOL_CHOOSE_AGAIN,
            "shift switch",
            "edge select",
            "shift toggle",
            "picture",
            "legend",
            "edge words",
            "hint",
        ]
    assert snap.TOOL_SHORT_STATES.count("tool-shift-620") == 1
    assert "tool-shift" not in snap.TOOL_SHORT_STATES
    assert snap.TOOL_ACTIONS["tool-shift"] is snap._act_tool_shift
    assert snap.TOOL_ACTIONS["tool-shift-620"] is snap._act_tool_shift_620
    assert snap.TOOL_AFTER_ACTIONS["tool-shift"] is snap._after_tool_choice
    assert snap.TOOL_AFTER_ACTIONS["tool-shift-620"] is snap._after_tool_shift_620
    assert snap.TOOL_NEEDS["tool-shift"] == "tool-choice"
    assert snap.TOOL_NEEDS["tool-shift-620"] == "tool-choice"


def test_the_edit_states_say_the_names_and_the_lines_the_page_does(snap) -> None:
    # The script imports nothing of smc at import: its copies of the editor's labels, class names
    # and lines are pinned here (m5 §36 D1, D9, D10, D15, #1074).
    from smc.plugins.fields_edit.algorithm import FieldProblem
    from smc.ui import field_editor, tool, tool_page

    assert snap.TOOL_WALK == field_editor.WALK_LABEL
    assert tool.EDIT_CARD.headline == snap.TOOL_EDIT_CARD_HEADLINE
    # Headline, the keys' one pane and the press: the card draws no why.
    assert (
        2 + bool(tool.EDIT_CARD.press) + bool(tool.EDIT_CARD.why)
        == snap.TOOL_EDIT_CARD_PANES
    )
    assert snap.TOOL_EDIT_BACK == field_editor.BACK_LABEL
    assert snap.TOOL_SAVE_LIST == field_editor.SAVE_LABEL
    assert snap.TOOL_EDIT_CLASS == tool_page.EDIT_NAME
    assert snap.TOOL_EDIT_MAP_NAME == tool_page.EDIT_MAP_NAME
    assert snap.TOOL_EDIT_MAP_NAME != snap.IMAGE_FIGURE_NAME
    assert snap.TOOL_EDIT_STEP == field_editor.STEP_LABEL
    # The step is a group of buttons, named as the page names them (m5 §39 D5): the walk picks
    # one of the two others than the default, and puts the default back.
    assert f"{max(field_editor.NUDGE_STEPS_UM):g} um" == snap.TOOL_EDIT_BIG_STEP
    assert f"{field_editor.DEFAULT_NUDGE_UM:g} um" == snap.TOOL_EDIT_DEFAULT_STEP
    assert snap.TOOL_EDIT_BIG_STEP != snap.TOOL_EDIT_DEFAULT_STEP
    assert snap.TOOL_EDIT_BUTTONS == (
        field_editor.NEXT_LABEL,
        field_editor.PREVIOUS_LABEL,
        field_editor.DELETE_LABEL,
        field_editor.ADD_LABEL,
        field_editor.UNDO_LABEL,
        field_editor.REDO_LABEL,
        field_editor.RETAKE_LABEL,
        field_editor.LIVE_LABEL,
    )
    # The frame's title names the field, its place, the well and its state; Live's adds a word.
    proposed = field_editor.FIELD_TITLE.format(
        name="B2_r003", k=4, n=14, well="B2", state=field_editor.STATE_PROPOSED
    )
    found = snap.TOOL_EDIT_TITLE.search(proposed)
    assert found is not None
    assert found.groups() == ("B2_r003", "4", "14", "B2")
    moved = field_editor.FIELD_TITLE.format(
        name="B2_r003",
        k=4,
        n=14,
        well="B2",
        state=field_editor.STATE_MOVED.format(dx=3.5, dy=0.0),
    )
    assert snap.TOOL_EDIT_MOVED in moved
    assert snap.TOOL_EDIT_MOVED not in proposed
    # The walk reads the distance back from the title, so that an arrow moving by another step
    # than the one picked is seen (m5 §39 D5).
    by = snap.TOOL_EDIT_BY.search(moved)
    assert by is not None
    assert (float(by.group(1)), float(by.group(2))) == (3.5, 0.0)
    assert snap.TOOL_EDIT_BY.search(proposed) is None
    added = field_editor.FIELD_TITLE.format(
        name="B2_a001", k=5, n=15, well="B2", state=field_editor.STATE_ADDED
    )
    assert snap.TOOL_EDIT_ADDED in added
    assert snap.TOOL_EDIT_ADDED not in proposed
    # The choice's own picture and an empty frame are not a field's frame.
    # Live's two titles and its light line, which the walk waits on (m5 §36 D11, D12).
    assert snap.TOOL_EDIT_LIVE in field_editor.LIVE_TITLE
    assert snap.TOOL_EDIT_LIVE not in field_editor.LIVE_ENDED_TITLE
    assert snap.TOOL_EDIT_LIVE_ENDED in field_editor.LIVE_ENDED_TITLE
    assert field_editor.LIGHT_LIVE.startswith(snap.TOOL_EDIT_LIGHT_LIVE)
    assert not field_editor.LIGHT_LINE.startswith(snap.TOOL_EDIT_LIGHT_LIVE)
    assert snap.TOOL_EDIT_TITLE.search(field_editor.TIME_TARGET) is None
    assert snap.TOOL_EDIT_TITLE.search(f"B2: {field_editor.STATE_NOT_A_FIELD}") is None
    # The lines under the buttons, each by what it begins with, and none taken for another.
    lines = {
        "field": field_editor.FIELD_LINE.format(name="B2_r003", k=4, n=14, well="B2"),
        "problems": field_editor.NO_PROBLEM,
        # One overlap (the singular) and two (the plural) are both the problems' line.
        "problems left": field_editor.problems_line(
            (FieldProblem("B2_r004", "overlap", "B2_a001"),)
        ),
        "problems left, plural": field_editor.problems_line(
            (
                FieldProblem("B2_r004", "overlap", "B2_a001"),
                FieldProblem("B2_r005", "overlap", "B2_a001"),
            )
        ),
        "time": field_editor.TIME_TARGET,
        "light": field_editor.LIGHT_LINE.format(channel="BF"),
        "focus": field_editor.FOCUS_LINE,
    }
    patterns = {
        "field": snap.TOOL_EDIT_FIELD_LINE,
        "problems": snap.TOOL_EDIT_PROBLEMS,
        "problems left": snap.TOOL_EDIT_PROBLEMS,
        "problems left, plural": snap.TOOL_EDIT_PROBLEMS,
        "time": snap.TOOL_EDIT_TIME,
        "light": snap.TOOL_EDIT_LIGHT,
        "focus": snap.TOOL_EDIT_FOCUS,
    }
    for name, line in lines.items():
        for other, pattern in patterns.items():
            matched = pattern.search(line) is not None
            assert matched == (pattern is patterns[name]), (name, other, line)
    # The three are read by the editor's parts, the third at the stand's height.
    parts = snap._tool_parts(_ToolPage(), "tool-edit")
    assert [name for name, _ in parts] == [
        "STOP",
        "card",
        "well picture",
        *snap.TOOL_EDIT_BUTTONS,
        snap.TOOL_SAVE_LIST,
        snap.TOOL_EDIT_BACK,
        "step's words",
        f"step's {snap.TOOL_EDIT_BIG_STEP} button",
        "problems line",
        "time line",
        "light line",
        "40x frame",
        # The row under the frame (m5 §41 D10).
        snap.TOOL_EDIT_CELLS_BUTTON,
        snap.TOOL_EDIT_ACCEPT_BUTTON,
        "cells line",
    ]
    assert snap.TOOL_SHORT_STATES.count("tool-edit-620") == 1
    assert snap.TOOL_ACTIONS["tool-edit"] is snap._act_tool_edit
    assert snap.TOOL_ACTIONS["tool-edit-cells"] is snap._act_tool_edit_cells
    assert snap.TOOL_AFTER_ACTIONS["tool-edit-cells"] is snap._after_tool_choice
    assert snap.TOOL_ACTIONS["tool-edit-moved"] is snap._act_tool_edit_moved
    assert snap.TOOL_ACTIONS["tool-edit-620"] is snap._act_tool_edit_620
    assert snap.TOOL_AFTER_ACTIONS["tool-edit-620"] is snap._after_tool_shift_620


def test_the_editors_card_is_read_from_its_headline_to_its_press(snap) -> None:
    # m5 §38 D3.4 (#1072, F6): the fact `card:` holds the three panes of the card, the keys' two
    # steps joined by ` / `; a page that draws none says so, and a pane that follows the card
    # (the field's line) is not part of it.
    from smc.ui.tool import EDIT_CARD

    steps = "\n".join(f"{n}. {step}" for n, step in enumerate(EDIT_CARD.steps, 1))
    press = f"3. {EDIT_CARD.press}"
    panes = ["strip", EDIT_CARD.headline, steps, press, "A1_r000: field 1 of 3, A1"]

    assert snap._edit_card(panes) == (
        f"{EDIT_CARD.headline} | 1. {EDIT_CARD.steps[0]} / 2. {EDIT_CARD.steps[1]} | {press}"
    )
    assert snap._edit_card(["strip", "A1_r000: field 1 of 3, A1"]) == "none"


def test_key_to_image_says_the_first_press_cold_and_the_median_of_the_others_warm(
    snap,
) -> None:
    # m5 §36 D15: the first press of N (cold), then the median of five more (warm).
    assert snap.key_to_image_text([]) == "none"
    assert snap.key_to_image_text([1.5]) == "first 1.50 s (cold)"
    assert snap.key_to_image_text([1.5, 0.9, 0.5, 0.7, 2.0, 0.6]) == (
        "first 1.50 s (cold), then a median of 0.70 s over 5 (warm)"
    )
    # An even count takes the mean of the two middle ones; the cold press is never in it.
    assert snap.key_to_image_text([9.0, 0.4, 0.8]) == (
        "first 9.00 s (cold), then a median of 0.60 s over 2 (warm)"
    )


class _EditorPage:
    """The tool's editor as ``tool-edit``'s walk sees it: a frame title that follows the keys.

    Field ``k`` of ``n`` is shown; ``n`` and ``p`` change it, ``d`` deletes the field shown (the
    next one is shown, the list one shorter), ``a`` adds one after it, a click or ``ArrowRight``
    moves it and ``z`` puts it back. Only the walk's button shows the first field: a click on
    another button (the step's) shows the field it showed.
    ``lag`` is how many rests a key's frame takes to reach the title (a browser's is never at
    once), ``extent`` the frame's ``(dw, dh, sent_width)`` as BokehJS reads them, and
    ``arrow_um`` how far ``ArrowRight`` moves (a step the page did not take moves less). ``l``
    starts Live and ends it, ``t`` takes the field's frame again, and the light line under the
    buttons follows; ``map_um`` is the well picture's x range, which the wheel narrows and widens.
    ``light`` is the line the page draws under Live, ``zooms`` whether its wheel zooms at all.
    """

    def __init__(
        self,
        *,
        n: int = 14,
        lag: int = 0,
        extent: tuple[float, float, float] = (512.0, 512.0, 512.0),
        arrow_um: float = 50.0,
        light: str = "Light: Live takes one frame after another until L ends it; channel BF",
        zooms: bool = True,
    ) -> None:
        self.k = 0
        self.n = n
        self.lag = lag
        self.extent = extent
        self.arrow_um = arrow_um
        self.light = light
        self.zooms = zooms
        self.live = ""
        self.map_um = 1000.0
        self.state = "as proposed"
        self.order: list[str] = []
        #: Where the mouse went, the corner the page is read from among them.
        self.moves: list[tuple[float, float]] = []
        self.rests = 0
        self.due: tuple[int, Any] | None = None
        self.viewport_size = {"width": 1280, "height": 800}
        self.keyboard = SimpleNamespace(press=self._press)
        self.mouse = SimpleNamespace(
            move=lambda x, y: self.moves.append((x, y)),
            click=lambda x, y: self._tap(x, y),
            wheel=self._wheel,
        )

    def _wheel(self, dx: float, dy: float) -> None:
        self.order.append(f"wheel:{dy:g}")
        if self.zooms:  # Bokeh's wheel zoom, measured: the range times 1 +- |dy| / 600
            self.map_um *= 1.0 + dy / 600.0

    def wait_for_function(self, script: str, *, arg: list[Any]) -> None:
        _name, width, wider = arg
        if not (self.map_um > width if wider else self.map_um < width):
            raise TimeoutError(f"the x range stayed at {self.map_um:g} um")

    def _title(self) -> str:
        if self.k == 0:
            return "B2: 14 fields"
        name = "B2_a001" if self.state == "added" else f"B2_r{self.k - 1:03d}"
        live = {
            "on": "; Live: L ends it, then T takes the field's frame",
            "ended": "; Live ended: T takes the field's frame",
        }.get(self.live, "")
        return f"{name}, field {self.k} of {self.n} in B2: {self.state}{live}"

    def _press(self, key: str) -> None:
        self.order.append(f"key:{key}")
        if self.lag:
            self.due = (self.rests + self.lag, lambda: self._apply(key))
        else:
            self._apply(key)

    def _apply(self, key: str) -> None:
        if key == "l":
            self.live = "ended" if self.live == "on" else "on"
            return
        self.live = ""
        self.state = "as proposed"
        if key == "n":
            self.k += 1
        elif key == "p":
            self.k -= 1
        elif key == "d":
            self.n -= 1
        elif key == "a":
            self.k += 1
            self.n += 1
            self.state = "added"
        elif key == "ArrowRight":
            self.state = f"moved by ({self.arrow_um:+.1f}, +0.0) um"

    def _tap(self, x: float, y: float) -> None:
        self.order.append(f"tap:{x:g},{y:g}")
        self.state = "moved by (+70.0, +0.0) um"

    def get_by_role(self, role: str, *, name: str, exact: bool = False) -> MagicMock:
        button = MagicMock()

        def click(**kw: Any) -> None:
            self.order.append(f"click:{name}")
            if name == "Look at the fields at the 40x":
                self.k = 1

        button.click.side_effect = click
        return button

    def locator(self, selector: str) -> MagicMock:
        found = MagicMock()
        light = self.light if self.live == "on" else "Light: as before"
        found.all_inner_texts.return_value = ["B2_r000: field 1 of 14, B2", light]
        group = MagicMock()
        group.count.return_value = 0
        found.get_by_role.return_value = group
        return found

    def evaluate(self, script: str, arg: list[Any]) -> Any:
        # ``_EDIT_MAP_JS``: the well picture's centre and its x range's width.
        if arg == ["smc-tool-edit-map"]:
            return [200.0, 300.0, self.map_um]
        # ``_IMAGE_POINT_JS`` takes the figure's name and a point in its units.
        if len(arg) == 3:
            self.order.append(f"point:{arg[1]:g},{arg[2]:g}")
            return [700.0, 400.0]
        dw, dh, sent = self.extent
        return {"title": self._title(), "dw": dw, "dh": dh, "sent_width": sent}

    def wait_for_timeout(self, milliseconds: float) -> None:
        self.rests += 1
        if self.due is not None and self.rests >= self.due[0]:
            apply = self.due[1]
            self.due = None
            apply()

    def set_viewport_size(self, size: dict[str, int]) -> None:
        self.order.append(f"viewport:{size['width']}x{size['height']}")


@pytest.mark.parametrize("lag", [0, 3])
def test_the_edit_state_opens_the_editor_then_times_n_once_cold_and_five_times_warm(
    snap, lag: int
) -> None:
    # With a lag, as in a browser, a title is drawn some rests after its press: each step of
    # the walk waits for what the page draws, or it reads the screen of the step before.
    page = _EditorPage(n=4, lag=lag)
    whole = page.map_um
    readings = dict(snap._act_tool_edit(page, _fake_stand()))
    # The wheel is notched back to where it was: the states after this one photograph the well.
    assert page.map_um == pytest.approx(whole, rel=0.02)
    # One press of the walk's button, then six keys that each change the field: N up to the
    # list's last field, P from there (a press at the last field would show nothing new). Then
    # Live on, off and the field's frame taken again, and a wheel notch on the well's picture
    # and back, before the mouse rests by the corner.
    assert page.order == [
        f"click:{snap.TOOL_WALK}",
        "key:n",
        "key:n",
        "key:n",
        "key:p",
        "key:n",
        "key:p",
        "key:l",
        "key:l",
        "key:t",
        f"wheel:{snap.TOOL_MAP_WHEEL_DELTA:g}",
        f"wheel:{-snap.TOOL_MAP_WHEEL_DELTA:g}",
    ]
    # The wheel is turned over the well's picture, then the mouse rests by the corner.
    assert page.moves[0] == (200.0, 300.0)
    assert page.moves[-1] != (200.0, 300.0)
    assert readings["first field"].startswith(
        "B2_r000, field 1 of 4 in B2: as proposed"
    )
    assert readings["key to image in the browser"].startswith("first ")
    assert "over 5 (warm)" in readings["key to image in the browser"]
    assert readings["field line"] == "B2_r000: field 1 of 14, B2"
    assert snap.TOOL_EDIT_LIVE in readings["L: Live"]
    assert readings["light line under Live"].startswith(snap.TOOL_EDIT_LIGHT_LIVE)
    assert snap.TOOL_EDIT_LIVE_ENDED in readings["L: Live ended"]
    assert "; Live" not in readings["T: the field's frame"]
    assert readings["wheel over the well's picture, x range"] == (
        "1000 um, then 900 um in, 990 um out"
    )


def test_a_light_line_that_does_not_say_live_fails_the_edit_state(snap) -> None:
    # The page that keeps saying the shutter opens for each frame only while Live goes is what
    # item 2 of #1154 is about: the walk fails on it, not photographs it.
    page = _EditorPage(n=4, light="Light: the shutter opens for each frame only")
    page.k = 1
    clock = iter(range(0, 10**6, 5))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(snap.time, "monotonic", lambda: float(next(clock)))
        with pytest.raises(snap.ChainFailedError, match="one frame after another"):
            snap._live_and_back(page)


def test_a_well_picture_whose_wheel_does_not_zoom_fails_the_edit_state(snap) -> None:
    page = _EditorPage(zooms=False)

    with pytest.raises(TimeoutError):
        snap._wheel_the_well_picture(page)


def test_the_edit_state_presses_the_fields_first_when_the_shift_view_is_up(
    snap,
) -> None:
    # `tool-shift-620` leaves the second view up: the walk's button is the choice's, so the
    # fields' view comes back first.
    page = _EditorPage(n=4)
    plain = page.locator

    def locator(selector: str) -> MagicMock:
        found = plain(selector)
        group = MagicMock()
        group.count.return_value = 1
        group.first.is_visible.return_value = True
        group.first.click.side_effect = lambda **kw: page.order.append(
            f"click:{selector}"
        )
        found.get_by_role.return_value = group
        return found

    page.locator = locator  # type: ignore[method-assign]
    snap._act_tool_edit(page, _fake_stand())
    assert page.order[:2] == [
        f"click:.{snap.TOOL_SHIFT_SWITCH_CLASS}",
        f"click:{snap.TOOL_WALK}",
    ]


def test_a_key_is_timed_to_the_title_that_names_the_next_field_not_to_the_press(
    snap,
) -> None:
    # A browser draws the frame some rests after the press: the wait is for the new title.
    page = _EditorPage(n=4, lag=3)
    page.k = 1
    title, _took = snap._edit_press(page, "n")
    assert title.startswith("B2_r001, field 2 of 4")
    # A title that never changes is a failure said with the title, never a 0 s figure.
    stuck = _EditorPage(n=4, lag=10**9)
    stuck.k = 1
    clock = iter(range(0, 10**6, 5))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(snap.time, "monotonic", lambda: float(next(clock)))
        with pytest.raises(snap.ChainFailedError, match="field 1 of 4"):
            snap._edit_press(stuck, "n")


def test_the_edit_620_state_reads_the_editor_at_the_stands_height_and_puts_the_viewport_back_on_failure(
    snap,
) -> None:
    page = _EditorPage(n=4)
    page.k = 1
    readings = dict(snap._act_tool_edit_620(page, _fake_stand()))
    assert page.order == ["viewport:1280x620"]
    assert readings["frame title"].startswith("B2_r000, field 1 of 4")
    assert snap.TOOL_AFTER_ACTIONS["tool-edit-620"](page, _fake_stand()) == []
    assert page.order[-1] == "viewport:1280x800"

    failing = _EditorPage(n=4)

    def boom(page: Any) -> list[tuple[str, str]]:
        raise snap.ChainFailedError("the panes could not be read")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(snap, "_edit_readings", boom)
        with pytest.raises(snap.ChainFailedError):
            snap._act_tool_edit_620(failing, _fake_stand())
    assert failing.order == ["viewport:1280x620", "viewport:1280x800"]


def test_the_edit_moved_state_clicks_right_of_the_centre_deletes_adds_and_walks_back_to_the_first(
    snap,
) -> None:
    # A frame 128 um wide and 96 um high, sent 512 px wide: a camera pixel is 0.25 um, so 60 px
    # right of the centre is x = 64 + 15 and the centre's height is y = 48.
    page = _EditorPage(n=6, extent=(128.0, 96.0, 512.0))
    page.k = 1
    readings = snap._act_tool_edit_moved(page, _fake_stand())
    assert page.order[:3] == ["key:n", "point:79,48", "tap:700,400"]
    assert page.order[3:5] == ["key:d", "key:a"]
    # Back to field 1 by P, one press per field: the added one was field 3.
    assert page.order[5:7] == ["key:p", "key:p"]
    # Then the step is picked by its button, the arrow is pressed while that button has the
    # focus, and the field and the step are put back (m5 §39 D5).
    assert page.order[7:] == [
        f"click:{snap.TOOL_EDIT_BIG_STEP}",
        "key:ArrowRight",
        "key:z",
        f"click:{snap.TOOL_EDIT_DEFAULT_STEP}",
    ]
    steps = dict(readings)
    assert snap.TOOL_EDIT_MOVED in steps["click"]
    assert snap.TOOL_EDIT_ADDED in steps["A"]
    assert ", field 1 of " in steps["P to the first"]
    assert snap.TOOL_EDIT_MOVED in steps["arrow after the step"]
    assert ", field 1 of " in steps["arrow after the step"]


def test_an_arrow_that_moves_by_another_step_than_the_one_picked_is_a_failure(
    snap,
) -> None:
    # A click on the step's button that never reaches the server leaves the step at 10 um: the
    # arrow is still heard and the title still says "moved by", so the walk reads how far (m5 §39
    # D5, FM-161).
    page = _EditorPage(n=6, arrow_um=10.0)
    page.k = 1

    with pytest.raises(snap.ChainFailedError, match="50 um"):
        snap._act_tool_edit_moved(page, _fake_stand())


#: Two boxes over a frame 128 um wide and 96 um high: ``(left, right, top, bottom, text)``.
_TWO_BOXES = [
    [10.0, 40.0, 10.0, 40.0, "single 0.93"],
    [70.0, 100.0, 50.0, 80.0, "doublet 0.71"],
]


class _CellsEditorPage(_EditorPage):
    """The editor with its cells row, as ``tool-edit-cells``'s walk sees it.

    Fields ``boxed`` have two boxes, the others none. ``c`` toggles the cells mode, ``v`` accepts,
    a click in the mode changes a cell (two clicks, two changes) and a key that changes the field
    drops them. ``click_moves`` makes a click in the mode move the field, which the page refuses;
    ``words`` replaces the line's counts, for a model that gives no classes.
    """

    def __init__(
        self,
        *,
        boxed: tuple[int, ...] = (2,),
        click_moves: bool = False,
        words: str = "",
    ) -> None:
        super().__init__(n=14, extent=(128.0, 96.0, 512.0))
        self.k = 1
        self.boxed = boxed
        self.click_moves = click_moves
        self.words = words
        self.mode = False
        self.changes = 0
        self.accepted = False
        self.point = (0.0, 0.0)
        self.clicked: list[tuple[float, float]] = []

    def _boxes(self) -> list[list[Any]]:
        return _TWO_BOXES if self.k in self.boxed and not self.words else []

    def _line(self) -> str:
        if self.words:
            return self.words
        count = len(self._boxes())
        parts = [f"{count} cells (the model's, 0.02 s after the image)"]
        if self.changes:
            parts.append(f"{self.changes} changed by you")
        parts.append("checked" if self.accepted else "not checked")
        if self.mode:
            parts.append(
                "A click on a cell changes its class; off every cell it adds one"
            )
        return "; ".join(parts)

    def _apply(self, key: str) -> None:
        if key == "c":
            self.mode = not self.mode
        elif key == "v":
            self.accepted = True
        else:
            super()._apply(key)
            self.changes, self.accepted = 0, False

    def _tap(self, x: float, y: float) -> None:
        if not self.mode or self.click_moves:
            super()._tap(x, y)
            return
        self.order.append(f"tap:{x:g},{y:g}")
        self.clicked.append(self.point)
        self.changes += 1
        self.accepted = False

    def locator(self, selector: str) -> MagicMock:
        found = super().locator(selector)
        found.all_inner_texts.return_value = [self._line()]
        return found

    def evaluate(self, script: str, arg: list[Any]) -> Any:
        if 'get_column("left")' in script:
            return self._boxes()
        if len(arg) == 3:
            self.point = (arg[1], arg[2])
        return super().evaluate(script, arg)


def test_the_cells_state_walks_to_a_field_with_cells_and_corrects_it_without_moving_it(
    snap,
) -> None:
    # m5 §41 D11: N until a frame has boxes (field 2 here), C, a click on a box, a click off every
    # box, V, then the mode off so that `tool-edit-moved`'s click recentres as before.
    page = _CellsEditorPage(boxed=(2,))

    readings = dict(snap._act_tool_edit_cells(page, _fake_stand()))

    assert [step for step in page.order if step.startswith("key:")] == [
        "key:n",
        "key:c",
        "key:v",
        "key:c",
    ]
    assert page.mode is False
    on_box, off_box = page.clicked
    assert on_box == (25.0, 25.0)  # the first box's centre
    x, y = off_box
    assert not any(
        left <= x <= right and top <= y <= bottom
        for left, right, top, bottom, _text in _TWO_BOXES
    )
    assert 0.0 < x < 128.0
    assert 0.0 < y < 96.0
    assert readings["field walked to"].startswith("B2_r001, field 2 of 14")
    assert readings["image to boxes in the browser"].endswith(" s")
    assert "1 changed by you" in readings["after a click on a box"]
    assert "2 changed by you" in readings["after a click off every box"]
    assert "; checked;" in readings["after V"]
    assert "A click on a cell" not in readings["mode off"]
    assert readings["boxes"] == "single 0.93, doublet 0.71"
    assert readings["title after the clicks"].startswith("unchanged: B2_r001")
    assert readings["cells line"].startswith("2 cells")


def test_a_click_in_the_cells_mode_that_moves_the_field_is_a_failure_of_the_walk(
    snap,
) -> None:
    # The mode's promise is that no click moves the field (m5 §41 D4): a browser is where a click
    # that reaches the move handler would show (FM-161).
    page = _CellsEditorPage(boxed=(2,), click_moves=True)
    clock = iter(range(0, 10**6, 5))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(snap.time, "monotonic", lambda: float(next(clock)))
        with pytest.raises(snap.ChainFailedError):
            snap._act_tool_edit_cells(page, _fake_stand())


@pytest.mark.parametrize(
    ("page", "words"),
    [
        (
            _CellsEditorPage(words="No classes: the model server is not there"),
            "not there",
        ),
        (_CellsEditorPage(boxed=()), "no cell was found on 6 fields"),
    ],
    ids=["no-classes", "no-cells"],
)
def test_the_cells_state_says_why_it_has_no_boxes(
    snap, page: _CellsEditorPage, words: str
) -> None:
    with pytest.raises(snap.ChainFailedError, match=words):
        snap._act_tool_edit_cells(page, _fake_stand())


def test_a_point_off_every_box_is_refused_when_the_boxes_cover_the_frame(snap) -> None:
    covering = [(-1.0, 129.0, -1.0, 97.0, "single")]

    with pytest.raises(snap.ChainFailedError, match="lies on a box"):
        snap._off_every_box(covering, 128.0, 96.0)
    assert snap._off_every_box([], 128.0, 96.0) == (128.0 / 20, 96.0 / 20)


def _group_page(snap: Any, **groups: Any) -> Any:
    """A page whose radio groups are ``{class: (drawn, buttons, active)}`` by keyword of the class's last word."""
    by_class = {
        snap.TOOL_SHIFT_SWITCH_CLASS: groups.get("switch"),
        snap.TOOL_SHIFT_APPLIED_CLASS: groups.get("toggle"),
    }

    def locator(selector: str) -> MagicMock:
        found = MagicMock()
        css = selector.removeprefix(".").split(" ")[0]
        group = by_class.get(css)
        found.count.side_effect = lambda: 0 if group is None else 1
        if group is None:
            return found
        drawn, buttons, active = group
        found.first.is_visible.side_effect = lambda: drawn
        if selector.endswith("button.bk-active"):
            found.count.side_effect = lambda: 0 if active is None else 1
            found.first.inner_text.side_effect = lambda: f" {active} "
        elif selector.endswith(" button"):
            found.all_inner_texts.side_effect = lambda: [f" {b} " for b in buttons]
        return found

    return SimpleNamespace(locator=locator)


def test_a_radio_group_is_read_as_what_it_shows_and_offers(snap) -> None:
    both = ("The fields", "The shift")
    page = _group_page(snap, switch=(True, both, "The shift"))

    assert (
        snap._group_state(page, snap.TOOL_SHIFT_SWITCH_CLASS)
        == "shows 'The shift' of The fields, The shift"
    )
    # A group the page does not draw, or draws hidden, says so, and is never guessed.
    assert snap._group_state(page, snap.TOOL_SHIFT_APPLIED_CLASS) == "not on the page"
    hidden = _group_page(snap, toggle=(False, both, None))
    assert snap._group_state(hidden, snap.TOOL_SHIFT_APPLIED_CLASS) == "not drawn"


def test_the_shift_is_pressed_only_when_the_switch_does_not_show_it_and_a_missing_switch_is_a_failure(
    snap, monkeypatch
) -> None:
    clicked: list[str] = []
    drawn = {"switch": True, "shows": "The fields"}
    button = MagicMock()
    button.first.is_visible.side_effect = lambda: drawn["switch"]
    button.first.click.side_effect = lambda **kw: clicked.append("The shift")
    monkeypatch.setattr(snap, "_group_button", lambda page, css, label: button)
    monkeypatch.setattr(
        snap,
        "_group_state",
        lambda page, css: f"shows {drawn['shows']!r} of The fields, The shift",
    )
    monkeypatch.setattr(snap, "_panes", lambda page: [])
    page = _ToolPage()

    snap._press_the_shift(page)
    assert clicked == ["The shift"]

    drawn["shows"] = "The shift"
    snap._press_the_shift(page)
    assert clicked == ["The shift"]

    # No second view on the screen: the recipe measured no shift from the texture. Said with the
    # page's shift line, not photographed on the fields' view.
    drawn["switch"] = False
    monkeypatch.setattr(snap, "TOOL_DRY_TIMEOUT_S", 0.0)
    monkeypatch.setattr(snap, "_panes", lambda page: [SHIFT_LINE])
    with pytest.raises(snap.ChainFailedError, match="offers no second view") as found:
        snap._press_the_shift(page)
    assert SHIFT_LINE in str(found.value)


def test_the_wait_for_the_shift_picture_ends_on_the_figure_title_of_the_state_asked(
    snap, monkeypatch
) -> None:
    fields = "B2: the choice at 1500 um"
    applied = (
        "B2, +Y wall: 10x (magenta) and 40x (green), shift (+16.4, -40.0) um applied"
    )
    unmoved = "B2, +Y wall: 10x (magenta) and 40x (green), as the stage read them, no shift applied"
    titles = [fields, applied, unmoved]
    seen: list[str] = []

    def image(page: Any) -> dict[str, Any]:
        seen.append("read")
        return {"title": titles[min(len(seen) - 1, len(titles) - 1)]}

    monkeypatch.setattr(snap, "_tool_image", image)
    page = _ToolPage()

    # The fields' title is not the picture's: one more poll, then it is drawn.
    snap._wait_for_the_shift_picture(page, applied=True)
    assert len(seen) == 2
    assert page.waits == [snap.TOOL_DRY_POLL_MS]

    # "no shift applied" says "applied" too: the state asked decides, not the word.
    seen.clear()
    titles[:] = [unmoved, unmoved]
    monkeypatch.setattr(snap, "TOOL_DRY_TIMEOUT_S", 0.0)
    with pytest.raises(snap.ChainFailedError, match="did not appear"):
        snap._wait_for_the_shift_picture(page, applied=True)
    snap._wait_for_the_shift_picture(page, applied=False)

    # And the other way: the title still on screen after *Without the shift* was pressed is the
    # applied one, which is not the state asked: one more poll before it is the unmoved picture.
    seen.clear()
    titles[:] = [applied, unmoved]
    monkeypatch.setattr(snap, "TOOL_DRY_TIMEOUT_S", 30)
    snap._wait_for_the_shift_picture(page, applied=False)
    assert len(seen) == 2


def test_a_shift_picture_that_could_not_be_drawn_is_a_failure_said_with_the_pages_words(
    snap, monkeypatch
) -> None:
    title = "B2, +Y wall: nothing to overlay"
    words = "The frames of this edge could not be read: no such file."
    monkeypatch.setattr(snap, "_tool_image", lambda page: {"title": title})
    monkeypatch.setattr(snap, "_panes", lambda page: ["strip", words])

    with pytest.raises(snap.ChainFailedError, match="drew no picture") as found:
        snap._wait_for_the_shift_picture(_ToolPage(), applied=True)

    assert title in str(found.value)
    assert words in str(found.value)


def test_the_shift_view_is_read_for_its_switch_select_toggle_title_lines_and_picture(
    snap, monkeypatch
) -> None:
    panes = [
        "strip",
        "Magenta: what 10x sees. Green: what 40x sees.",
        "40x sees this edge (+16.4, -40.0) um from 10x: the best match is 2.7 times the next.",
        "Wheel: zoom in (0.50 um a pixel); Enlarge: the whole window",
        SHIFT_LINE,
    ]
    monkeypatch.setattr(snap, "_panes", lambda page: panes)
    monkeypatch.setattr(
        snap,
        "_tool_image",
        lambda page: {
            **FILLS_HEIGHT,
            "title": "B2, +Y wall: 10x (magenta) and 40x (green)",
        },
    )
    monkeypatch.setattr(snap, "_group_state", lambda page, css: f"group {css}")
    monkeypatch.setattr(snap, "_select_state", lambda select: "shows 'B2 +Y' of B2 +Y")
    page = _ToolPage()

    readings = dict(snap._shift_readings(page))

    assert list(readings) == [
        "switch",
        "edge select",
        "toggle",
        "figure title",
        "legend",
        "edge words",
        "hint",
        "picture drawn",
        "picture fills the inner height",
        "figure inner",
        "shift",
    ]
    assert readings["switch"] == f"group {snap.TOOL_SHIFT_SWITCH_CLASS}"
    assert readings["toggle"] == f"group {snap.TOOL_SHIFT_APPLIED_CLASS}"
    assert readings["edge select"] == "shows 'B2 +Y' of B2 +Y"
    assert readings["legend"].startswith("Magenta: ")
    assert readings["edge words"].startswith("40x sees this edge (+16.4")
    assert readings["hint"].startswith("Wheel: zoom in (0.50 um")
    assert readings["picture drawn"] == "612 x 612 px"
    assert readings["picture fills the inner height"].startswith("yes")
    assert readings["figure inner"] == "780 x 612 px"
    assert readings["shift"] == SHIFT_LINE
    # A line the page does not draw is said as none and never guessed.
    monkeypatch.setattr(snap, "_panes", lambda page: ["strip"])
    assert dict(snap._shift_readings(page))["legend"] == "none"


class _EdgeSelect:
    """The shift view's edge select: ``options`` as the page labels them, ``shown`` the one picked, and every pick."""

    def __init__(self, options: list[str], shown: str) -> None:
        self.options = options
        self.shown = shown
        self.picked: list[str] = []
        self.first = self

    def evaluate(self, script: str) -> str:
        return self.shown

    def locator(self, selector: str) -> Any:
        return SimpleNamespace(all_inner_texts=lambda: list(self.options))

    def select_option(self, *, label: str) -> None:
        self.shown = label
        self.picked.append(label)


def _edge_page(select: _EdgeSelect) -> Any:
    return SimpleNamespace(
        locator=lambda selector: select, wait_for_timeout=lambda milliseconds: None
    )


def test_another_edge_is_picked_read_and_left_for_the_first(snap, monkeypatch) -> None:
    from smc.ui import shift_overlay

    def option(side: str, where: str, what: str) -> str:
        return shift_overlay.SHIFT_EDGE_OPTION.format(
            well="B2", side=side, where=where, what=what
        )

    top = option("+Y", "top", "+16.4, -40.0 um")
    none = option("-X", "left", shift_overlay.SHIFT_EDGE_NO_SHIFT)
    bottom = option("-Y", "bottom", "+16.2, -40.1 um")
    select = _EdgeSelect([top, none, bottom], top)
    waited: list[str] = []
    monkeypatch.setattr(
        snap,
        "_wait_for_the_shift_picture",
        lambda page, *, applied, edge="": waited.append(edge),
    )
    monkeypatch.setattr(
        snap, "_tool_image", lambda page: {"title": f"B2, {select.shown[3:5]} wall: x"}
    )
    monkeypatch.setattr(snap, "_panes", lambda page: ["40x sees this edge (x) um"])

    readings = dict(snap._pick_another_edge(_edge_page(select)))

    # The edge with no shift is not picked: its picture is never "applied".
    assert select.picked == [bottom, top]
    assert waited == ["B2, -Y wall:", "B2, +Y wall:"]
    # What the walk waits for is how the page's own title begins: a reworded title fails here
    # and not at the next /ui-check.
    title = shift_overlay.SHIFT_TITLE.format(
        well="B2", side="-Y", origin="10x", target="40x", state="x"
    )
    assert title.startswith(waited[0])
    assert readings["another edge"] == bottom
    assert readings["its title"] == "B2, -Y wall: x"
    assert readings["its words"] == "40x sees this edge (x) um"


def test_a_select_with_no_other_edge_with_a_shift_fails_the_shift_state(
    snap, monkeypatch
) -> None:
    from smc.ui import shift_overlay

    only = shift_overlay.SHIFT_EDGE_OPTION.format(
        well="B2", side="+Y", where="top", what="+16.4, -40.0 um"
    )
    select = _EdgeSelect([only], only)

    with pytest.raises(snap.ChainFailedError, match="no other edge"):
        snap._pick_another_edge(_edge_page(select))
    assert select.picked == []


def test_the_wait_for_the_shift_picture_takes_no_picture_of_the_edge_picked_before(
    snap, monkeypatch
) -> None:
    titles = iter(
        [
            "B2, +Y wall: 10x (magenta) and 40x (green), shift (+1.0, +2.0) um applied",
            "B2, -Y wall: 10x (magenta) and 40x (green), shift (+1.0, +2.0) um applied",
        ]
    )
    seen: list[str] = []

    def image(page: Any) -> dict[str, Any]:
        seen.append(next(titles))
        return {"title": seen[-1]}

    monkeypatch.setattr(snap, "_tool_image", image)
    page = _ToolPage()

    snap._wait_for_the_shift_picture(page, applied=True, edge="B2, -Y wall:")

    assert len(seen) == 2


def test_the_shift_states_go_through_their_presses_in_order_and_the_short_one_puts_the_viewport_back(
    snap, monkeypatch
) -> None:
    order: list[str] = []
    stand = _fake_stand()

    def button(page: Any, css: str, label: str) -> MagicMock:
        found = MagicMock()
        found.click.side_effect = lambda **kw: order.append(f"click:{label}")
        return found

    monkeypatch.setattr(snap, "_press_the_shift", lambda page: order.append("press"))
    monkeypatch.setattr(snap, "_group_button", button)
    monkeypatch.setattr(snap, "_short_page", lambda page: order.append("short"))
    monkeypatch.setattr(
        snap, "_after_short", lambda page, stand: order.append("viewport back")
    )
    monkeypatch.setattr(snap, "_mouse_away", lambda page: order.append("mouse away"))
    monkeypatch.setattr(
        snap,
        "_wait_for_the_shift_picture",
        lambda page, *, applied, edge="": order.append(f"wait applied={applied}"),
    )
    monkeypatch.setattr(snap, "_shift_readings", lambda page: [("title", "t")])

    def another(page: Any) -> list[tuple[str, str]]:
        order.append("another edge")
        return [("another edge", "B2 -Y")]

    monkeypatch.setattr(snap, "_pick_another_edge", another)
    page = _ToolPage()

    assert snap._act_tool_shift(page, stand) == [
        ("title", "t"),
        ("another edge", "B2 -Y"),
    ]
    # The other edge is read, and left for the first, before the view's own readings.
    assert order == ["press", "wait applied=True", "another edge"]

    # At the stand's height the page is shrunk before the toggle is pressed, so that the view is
    # laid out short and never resized under the photograph; the after-action puts it back.
    order.clear()
    assert snap._act_tool_shift_620(page, stand) == [("title", "t")]
    assert order == [
        "press",
        "short",
        "click:Without the shift",
        "wait applied=False",
        "mouse away",
    ]
    order.clear()
    assert snap._after_tool_shift_620(page, stand) == []
    assert order == ["viewport back"]

    # A failure after the shrink puts the viewport back at once and goes on raising.
    order.clear()

    def refused(page: Any, *, applied: bool) -> None:
        raise snap.ChainFailedError("the shift view drew no picture")

    monkeypatch.setattr(snap, "_wait_for_the_shift_picture", refused)
    with pytest.raises(snap.ChainFailedError, match="drew no picture"):
        snap._act_tool_shift_620(page, stand)
    assert order[-1] == "viewport back"


@pytest.mark.parametrize(
    ("found", "size"),
    [
        # 612 px for 100 units over a range of 100: 6.12 px a unit, both ways.
        (FILLS_HEIGHT, (612.0, 612.0)),
        # The y range wider than the picture: it is drawn smaller than its frame's height.
        ({**FILLS_HEIGHT, "y0": -10.0, "y1": 110.0}, (612.0, 612.0 * 100 / 120)),
        # The y range flipped by the figure (row 0 on top): a span is a span.
        ({**FILLS_HEIGHT, "y0": 100.0, "y1": 0.0}, (612.0, 612.0)),
        # A part the browser did not give, or a range with no span, is not guessed.
        ({k: v for k, v in FILLS_HEIGHT.items() if k != "inner_height"}, None),
        ({**FILLS_HEIGHT, "x1": FILLS_HEIGHT["x0"]}, None),
        ({**FILLS_HEIGHT, "dw": 0.0}, None),
        ({}, None),
    ],
)
def test_the_pictures_drawn_size_is_its_units_over_the_frame_ranges(
    snap, found: dict[str, Any], size: tuple[float, float] | None
) -> None:
    drawn = snap.drawn_size(found)
    if size is None:
        assert drawn is None
    else:
        assert drawn == pytest.approx(size)


@pytest.mark.parametrize(
    ("found", "verdict"),
    [
        (FILLS_HEIGHT, "yes (drawn 612 x 612 px in an inner frame 780 x 612 px)"),
        # 1 px short of the height is within the 2 px of the plan, 3 px is not.
        (
            {**FILLS_HEIGHT, "y1": 100.0 + 100.0 / 612.0},
            "yes (drawn 612 x 611 px in an inner frame 780 x 612 px)",
        ),
        (
            {**FILLS_HEIGHT, "y1": 100.0 + 3 * 100.0 / 612.0},
            "NO (drawn 612 x 609 px in an inner frame 780 x 612 px)",
        ),
        ({**FILLS_HEIGHT, "y0": -10.0, "y1": 110.0}, "NO (drawn 612 x 510 px"),
        # The height is the frame's, but the width is not in proportion: the picture is stretched
        # (what a padding on one range alone drew: a round well 564 x 620 px).
        (
            {**FILLS_HEIGHT, "x0": 0.0, "x1": 780.0 / 564.0 * 100.0},
            "NO (drawn 564 x 612 px in an inner frame 780 x 612 px, the picture is stretched)",
        ),
        ({}, "?"),
    ],
)
def test_the_picture_fills_the_height_when_its_drawn_height_is_the_frames_within_two_pixels(
    snap, found: dict[str, Any], verdict: str
) -> None:
    assert snap.TOOL_FILL_PX == 2.0
    assert snap.TOOL_ASPECT_TOLERANCE == 0.01
    assert snap.picture_fills_height(found).startswith(verdict)


def test_the_choice_state_answers_the_scan_objectives_focus_only_when_no_state_did_then_waits_and_reads_the_screen(
    snap,
) -> None:
    # The recipe waits at the focus question of the scan objective (version 9, #988). The state
    # `tool-going-offline` presses *In focus: go on* since #1042 (m5 §30.15 D108): the choice
    # presses it only when the page still draws it, that state having not run.
    page = _ChoicePage(
        snap,
        shown={snap.TOOL_FOCUSED, snap.TOOL_SAVE_LIST, snap.TOOL_CHOOSE_AGAIN},
        panes=[["strip", COUNTS_800, BAND_LINE_800, SHIFT_LINE]],
    )
    snap._act_tool_choice(page, _fake_stand())
    assert page.order == [f"click:{snap.TOOL_FOCUSED}"]

    page = _ChoicePage(snap, panes=[["strip", COUNTS_800, BAND_LINE_800, SHIFT_LINE]])

    readings = snap._act_tool_choice(page, _fake_stand())

    # The focus question was answered by the going screen's state: nothing is pressed.
    assert page.order == []
    # No poll when the screen is there at the first look: the picture's rest alone.
    assert page.waits == [snap.TOOL_SHORT_SETTLE_MS]
    assert readings == [
        ("counts", COUNTS_800),
        ("band in use", BAND_LINE_800),
        ("band typed", "800"),
        ("well select", "B3: 10 fields, 10 objects, B2: 5 fields, 5 objects"),
        ("figure title", "B3: the choice at 800 um"),
        ("figure inner", "780 x 612 px"),
        (
            "picture fills the inner height",
            "yes (drawn 612 x 612 px in an inner frame 780 x 612 px)",
        ),
        ("shift", SHIFT_LINE),
    ]


def test_the_choice_state_says_none_for_a_line_the_page_does_not_draw(snap) -> None:
    page = _ChoicePage(snap, panes=[["strip", COUNTS_800]])
    page.image = {}
    page.options = []

    readings = dict(snap._act_tool_choice(page, _fake_stand()))

    assert readings["band in use"] == "none"
    assert readings["shift"] == "none"
    assert readings["well select"] == "none"
    assert readings["figure title"] == "?"
    assert readings["figure inner"] == "?"
    assert readings["picture fills the inner height"] == "?"


def test_the_choice_state_polls_while_the_save_button_waits_or_the_counts_are_not_drawn(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    # No counts line yet, then the line with *Save* still disabled (a choice is being made),
    # then both.
    page = _ChoicePage(
        snap,
        clock=clock,
        panes=[["strip"], ["strip", COUNTS_800], ["strip", COUNTS_800]],
    )
    page.disabled.add(snap.TOOL_SAVE_LIST)
    page.on_wait = lambda count: (
        page.disabled.discard(snap.TOOL_SAVE_LIST) if count == 2 else None
    )

    snap._act_tool_choice(page, _fake_stand())

    assert page.waits == [500, 500, snap.TOOL_SHORT_SETTLE_MS]


def test_the_choice_state_that_finds_the_ended_screen_says_its_words(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ChoicePage(
        snap,
        shown={snap.TOOL_TRY_AGAIN},
        clock=clock,
        panes=[["strip", "This step did not finish.", "route: chose no field"]],
    )

    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_choice(page, _fake_stand())

    assert str(caught.value) == (
        "the tool's recipe ended on its ended screen while the page waited for the "
        "choice of the fields: This step did not finish. | route: chose no field"
    )
    assert page.waits == []


def test_the_choice_state_that_never_comes_says_what_the_page_held(
    snap, monkeypatch
) -> None:
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ChoicePage(
        snap, shown=set(), clock=clock, panes=[["strip", "Step 12 of 17"]]
    )

    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_choice(page, _fake_stand())

    assert str(caught.value) == (
        f"the choice of the fields did not appear within {snap.TOOL_SCAN_TIMEOUT_S} s "
        "(the panes: Step 12 of 17)"
    )
    assert clock.now == pytest.approx(snap.TOOL_SCAN_TIMEOUT_S, abs=1.0)


FIELDS_TITLE = "The 72 fields and their route"
STILL = "The stand does not move: smc is working on what it already measured."


def test_the_going_offline_state_answers_the_focus_then_waits_for_the_still_line_and_the_fields_title(
    snap, monkeypatch
) -> None:
    # m5 §30.15 D103, D108 (#1042): the step that moves nothing says so. The state presses the
    # scan objective's focus question and polls until the working panel says it **and** the
    # step is the fields' one (the line is also the cells step's, and `route` is the one that
    # lasts), never a fixed delay (FM-162).
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _CardPage(
        shown={snap.TOOL_FOCUSED},
        clock=clock,
        chip="Working",
        card=(FIELDS_TITLE, STILL, "12 s so far"),
        panes=[
            ["strip", "Check the cells", STILL],
            ["strip", FIELDS_TITLE],
            ["strip", FIELDS_TITLE, STILL, "12 s so far"],
        ],
    )

    readings = snap._act_tool_going_offline(page, _fake_stand())

    assert page.order == [f"click:{snap.TOOL_FOCUSED}"]
    assert page.waits == [snap.TOOL_DRY_POLL_MS] * 2
    assert page.polls == 3
    assert readings == [
        ("chip", "Working"),
        ("panel", f"{FIELDS_TITLE} | {STILL} | 12 s so far"),
    ]


def test_the_going_offline_state_says_the_words_of_an_ended_screen_at_once(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _CardPage(
        shown={snap.TOOL_FOCUSED, snap.TOOL_TRY_AGAIN},
        clock=clock,
        panes=[["strip", "This step did not finish.", "route: chose no field"]],
    )
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_going_offline(page, _fake_stand())
    assert str(caught.value) == (
        "the tool's recipe ended on its ended screen while the page waited for the "
        "fields' going screen: This step did not finish. | route: chose no field"
    )
    assert page.waits == []


def test_the_going_offline_state_that_never_says_the_still_line_names_it_and_what_the_page_held(
    snap, monkeypatch
) -> None:
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _CardPage(
        shown={snap.TOOL_FOCUSED}, clock=clock, panes=[["strip", FIELDS_TITLE]]
    )
    with pytest.raises(snap.ChainFailedError) as caught:
        snap._act_tool_going_offline(page, _fake_stand())
    words = str(caught.value)
    assert snap.TOOL_STILL_LINE in words
    assert f"within {snap.TOOL_SCAN_TIMEOUT_S} s" in words
    assert f"(the panes: {FIELDS_TITLE})" in words
    assert clock.now == pytest.approx(snap.TOOL_SCAN_TIMEOUT_S, abs=1.0)


def test_the_going_offline_state_reads_the_panel_again_a_tick_later(snap) -> None:
    page = _CardPage(card=(FIELDS_TITLE, STILL, "13 s so far"))
    assert snap._after_tool_going_offline(page, _fake_stand()) == [
        ("panel a tick later", f"{FIELDS_TITLE} | {STILL} | 13 s so far")
    ]
    assert page.waits == [snap.SETTLE_MS]
    # A step that ended meanwhile leaves no panel: the line says so.
    ended = MagicMock()
    ended.locator.return_value.count.return_value = 0
    assert snap._after_tool_going_offline(ended, _fake_stand()) == [
        ("panel a tick later", "none")
    ]
    assert snap.TOOL_ACTIONS["tool-going-offline"] is snap._act_tool_going_offline
    assert (
        snap.TOOL_AFTER_ACTIONS["tool-going-offline"] is snap._after_tool_going_offline
    )


def test_the_band_state_types_the_band_with_no_enter_and_presses_the_button_the_way_a_hand_does(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    # The old choice's counts stay until the new one is drawn: the wait is for the typed band.
    page = _ChoicePage(
        snap,
        clock=clock,
        panes=[
            ["strip", COUNTS_800],
            ["strip", COUNTS_1500, BAND_LINE_800],
        ],
    )

    readings = dict(snap._act_tool_choice_band(page, _fake_stand()))

    # The number is typed (``fill``: the input's own event, no Enter), then the mouse moves to
    # the middle of the button and goes down, rests and comes up.
    assert page.order == ["fill:1500", "move:185,255", "down", "up"]
    assert page.waits == [snap.TOOL_PRESS_MS, 500, snap.TOOL_SHORT_SETTLE_MS]
    assert snap.TOOL_PRESS_MS > 0
    assert readings["counts"] == COUNTS_1500
    assert readings["band typed"] == "1500"


def test_the_band_state_says_so_when_the_page_draws_no_choose_again_button(
    snap,
) -> None:
    page = _ChoicePage(snap)
    page.box = None

    with pytest.raises(snap.ChainFailedError, match="draws no 'Choose again' button"):
        snap._act_tool_choice_band(page, _fake_stand())

    # Nothing was pressed.
    assert "down" not in page.order


def test_the_choice_states_leave_the_screen_as_it_is_and_the_drive_stops_the_tool_last(
    snap, monkeypatch, tmp_path
) -> None:
    assert snap._after_tool_choice(_ChoicePage(snap), _fake_stand()) == []
    assert snap.TOOL_AFTER_ACTIONS["tool-choice"] is snap._after_tool_choice
    assert snap.TOOL_AFTER_ACTIONS["tool-choice-band"] is snap._after_tool_choice
    assert snap.TOOL_ACTIONS["tool-choice"] is snap._act_tool_choice
    assert snap.TOOL_ACTIONS["tool-choice-band"] is snap._act_tool_choice_band

    # The server's last act is a STOP, whatever the last state did (the recipe goes on by
    # itself after the map, and a scan left going ends with the server killed): once for
    # the scan server, never for the dry-run one, which has no scan.
    stops: list[str] = []
    monkeypatch.setattr(snap, "_stop_the_tool", lambda page: stops.append("stop"))
    monkeypatch.setattr(
        snap,
        "TOOL_ACTIONS",
        {name: lambda p, s: [] for name in snap.TOOL_STATES},
    )
    monkeypatch.setattr(
        snap, "TOOL_AFTER_ACTIONS", {name: lambda p, s: [] for name in snap.TOOL_STATES}
    )
    monkeypatch.setattr(snap, "TOOL_NEEDS", {})
    for names, expected in (
        (snap.TOOL_SCAN_STATES, ["stop"]),
        (snap.TOOL_DRY_STATES, []),
    ):
        stops.clear()
        context = MagicMock()
        context.new_page.return_value = _fake_page()
        snap.drive_tool(
            SimpleNamespace(Error=_FakeError),
            context,
            port=1,
            plans=[snap.StatePlan(name, True) for name in names],
            stand=_fake_stand(),
            out=tmp_path,
        )
        assert stops == expected, names


def test_the_stop_of_the_tool_presses_the_headers_first_stop_button(snap) -> None:
    page = _ChoicePage(snap, shown={"STOP"})

    snap._stop_the_tool(page)

    assert page.order == ["click:STOP"]
    assert page.waits == [snap.SETTLE_MS]


def test_the_choice_states_are_read_by_their_parts_and_the_dark_server_serves_the_scan_states_of_the_demo_sample_stands_only(
    snap,
) -> None:
    for state in snap.TOOL_CHOICE_STATES:
        parts = snap._tool_parts(_ToolPage(), state)
        assert [name for name, _ in parts] == [
            "STOP",
            "Save the list for NIS-Elements",
            "band input",
            "Choose again",
            "well select",
            "picture",
        ]
    assert frozenset({"demo-sample", "demo-sample-rough"}) == snap.DARK_STANDS
    assert snap.DARK_SCRIPT == snap.ROOT / "scripts" / "dev" / "ui_snap_dark.py"
    assert snap.DARK_SCRIPT.is_file()


def test_the_rough_stand_takes_the_dark_scan_server(
    snap, monkeypatch, tmp_path
) -> None:
    # #1066: `demo-sample-rough` is `demo-sample` over a FakeCore that misbehaves, with the
    # same plate and recipe, so its scan states are served by the dark script (the cells the
    # survey finds, the calibrations at both objectives) and not by the plain server, whose
    # recipe would end at the survey with no field. `demo-zeiss` and the plain demo are not.
    commands: dict[str, list[list[str]]] = {}
    current: list[str] = []

    def popen(*args: Any, **kwargs: Any) -> MagicMock:
        commands.setdefault(current[0], []).append(list(args[0]))
        child = MagicMock()
        child.wait.return_value = 0
        return child

    def drive(pw, context, **kw: Any) -> tuple[list, list, Counter]:
        return [], [], Counter()

    monkeypatch.setattr(snap, "drive", drive)
    monkeypatch.setattr(snap, "drive_tool", lambda *a, **kw: ([], [], Counter()))
    monkeypatch.setattr(snap, "free_port", lambda: 1)
    monkeypatch.setattr(snap, "wait_for_serving", lambda server, log: None)
    monkeypatch.setattr(snap.subprocess, "Popen", popen)
    outcome = snap.StopOutcome("sigint", 0, 0.1, "stopped by SIGINT, exit 0", True)
    monkeypatch.setattr(snap, "stop_server", lambda server: outcome)
    monkeypatch.setattr(snap, "_say", lambda text="": None)
    dark_calls = _the_dark_profile_is_not_read(snap, monkeypatch)
    dark_runs: dict[str, int] = {}
    for name in ("demo-sample-rough", "demo-sample", "demo-zeiss"):
        current[:] = [name]
        before = len(dark_calls)
        out = tmp_path / name
        out.mkdir()
        args = snap.build_parser().parse_args(["--stand", name, "--out", str(out)])
        snap._serve_and_drive(
            args, SimpleNamespace(), MagicMock(), Path("/p"), out, out
        )
        dark_runs[name] = len(dark_calls) - before

    # The dark copy is made once, for the scan server, on both demo-sample stands.
    assert dark_runs["demo-sample-rough"] == dark_runs["demo-sample"] == 1
    assert dark_runs["demo-zeiss"] == 0
    for name in ("demo-sample-rough", "demo-sample"):
        through_the_script = [
            c for c in commands[name] if c[1:2] == [str(snap.DARK_SCRIPT)]
        ]
        assert [c[2] for c in through_the_script] == ["seed", "serve"], name
    assert not any(c[1:2] == [str(snap.DARK_SCRIPT)] for c in commands["demo-zeiss"])


@pytest.mark.parametrize("dry_run", [True, False])
def test_the_dark_server_is_started_through_its_script_with_the_servers_own_arguments(
    snap, dry_run: bool
) -> None:
    plain = snap.server_command(
        "py", Path("p.toml"), Path("run.json"), 5006, dry_run=dry_run
    )
    dark = snap.server_command(
        "py", Path("p.toml"), Path("run.json"), 5006, dry_run=dry_run, dark=True
    )

    assert plain[:3] == ["py", "-m", "smc.cli"]
    assert dark[:3] == ["py", str(snap.DARK_SCRIPT), "serve"]
    # What follows is the same, so the page served is the one the other servers serve.
    assert dark[3:] == plain[3:]
    assert plain[3:5] == ["ui", "plate"]
    assert ("--dry-run" in dark) is dry_run


def test_the_dark_profile_is_a_copy_with_the_cells_dark_and_the_original_is_untouched(
    snap, tmp_path
) -> None:
    from smc.hardware.profile import Profile

    original = snap.PROFILES_DIR / "demo-sample.toml"
    before = original.read_text(encoding="utf-8")

    copy = snap.dark_profile(original, tmp_path)

    assert copy == (tmp_path / "demo-sample-dark.toml").resolve()
    assert original.read_text(encoding="utf-8") == before
    loaded = Profile.load(copy)
    assert loaded.sample is not None
    assert loaded.sample.cell_radius_um == 6.0
    assert loaded.sample.cell_intensity == -2500.0
    # The 40x sees the plate 16 um to the right and 40 um above where the 10x does, so that the
    # shift view has a shift to apply (m5 §37 D9, #1056); the repository's profile has none.
    assert loaded.sample.objective_shift_um == {
        "Nikon 40X Plan Fluor ELWD": (16.0, -40.0)
    }
    untouched = Profile.load(original).sample
    assert untouched is not None
    assert untouched.objective_shift_um == {}
    # Nothing else of the profile changed: every other line is the original's.
    changed = [
        (a, b)
        for a, b in zip(
            before.splitlines(),
            copy.read_text(encoding="utf-8").splitlines(),
            strict=True,
        )
        if a != b
    ]
    assert len(changed) == 3
    assert {a.split("=")[0].strip(" #") for a, _ in changed} == {
        "cell_radius_um",
        "cell_intensity",
        "objective_shift_um",
    }


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # A profile rewritten with no such line, or with two: no quiet pass on bright cells.
        ("cell_radius_um", "cell_radius = "),
        ("# cell_intensity", "# cell_brightness"),
        # The shift line too: no shift to apply is a plate the shift view could not be tried on.
        ("# objective_shift_um", "# objective_offset_um"),
    ],
)
def test_a_profile_without_the_line_to_set_is_refused_so_the_cells_are_never_quietly_bright(
    snap, tmp_path, old: str, new: str
) -> None:
    text = (snap.PROFILES_DIR / "demo-sample.toml").read_text(encoding="utf-8")
    assert text.count(old) == 1
    broken = tmp_path / "broken.toml"
    broken.write_text(text.replace(old, new), encoding="utf-8")

    with pytest.raises(snap.ChainFailedError, match="has no single"):
        snap.dark_profile(broken, tmp_path)

    assert not (tmp_path / "broken-dark.toml").exists()


def test_a_profile_with_the_line_twice_is_refused(snap, tmp_path) -> None:
    text = (snap.PROFILES_DIR / "demo-sample.toml").read_text(encoding="utf-8")
    twice = tmp_path / "twice.toml"
    twice.write_text(text + "\ncell_radius_um = 3.0\n", encoding="utf-8")

    with pytest.raises(snap.ChainFailedError, match="has no single cell_radius_um"):
        snap.dark_profile(twice, tmp_path)


def test_the_dark_seed_is_one_run_of_its_script_and_a_failure_names_its_words(
    snap, monkeypatch, tmp_path
) -> None:
    seen: list[list[str]] = []

    def fails(command: list[str], **kwargs: Any) -> Any:
        seen.append(command)
        return SimpleNamespace(
            failure=lambda: (
                "camera-calibration at Nikon 40X Plan Fluor ELWD ended failed"
            )
        )

    monkeypatch.setattr(snap, "run_step", fails)
    stand = snap.Stand(
        "py", Path("p.toml"), tmp_path / "run.json", tmp_path / "chain.log", {}
    )

    with pytest.raises(snap.ChainFailedError, match="ended failed"):
        stand.run_dark_seed(tmp_path / "scratch.json")

    assert seen == [
        ["py", str(snap.DARK_SCRIPT), "seed", "p.toml", str(tmp_path / "scratch.json")]
    ]

    monkeypatch.setattr(
        snap, "run_step", lambda command, **kw: SimpleNamespace(failure=lambda: None)
    )
    stand.run_dark_seed(tmp_path / "scratch.json")


def test_the_dark_seed_without_times_says_so_to_its_script(
    snap, monkeypatch, tmp_path
) -> None:
    seen: list[list[str]] = []

    def passes(command: list[str], **kwargs: Any) -> Any:
        seen.append(command)
        return SimpleNamespace(failure=lambda: None)

    monkeypatch.setattr(snap, "run_step", passes)
    stand = snap.Stand(
        "py", Path("p.toml"), tmp_path / "run.json", tmp_path / "chain.log", {}
    )

    snap.keep_tool_calibrations(
        stand, tmp_path / "scratch.json", dark=True, times=False
    )

    assert seen == [
        [
            "py",
            str(snap.DARK_SCRIPT),
            "seed",
            "p.toml",
            str(tmp_path / "scratch.json"),
            "--no-times",
        ]
    ]


@pytest.mark.parametrize("state", ["tool-closed-short", "tool-focus-short"])
def test_a_short_tool_state_that_fails_leaves_the_next_one_at_the_runs_height(
    snap, monkeypatch, tmp_path, state: str
) -> None:
    page = _fake_page()

    def shrinks_and_fails(page: Any, stand: Any) -> list:
        page.set_viewport_size({"width": 1280, "height": 620})
        raise snap.ChainFailedError("the button was not found")

    monkeypatch.setattr(snap, "TOOL_ACTIONS", {state: shrinks_and_fails})
    # The state is walked alone: what it goes on from is not this test's.
    monkeypatch.setattr(snap, "TOOL_NEEDS", {})
    context = MagicMock()
    context.new_page.return_value = page
    records, _, _ = snap.drive_tool(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[snap.StatePlan(state, True)],
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert [(r.name, r.reached, r.reason) for r in records] == [
        (state, False, "the button was not found")
    ]
    assert page.set_viewport_size.call_args_list[-1].args == (
        {"width": 1280, "height": 800},
    )
    page.screenshot.assert_any_call(path=str(tmp_path / f"{state}-FAILED.png"))


def test_every_dry_run_state_says_the_button_the_page_drew_as_a_fact_of_the_summary(
    snap, monkeypatch, tmp_path
) -> None:
    assert set(snap.TOOL_AFTER_ACTIONS) == set(snap.TOOL_STATES)
    assert set(snap.TOOL_ACTIONS) == set(snap.TOOL_STATES)
    monkeypatch.setattr(
        snap, "TOOL_ACTIONS", {name: lambda p, s: [] for name in snap.TOOL_DRY_STATES}
    )
    page = _fake_page()
    by_role = page.get_by_role.side_effect

    def one_of_each(role: str, name: object = None, **kwargs: object) -> MagicMock:
        found = by_role(role, name=name, **kwargs)
        found.count.return_value = 1
        return found

    page.get_by_role.side_effect = one_of_each
    # The refusal's after-hook presses the suggestion button, which this page does not draw: its
    # own test (``test_the_folder_refused_state_presses_the_suggestion_button...``) says so.
    monkeypatch.setitem(
        snap.TOOL_AFTER_ACTIONS, "tool-folder-refused", snap._after_tool_folder
    )
    # The recipe select shows the last label chosen in it (`?` before any): `tool-recipe` chooses
    # the first recipe again and reads it back.
    chosen = ["?"]
    select = MagicMock()
    select.select_option.side_effect = lambda label: chosen.__setitem__(0, label)
    select.evaluate.side_effect = lambda script: chosen[0]
    everything_else = page.locator.return_value
    page.locator.side_effect = lambda selector: (
        select if selector == f".{snap.TOOL_RECIPE_CLASS} select" else everything_else
    )
    context = MagicMock()
    context.new_page.return_value = page
    records, _, _ = snap.drive_tool(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[snap.StatePlan(name, True) for name in snap.TOOL_DRY_STATES],
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert all(r.reached for r in records)
    # Every tool state says how wide its page is and what the rail says (m5 §38.4): the fake
    # page answers neither (``evaluate`` is no pair, and it draws no rail and no header row).
    look = [
        "page width: ?",
        "rail: not on the page",
        "rail time: not on the page",
        "tab title: ?",
        "header row: not on the page",
    ]
    button = "button: Connect the stand (enabled)"
    # The two focus states say how many *Whole plate* buttons the screen draws (#911).
    folder = [
        button,
        # The fake page has no input (``count()`` is 0): the reading says so, never a guess.
        "folder row: not on the page",
        "Use this folder button: enabled",
        "suggestion button: not on the page",
    ]
    assert [(r.name, r.facts) for r in records] == [
        ("tool-closed", [*look, button]),
        ("tool-closed-short", [*look, button]),
        # The recipe select's options and what it showed, then the button (the fake page's
        # select holds one pane and shows nothing it can read).
        (
            "tool-recipe",
            [*look, "recipe options: a pane", "recipe shown: ?", button],
        ),
        # The card's state says the buttons drawn and whether the recipe select is still there
        # (the fake page's holds no element of that class: the reading says so).
        ("tool-lacks", [*look, button, "recipe select: not on the page"]),
        ("tool-wells", [*look, button]),
        # The two folder states say the row's text and whether *Use this folder* can be pressed
        # (m5 §33 D13).
        ("tool-folder-refused", [*look, *folder]),
        ("tool-folder-used", [*look, *folder]),
        ("tool-focus", [*look, button, "Whole plate buttons: 1"]),
        ("tool-focus-short", [*look, button, "Whole plate buttons: 1"]),
        # The condenser's state reads the same two after its press, then the viewport is back.
        ("tool-focus-condenser", [*look, button, "Whole plate buttons: 1"]),
        # The done screen's line of where the plate was written, whole: the fake page draws none.
        ("tool-dry-end", [*look, button, "written line: not on the page"]),
    ]


def test_every_tool_state_reads_its_page_width_and_its_rail_where_it_was_photographed(
    snap, monkeypatch, tmp_path
) -> None:
    # m5 §38.4 (#1072, F1): a page wider than its window is a fact of the summary, not a thing a
    # state's x has to show; the rail's words say where the recipe is. Both are read **before**
    # an after-hook goes on from the state (``tool-ask-plane``'s hook answers its question).
    order: list[str] = []
    monkeypatch.setattr(snap, "TOOL_ACTIONS", {"tool-wells": lambda p, s: []})
    monkeypatch.setattr(
        snap,
        "TOOL_AFTER_ACTIONS",
        {"tool-wells": lambda p, s: order.append("after") or [("after", "x")]},
    )
    monkeypatch.setattr(snap, "TOOL_NEEDS", {})
    monkeypatch.setattr(
        snap,
        "_look_readings",
        lambda p: order.append("look") or [("page width", "1280 of 1280")],
    )
    page = _fake_page()
    context = MagicMock()
    context.new_page.return_value = page
    records, _, _ = snap.drive_tool(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[snap.StatePlan("tool-wells", True)],
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert order == ["look", "after"]
    assert records[0].facts == ["page width: 1280 of 1280", "after: x"]


def test_the_page_width_says_the_scroll_width_of_the_window_and_a_page_that_does_not_answer(
    snap,
) -> None:
    page = MagicMock()
    page.evaluate.return_value = [1360, 1280]
    assert snap._page_width(page) == "1360 of 1280"
    page.evaluate.return_value = None
    assert snap._page_width(page) == "?"


def test_the_rail_reads_as_its_words_and_says_when_the_page_draws_none(snap) -> None:
    page = MagicMock()
    page.locator.return_value.count.return_value = 0
    assert snap._rail_words(page) == "not on the page"
    # A rail with no words element is a rail of another shape: said, never guessed.
    host = MagicMock()
    host.count.return_value = 1
    host.first.locator.return_value.count.return_value = 0
    page.locator.return_value = host
    assert snap._rail_words(page) == "no words"
    host.first.locator.return_value.count.return_value = 1
    host.first.locator.return_value.first.inner_text.return_value = (
        "  Step 9 of 17:\n The focus map  "
    )
    assert snap._rail_words(page) == "Step 9 of 17: The focus map"
    page.locator.assert_called_with(f".{snap.TOOL_RAIL_CLASS}")
    host.first.locator.assert_called_with(f".{snap.TOOL_RAIL_WORDS_CLASS}")


def test_a_reading_of_the_look_that_fails_is_a_question_mark_and_never_a_state_not_reached(
    snap, monkeypatch
) -> None:
    def refuses(page: Any) -> str:
        raise RuntimeError("the page went away\nwith a second line")

    monkeypatch.setattr(snap, "_page_width", refuses)
    monkeypatch.setattr(snap, "_rail_words", lambda page: "Done: 17 of 17 steps")
    monkeypatch.setattr(snap, "_rail_time", refuses)
    monkeypatch.setattr(snap, "_tab_title", lambda page: "smc: done")
    monkeypatch.setattr(snap, "_header_row", refuses)
    assert snap._look_readings(MagicMock()) == [
        ("page width", "? (the page went away)"),
        ("rail", "Done: 17 of 17 steps"),
        ("rail time", "? (the page went away)"),
        ("tab title", "smc: done"),
        ("header row", "? (the page went away)"),
    ]


def test_the_header_rows_height_is_read_to_a_tenth_of_a_pixel(snap) -> None:
    # #1179: a header 1 px higher moved every screen down and was said by no line.
    page = MagicMock()
    page.locator.return_value.count.return_value = 0
    assert snap._header_row(page) == "not on the page"
    row = MagicMock()
    row.count.return_value = 1
    row.first.bounding_box.return_value = _box(0, 0, 1280, 41.09)
    page.locator.return_value = row
    assert snap._header_row(page) == "41.1 px"
    row.first.bounding_box.return_value = _box(0, 0, 1280, 42)
    assert snap._header_row(page) == "42.0 px"
    row.first.bounding_box.return_value = None
    assert snap._header_row(page) == "not drawn"
    page.locator.assert_called_with(f".{snap.TOOL_HEADER_CLASS}")


def test_a_tool_state_says_no_sticky_header_line(snap, monkeypatch) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    page.get_by_role.return_value.count.return_value = 0
    monkeypatch.setattr(snap, "_tool_parts", lambda page, state: [])
    monkeypatch.setattr(snap, "_frame_parts", lambda page: [])
    # The tool has no sticky header: the browser's walk for one reads 0.
    page.evaluate.return_value = 0

    for state in snap.TOOL_STATES:
        lines = snap._on_screen(page, state)
        assert not [line for line in lines if line.startswith("header:")], state
    # A bench state, on the same page, still says the sticky header's.
    assert "header: 0 px" in snap._on_screen(page, "snap")


def test_the_rails_time_and_the_tabs_title_read_as_they_are_drawn(snap) -> None:
    # m5 §40 D4, D7: the done screen draws no time, a page without a rail is said, and the
    # title is the browser's own.
    page = MagicMock()
    page.locator.return_value.count.return_value = 0
    assert snap._rail_time(page) == "not on the page"
    host = MagicMock()
    host.count.return_value = 1
    host.first.locator.return_value.count.return_value = 0
    page.locator.return_value = host
    assert snap._rail_time(page) == "none"
    host.first.locator.return_value.count.return_value = 1
    host.first.locator.return_value.first.inner_text.return_value = (
        "  about 4 min\n left  "
    )
    assert snap._rail_time(page) == "about 4 min left"
    page.locator.assert_called_with(f".{snap.TOOL_RAIL_CLASS}")
    host.first.locator.assert_called_with(f".{snap.TOOL_RAIL_TIME_CLASS}")

    page.title.return_value = "smc: waiting for you"
    assert snap._tab_title(page) == "smc: waiting for you"
    page.title.return_value = None
    assert snap._tab_title(page) == "?"


def test_every_step_of_the_chain_is_started_with_the_stands_own_environment(
    snap, monkeypatch, tmp_path
) -> None:
    # The seeds are the real writers of the store: a step that took `os.environ` instead of
    # the Stand's environment would keep its calibration in the caller's store (FM-293),
    # whatever the server's own environment says.
    monkeypatch.setenv("SMC_STAND_DATA", "/real/store")
    seen: list[dict[str, str]] = []

    def run_step(command, **kw: Any):
        seen.append(dict(kw["env"]))
        return snap.StepOutcome("camera-calibration", 0, 0.1, "")

    monkeypatch.setattr(snap, "run_step", run_step)
    env = snap.child_env(os.environ, tmp_path / "stand-data")
    stand = snap.Stand(
        "py", Path("/p.toml"), Path("/work/run.json"), Path("/c.log"), env
    )
    stand.run_chain([snap.CALIBRATION_STEP])

    def failing_step(command, **kw: Any):
        seen.append(dict(kw["env"]))
        words = "x camera-calibration: the probe left the frame"
        return snap.StepOutcome("camera-calibration", 1, 0.1, words)

    monkeypatch.setattr(snap, "run_step", failing_step)
    stand.run_failing(snap.CALIBRATION_STEP)

    # The run of the chain and the run of a seed that must fail: both the Stand's.
    assert [e["SMC_STAND_DATA"] for e in seen] == [str(tmp_path / "stand-data")] * 2


def test_the_scripts_store_setting_is_the_stores_own_name(snap) -> None:
    from smc.plugins.kept import STAND_DATA_ENV

    assert snap._STAND_DATA_ENV == STAND_DATA_ENV


def _evaluating(answer: object) -> MagicMock:
    element = MagicMock()
    if isinstance(answer, Exception):
        element.evaluate.side_effect = answer
    else:
        element.evaluate.return_value = answer
    return element


def test_on_screen_measures_the_first_line_of_a_pane_and_never_guesses(
    snap, monkeypatch
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 620}
    page.get_by_role.return_value.count.return_value = 0

    def part(name: str, element: MagicMock) -> tuple[str, MagicMock]:
        found = MagicMock()
        found.count.return_value = 1
        found.first = element
        element.bounding_box.return_value = _box(10, 500, 380, 300)  # the whole pane
        return name, found

    parts = [
        # Three lines under the fold, the first one inside: the whole pane's box would say NO.
        part(snap.NUMBERS_PART, _evaluating(_box(10, 559, 7, 14))),
        # The first line below the fold: NO, with where.
        part(snap.FAILED_PART, _evaluating(_box(10, 640, 7, 14))),
    ]
    monkeypatch.setattr(snap, "_short_parts", lambda page, state: parts)
    for state in ("stand-620", "stand-failed-620"):
        # The new state's parts are the short page's too, not the frame's (#658).
        lines = snap._on_screen(page, state)
        assert lines[:2] == [
            "calibration numbers, first line: yes (y 559 to 573 of 620, x 10 to 17 of 1280)",
            "calibration failed, first line: NO (y 640 to 654 of 620, x 10 to 17 of 1280)",
        ], state
    # The browser's answer is read from the element's first text, through its shadow roots.
    assert "NodeFilter.SHOW_TEXT" in snap._FIRST_LINE_JS
    parts[0][1].first.evaluate.assert_called_with(snap._FIRST_LINE_JS)
    # A pane with no text drawn, one the browser refuses, and an answer that is no box: `not
    # drawn` for the first and `?` for the others, never the box of the whole pane.
    for answer, line in (
        (None, "not drawn"),
        (_FakeError("the page is closed"), "?"),
        ("tall", "?"),
        ({"x": 1, "y": 2}, "?"),
        (_box(10, True, 7, 14), "?"),
    ):
        parts[:] = [part(snap.NUMBERS_PART, _evaluating(answer))]
        assert snap._on_screen(page, "stand-620")[0] == (
            f"calibration numbers, first line: {line}"
        )
    # The other parts keep their own box: only the two panes are read by their first line.
    assert snap.FIRST_LINE_PARTS == (
        "calibration numbers, first line",
        "calibration failed, first line",
    )


# --- the guided states of the Wells and Scan screens (m5 §17.10.4, #445) ----------------


UPRIGHT = "A1 at the back left"
TURNED = "A1 at the front right"


def _recording_page(*, plate_lies: str = TURNED) -> tuple[MagicMock, list[str]]:
    """A page that writes what an action does, in order: a click by its name, a fill, a key, a wait by its text.

    *Connect* is enabled never, so the action does not click it (FM-162); a wait for a pane's
    text is ``wait:<text or pattern>`` and the wait for the strip to lose ``not connected`` is
    ``wait-detached:``. The *Plate lies* select offers the two options of a stand that says its
    sides, shows ``plate_lies`` (the ``turned`` state leaves it turned), and writes the option
    chosen as ``select:<label>``.
    """
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    order: list[str] = []

    def role(*args: object, **kwargs: object) -> MagicMock:
        name = kwargs.get("name")
        found = MagicMock()
        found.is_enabled.return_value = False
        found.click.side_effect = lambda: order.append(
            f"click:{getattr(name, 'pattern', name)}"
        )
        return found

    def filtered(*, has_text: object) -> MagicMock:
        label = getattr(has_text, "pattern", has_text)
        found = MagicMock()
        found.first.wait_for.side_effect = lambda **kw: order.append(f"wait:{label}")
        found.wait_for.side_effect = lambda **kw: order.append(f"wait-detached:{label}")

        def nth(index: int) -> MagicMock:
            item = MagicMock()
            item.wait_for.side_effect = lambda **kw: order.append(
                f"wait-nth{index}:{label}"
            )
            return item

        found.nth.side_effect = nth
        return found

    page.get_by_role.side_effect = role
    page.locator.return_value.filter.side_effect = filtered
    box = page.get_by_label.return_value
    box.fill.side_effect = lambda text: order.append(f"fill:{text}")
    box.press.side_effect = lambda key: order.append(f"press:{key}")
    box.wait_for.side_effect = lambda **kw: order.append("wait-select")
    box.locator.return_value.all_inner_texts.return_value = [f" {UPRIGHT} ", TURNED]
    box.evaluate.return_value = f" {plate_lies} "
    box.select_option.side_effect = lambda label: order.append(f"select:{label}")
    return page, order


def test_the_wells_laid_out_state_clicks_the_pages_own_buttons_and_ends_on_texts(
    snap,
) -> None:
    page, order = _recording_page()
    assert snap.ACTIONS["wells-laid-out"] is snap._act_wells_laid_out
    snap._act_wells_laid_out(page, _no_chain())
    # The guided path, by the screens' own buttons: Plate, the plate declared upright (the
    # `turned` state left it turned, and the sample's centres are refused for a plate that lies
    # turned) with the wait for its outcome, *Register the plate* and the wait for its outcome
    # line, Wells, the two wells, *Lay out the fields* and the waits for its outcome and for
    # the count of the known block: every wait is for a text the server draws when its run
    # ends (FM-162), never a delay.
    assert order == [
        r"wait-detached:\| not connected\b",
        r"click:^2\. Plate",
        "wait-select",
        f"select:{UPRIGHT}",
        "wait:Plate orientation done",
        "click:Register the plate",
        "wait:Registration done",
        r"click:^3\. Wells",
        "fill:B2,B11",
        "press:Enter",
        "click:Lay out the fields",
        "wait:Field layout done",
        r"wait:Fields: \d+ in 2 wells",
    ]
    page.wait_for_timeout.assert_not_called()


def test_the_wells_laid_out_state_types_the_two_wells_of_the_stands_own_plate(
    snap,
) -> None:
    # B11 is no well of a 24-well plate: `demo-zeiss` types B2 and B5 (#893).
    page, order = _recording_page()
    snap._act_wells_laid_out(page, _fake_stand(sample=snap.DEMO_ZEISS_SAMPLE))
    assert "fill:B2,B5" in order
    assert "fill:B2,B11" not in order
    assert order[-1] == r"wait:Fields: \d+ in 2 wells"


def test_the_wells_laid_out_state_leaves_a_plate_that_is_already_upright_alone(
    snap,
) -> None:
    # A run with `--no-results` never turns the plate: no switch, and no wait for a run that
    # was never started.
    page, order = _recording_page(plate_lies=UPRIGHT)
    snap._act_wells_laid_out(page, _no_chain())
    assert order[:4] == [
        r"wait-detached:\| not connected\b",
        r"click:^2\. Plate",
        "wait-select",
        "click:Register the plate",
    ]
    assert not [line for line in order if line.startswith("select:")]
    assert "wait:Plate orientation done" not in order
    page.wait_for_timeout.assert_not_called()


def test_declare_upright_selects_the_first_option_whatever_its_words(snap) -> None:
    # The usual pose is the select's first option on every stand (m5 §26 D4), and no option
    # says *Turned* any more (D3): the first is chosen by its place, not by a word. A page
    # left on the second option goes back to the first, and waits for the run's outcome.
    page, order = _recording_page(plate_lies="A1 at the front right")
    box = page.get_by_label.return_value
    # A stand whose usual pose is the one in the stage's terms turned: its first option is
    # the one that used to be called turned.
    box.locator.return_value.all_inner_texts.return_value = [
        "",
        " A1 at the back left ",
        "A1 at the front right",
    ]
    snap._declare_upright(page)
    assert order == [
        "wait-select",
        "select:A1 at the back left",
        "wait:Plate orientation done",
    ]


def test_declare_upright_leaves_the_first_option_alone(snap) -> None:
    page, order = _recording_page(plate_lies="A1 at the back left")
    snap._declare_upright(page)
    assert order == ["wait-select"]


def test_the_scanned_state_starts_the_scan_and_waits_for_its_own_outcome(snap) -> None:
    page, order = _recording_page()
    assert snap.ACTIONS["scanned"] is snap._act_scanned
    snap._act_scanned(page, _no_chain())
    # `Scan done` is not in `Field layout done`: the wait is for the scan's own outcome line.
    assert order == [r"click:^4\. Scan", "click:Start the scan", "wait:Scan done"]
    assert "scan done" not in "field layout done in 0.0 s"
    page.wait_for_timeout.assert_not_called()


def test_the_results_all_state_opens_results_waits_for_the_done_row_runs_all_and_waits_for_the_outcome(
    snap,
) -> None:
    page, order = _recording_page()
    assert snap.ACTIONS["results-all"] is snap._act_results_all
    snap._act_results_all(page, _no_chain())
    # The click on the button comes after the wait for the redrawn row (the screen is swapped by
    # the server), and the last wait is the strip's own `Run all that are left: done`: no delay anywhere (FM-162).
    assert order == [
        r"click:^5\. Results",
        f"wait-nth1:{snap.DONE_ROW.pattern}",
        "click:Run all that are left",
        "wait:Run all that are left: done",
    ]
    page.wait_for_timeout.assert_not_called()
    # The button is found by its whole name: no row's *Run* answers to it.
    page.get_by_role.assert_any_call("button", name="Run all that are left", exact=True)


def test_the_results_screens_words_are_the_guides(snap) -> None:
    from smc.ui.guide import (
        FILES_HEADING,
        RESULT_NAMES,
        RESULT_TOOLS,
        RUN_ALL_LABEL,
    )

    # The script imports nothing of smc at import, so its copy of the words is pinned.
    assert tuple(RESULT_NAMES[tool] for tool in RESULT_TOOLS) == snap.RESULT_ROWS
    assert snap.RUN_ALL == RUN_ALL_LABEL
    assert snap.FILES_HEADING == FILES_HEADING


def test_the_done_row_pattern_matches_a_state_line_and_not_the_chains_line(
    snap,
) -> None:
    assert snap.DONE_ROW.search("Done 2026-11-12 09:30:00 UTC")
    assert snap.DONE_ROW.search("Done 2026-11-12 09:30:00 UTC (dry run)")
    # The chain's own line is `Done: ...`, the files block's `Scan frames: ...`.
    assert not snap.DONE_ROW.search("Done: Count the cells, Density per well.")
    assert not snap.DONE_ROW.search("Ready")
    assert not snap.DONE_ROW.search("Not usable: Done 2026-11-12")


def test_the_results_parts_are_the_frames_and_the_screens_title_and_run_all(
    snap,
) -> None:
    page = MagicMock()
    parts = dict(snap._results_parts(page))
    assert list(parts) == [
        "STOP",
        "step bar",
        "map",
        "image",
        "drive bar",
        "title",
        "first action",
    ]
    page.get_by_role.assert_any_call("button", name="Run all that are left", exact=True)
    page.locator.return_value.filter.assert_any_call(has_text=re.compile(r"^Results$"))


def test_on_screen_reads_the_results_parts_of_results_all_and_only_there(
    snap, monkeypatch
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    page.get_by_role.return_value.count.return_value = 0
    found = MagicMock()
    found.count.return_value = 1
    # The button past the page's bottom: what the summary must say as NO.
    found.first.bounding_box.return_value = _box(10, 150, 170, 31)
    title = MagicMock()
    title.count.return_value = 1
    title.first.bounding_box.return_value = _box(10, 142, 370, 17)
    monkeypatch.setattr(
        snap, "_results_parts", lambda page: [("title", title), ("first action", found)]
    )
    assert snap._on_screen(page, "results-all") == [
        "title: yes (y 142 to 159 of 800, x 10 to 380 of 1280)",
        "first action: yes (y 150 to 181 of 800, x 10 to 180 of 1280)",
        "offsets block: not on this screen",
    ]
    # Another state reads the frame's parts, as before.
    monkeypatch.setattr(snap, "_frame_parts", lambda page: [("STOP", title)])
    assert snap._on_screen(page, "snap") == [
        "STOP: yes (y 142 to 159 of 800, x 10 to 380 of 1280)",
        "offsets block: not on this screen",
    ]


def test_the_enlarged_parts_are_the_bars_own_stop_the_image_and_the_drive_bar(
    snap,
) -> None:
    page = MagicMock()
    parts = dict(snap._enlarged_parts(page))
    assert list(parts) == ["second STOP", "image", "drive bar"]
    # The strip's STOP is in the header and always in the window: the one to look for is the
    # LAST button of that name (the bar's own, after the header in the DOM), and the image is
    # the last figure (the map's is the first).
    assert parts["second STOP"] is page.get_by_role.return_value.last
    page.get_by_role.assert_any_call("button", name="STOP")
    assert parts["image"] is page.locator.return_value.last
    page.locator.assert_any_call(".bk-Figure")
    page.get_by_role.assert_any_call("button", name=snap._DRIVE_TOGGLE)


def test_on_screen_reads_the_enlarged_parts_of_enlarged_and_only_there(
    snap, monkeypatch
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    page.get_by_role.return_value.count.return_value = 0
    stop = MagicMock()
    stop.count.return_value = 1
    stop.first.bounding_box.return_value = _box(10, 5, 58, 31)
    # The bar's STOP past the page's top, as an overlay that scrolled would put it: NO.
    away = MagicMock()
    away.count.return_value = 1
    away.first.bounding_box.return_value = _box(0, -40, 1280, 433)
    monkeypatch.setattr(
        snap, "_enlarged_parts", lambda page: [("second STOP", stop), ("image", away)]
    )
    assert snap._on_screen(page, "enlarged") == [
        "second STOP: yes (y 5 to 36 of 800, x 10 to 68 of 1280)",
        "image: NO (y -40 to 393 of 800, x 0 to 1280 of 1280)",
        "offsets block: not on this screen",
    ]
    # Another state reads the frame's parts, as before.
    monkeypatch.setattr(snap, "_frame_parts", lambda page: [("STOP", stop)])
    assert snap._on_screen(page, "snap") == [
        "STOP: yes (y 5 to 36 of 800, x 10 to 68 of 1280)",
        "offsets block: not on this screen",
    ]


def test_on_screen_reads_the_tool_parts_of_every_tool_state_and_says_the_zoom_below_the_fold_as_it_is(
    snap, monkeypatch
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    page.get_by_role.return_value.count.return_value = 0

    def drawn(box: dict[str, float]) -> MagicMock:
        found = MagicMock()
        found.count.return_value = 1
        found.first.bounding_box.return_value = box
        return found

    # The focus screen as measured (2026-12-09, #859): the zoom's box runs from y 515 to 815 of
    # an 800 px window, so its lower part is under the fold, and the summary must say NO.
    parts = [
        ("whole plate", drawn(_box(0, 234, 640, 240))),
        ("zoom", drawn(_box(0, 515, 640, 300))),
        ("image", drawn(_box(640, 82, 640, 630))),
    ]
    asked: list[str] = []

    def tool_parts(page: Any, state: str) -> list:
        asked.append(state)
        return parts

    def bench_parts(page: Any) -> list:
        raise AssertionError("a tool state was measured with the bench's parts")

    monkeypatch.setattr(snap, "_tool_parts", tool_parts)
    monkeypatch.setattr(snap, "_frame_parts", bench_parts)
    for state in snap.TOOL_STATES:
        assert snap._on_screen(page, state) == [
            "whole plate: yes (y 234 to 474 of 800, x 0 to 640 of 1280)",
            "zoom: NO (y 515 to 815 of 800, x 0 to 640 of 1280)",
            "image: yes (y 82 to 712 of 800, x 640 to 1280 of 1280)",
            "offsets block: not on this screen",
        ]
    assert asked == list(snap.TOOL_STATES)


def test_a_tool_states_step_is_said_to_be_none_and_the_benchs_is_not(snap) -> None:
    page = MagicMock()
    page.viewport_size = None
    # No step button, no expert switch, no Wells box, no text pane: only what the state says.
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.filter.return_value.count.return_value = 0
    page.locator.return_value.all_inner_texts.return_value = []
    page.get_by_label.return_value.count.return_value = 0
    for state in snap.TOOL_STATES:
        assert snap._read_page(page, state)[0] == "(the tool's page has no step bar)"
    assert snap._read_page(page, "snap")[0] is None
    assert snap._read_page(page)[0] is None


def test_the_enlarged_state_looks_for_the_figure_and_the_pressed_class_by_these_selectors(
    snap,
) -> None:
    # A fake page accepts any selector, so a mistyped one passes every other test: the strings
    # the real page is read by are pinned (measured on Panel 1.11.1: `bk-Figure` is the figure's
    # host, a pressed Toggle's button has `bk-active`).
    page = _boxes_page(_BEFORE_BOX)
    assert snap._image_box(page) == _BEFORE_BOX
    page.locator.assert_called_once_with(".bk-Figure")
    acting = _boxes_page(_BEFORE_BOX)
    snap._act_enlarged(acting, _no_chain())
    acting.locator.assert_any_call("button.bk-active")
    after = _boxes_page(_BEFORE_BOX, _ENLARGED_BOX, _BEFORE_BOX)
    stand = _no_chain()
    snap._act_enlarged(after, stand)
    snap._after_enlarged(after, stand)
    selectors = {call.args[0] for call in after.locator.call_args_list}
    assert selectors == {".bk-Figure", "button.bk-active"}


def test_results_facts_say_the_rows_the_chain_line_and_the_files_or_that_they_are_not_on_the_page(
    snap,
) -> None:
    texts = [
        "Results",
        "Each step reads the one before. Run the next one, or all that are left.",
        "Done: Report, Export for NIS-Elements.",
        "Count the cells",
        "Done 2026-11-12 09:00:00 UTC",
        "Density per well",
        "Done 2026-11-12 09:00:01 UTC",
        "Route through the densest fields",
        "Done 2026-11-12 09:00:02 UTC",
        "Report",
        "Done 2026-11-12 09:00:03 UTC (dry run)",
        "Export for NIS-Elements",
        "Done 2026-11-12 09:00:04 UTC (dry run)",
        "Where the files are",
        "Scan frames: /run/scan\nReport: /run/report.html",
    ]
    assert snap.results_facts(texts) == [
        "row Count the cells: Done 2026-11-12 09:00:00 UTC",
        "row Density per well: Done 2026-11-12 09:00:01 UTC",
        "row Route through the densest fields: Done 2026-11-12 09:00:02 UTC",
        "row Report: Done 2026-11-12 09:00:03 UTC (dry run)",
        "row Export for NIS-Elements: Done 2026-11-12 09:00:04 UTC (dry run)",
        "chain: Done: Report, Export for NIS-Elements.",
        "files: Scan frames: /run/scan | Report: /run/report.html",
    ]
    # A pane the page did not draw is said, never guessed; a name that ends the list has no
    # state line after it.
    assert snap.results_facts(["Results", "Count the cells"]) == [
        "row Count the cells: not on the page",
        *(f"row {name}: not on the page" for name in snap.RESULT_ROWS[1:]),
        "chain: not on the page",
        "files: not on the page",
    ]
    assert snap.results_facts([]) == [
        *(f"row {name}: not on the page" for name in snap.RESULT_ROWS),
        "chain: not on the page",
        "files: not on the page",
    ]
    # The chain's line is the first that starts as one: running, done or stopped.
    assert snap.results_facts(["Running Count the cells (1 of 5)."])[-2] == (
        "chain: Running Count the cells (1 of 5)."
    )
    assert snap.results_facts(["Stopped at Report by STOP."])[-2] == (
        "chain: Stopped at Report by STOP."
    )


def test_the_summary_says_the_results_all_facts_in_their_order(snap) -> None:
    record = snap.StateRecord(
        name="results-all",
        reached=True,
        step="5. Results ✓",
        facts=["row Report: Done 2026-11-12 09:00:03 UTC (dry run)", "chain: Done."],
    )
    text = snap.format_summary(
        [record], server="stopped by SIGINT", server_errors=[], browser_errors=[]
    )
    lines = text.splitlines()
    start = lines.index("== results-all ==")
    assert lines[start : start + 5] == [
        "== results-all ==",
        "reached",
        "step: 5. Results ✓",
        "row Report: Done 2026-11-12 09:00:03 UTC (dry run)",
        "chain: Done.",
    ]


def test_no_action_clicks_a_tools_own_run_button(snap) -> None:
    # The skill's rule: the script presses the guided screens' three buttons, the Results
    # screen's *Run all that are left* and no tool's own *Run <tool>* (the expert view's, nor
    # a Results row's), nor Drive, STOP or Resume.
    import inspect

    for name, action in snap.ACTIONS.items():
        source = inspect.getsource(action)
        assert 'name="Run ' not in source, name
        assert "^Run " not in source, name
        for forbidden in ("Drive", "Resume", 'name="STOP"'):
            assert forbidden not in source.replace("Drive to", ""), (name, forbidden)
    buttons = set()
    for name in snap.GUIDED_STATES:
        page, order = _recording_page()
        snap.ACTIONS[name](page, _no_chain())
        buttons |= {
            line.removeprefix("click:") for line in order if line.startswith("click:")
        }
    assert {"Register the plate", "Lay out the fields", "Start the scan"} <= buttons


def test_the_guided_parts_are_the_frames_and_the_screens_title_and_first_action(
    snap,
) -> None:
    page = MagicMock()
    wells = {n: c for n, c in snap._guided_parts(page, "wells-laid-out")}
    assert list(wells) == [
        "STOP",
        "step bar",
        "map",
        "image",
        "drive bar",
        "title",
        "first action",
    ]
    page.get_by_role.assert_any_call("button", name="Lay out the fields")
    page.locator.return_value.filter.assert_any_call(has_text="Which wells?")
    # `wells-timed` is on the Wells screen too: the same title, the same first action.
    page = MagicMock()
    snap._guided_parts(page, "wells-timed")
    page.get_by_role.assert_any_call("button", name="Lay out the fields")
    page.locator.return_value.filter.assert_any_call(has_text="Which wells?")
    page = MagicMock()
    snap._guided_parts(page, "scanned")
    page.get_by_role.assert_any_call("button", name="Start the scan")
    page.locator.return_value.filter.assert_any_call(has_text="Scan B2 and B11")
    # `scan-focus-map` is on the Scan screen too: the same title, the same first action, which the
    # focus block now sits above.
    page = MagicMock()
    snap._guided_parts(page, "scan-focus-map")
    page.get_by_role.assert_any_call("button", name="Start the scan")
    page.locator.return_value.filter.assert_any_call(has_text="Scan B2 and B11")


def test_the_scan_screens_title_is_read_for_the_wells_of_the_stands_plate(snap) -> None:
    # The Scan screen's title names the plan's wells: B2 and B11 on `demo-sample`, B2 and B5 on
    # the 24-well plate of `demo-zeiss`. The Wells screen's stays the screen's own name.
    for state in ("scanned", "scan-focus-map"):
        page = MagicMock()
        snap._guided_parts(page, state, snap.DEMO_ZEISS_SAMPLE)
        page.locator.return_value.filter.assert_any_call(has_text="Scan B2 and B5")
    page = MagicMock()
    snap._guided_parts(page, "wells-laid-out", snap.DEMO_ZEISS_SAMPLE)
    page.locator.return_value.filter.assert_any_call(has_text="Which wells?")


def test_on_screen_hands_the_stands_sample_to_the_guided_parts(
    snap, monkeypatch
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    seen: list[object] = []

    def parts(page, state, sample):
        seen.append(sample)
        return []

    monkeypatch.setattr(snap, "_guided_parts", parts)
    monkeypatch.setattr(snap, "_header_height_px", lambda page: None)
    monkeypatch.setattr(snap, "_offsets_block_line", lambda page: "")
    snap._on_screen(page, "scanned", snap.DEMO_ZEISS_SAMPLE)
    assert seen == [snap.DEMO_ZEISS_SAMPLE]
    seen.clear()
    snap._read_page(page, "scanned", snap.DEMO_ZEISS_SAMPLE)
    assert seen == [snap.DEMO_ZEISS_SAMPLE]


def test_on_screen_reads_the_guided_parts_of_a_guided_state_and_only_there(
    snap, monkeypatch
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    page.get_by_role.return_value.count.return_value = 0

    def part(name: str, box: dict[str, float]) -> tuple[str, MagicMock]:
        found = MagicMock()
        found.count.return_value = 1
        found.first.bounding_box.return_value = box
        return name, found

    guided = [
        part("STOP", _box(1200, 5, 60, 30)),
        part("title", _box(10, 142, 370, 17)),
        # The first action past the page's bottom: what the summary must say as NO.
        part("first action", _box(10, 790, 120, 31)),
    ]
    monkeypatch.setattr(snap, "_guided_parts", lambda page, state, sample: guided)
    for state in ("wells-laid-out", "wells-timed", "scanned", "scan-focus-map"):
        assert snap._on_screen(page, state) == [
            "STOP: yes (y 5 to 35 of 800, x 1200 to 1260 of 1280)",
            "title: yes (y 142 to 159 of 800, x 10 to 380 of 1280)",
            "first action: NO (y 790 to 821 of 800, x 10 to 130 of 1280)",
            "offsets block: not on this screen",
        ]
    # A state that is not guided reads the frame's parts, as before.
    frame = _located({"STOP": _box(1200, 5, 60, 30)})
    monkeypatch.setattr(snap, "_frame_parts", lambda page: frame)
    assert snap._on_screen(page, "snap")[0] == (
        "STOP: yes (y 5 to 35 of 800, x 1200 to 1260 of 1280)"
    )
    # The frame's five parts, then the offsets block's line.
    assert len(snap._on_screen(page, "snap")) == 6


def test_scan_facts_say_the_progress_and_the_result_or_that_they_are_not_on_the_page(
    snap,
) -> None:
    texts = [
        "Scan B2 and B11",
        "72 fields at Nikon 10X S Fluor. STOP, at the top right, stops the scan.",
        "Field 72 of 72\nElapsed 0 s",
        "Scanned in a dry run: no frame was taken\nassumed: dry run: 72 fields walked",
    ]
    unread = "count cells: not read; not on the page; Start the scan not read"  # m5 §27.6, below
    assert snap.scan_facts(texts) == [
        "progress: Field 72 of 72 | Elapsed 0 s",
        "result: Scanned in a dry run: no frame was taken | assumed: dry run: 72 "
        "fields walked",
        unread,
    ]
    # A pane the page did not draw is said, never guessed.
    assert snap.scan_facts(["Scan B2 and B11"]) == [
        "progress: not on the page",
        "result: not on the page",
        unread,
    ]
    assert snap.scan_facts([]) == [
        "progress: not on the page",
        "result: not on the page",
        unread,
    ]


def test_scan_facts_say_the_count_cells_check_its_line_and_where_start_the_scan_is(
    snap,
) -> None:
    from smc.ui.guide import COUNT_CELLS_DRY

    texts = ["Scan B2 and B11", COUNT_CELLS_DRY, "Field 72 of 72\nElapsed 0 s"]
    readings = [
        ("default", "a reading of another state's, ignored"),
        (snap.COUNT_CELLS_CHECK, "unchecked, disabled"),
        (snap.START_THE_SCAN_BOX, "wholly inside the page (y 412 to 444 of 800)"),
    ]
    assert snap.scan_facts(texts, readings)[2] == (
        f"count cells: unchecked, disabled; {COUNT_CELLS_DRY}; Start the scan wholly "
        "inside the page (y 412 to 444 of 800)"
    )
    assert snap.state_facts("scanned", texts, readings) == snap.scan_facts(
        texts, readings
    )
    pairs = "With the cells settings of the Results screen: detector=blobs."
    assert snap.scan_facts([pairs], readings[1:2])[2] == (
        f"count cells: unchecked, disabled; {pairs}; Start the scan not read"
    )


def test_the_count_cells_words_are_the_guides(snap) -> None:
    from smc.ui.guide import COUNT_CELLS_DRY, COUNT_CELLS_LABEL, count_cells_note

    # The script imports nothing of smc at import, so its copy of the words is pinned.
    assert snap.COUNT_CELLS_LABEL == COUNT_CELLS_LABEL
    assert count_cells_note([]).startswith(snap.COUNT_CELLS_NOTE_STARTS[0])
    assert count_cells_note(["a=b"]).startswith(snap.COUNT_CELLS_NOTE_STARTS[0])
    assert COUNT_CELLS_DRY.startswith(snap.COUNT_CELLS_NOTE_STARTS[1])


@pytest.mark.parametrize(
    ("found", "said"),
    [
        ([True, False], "checked, enabled"),
        ([False, True], "unchecked, disabled"),
        (None, "not on the page"),
        (["yes", False], "not on the page"),
    ],
)
def test_the_scanned_state_reads_the_count_cells_check_as_the_page_answers(
    snap, found: Any, said: str
) -> None:
    page = MagicMock()
    page.evaluate.return_value = found
    page.viewport_size = {"width": 1280, "height": 800}
    page.get_by_role.return_value.bounding_box.return_value = {
        "y": 343.0,
        "height": 31.0,
    }
    readings = snap._act_scanned(page, MagicMock())
    assert readings == [
        (snap.COUNT_CELLS_CHECK, said),
        (snap.START_THE_SCAN_BOX, "wholly inside the page (y 343 to 374 of 800)"),
    ]
    # The label the page's script looks for is the check's own.
    assert page.evaluate.call_args.args[1] == snap.COUNT_CELLS_LABEL


def test_inside_the_page_says_a_box_wholly_inside_partly_out_or_not_drawn(
    snap,
) -> None:
    page = SimpleNamespace(viewport_size={"width": 1280, "height": 800})

    def box(y: float, height: float) -> Any:
        return SimpleNamespace(bounding_box=lambda: {"y": y, "height": height})

    assert snap._inside_the_page(page, box(412.0, 32.0)) == (
        "wholly inside the page (y 412 to 444 of 800)"
    )
    assert snap._inside_the_page(page, box(790.0, 32.0)) == (
        "NOT wholly inside the page (y 790 to 822 of 800)"
    )
    assert snap._inside_the_page(page, SimpleNamespace(bounding_box=lambda: None)) == (
        "not drawn"
    )


def test_the_summary_says_a_states_facts_after_what_is_on_screen(snap) -> None:
    record = snap.StateRecord(
        name="scanned",
        reached=True,
        step="4. Scan",
        texts=["Field 72 of 72"],
        on_screen=["title: yes (y 142 to 159 of 800, x 10 to 380 of 1280)"],
        facts=["progress: Field 72 of 72", "result: Scanned: 72 frames, 0 failed"],
    )
    text = snap.format_summary(
        [record], server="stopped by SIGINT", server_errors=[], browser_errors=[]
    )
    lines = text.splitlines()
    start = lines.index("== scanned ==")
    assert lines[start : start + 6] == [
        "== scanned ==",
        "reached",
        "step: 4. Scan",
        "on screen: title: yes (y 142 to 159 of 800, x 10 to 380 of 1280)",
        "progress: Field 72 of 72",
        "result: Scanned: 72 frames, 0 failed",
    ]


def test_only_the_scanned_wells_timed_and_results_all_states_carry_facts(
    snap, tmp_path
) -> None:
    page = _fake_page()
    records, _, _ = _drive(snap, tmp_path, page, lambda steps: None)
    by_name = {r.name: r for r in records}
    # The fake page's one pane is `a pane`: neither line is on it, and each says so.
    assert by_name["scanned"].facts[:2] == [
        "progress: not on the page",
        "result: not on the page",
    ]
    # The check's line is not on the fake page either, and its box is no box (m5 §27.6); the
    # check's own state is whatever the fake's mock answers.
    (count,) = by_name["scanned"].facts[2:]
    assert count.startswith("count cells: ")
    assert count.endswith("; not on the page; Start the scan not drawn")
    assert by_name["results-all"].facts == [
        *(f"row {name}: not on the page" for name in snap.RESULT_ROWS),
        "chain: not on the page",
        "files: not on the page",
    ]
    # `wells-timed` says its three reads, each as not on the page when the line is not.
    assert by_name["wells-timed"].facts == [
        "time (autofocus default): not on the page",
        "time (autofocus off): not on the page",
        "time (autofocus required): not on the page",
    ]
    # The two Stand states say their seed, and no other state says anything.
    assert by_name["stand-620"].facts == [
        "calibration seed: seeded by a real camera-calibration on the simulated stage"
    ]
    assert by_name["stand-failed-620"].facts == [
        f"failing calibration seed: {FAILING_SEED}"
    ]
    # `enlarged` says its three boxes; a fake page gives no box, and each says `?`, never a guess.
    assert by_name["enlarged"].facts == [
        "canvas before Enlarge: ?",
        "canvas enlarged: ?",
        "canvas after Reduce: ?; same box as before: ?",
    ]
    # `scan-focus-map` says the focus map pane, as not on the page when the page has none.
    assert by_name["scan-focus-map"].facts == ["focus map: not on the page"]
    # `well-framed` says the frame it clicked, the map's ranges and the image's title (m5 §24.6):
    # the fake page answers the probe with the same ranges every time.
    ranges = "x -60000 to 60000, y -40000 to 40000"
    assert by_name["well-framed"].facts == [
        "frame clicked: B2 B2_0000 at (9000.0, 4500.0)",
        f"map before: {ranges}",
        f"map framed: {ranges}; holds the well: yes",
        "image title after the click: B2 B2_0000; 3 cells",
        f"map after Whole plate: {ranges}; same ranges as before: yes",
    ]
    # `snap` says whether the Drive bar draws the condenser's select (m5 §31 D12): the fake page
    # has none by that label, and says so.
    assert by_name["snap"].facts == ["condenser row: not on the page"]
    assert [n for n, r in by_name.items() if r.facts] == [
        "snap",
        "enlarged",
        "results-all",
        "well-framed",
        "stand-620",
        "wells-timed",
        "scanned",
        "scan-focus-map",
        "stand-failed-620",
    ]


# --- `scan-focus-map`: the Scan screen's focus map lines with `map` typed (m5 §25, #634) ---


def test_the_focus_map_state_types_map_in_the_cell_focus_field_and_waits_for_the_pane(
    snap,
) -> None:
    page = MagicMock()
    order: list[str] = []

    def role(*args: object, **kwargs: object) -> MagicMock:
        found = MagicMock()
        found.click.side_effect = lambda: order.append(
            f"click:{getattr(kwargs.get('name'), 'pattern', kwargs.get('name'))}"
        )
        return found

    box = MagicMock()
    box.fill.side_effect = lambda text: order.append(f"fill:{text}")
    box.press.side_effect = lambda key: order.append(f"press:{key}")
    pane = MagicMock()
    pane.first.wait_for.side_effect = lambda **kw: order.append("wait:the pane")
    page.get_by_role.side_effect = role
    page.get_by_label.return_value = box
    page.locator.return_value.filter.return_value = pane

    assert snap.ACTIONS["scan-focus-map"] is snap._act_scan_focus_map
    assert snap._act_scan_focus_map(page, _no_chain()) is None

    # The Scan screen first (the step button is idempotent), then the field, Enter, and the wait
    # for the pane's own words: never a delay (FM-162).
    assert order == ["click:^4\\. Scan", "fill:map", "press:Enter", "wait:the pane"]
    page.get_by_label.assert_called_once_with(snap.CELL_FOCUS_FIELD, exact=True)
    (wait_for,) = page.locator.return_value.filter.call_args.kwargs.values()
    assert wait_for is snap.FOCUS_MAP_LINE
    assert snap.CELL_FOCUS_FIELD == "cell_focus"
    # The page is never told to sleep: the state is an act and a wait for its text.
    page.wait_for_timeout.assert_not_called()


def test_the_script_pins_the_focus_map_names_to_the_page_and_the_guide(snap) -> None:
    from smc.ui.guide import (
        FOCUS_MAP_NONE,
        KeptMap,
        focus_map_lines,
    )
    from smc.ui.plate_page import _CELL_FOCUS_FIELD

    # The script imports nothing of smc at import: its copy of the field's label is the page's.
    assert _CELL_FOCUS_FIELD == ("scan", snap.CELL_FOCUS_FIELD)
    # Every first line `focus_map_lines` can say starts with one of the words the script reads, and
    # the pattern the state waits for finds each of them.
    kept = KeptMap(
        file="run.focus-map.json",
        wells=("B2",),
        objective="Nikon 10X S Fluor",
        scanned_utc=None,
        problem=None,
    )
    broken = KeptMap(
        file="run.focus-map.json",
        wells=(),
        objective=None,
        scanned_utc=None,
        problem="it holds no scan",
    )
    firsts = [
        focus_map_lines(cell_focus="map", typed_map="", kept=None, first_well="B2")[0],
        focus_map_lines(
            cell_focus="map", typed_map="x.json", kept=None, first_well="B2"
        )[0],
        focus_map_lines(cell_focus="map", typed_map="", kept=kept, first_well="B2")[0],
        focus_map_lines(cell_focus="map", typed_map="", kept=broken, first_well="B2")[
            0
        ],
    ]
    assert firsts[0] == FOCUS_MAP_NONE
    for first in firsts:
        assert first.startswith(snap.FOCUS_MAP_STARTS), first
        assert snap.FOCUS_MAP_LINE.search(first), first


def test_focus_map_facts_say_the_pane_with_its_lines_joined_or_that_it_is_not_on_the_page(
    snap,
) -> None:
    pane = (
        "No focus map kept yet: scan the wells with the autofocus locked first; the "
        "page keeps that scan as the map.\n"
        "Before you start: with Live, focus by eye on the cells near the centre of B11."
    )
    assert snap.focus_map_facts(["Scan B2 and B11", pane, "Field 72 of 72"]) == [
        "focus map: No focus map kept yet: scan the wells with the autofocus locked "
        "first; the page keeps that scan as the map. | Before you start: with Live, "
        "focus by eye on the cells near the centre of B11."
    ]
    assert snap.state_facts("scan-focus-map", [pane]) == snap.focus_map_facts([pane])
    # A kept map, a typed one and a file that cannot be read are the pane too.
    for first in (
        "Focus map: the scan of B2 at Nikon 10X S Fluor, kept by the page in run.json.",
        "Focus map: ten.json, typed on this page.",
        "The kept focus map run.focus-map.json cannot be read (it holds no scan).",
    ):
        assert snap.focus_map_facts([first]) == [f"focus map: {first}"]
    # A page that draws none is said so, never guessed.
    assert snap.focus_map_facts(["Scan B2 and B11"]) == ["focus map: not on the page"]
    assert snap.focus_map_facts([]) == ["focus map: not on the page"]


# --- `wells-timed`: the Wells screen's Time line under the three autofocus modes (m5 §17.12.12 D42, #592) ---

DEFAULT_LINE = (
    "Time: about 14 s, with the autofocus locked again in each well; about 13 s if it "
    "is off at the start"
)
OFF_LINE = "Time: about 13 s, with the autofocus not used"
REQUIRED_LINE = "Time: about 14 s, with the autofocus locked again in each well"


def _timed_page(
    *, fails_waiting_after: str | None = None
) -> tuple[MagicMock, list[str]]:
    """A page that writes what ``wells-timed`` does in order, and answers a read of the ``Time`` line with the next of the three.

    The block is a ``pre`` of several lines (the objective, the fields, the time), as the
    Wells screen's known block is, so that the action must pick the line out of it. A wait is
    ``wait:<text>`` for a pane that holds a text and ``wait-not:<text>`` for one that holds the
    ``Time`` line and not the last one read: the wait for the line to change, never a delay.
    ``fails_waiting_after`` is a line whose change never comes: the wait for the line to
    differ from it raises, as a Playwright timeout does.
    """
    page = MagicMock()
    order: list[str] = []
    reads = iter([DEFAULT_LINE, OFF_LINE, REQUIRED_LINE])

    def role(*args: object, **kwargs: object) -> MagicMock:
        found = MagicMock()
        found.click.side_effect = lambda: order.append(f"click:{kwargs.get('name')}")
        return found

    def filtered(*, has_text: object) -> MagicMock:
        label = getattr(has_text, "pattern", has_text)
        pane = MagicMock()
        pane.first.wait_for.side_effect = lambda **kw: order.append(f"wait:{label}")
        pane.first.inner_text.side_effect = lambda: (
            f"Objective: Nikon 10X S Fluor\nFields: 144 in 2 wells\n{next(reads)}"
        )

        def changed(*, has_not_text: str) -> MagicMock:
            later = MagicMock()

            def wait_for_the_change(**kw: object) -> None:
                order.append(f"wait-not:{has_not_text}")
                if has_not_text == fails_waiting_after:
                    raise _FakeError("Locator.wait_for: Timeout 10000ms exceeded.")

            later.first.wait_for.side_effect = wait_for_the_change
            return later

        pane.filter.side_effect = changed
        return pane

    page.get_by_role.side_effect = role
    page.locator.return_value.filter.side_effect = filtered
    box = page.get_by_label.return_value
    box.fill.side_effect = lambda text: order.append(f"fill:{text}")
    box.press.side_effect = lambda key: order.append(f"press:{key}")
    return page, order


def test_the_wells_timed_state_times_the_stand_first_then_reads_the_time_line_three_times(
    snap,
) -> None:
    page, order = _timed_page()
    stand = SimpleNamespace(
        run_chain=lambda steps: order.append(
            "chain:" + ",".join(f"{s.plugin}{list(s.params)}" for s in steps)
        )
    )
    assert snap.ACTIONS["wells-timed"] is snap._act_wells_timed
    readings = snap._act_wells_timed(page, stand)
    # The `timing` of one repeat runs before the page is asked to read it again (Refresh, in
    # the map's header row), the plan is laid out again (the old one is out of date, since it
    # read no timings), and the first wait is for the line to read a duration. The field is
    # left empty for the first read, typed `off` and `required` for the others, Enter each
    # time, a wait for the line to change after each, and put back at the end: every wait is
    # for a text the server draws, never a delay (FM-162).
    assert order == [
        "chain:timing[('repeats', '1')]",
        "click:Refresh",
        "click:Lay out the fields",
        "wait:Time: about",
        "fill:off",
        "press:Enter",
        f"wait-not:{DEFAULT_LINE}",
        "fill:required",
        "press:Enter",
        f"wait-not:{OFF_LINE}",
        "fill:",
        "press:Enter",
        f"wait:{DEFAULT_LINE}",
    ]
    assert readings == [
        ("default", DEFAULT_LINE),
        ("off", OFF_LINE),
        ("required", REQUIRED_LINE),
    ]
    page.wait_for_timeout.assert_not_called()
    # The field is found by the label the page draws, once.
    page.get_by_label.assert_called_once_with(snap.AUTOFOCUS_FIELD, exact=True)


@pytest.mark.parametrize(
    ("fails_after", "typed_last"),
    [
        pytest.param(DEFAULT_LINE, "off", id="the line never changes for off"),
        pytest.param(OFF_LINE, "required", id="the line never changes for required"),
    ],
)
def test_a_wells_timed_that_fails_while_the_field_is_typed_puts_it_back_all_the_same(
    snap, fails_after: str, typed_last: str
) -> None:
    # The state is named as not reached (the failure propagates), but the field must not
    # stay `required` or `off` for the next state: `scanned` would then fail on the page's own
    # `autofocus=required, and the autofocus is off` and say only that a wait timed out (the
    # review of #592 reproduced it on the real page).
    page, order = _timed_page(fails_waiting_after=fails_after)
    with pytest.raises(_FakeError, match="Timeout 10000ms exceeded"):
        snap._act_wells_timed(page, _no_chain())
    assert f"fill:{typed_last}" in order
    assert order[-2:] == ["fill:", "press:Enter"]
    # Put back once, and not waited for: the page is what failed.
    assert order.count("fill:") == 1
    assert not any(line == f"wait:{DEFAULT_LINE}" for line in order)


def test_the_wells_timed_state_names_what_the_page_draws(snap) -> None:
    from smc.ui.guide import TIME_NOT_KNOWN
    from smc.ui.plate_page import _AUTOFOCUS_FIELD

    # The script imports nothing of smc at import: its copy of the field's label is pinned,
    # and so is the wait's pattern, which the unknown line must not satisfy (FM-170: the
    # state would then photograph a plan with no time and call it timed).
    assert _AUTOFOCUS_FIELD == ("scan", snap.AUTOFOCUS_FIELD)
    assert snap.TIME_LINE.search(DEFAULT_LINE)
    assert snap.TIME_LINE.search(OFF_LINE)
    assert not snap.TIME_LINE.search(TIME_NOT_KNOWN)
    assert snap.Step("timing", (("repeats", "1"),)) == snap.TIMING_STEP


def test_the_wells_timed_facts_say_the_three_reads_in_their_order(snap) -> None:
    readings = [
        ("default", DEFAULT_LINE),
        ("off", OFF_LINE),
        ("required", REQUIRED_LINE),
    ]
    assert snap.state_facts("wells-timed", [], readings) == [
        f"time (autofocus default): {DEFAULT_LINE}",
        f"time (autofocus off): {OFF_LINE}",
        f"time (autofocus required): {REQUIRED_LINE}",
    ]
    # No other state says them, and one that was not read says nothing.
    assert snap.state_facts("scanned", ["Field 1 of 2"], readings) == snap.scan_facts(
        ["Field 1 of 2"]
    )
    assert snap.state_facts("wells-timed", []) == []
    record = snap.StateRecord(
        name="wells-timed",
        reached=True,
        step="3. Wells ✓",
        facts=snap.state_facts("wells-timed", [], readings),
    )
    text = snap.format_summary(
        [record], server="stopped by SIGINT", server_errors=[], browser_errors=[]
    )
    lines = text.splitlines()
    start = lines.index("== wells-timed ==")
    assert lines[start : start + 6] == [
        "== wells-timed ==",
        "reached",
        "step: 3. Wells ✓",
        f"time (autofocus default): {DEFAULT_LINE}",
        f"time (autofocus off): {OFF_LINE}",
        f"time (autofocus required): {REQUIRED_LINE}",
    ]


# --- the chain against the plugins ------------------------------------------


def test_every_param_of_the_chain_is_a_param_of_its_plugin(snap) -> None:
    """A renamed key would end each `smc run` with exit 2, at the first browser run."""
    from smc.plugins.params import parse_params
    from smc.plugins.registry import load

    for step in [*snap.CHAIN, snap.ROUTE_STEP, snap.TIMING_STEP]:
        params = load(step.plugin).plugin.Params
        parse_params(params, [f"{key}={value}" for key, value in step.params])


# --- round 2: the header's height and the drive bar's last control (m5 §17.12 D15, #475) ---


def test_on_screen_adds_the_headers_height_when_the_browser_says_it(
    snap, monkeypatch
) -> None:
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": 800}
    page.get_by_role.return_value.count.return_value = 0
    parts = _located({"STOP": _box(1200, 5, 60, 30)})
    monkeypatch.setattr(snap, "_frame_parts", lambda page: parts)
    page.evaluate.return_value = 137.4

    lines = snap._on_screen(page)

    # The header's height comes before the offsets block's line, which ends every state.
    assert lines[-2:] == ["header: 137 px", "offsets block: not on this screen"]
    assert lines[0].startswith("STOP: yes (")
    # The script it ran reads the sticky element's height through the shadow roots.
    page.evaluate.assert_called_once_with(snap._HEADER_HEIGHT_JS)
    assert "sticky" in snap._HEADER_HEIGHT_JS
    assert "shadowRoot" in snap._HEADER_HEIGHT_JS
    # A page that gives no number (a fake, a header the browser cannot find) says nothing:
    # nothing is guessed.
    for answer in (None, "tall", True):
        page.evaluate.return_value = answer
        assert not [
            line for line in snap._on_screen(page) if line.startswith("header:")
        ]
    page.evaluate.side_effect = RuntimeError("the page is closed")
    assert not [line for line in snap._on_screen(page) if line.startswith("header:")]


def test_the_drive_bars_part_is_its_last_control_the_drive_toggle(snap) -> None:
    page = MagicMock()
    parts = dict(snap._frame_parts(page))
    assert list(parts) == ["STOP", "step bar", "map", "image", "drive bar"]
    # The toggle is the lowest control of the bar (the notes under it may be below the fold).
    names = [
        call.kwargs.get("name")
        for call in page.get_by_role.call_args_list
        if call.args == ("button",)
    ]
    patterns = [name for name in names if hasattr(name, "pattern")]
    assert [p.pattern for p in patterns][-1] == r"^Drive\b"
    assert snap._DRIVE_TOGGLE.search("Drive (click moves the stage)")
    # (*Drive to* is a select, not a button: the role filter leaves it out.)
    assert not snap._DRIVE_TOGGLE.search("Light off")


# --- the proposals' review on `demo-zeiss`: the preset's pair, the copy of the profile and the circle's place (timelapse §4.4 D54, #1068) ---


def test_the_tool_walk_on_demo_zeiss_scans_the_wells_with_the_pair_of_the_zeiss_embryos_preset(
    snap, tmp_path
) -> None:
    # The tool has no preset control, so the walk serves a copy of the profile whose scan-plan
    # suggestion is the preset's pair: the copy and the preset are one fact, pinned here.
    from smc.hardware.profile import Profile

    if sys.version_info >= (3, 11):
        import tomllib
    else:  # pragma: no cover - exercised on the 3.10 CI job
        import tomli as tomllib

    preset = tomllib.loads(
        (snap.PROFILES_DIR / "presets" / f"{snap.EMBRYO_PRESET}.toml").read_text(
            encoding="utf-8"
        )
    )
    assert preset["stand"] == "demo-zeiss"
    assert tuple(preset["params"]["scan-plan"]) == snap.EMBRYO_SCAN_PLAN
    assert preset["wells"] == ",".join(snap.TOOL_WELLS)
    assert "demo-zeiss" in snap.ONE_SHOT_STANDS

    copy = snap.embryo_profile(snap.stand_profile("demo-zeiss"), tmp_path)

    loaded = Profile.load(copy)
    assert tuple(loaded.suggest["scan-plan"].params) == snap.EMBRYO_SCAN_PLAN
    # What the repository's file suggests is not changed, and the rest of the copy is the file's.
    original = Profile.load(snap.stand_profile("demo-zeiss"))
    assert tuple(original.suggest["scan-plan"].params) == ("coverage=0.09",)
    assert loaded.sample == original.sample
    assert (tmp_path / "demo-zeiss.cfg").is_file()
    assert loaded.microscope.name == "demo-zeiss"


def test_the_embryos_copy_of_a_profile_with_no_scan_plan_suggestion_is_refused_with_the_reason(
    snap, tmp_path
) -> None:
    bare = tmp_path / "bare.toml"
    bare.write_text('[microscope]\nname = "bare"\n', encoding="utf-8")

    with pytest.raises(snap.ChainFailedError, match="no single"):
        snap.embryo_profile(bare, tmp_path)


def _spots(**overrides):
    found = {
        "spots": [{"text": "[B2_1]", "x": 300.0, "y": 100.0}],
        "frame_x": 50.0,
        "frame_y": 10.0,
        "frame_width": 600.0,
        "frame_height": 400.0,
        "x0": 0.0,
        "x1": 600.0,
        "y0": 400.0,
        "y1": 0.0,
        "canvas_width": 700.0,
        "canvas_height": 450.0,
    }
    found.update(overrides)
    return found


def test_a_circles_place_is_the_fraction_of_the_canvas_from_its_middle_that_a_click_is_given_in(
    snap,
) -> None:
    # y runs down the picture here (row 0 on top: the range starts at the bottom edge, 400).
    # x 300 of 0..600 is the middle of the plot area, 50 + 300 = 350 of 700: the canvas's middle.
    # y 100 of 400..0 is a quarter of the way down: 10 + 100 = 110 of 450.
    dx, dy = snap.spot_offset(_spots())
    assert dx == pytest.approx(0.0)
    assert dy == pytest.approx(110.0 / 450.0 - 0.5)
    # The same circle where the y range runs the usual way (start 0 at the bottom): the same place
    # for the point that is three quarters of the way up.
    dx2, dy2 = snap.spot_offset(
        _spots(y0=0.0, y1=400.0, spots=[{"text": "a", "x": 300.0, "y": 300.0}])
    )
    assert (dx2, dy2) == pytest.approx((dx, dy))
    # The second circle is asked for by its index.
    two = _spots(
        spots=[{"text": "a", "x": 0.0, "y": 0.0}, {"text": "b", "x": 600.0, "y": 400.0}]
    )
    assert snap.spot_offset(two, 1) == pytest.approx(
        (650.0 / 700.0 - 0.5, 410.0 / 450.0 - 0.5)
    )


@pytest.mark.parametrize(
    "override",
    [
        {"spots": []},
        {"spots": [{"text": "a", "x": 900.0, "y": 100.0}]},
        {"frame_width": 0.0},
        {"x1": 0.0},
        {"canvas_width": None},
        {"x0": None},
    ],
    ids=[
        "no circle",
        "off the plot area",
        "no plot area",
        "empty range",
        "no canvas",
        "no range",
    ],
)
def test_a_circle_with_no_place_gives_none_and_never_a_guess(snap, override) -> None:
    assert snap.spot_offset(_spots(**override)) is None


def test_the_visited_state_names_the_next_button_the_well_select_the_plate_the_picture_and_the_sheet(
    snap,
) -> None:
    parts = snap._tool_parts(_parts_page(), "tool-mark-visited")

    assert [name for name, _ in parts] == [
        "STOP",
        snap.TOOL_NEXT,
        "well select",
        "whole plate",
        "picture",
        "first card",
    ]


class _SheetPage(_ToolPage):
    """A marks screen whose sheet holds cards of the wells: ``cards`` is the count of each well's boxes by poll (the last stays), ``panes`` the page's lines, a tick on a box draws the next line of ``ticks``."""

    def __init__(
        self,
        cards: list[dict[str, int]],
        *,
        checked: bool = False,
        ticks: tuple[str, ...] = (),
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.cards = cards
        self.card_polls: dict[str, int] = {}
        self.checked = checked
        self.ticks = list(ticks)
        self.labels: list[str] = []

    def locator(self, selector: str) -> MagicMock:
        if selector != ".smc-tool-sheet .smc-card":
            return super().locator(selector)
        sheet = MagicMock()

        def filtered(*, has_text: Any) -> MagicMock:
            # The cards of one well, read by the words of their checkbox (the text engine reads
            # through the shadow root; ``get_by_label`` and ``inner_text`` do not, #1068).
            pattern = has_text.pattern
            self.labels.append(pattern)
            well = pattern[:2]
            found = MagicMock()

            def count() -> int:
                at = self.card_polls.get(well, 0)
                self.card_polls[well] = at + 1
                return self.cards[min(at, len(self.cards) - 1)].get(well, 0)

            def check(**kw: Any) -> None:
                self.order.append(f"check:{well}")
                if self.ticks:
                    self.script.append([self.ticks.pop(0)])
                    self.polls = len(self.script) - 1

            def box(selector: str) -> MagicMock:
                self.order.append(f"box:{selector}")
                found_box = MagicMock()
                found_box.is_checked.side_effect = lambda: self.checked
                found_box.check.side_effect = check
                return found_box

            found.count.side_effect = count
            found.first.locator.side_effect = box
            return found

        sheet.filter.side_effect = filtered
        return sheet


def test_the_proposals_wait_polls_until_each_well_has_a_card_and_counts_them(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _SheetPage([{}, {"B2": 3}, {"B2": 3, "B3": 3}], clock=clock)

    assert snap._wait_for_the_proposals(page) == 6

    # A card is found by the words of its checkbox, `<well>_<n>: image it`, with the text engine:
    # Panel draws a widget in a shadow root, which `inner_text` and `get_by_label` do not read
    # (the first runs of `tool-marks` counted six cards and none of their words).
    assert re.match(page.labels[0], "B2_1: image it")
    assert not re.match(page.labels[0], "B3_1: image it")
    assert page.waits == [500, 500]


def test_the_proposals_wait_ends_at_its_bound_and_says_which_well_had_no_card(
    snap, monkeypatch
) -> None:
    clock = _Clock(limit=1000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _SheetPage([{"B2": 3}], panes=[["strip", "Choose the objects"]], clock=clock)

    with pytest.raises(snap.ChainFailedError) as raised:
        snap._wait_for_the_proposals(page)

    text = str(raised.value)
    assert f"within {snap.TOOL_SCAN_TIMEOUT_S} s" in text
    assert "'B3': 0" in text
    assert "Choose the objects" in text
    assert clock.now >= snap.TOOL_SCAN_TIMEOUT_S


def test_a_tick_on_the_first_card_of_a_well_waits_for_the_line_over_the_sheet_to_change(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _SheetPage(
        [{"B2": 3}],
        ticks=("1 of 6 ticked: the time-lapse images them in this order",),
        panes=[["0 of 6 ticked: the time-lapse images them in this order"]],
        clock=clock,
    )

    assert snap._tick_the_first_card_of(page, "B2") is True

    assert page.order == ["box:input[type=checkbox]", "check:B2"]
    assert snap._ticked_line(page).startswith("1 of 6 ticked")


def test_a_card_that_is_ticked_already_is_left_alone_and_a_well_with_no_card_fails_the_state(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    ticked = _SheetPage([{"B2": 3}], checked=True, clock=clock)
    assert snap._tick_the_first_card_of(ticked, "B2") is False
    assert "check:B2" not in ticked.order

    none = _SheetPage([{}], clock=clock)
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._tick_the_first_card_of(none, "B3")
    assert "no card of B3" in str(raised.value)


def test_a_tick_the_page_never_draws_fails_at_the_bound_with_the_line_it_still_reads(
    snap, monkeypatch
) -> None:
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _SheetPage(
        [{"B2": 3}], panes=[["0 of 6 ticked: the time-lapse images them"]], clock=clock
    )

    with pytest.raises(snap.ChainFailedError) as raised:
        snap._tick_the_first_card_of(page, "B2")

    assert f"within {snap.TOOL_SCAN_TIMEOUT_S} s" in str(raised.value)
    assert "0 of 6 ticked" in str(raised.value)


def test_the_visit_wait_polls_for_the_pages_own_line_and_names_the_panes_at_its_bound(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(
        panes=[["strip"], ["strip", "B2_1: 1 of 2, to image"]], clock=clock
    )
    assert snap._wait_for_the_visit(page) == "B2_1: 1 of 2, to image"
    assert page.waits == [500]

    late = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", late.namespace())
    never = _ToolPage(panes=[["strip", "Going to B2_1"]], clock=late)
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._wait_for_the_visit(never)
    assert f"within {snap.TOOL_SCAN_TIMEOUT_S} s" in str(raised.value)
    assert "Going to B2_1" in str(raised.value)


def test_the_visited_state_ticks_a_card_in_each_well_presses_next_and_reads_where_the_stage_is(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    ticked: list[str] = []
    monkeypatch.setattr(
        snap, "_tick_the_first_card_of", lambda page_, well: ticked.append(well) or True
    )
    page = _ToolPage(
        panes=[["strip", "B2_1: 1 of 2, to image", "2 of 6 ticked: images them"]],
        clock=clock,
    )

    readings = snap._act_tool_mark_visited(page, _fake_stand())

    assert ticked == ["B2", "B3"]
    assert page.order == ["click:Next (N)"]
    assert readings == [
        ("boxes ticked by the walk", "2"),
        ("line of the visit", "B2_1: 1 of 2, to image"),
        ("line over the sheet", "2 of 6 ticked: images them"),
    ]


# --- a run says where it is (#1155) ------------------------------------------


def _progress_lines(out: Path) -> list[str]:
    log = out / "progress.log"
    return log.read_text(encoding="utf-8").splitlines() if log.is_file() else []


def _as_lines(records: list[Any]) -> list[str]:
    return [
        f"{r.name}: reached" if r.reached else f"{r.name}: not reached: {r.reason}"
        for r in records
    ]


def test_each_bench_state_is_a_line_of_progress_log_before_the_next_is_read(
    snap, tmp_path
) -> None:
    """A run takes about twelve minutes and its output stayed empty to the end (#1155)."""
    page = _fake_page()
    before: dict[str, int] = {}
    page.screenshot.side_effect = lambda **kw: before.__setitem__(
        Path(kw["path"]).name, len(_progress_lines(tmp_path))
    )
    records, _, _ = _drive(snap, tmp_path, page, lambda steps: None)
    assert _progress_lines(tmp_path) == _as_lines(records)
    reached = [(i, r.name) for i, r in enumerate(records) if r.reached]
    assert len(reached) > 5
    # When state i is photographed, the log holds exactly the i states that ended.
    assert [before[f"{name}.png"] for _, name in reached] == [i for i, _ in reached]


def test_a_bench_state_that_fails_or_cannot_be_reached_is_a_line_too(
    snap, tmp_path
) -> None:
    page = _fake_page(fails_on_fill=True)
    context = MagicMock()
    context.new_page.return_value = page
    records, _, _ = snap.drive(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[
            snap.StatePlan("empty", False, "no page to draw"),
            snap.StatePlan("wells-selected", True),
        ],
        stand_name="demo-sample",
        results=True,
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert [r.reached for r in records] == [False, False]
    assert _progress_lines(tmp_path) == _as_lines(records)


def test_every_tool_state_is_a_line_reached_or_not(snap, monkeypatch, tmp_path) -> None:
    context = MagicMock()
    context.new_page.return_value = _fake_page()

    def fails(page: Any, stand: Any) -> list:
        raise snap.ChainFailedError("the plate list was not found")

    monkeypatch.setattr(
        snap,
        "TOOL_ACTIONS",
        {"tool-focus-enlarged": fails, "tool-closed": lambda page, stand: []},
    )
    records, _, _ = snap.drive_tool(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[
            snap.StatePlan("tool-closed", True),
            snap.StatePlan("tool-focus-enlarged", True),
            snap.StatePlan("tool-ask-plane", True),
            snap.StatePlan("tool-lacks", False, "nothing lacks"),
        ],
        stand=_fake_stand(),
        out=tmp_path,
    )
    assert [r.reached for r in records] == [True, False, False, False]
    assert _progress_lines(tmp_path) == _as_lines(records)


def test_a_bench_server_that_never_serves_is_a_line_of_progress_log(
    snap, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(snap, "free_port", lambda: 1)
    monkeypatch.setattr(
        snap, "wait_for_serving", lambda server, log: "the server exited 2"
    )
    monkeypatch.setattr(snap.subprocess, "Popen", lambda *a, **kw: MagicMock())
    stopped = snap.StopOutcome("sigint", 0, 0.1, "stopped by SIGINT, exit 0", True)
    monkeypatch.setattr(snap, "stop_server", lambda server: stopped)
    args = snap.build_parser().parse_args(
        ["--stand", "demo-sample", "--out", str(tmp_path)]
    )
    code = snap._serve_and_drive(
        args, SimpleNamespace(), MagicMock(), Path("/p"), tmp_path, tmp_path
    )
    assert code == 1
    assert _progress_lines(tmp_path) == ["ui-check: the server exited 2"]


def test_the_states_of_a_server_that_never_serves_are_lines_of_progress_log(
    snap, monkeypatch, tmp_path
) -> None:
    _serve_all(snap, monkeypatch, tmp_path, tool_failure="the server exited 2")
    lines = _progress_lines(tmp_path / "out")
    for name in snap.TOOL_SCAN_STATES:
        reason = _never_on_demo_sample(snap).get(name, "the server exited 2")
        assert f"{name}: not reached: {reason}" in lines
    assert lines[-1].startswith("ui-check: ")
    assert "states reached; server: " in lines[-1]


def test_an_earlier_progress_log_that_cannot_be_removed_is_emptied(
    snap, tmp_path, monkeypatch, capsys
) -> None:
    """A viewer holds it open on Windows: its ``ui-check: exit 0`` must not end a wait."""
    log = tmp_path / "progress.log"
    log.write_text("ui-check: exit 0\n", encoding="utf-8")
    real_unlink = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "progress.log":
            raise PermissionError(13, "in use")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    snap.clear_outputs(tmp_path)
    assert log.read_text(encoding="utf-8") == ""
    assert "note: could not remove" in capsys.readouterr().out


def test_a_progress_log_that_cannot_be_written_is_a_note_and_the_run_goes_on(
    snap, tmp_path, capsys
) -> None:
    (tmp_path / "progress.log").mkdir()  # a directory takes no line, on any system
    snap._progress(tmp_path, "empty: reached")
    said = capsys.readouterr().out
    assert "empty: reached" in said
    assert "note: could not write" in said


def test_a_reason_of_several_lines_is_one_line_of_progress_log(snap, tmp_path) -> None:
    # The wait reads the last line: a reason split over two would be read as its tail.
    snap._progress(tmp_path, "tool-choice: not reached: a\nb\r\nc")
    assert _progress_lines(tmp_path) == ["tool-choice: not reached: a b c"]


@pytest.mark.parametrize(
    ("ends", "code"),
    [
        (0, 0),
        (3, 3),
        (KeyboardInterrupt(), 130),
        (RuntimeError("boom"), 1),
        (SystemExit(1), 1),
    ],
    ids=["clean", "to-read", "ctrl-c", "error", "no-playwright"],
)
def test_a_run_ends_its_progress_log_with_its_exit_code(
    snap, monkeypatch, tmp_path, ends, code
) -> None:
    """``wait_for_run.py --log`` ends on this line, so a run that died says so too (#1155)."""
    out = tmp_path / "out"
    out.mkdir()
    (out / "progress.log").write_text("ui-check: exit 0\n", encoding="utf-8")
    monkeypatch.setattr(snap, "stand_profile", lambda name: Path("/p"))

    def load() -> Any:
        # A PC without Playwright ends here, before the run has a browser or a folder.
        if isinstance(ends, SystemExit):
            raise ends
        return SimpleNamespace()

    monkeypatch.setattr(snap, "load_playwright", load)

    def session(*args: Any) -> int:
        if isinstance(ends, BaseException):
            raise ends
        return ends

    monkeypatch.setattr(snap, "_session", session)
    before = signal.getsignal(signal.SIGINT)
    argv = ["--stand", "demo", "--out", str(out)]
    try:
        if isinstance(ends, (RuntimeError, SystemExit)):
            with pytest.raises(type(ends)):
                snap.main(argv)
        else:
            assert snap.main(argv) == code
    finally:
        signal.signal(signal.SIGINT, before)
    assert _progress_lines(out) == [f"ui-check: exit {code}"]


# --- the marks walk's four states of timelapse §4.6 D72 (#1144) ---------------------------


def test_a_visit_that_did_not_get_there_is_the_line_of_the_visit(snap) -> None:
    line = "B2_1 was not reached: X is outside the soft limits"
    assert snap._visit_line(["strip", line]) == ("B2_1", line)
    assert snap._visit_line(["strip", "Going to B2_1"]) is None


@pytest.mark.parametrize(
    "panes",
    [
        ["strip", "B2_1 was not reached: X is outside the soft limits"],
        ["strip", "Go to a mark failed: the plate is not registered"],
        # the issue's case: the visit's line is on the page, and so is the failure
        ["B2_1: 1 of 2, to image", "Go to a mark failed: the stage did not move"],
    ],
)
def test_a_visit_that_did_not_get_there_fails_the_state_with_the_pages_words(
    snap, monkeypatch, panes
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(panes=[panes], clock=clock)

    with pytest.raises(snap.ChainFailedError) as raised:
        snap._wait_for_the_visit(page)

    assert panes[-1] in str(raised.value)
    assert page.waits == []  # at once, not at the bound


def test_the_line_of_another_marks_missed_visit_is_not_the_one_waited_for(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    old = "B2_1 was not reached: X is outside the soft limits"
    page = _ToolPage(panes=[[old], ["B3_1: 2 of 2, to image"]], clock=clock)

    assert snap._wait_for_the_visit(page, other_than="B2_1") == (
        "B3_1: 2 of 2, to image"
    )


def test_each_need_is_a_state_that_comes_before_the_one_that_needs_it(snap) -> None:
    order = {name: i for i, name in enumerate(snap.STATE_NAMES)}
    for needs in (snap.BENCH_NEEDS, snap.TOOL_NEEDS):
        for state, need in needs.items():
            assert order[need] < order[state], (state, need)
    assert not set(snap.BENCH_NEEDS) & set(snap.TOOL_NEEDS)


def test_a_chosen_state_brings_what_it_goes_on_from(snap) -> None:
    assert snap.with_needs(["turned"]) == ("wells-selected", "after-density", "turned")
    assert snap.with_needs(["tool-mark-keys"]) == (
        "tool-lapse-focus",
        "tool-lapse-going",
        "tool-halted",
        "tool-marks",
        "tool-mark-visited",
        "tool-mark-keys",
    )
    # in the walk's order whatever the order asked, each state once
    assert snap.with_needs(["enlarged", "empty", "snap"]) == (
        "empty",
        "wells-selected",
        "snap",
        "enlarged",
    )


@pytest.mark.parametrize(
    ("state", "brought"),
    [
        ("snap", {"wells-selected"}),
        ("enlarged", {"wells-selected", "snap"}),
        ("after-density", {"wells-selected"}),
        ("with-route", {"wells-selected", "after-density"}),
        ("results-all", {"wells-selected", "after-density", "with-route"}),
        ("well-framed", {"wells-selected", "after-density"}),
        ("turned", {"wells-selected", "after-density"}),
        ("wells-timed", {"wells-laid-out"}),
        ("scanned", {"wells-laid-out"}),
        ("scan-focus-map", {"wells-laid-out"}),
    ],
)
def test_each_state_of_the_bench_brings_the_page_it_reads(
    snap, state: str, brought: set[str]
) -> None:
    assert set(snap.with_needs([state])) == brought | {state}


def test_a_chosen_state_brings_the_lock_where_the_first_one_is_refused(snap) -> None:
    # #1169 leaves the lock to ``tool-lock-refused`` on such a stand: a chosen set without it
    # waited for B3's plane question at a focus nobody had answered (#1173).
    for stand in snap.ALLOWED_STANDS:
        brought = snap.with_needs(["tool-going-scan"], stand)
        assert ("tool-lock-refused" in brought) == (
            stand in snap.FIRST_LOCK_REFUSED_STANDS
        ), stand
    assert snap.with_needs(["tool-ask-plane"], "demo-sample-rough") == (
        "tool-focus-enlarged",
        "tool-lock-refused",
        "tool-ask-plane",
    )


def test_states_takes_known_names_and_names_the_unknown_one(snap, capsys) -> None:
    parser = snap.build_parser()
    assert parser.parse_args([]).states is None
    args = parser.parse_args(["--states", "turned, tool-marks,"])
    assert args.states == ("turned", "tool-marks")
    for text, said in (
        ("turned,nope", "unknown state(s): nope"),
        (" , ", "no state named"),
    ):
        with pytest.raises(SystemExit) as caught:
            parser.parse_args(["--states", text])
        assert caught.value.code == 2
        err = capsys.readouterr().err
        assert said in err
        assert "tool-mark-driven" in err  # the states are listed


def test_a_chosen_set_starts_no_server_for_the_others_and_says_it_was_chosen(
    snap, monkeypatch, tmp_path
) -> None:
    bench: list[str] = []
    _, summary, commands = _serve_all(
        snap,
        monkeypatch,
        tmp_path,
        options=("--states", "turned,tool-wells"),
        bench_plans=bench,
    )
    # the bench's server, then the dry-run server's seed and server: no other tool server
    assert [_what(command) for command in commands] == [
        ["ui", "plate"],
        ["run", "camera-calibration"],
        ["ui", "plate"],
    ]
    assert bench == ["wells-selected", "after-density", "turned"]
    assert summary.startswith(
        "chosen states (not a whole walk): wells-selected, after-density, turned, "
        "tool-wells\n== "
    )
    assert "(chosen states, not a whole walk)" in _progress_lines(tmp_path / "out")[-1]


def test_a_whole_walk_says_nothing_about_chosen_states(
    snap, monkeypatch, tmp_path
) -> None:
    _, summary, _ = _serve_all(snap, monkeypatch, tmp_path)
    assert summary.startswith("== ")
    assert "not a whole walk" not in _progress_lines(tmp_path / "out")[-1]


def test_a_chain_that_fails_leaves_a_chosen_set_as_chosen(snap, tmp_path) -> None:
    def run_chain(steps) -> None:
        raise snap.ChainFailedError("cells exited 1: x")

    chosen = snap.with_needs(["turned", "plate-620"])
    context = MagicMock()
    context.new_page.return_value = _fake_page()
    records, _, _ = snap.drive(
        SimpleNamespace(Error=_FakeError),
        context,
        port=1,
        plans=[
            p for p in snap.plan_states("demo-sample", results=True) if p.name in chosen
        ],
        stand_name="demo-sample",
        results=True,
        stand=_fake_stand(run_chain),
        out=tmp_path,
    )

    assert [(r.name, r.reached) for r in records] == [
        ("wells-selected", True),
        ("after-density", False),
        ("turned", False),
        ("plate-620", True),
    ]
    assert records[2].reason == "needs the chain: cells exited 1: x"


def test_the_marks_are_asked_only_when_the_well_select_and_the_question_are_drawn(
    snap, monkeypatch
) -> None:
    monkeypatch.setattr(snap, "_panes", lambda page: ["Choose the objects to image"])
    monkeypatch.setattr(snap, "_well_options", lambda page: "none")
    assert not snap._marks_asked(object())
    monkeypatch.setattr(snap, "_well_options", lambda page: "B2, B3")
    assert snap._marks_asked(object())
    monkeypatch.setattr(snap, "_panes", lambda page: ["Put the plate on."])
    assert not snap._marks_asked(object())


def test_the_scan_wait_reads_the_progress_line_once_a_scan_frame_is_drawn(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    monkeypatch.setattr(snap, "_marks_asked", lambda page: False)
    # The registration's frame first: not the scan yet.
    titles = iter(["512x512 uint16, exposure 10 ms", "scan 3: B2_0002"])
    monkeypatch.setattr(snap, "_tool_image", lambda page: {"title": next(titles)})
    note = "3 of 72: B2_0002 (0:01 so far)"
    page = _ToolPage(panes=[["strip", note]], clock=clock)

    readings = snap._wait_for_the_scan(page)

    assert readings == [("note", note), ("image title", "scan 3: B2_0002")]
    assert page.waits == [250]


def test_a_scan_that_ended_before_it_was_read_is_said_and_no_failure(
    snap, monkeypatch
) -> None:
    monkeypatch.setattr(snap, "_marks_asked", lambda page: True)
    assert snap._wait_for_the_scan(_ToolPage()) == [
        ("note", snap.TOOL_SCAN_ENDED_FIRST)
    ]


def test_the_scan_wait_fails_on_the_ended_screen_and_at_its_bound(
    snap, monkeypatch
) -> None:
    monkeypatch.setattr(snap, "_marks_asked", lambda page: False)
    ended = _ToolPage(shown={snap.TOOL_TRY_AGAIN}, panes=[["strip", "no focus"]])
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._wait_for_the_scan(ended)
    assert "ended on its ended screen" in str(raised.value)
    assert "no focus" in str(raised.value)

    late = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", late.namespace())
    monkeypatch.setattr(snap, "_tool_image", lambda page: {"title": "512x512"})
    never = _ToolPage(panes=[["strip"]], clock=late)
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._wait_for_the_scan(never)
    assert f"within {snap.TOOL_SCAN_TIMEOUT_S} s" in str(raised.value)


def _marks_620(snap: Any, monkeypatch: pytest.MonkeyPatch) -> _ToolPage:
    page = _ToolPage()
    monkeypatch.setattr(
        snap, "_wait_for_the_marks", lambda page_: page.order.append("marks waited")
    )
    return page


def test_the_marks_at_620_are_drawn_by_a_new_load_and_the_viewport_and_page_come_back(
    snap, monkeypatch
) -> None:
    page = _marks_620(snap, monkeypatch)
    monkeypatch.setattr(
        snap,
        "_after_tool_marks",
        lambda page_, stand: page.order.append("read") or [("a", "b")],
    )
    stand = _fake_stand()

    snap._act_tool_marks_620(page, stand)
    readings = snap._after_tool_marks_620(page, stand)

    assert readings == [("a", "b")]
    loaded = ["reload", "load:networkidle", "marks waited"]
    assert page.order == [
        "viewport:1280x620",
        *loaded,
        "read",
        "viewport:1280x800",
        *loaded,
    ]


def test_a_failure_at_620_puts_the_viewport_back_and_loads_the_page_again(
    snap, monkeypatch
) -> None:
    page = _marks_620(snap, monkeypatch)
    calls: list[int] = []

    def waited(page_: Any) -> None:
        page.order.append("marks waited")
        calls.append(1)
        if len(calls) == 1:
            raise snap.ChainFailedError("no sheet")

    monkeypatch.setattr(snap, "_wait_for_the_marks", waited)

    with pytest.raises(snap.ChainFailedError):
        snap._act_tool_marks_620(page, _fake_stand())

    assert page.order[-4:] == [
        "viewport:1280x800",
        "reload",
        "load:networkidle",
        "marks waited",
    ]


def test_the_marks_screens_readings_give_the_size_of_the_mosaics_figure(
    snap, monkeypatch
) -> None:
    monkeypatch.setattr(
        snap, "_tool_image", lambda page: {"inner_width": 780, "inner_height": 650}
    )
    readings = dict(snap._after_tool_marks(_ToolPage(), _fake_stand()))
    assert readings["image figure inner"] == "780 x 650 px"


def test_the_keys_state_presses_n_k_and_d_from_a_cards_box_and_waits_for_each_line(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    before = "B2_1: 1 of 2, to image"
    page = _ToolPage(
        panes=[
            [before],
            # The line of the visit before is still drawn for a tick after the press.
            [before],
            ["Going to B3_1"],
            ["B3_1: 2 of 2, to image"],
            ["B3_1 will be imaged"],
            ["B3_1 will not be imaged"],
        ],
        clock=clock,
    )
    monkeypatch.setattr(snap, "_focus_a_card", lambda page_: page.order.append("focus"))

    readings = snap._act_tool_mark_keys(page, _fake_stand())

    assert page.order == ["focus", "key:n", "focus", "key:k", "focus", "key:d"]
    assert readings == [
        ("line after N", "B3_1: 2 of 2, to image"),
        ("line after K", "B3_1 will be imaged"),
        ("line after D", "B3_1 will not be imaged"),
    ]


def test_a_line_that_does_not_come_fails_the_keys_state_with_the_pages_words(
    snap, monkeypatch
) -> None:
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(panes=[["strip", "B3_1: 2 of 2, to image"]], clock=clock)

    with pytest.raises(snap.ChainFailedError) as raised:
        snap._wait_for_the_words(page, "B3_1 will be imaged")

    assert f"within {snap.TOOL_SCAN_TIMEOUT_S} s" in str(raised.value)
    assert "B3_1: 2 of 2, to image" in str(raised.value)


def test_a_card_is_focused_by_its_checkbox(snap) -> None:
    page = MagicMock()

    snap._focus_a_card(page)

    page.locator.assert_called_once_with(".smc-tool-sheet .smc-card")
    card = page.locator.return_value.first
    card.locator.assert_called_once_with("input[type=checkbox]")
    card.locator.return_value.focus.assert_called_once_with()


def _current_card_page(
    card: dict[str, float] | None,
    sheet: dict[str, float] | None,
    *,
    window: int = 800,
) -> MagicMock:
    """A page whose current card and sheet box have the boxes given, ``None`` for none."""
    page = MagicMock()
    page.viewport_size = {"width": 1280, "height": window}

    def locator(selector: str) -> MagicMock:
        box = {".smc-card.smc-current": card, ".smc-tool-sheet-box": sheet}[selector]
        found = MagicMock()
        found.count.return_value = 0 if box is None else 1
        found.first.bounding_box.return_value = box
        return found

    page.locator.side_effect = locator
    return page


def test_the_current_card_reading_says_in_view_or_out_of_view(snap) -> None:
    from smc.ui import tool_page

    sheet = {"x": 0.0, "y": 360.0, "width": 360.0, "height": 400.0}
    card = {"x": 0.0, "y": 400.0, "width": 150.0, "height": 210.0}

    inside = snap._current_card_in_view(_current_card_page(card, sheet))
    assert inside == (
        "in view (card y 400 to 610, sheet 360 to 760 in a window of 800)"
    )
    # Under the sheet's box.
    under = snap._current_card_in_view(_current_card_page({**card, "y": 700.0}, sheet))
    assert under.startswith("OUT of view")
    # In the box and under the window: the box runs past it at 620 px.
    short = snap._current_card_in_view(
        _current_card_page({**card, "y": 500.0}, sheet, window=620)
    )
    assert short.startswith("OUT of view")
    # Above the box's top, scrolled past.
    above = snap._current_card_in_view(_current_card_page({**card, "y": 340.0}, sheet))
    assert above.startswith("OUT of view")
    assert snap._current_card_in_view(_current_card_page(None, sheet)) == (
        "OUT of view (no card is current)"
    )

    assert snap.TOOL_SHEET_BOX_CLASS == tool_page.SHEET_BOX_NAME
    assert snap.TOOL_CURRENT_CARD_CLASS == tool_page.CURRENT_CARD_NAME
    assert snap.TOOL_LAST_MARK == tool_page.LAST_MARK


def _walk_page(
    snap: Any, monkeypatch: pytest.MonkeyPatch, panes: list[list[str]], clock: Any
) -> _ToolPage:
    """The marks screen as the walk of the current card sees it: the sheet, the reload and the two readings faked."""
    page = _ToolPage(panes=panes, clock=clock)
    sheet = MagicMock()
    sheet.last.locator.return_value.click.side_effect = lambda: page.order.append(
        "click:the last card's Go to"
    )
    monkeypatch.setattr(snap, "_the_sheet", lambda page_: sheet)
    monkeypatch.setattr(
        snap, "_wait_for_the_marks", lambda page_: page.order.append("marks waited")
    )
    monkeypatch.setattr(snap, "_focus_a_card", lambda page_: page.order.append("focus"))
    monkeypatch.setattr(snap, "_current_card_in_view", lambda page_: "in view (x)")
    monkeypatch.setattr(snap, "_selected_well", lambda page_: "B3")
    return page


def test_the_walk_of_the_current_card_goes_to_the_end_reloads_and_comes_back_at_620(
    snap, monkeypatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _walk_page(
        snap,
        monkeypatch,
        [
            ["B3_1 will not be imaged"],
            ["B3_1: 2 of 2, not to image"],
            ["B3_1 is the last one"],
            ["B3_1: 2 of 2, not to image"],
            ["B2_1: 1 of 2, to image"],
        ],
        clock,
    )

    readings = snap._walk_the_current_card(page, _fake_stand())

    loaded = ["reload", "load:networkidle", "marks waited"]
    assert page.order == [
        "click:the last card's Go to",
        "focus",
        "key:n",
        *loaded,
        "viewport:1280x620",
        "focus",
        "key:p",
        "viewport:1280x800",
        *loaded,
    ]
    assert readings == [
        ("card after N at the end", "in view (x)"),
        ("card after a new load", "in view (x)"),
        ("well shown after a new load", "B3"),
        ("card after P at 620 px", "in view (x)"),
    ]


def test_a_failure_of_the_walk_at_620_puts_the_viewport_back_and_loads_the_page_again(
    snap, monkeypatch
) -> None:
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    # P never reaches another mark: the wait ends at its bound.
    page = _walk_page(
        snap,
        monkeypatch,
        [
            ["B3_1: 2 of 2, not to image"],
            ["B3_1 is the last one"],
            ["B3_1: 2 of 2, not to image"],
        ],
        clock,
    )

    with pytest.raises(snap.ChainFailedError):
        snap._walk_the_current_card(page, _fake_stand())

    assert page.order[-4:] == [
        "viewport:1280x800",
        "reload",
        "load:networkidle",
        "marks waited",
    ]


def test_the_walks_four_new_states_are_read_by_the_parts_of_their_screens(snap) -> None:
    def names(state: str) -> list[str]:
        return [name for name, _ in snap._tool_parts(_parts_page(), state)]

    assert names("tool-lapse-focus") == [
        "STOP",
        "state chip",
        "state panel",
        snap.TOOL_FOCUSED,
        "image",
    ]
    assert names("tool-lapse-going") == ["STOP", "state chip", "state panel", "image"]
    assert names("tool-halted") == [
        "STOP",
        "state chip",
        "state panel",
        snap.TOOL_TRY_AGAIN,
    ]
    assert names("tool-marks-620") == names("tool-marks")
    assert names("tool-mark-keys") == names("tool-mark-visited")


# --- a time-lapse that cannot take an image says so (timelapse §4.9, #1233) ---------------------


def test_the_stands_whose_z_is_in_doubt_are_those_whose_rough_entry_is_on(
    snap,
) -> None:
    # A stand that gains or loses the entry must turn this red, or its plate card would be
    # looked for where it is never drawn, and `tool-lapse-end` would wait for the wrong end.
    from smc.hardware.profile import Profile
    from smc.testing.rough_stand import ZEISS_OBSERVER7

    assert "z-frame-in-doubt" in {entry.name for entry in ZEISS_OBSERVER7}
    doubtful = set()
    for name in snap.ALLOWED_STANDS:
        rough = Profile.load(snap.PROFILES_DIR / f"{name}.toml").rough
        if (
            rough is not None
            and rough.like == "zeiss-observer7"
            and "z-frame-in-doubt" not in rough.off
        ):
            doubtful.add(name)
    assert doubtful == snap.Z_IN_DOUBT_STANDS
    assert snap.Stand.__dataclass_fields__["z_in_doubt"].default is False
    source = Path(snap.__file__).read_text(encoding="utf-8")
    assert source.count("z_in_doubt=args.stand in Z_IN_DOUBT_STANDS") == 2


def test_the_words_the_two_lapse_states_wait_for_are_the_recipes_own(snap) -> None:
    from smc.recipes.plate_to_timelapse import Z_BEFORE_THE_PLATE, Z_NOT_SET

    assert Z_BEFORE_THE_PLATE.headline == snap.TOOL_TURN_FIRST
    assert Z_NOT_SET.startswith(snap.TOOL_Z_NOT_SET)


def test_the_plate_card_in_doubt_is_read_at_the_stands_height_and_the_next_state_goes_on_from_it(
    snap, monkeypatch
) -> None:
    page, stand = _marks_walk(snap, monkeypatch, z_in_doubt=True, holds_a_lock=False)
    monkeypatch.setattr(snap, "_panes", lambda page_: ["strip", snap.TOOL_TURN_FIRST])
    monkeypatch.setattr(snap, "_card_lines", lambda page_: [snap.TOOL_TURN_FIRST, "1"])
    monkeypatch.setattr(snap, "_in_view", lambda page_, locator: "yes (the box)")

    readings = snap._act_tool_lapse_plate(page, stand)

    assert readings == [("card", f"{snap.TOOL_TURN_FIRST} | 1")]
    assert page.order[:4] == [
        "recipe",
        "click:Connect the stand",
        "wait:The plate is on: go on@240000",
        "viewport:1280x620",
    ]
    page.shown.add(snap.TOOL_PLATE_ON)
    after = dict(snap._after_tool_lapse_plate(page, stand))
    assert after[f"{snap.TOOL_PLATE_ON} in the window"] == "yes (the box)"
    assert page.order[-1] == "viewport:1280x800"
    # The stand is open and the recipe chosen: the focus state does neither again.
    done = len(page.order)
    snap._act_tool_lapse_focus(page, stand)
    assert page.order[done] == "select:Plate=96-well"
    assert page.order.count("click:Connect the stand") == 1


@pytest.mark.parametrize(
    ("doubt", "refusal", "shown", "reached"),
    [
        (False, False, "Start a new plate", True),
        (True, True, None, True),
        # What #1233 was: a stand in doubt whose recipe ends done.
        (True, False, "Start a new plate", False),
        (False, True, None, False),
        (False, False, "Try again", False),
        (True, False, "Try again", False),
    ],
)
def test_the_end_of_the_lapse_is_the_done_screen_or_in_doubt_the_refusal_and_nothing_else(
    snap, monkeypatch, doubt: bool, refusal: bool, shown: str | None, reached: bool
) -> None:
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    line = f"Run the recipe: {snap.TOOL_Z_NOT_SET} until the objective is turned"
    # The first read is the marks screen as the press left it: the wait is a poll.
    page = _ToolPage(
        panes=[["strip", "going"], ["strip", line if refusal else "words"]],
        clock=clock,
    )
    stand = _fake_stand(z_in_doubt=doubt)
    real = page.wait_for_timeout

    def rest(ms: float) -> None:
        real(ms)
        if shown is not None:
            page.shown.add(shown)

    monkeypatch.setattr(page, "wait_for_timeout", rest)
    monkeypatch.setattr(snap, "_chip_words", lambda page_: "smc is done")

    if reached:
        [(name, words)] = snap._wait_for_the_lapse(page, stand)
        assert (name, words) == (
            ("refusal", line) if refusal else ("chip", "smc is done")
        )
    else:
        with pytest.raises(snap.ChainFailedError, match="did not end as it does"):
            snap._wait_for_the_lapse(page, stand)
    assert page.waits


def test_a_lapse_that_never_ends_is_said_at_the_bound(snap, monkeypatch) -> None:
    clock = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", clock.namespace())
    page = _ToolPage(panes=[["strip", "still going"]], clock=clock)
    with pytest.raises(snap.ChainFailedError, match="did not end within 240 s"):
        snap._wait_for_the_lapse(page, _fake_stand())


def test_the_imaging_state_waits_for_a_time_point_and_says_when_the_lapse_ended_first(
    snap, monkeypatch
) -> None:
    # timelapse §4.10 D96 (#1073): *Chosen: go on* pressed, then the progress line of a time
    # point is read; a time-lapse that ended before it was read is no failure, the ended
    # screen is one, and the wait has a bound.
    clock = _Clock()
    monkeypatch.setattr(snap, "time", clock.namespace())
    line = "1 of 6: time point 1 of 3, B2_1, no tracker (0:00 so far)"
    page = _ToolPage(panes=[["strip", "starting"], ["strip", line]], clock=clock)

    readings = snap._act_tool_lapse_imaging(page, _fake_stand())

    assert readings == [("note", line)]
    assert page.order[0] == f"click:{snap.TOOL_MARKED}"
    assert page.waits == [250]
    assert snap._after_tool_lapse_imaging(page, _fake_stand()) == [("note after", line)]

    done = _ToolPage(shown={snap.TOOL_NEW_PLATE}, panes=[["strip", "done"]])
    assert snap._wait_for_the_imaging(done) == [("note", snap.TOOL_LAPSE_ENDED_FIRST)]
    # Read, then over before the picture (one object at no interval): the summary says so.
    over = _ToolPage(shown={snap.TOOL_NEW_PLATE}, panes=[["strip", "done"]])
    assert snap._after_tool_lapse_imaging(over, _fake_stand()) == [
        ("note after", snap.TOOL_LAPSE_ENDED_AFTER)
    ]
    ended = _ToolPage(shown={snap.TOOL_TRY_AGAIN}, panes=[["strip", "no channel"]])
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._wait_for_the_imaging(ended)
    assert "ended on its ended screen" in str(raised.value)
    assert "no channel" in str(raised.value)
    late = _Clock(limit=2000)
    monkeypatch.setattr(snap, "time", late.namespace())
    never = _ToolPage(panes=[["strip", "starting"]], clock=late)
    with pytest.raises(snap.ChainFailedError) as raised:
        snap._wait_for_the_imaging(never)
    assert f"within {snap.TOOL_SCAN_TIMEOUT_S} s" in str(raised.value)

    # `tool-lapse-end` presses the marks' button only while it is still drawn: after the
    # press of the imaging state it is gone, and a press would wait for it in vain.
    monkeypatch.setattr(snap, "_chip_words", lambda page_: "smc is done")
    gone = _ToolPage(shown={snap.TOOL_NEW_PLATE}, panes=[["strip", "done"]])
    snap._act_tool_lapse_end(gone, _fake_stand())
    assert not [entry for entry in gone.order if entry.startswith("click")]
    drawn = _ToolPage(shown={snap.TOOL_MARKED, snap.TOOL_NEW_PLATE})
    snap._act_tool_lapse_end(drawn, _fake_stand())
    assert drawn.order[0] == f"click:{snap.TOOL_MARKED}"


def test_the_two_lapse_states_are_read_by_the_parts_of_their_screens(snap) -> None:
    def names(state: str) -> list[str]:
        return [name for name, _ in snap._tool_parts(_parts_page(), state)]

    assert names("tool-lapse-imaging") == names("tool-lapse-going")

    assert names("tool-lapse-plate") == [
        "STOP",
        "state chip",
        "state panel",
        snap.TOOL_PLATE_ON,
        "map",
    ]
    assert names("tool-lapse-end") == ["STOP", "state chip"]


# --- a STOP in the wells' scan (m5 §45 D3, D4, #1204) -----------------------------------------


def test_tool_halted_presses_stop_and_reads_the_ended_screens_card(
    snap, monkeypatch
) -> None:
    monkeypatch.setattr(snap, "_marks_asked", lambda page: False)
    card = [
        "STOP was pressed",
        "Press Resume (top right)",
        'Press "Try again"',
        "Why: Try again does this step again.",
    ]
    monkeypatch.setattr(snap, "_card_lines", lambda page: card)
    page = _ToolPage()
    page.on_click["STOP"] = lambda: page.shown.add(snap.TOOL_TRY_AGAIN)

    readings = snap._act_tool_halted(page, SimpleNamespace())

    assert readings == [("halted card", " | ".join(card))]
    assert page.order == ["click:STOP"]


def test_tool_halted_says_a_scan_that_ended_before_the_stop_and_presses_nothing(
    snap, monkeypatch
) -> None:
    monkeypatch.setattr(snap, "_marks_asked", lambda page: True)
    page = _ToolPage()

    assert snap._act_tool_halted(page, SimpleNamespace()) == [
        ("halted card", snap.TOOL_SCAN_ENDED_FIRST)
    ]
    assert snap._after_tool_halted(page, SimpleNamespace()) == []
    assert page.order == []


@pytest.mark.parametrize(
    ("warning", "said"),
    [
        ("", "none"),
        (
            "the well view failed: RecursionError (see the server's log)",
            "the well view failed: RecursionError (see the server's log)",
        ),
    ],
)
def test_tool_halted_resumes_tries_again_and_reads_the_warning_line(
    snap, monkeypatch, warning: str, said: str
) -> None:
    note = "1 of 72: B2_0001 (0:01 so far)"
    monkeypatch.setattr(snap, "_wait_for_the_scan", lambda page: [("note", note)])
    monkeypatch.setattr(snap, "_chip_words", lambda page: "smc is working")
    monkeypatch.setattr(snap, "_warning_line", lambda page: warning)
    page = _ToolPage(shown={snap.TOOL_TRY_AGAIN, snap.TOOL_RESUME})
    page.on_click[snap.TOOL_RESUME] = lambda: page.shown.discard(snap.TOOL_RESUME)
    page.on_click[snap.TOOL_TRY_AGAIN] = lambda: page.shown.discard(snap.TOOL_TRY_AGAIN)

    readings = snap._after_tool_halted(page, SimpleNamespace())

    assert readings == [
        ("after try again", f"smc is working; {note}"),
        ("warning line", said),
    ]
    timeout = f"{snap.TOOL_SCAN_TIMEOUT_S * 1000:g}"
    assert page.order == [
        f"click:{snap.TOOL_RESUME}",
        f"wait:{snap.TOOL_RESUME}@{timeout}",
        f"click:{snap.TOOL_TRY_AGAIN}",
        f"wait:{snap.TOOL_TRY_AGAIN}@{timeout}",
    ]


def test_the_warning_line_is_the_lines_the_page_draws_or_nothing(snap) -> None:
    page = MagicMock()
    page.locator.return_value.all_inner_texts.return_value = ["  a line \n", " "]
    assert snap._warning_line(page) == "a line"
    page.locator.return_value.all_inner_texts.return_value = []
    assert snap._warning_line(page) == ""
    page.locator.assert_called_with(f".{snap.TOOL_WARNING_CLASS}:visible pre")
