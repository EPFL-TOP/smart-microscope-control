"""The rough demo-zeiss stand opened from its profile, on the demo adapters (m1 §8, "The rough demo-zeiss stand", #1069).

``Microscope.open`` builds the stand from ``profiles/demo-zeiss-rough.toml``: the Zeiss's Python
devices over a ``FakeMTB`` that misbehaves as the Zeiss's did at sessions 2 and 3, under the
demo camera. What these tests open is what ``smc ui``, ``smc run`` and ``smc doctor`` open with
``-p demo-zeiss-rough``. The MTB session is the process's one: every opener here closes in a
``finally``, and a stand that leaked it would make every later Zeiss fake stand of the worker
fail (``demo-zeiss``'s tests say so too).

The login that hangs is bounded by the session's own ``LOGIN_TIMEOUT_S`` (60 s, #1039). A test
that hangs it cuts the bound to 0.3 s **for that open only** and leaves every other login of the
test under 30 s, so that a thread late by a few tenths of a second on a loaded runner is not read
as stuck (FM-44, #1039's lesson). The opens that must hang run on a thread joined with a timeout,
so that a bound that is missing fails the test and does not hang the worker; no clock is read.
"""

from __future__ import annotations

import importlib
import logging
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import smc.testing.rough_stand as rough_stand
from smc.cli import app
from smc.hardware.backends.zeiss_mtb import session as mtb_session
from smc.hardware.capabilities import Camera, XYStage, ZStage
from smc.hardware.errors import CoreError, ProfileError, SafetyRefusedError
from smc.hardware.microscope import Microscope
from smc.hardware.profile import Profile
from smc.recipes import PLATE_TO_TIMELAPSE
from smc.testing import fake_mtb as fake_mtb_module
from smc.testing.fake_mtb import FakeMTB
from smc.testing.rough_stand import isolate, rough_lines
from smc.testing.sample_stand import StandSampleCamera
from smc.ui.controller import PlatePage

pytestmark = pytest.mark.demo

REPO = Path(__file__).resolve().parents[1]
PROFILES = REPO / "profiles"
ROUGH = PROFILES / "demo-zeiss-rough.toml"
DEMO_ZEISS = PROFILES / "demo-zeiss.toml"
#: B2 of the plate the file says lies where it does, in µm: the shifted A1 of ``[sample]``
#: (-38811.2, -32652.5) and one pitch (19 000 µm) on each axis. The unshifted plate has plastic
#: there: its columns are at -28 500 and -9 500, and 8.7 mm from a column's centre is past a
#: 15.6 mm well's wall.
SHIFTED_B2_UM = (-19811.2, -13652.5)
#: The bound a login that must hang is cut to, and the one every other login of such a test has.
HANG_BOUND_S = 0.3
SAFE_BOUND_S = 30.0
#: How long a thread that runs a bounded open may take before the bound is judged missing.
JOIN_S = 60.0

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
#: `smc.hardware.microscope` as a module: `smc.hardware` names a `microscope` of its own.
MICROSCOPE_MODULE = importlib.import_module("smc.hardware.microscope")


@pytest.fixture(autouse=True)
def _restore_smc_logging() -> Iterator[None]:
    # The CLI's root callback replaces the smc logger's handler and level.
    logger = logging.getLogger("smc")
    saved = (logger.level, list(logger.handlers), logger.propagate)
    yield
    logger.setLevel(saved[0])
    logger.handlers[:] = saved[1]
    logger.propagate = saved[2]


@pytest.fixture
def adapters(mm_available: bool) -> None:
    """Skips where Micro-Manager's demo adapters are absent (CI fails instead under SMC_REQUIRE_MM)."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> list[FakeMTB]:
    """Every ``FakeMTB`` the rough stand made during the test, in the order of the opens."""
    fakes: list[FakeMTB] = []

    class Recording(FakeMTB):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            fakes.append(self)

    monkeypatch.setattr(fake_mtb_module, "FakeMTB", Recording)
    return fakes


@pytest.fixture
def login_waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The bound of every wait for a login thread, kept: what the session waited, with no clock to read (FM-44)."""
    waits: list[float] = []
    real = mtb_session._wait_for_login

    def counting(done: threading.Event, timeout_s: float) -> bool:
        waits.append(timeout_s)
        return real(done, timeout_s)

    monkeypatch.setattr(mtb_session, "_wait_for_login", counting)
    return waits


@pytest.fixture
def safe_bound(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Set the login's bound for the next open: the real 60 s is too long for a test, 0.3 s too short for a login that must succeed."""
    monkeypatch.setattr(mtb_session, "LOGIN_TIMEOUT_S", SAFE_BOUND_S)

    def set_bound(seconds: float) -> None:
        monkeypatch.setattr(mtb_session, "LOGIN_TIMEOUT_S", seconds)

    return set_bound


def _join_login_threads() -> None:
    """The ``mtb-login`` threads of a hung login end once the stand's block released them."""
    for thread in threading.enumerate():
        if thread.name == "mtb-login":
            thread.join(10)


@pytest.fixture(autouse=True)
def _no_login_thread_outlives_the_test() -> Iterator[None]:
    yield
    _join_login_threads()
    alive = [t.name for t in threading.enumerate() if t.name == "mtb-login"]
    assert alive == [], "a hung login outlived its test (FM-44)"


def _session_is_free() -> None:
    """Enter ``use_api_factory`` and leave it: refused with ``MTBSessionError`` while a session is held."""
    with mtb_session.use_api_factory(FakeMTB):
        pass


def _text(output: str) -> str:
    """The output as the operator reads it: no colour codes, whatever the CI forces (FM-72)."""
    return _ANSI.sub("", output)


def _profile(*off: str) -> Profile:
    profile = Profile.load(ROUGH)
    assert profile.rough is not None
    return profile.model_copy(
        update={"rough": profile.rough.model_copy(update={"off": off})}
    )


def _open_refused(profile: Profile) -> tuple[str, str]:
    """The text of the ``CoreError`` ``Microscope.open(profile)`` raises, and the type of its cause, on a thread joined with a timeout.

    Text only: an exception kept in a local would hold its traceback, and with it the frames
    that hold the stand (FM-98). The open must be refused, or the test fails; one that does not
    return fails with the bound's name.
    """
    outcome: list[tuple[str, str] | Microscope | BaseException] = []

    def run() -> None:
        try:
            outcome.append(Microscope.open(profile))
        except CoreError as exc:
            outcome.append((str(exc), type(exc.__cause__).__name__))
        except BaseException as exc:
            outcome.append(exc)

    thread = threading.Thread(target=run, name="test-open", daemon=True)
    thread.start()
    thread.join(JOIN_S)
    assert not thread.is_alive(), (
        "the open did not return: the login has no bound (#1039)"
    )
    (result,) = outcome
    if isinstance(result, Microscope):
        result.close()
        pytest.fail("the open was not refused")
    if isinstance(result, BaseException):
        raise result
    return result


def test_the_rough_zeiss_profile_opens_with_demo_zeisss_devices_and_the_stand_has_the_rows_toward_plus_y(
    adapters: None, safe_bound: Callable[[float], None]
) -> None:
    demo_zeiss = Profile.load(DEMO_ZEISS)

    with Microscope.open(Profile.load(ROUGH)) as stand:
        # The Zeiss's twelve devices and the roles of `demo-zeiss`, on the same labels.
        assert len(stand.devices) == 12
        for role, label in demo_zeiss.roles.assign.items():
            assert stand.roles.get(role) == label
        assert isinstance(stand.require(Camera), StandSampleCamera)
        # The stand's profile is the one loaded, as written: the page and the facade read the
        # same keys (D17), the rows toward +Y and the plate where the file says it lies.
        assert stand.profile.microscope.name == "demo-zeiss-rough"
        assert stand.profile.holder.stage_mirrored is True
        assert stand.profile.sample is not None
        assert stand.profile.sample.a1_center_xy_um == (-38811.2, -32652.5)
        assert stand.profile.rough is not None


def test_the_camera_images_the_plate_where_the_file_says_it_lies(
    adapters: None, safe_bound: Callable[[float], None]
) -> None:
    # The same stage position, the shifted plate and the plate where the holder says it is:
    # a well with its cells (3000) and plastic (800), measured by the build (m1 §8).
    shifted = Profile.load(ROUGH)
    with Microscope.open(shifted) as stand:
        stand.require(XYStage).move_to_um(*SHIFTED_B2_UM)
        over_b2 = float(stand.require(Camera).snap().mean())
    # `rows-toward-plus-y` alone: the restart's key is removed, and both knobs are off.
    unshifted = isolate(shifted, "rows-toward-plus-y")
    assert unshifted.sample is not None
    assert unshifted.sample.a1_center_xy_um is None
    with Microscope.open(unshifted) as stand:
        stand.require(XYStage).move_to_um(*SHIFTED_B2_UM)
        over_plastic = float(stand.require(Camera).snap().mean())

    assert over_b2 > 2500
    assert over_plastic < 1500


def test_the_z_frame_on_the_rough_stand_is_in_doubt_and_an_absolute_move_is_refused_in_the_layers_words(
    adapters: None, safe_bound: Callable[[float], None]
) -> None:
    with Microscope.open(Profile.load(ROUGH)) as stand:
        frame = stand.z_frame()
        assert frame is not None
        assert frame.absolute is False
        z = stand.require(ZStage)
        before = z.position_um()

        with pytest.raises(SafetyRefusedError) as refused:
            z.move_to_um(10.0)

        text = str(refused.value)
        assert "the frame of Z is in doubt" in text
        assert "start smc again" in text
        assert z.position_um() == pytest.approx(before, abs=1e-9)


def test_with_z_frame_in_doubt_off_the_frame_is_absolute_and_the_move_goes(
    adapters: None, safe_bound: Callable[[float], None]
) -> None:
    # `[rough] off` read at three layers with three different values: the profile's file says
    # the entry is on (the test above), the session turns it off, and the facade says so.
    with Microscope.open(_profile("z-frame-in-doubt")) as stand:
        frame = stand.z_frame()
        assert frame is not None
        assert frame.absolute is True
        landed = stand.require(ZStage).move_to_um(10.0)
        assert landed == pytest.approx(10.0, abs=0.1)


def test_a_rough_off_that_names_a_key_of_the_file_is_refused_at_open_and_leaves_no_session(
    adapters: None,
) -> None:
    with pytest.raises(ProfileError, match=r"remove .*\[sample\] a1_center_xy_um"):
        Microscope.open(_profile("xy-restarts-at-power-on"))

    _session_is_free()


def test_the_second_open_of_a_process_gives_up_within_the_bound_with_the_diagnosis_and_the_third_connects(
    adapters: None,
    made: list[FakeMTB],
    login_waits: list[float],
    safe_bound: Callable[[float], None],
) -> None:
    profile = Profile.load(ROUGH)
    # The first open of a process connects, as a command that opens once does.
    with Microscope.open(profile) as first:
        assert len(first.devices) == 12
    safe_bound(HANG_BOUND_S)

    message, cause = _open_refused(profile)

    assert "MTB STUCK" in message
    assert f"did not return within {HANG_BOUND_S:g} s" in message
    assert message.count(mtb_session.MTB_RECOVERY) == 1
    # The load's own error (the .cfg's last line is refused first) is what the diagnosis rides on.
    assert cause == "CoreError"
    assert login_waits == [SAFE_BOUND_S, HANG_BOUND_S]
    assert [fake.login_hangs for fake in made] == [False, True]
    # The block was left with the failed open: no session is held, and no login thread is
    # left once the hung fake was released (FM-46, FM-44).
    _join_login_threads()
    assert [t for t in threading.enumerate() if t.name == "mtb-login"] == []
    _session_is_free()
    # The third open connects, with one login of its own.
    safe_bound(SAFE_BOUND_S)
    with Microscope.open(profile) as third:
        assert len(third.devices) == 12
    assert [fake.login_hangs for fake in made] == [False, True, False]
    assert made[2].logins == 1
    assert made[1].logins <= 1  # a released login succeeds, late and unused


def test_a_command_that_opens_once_never_meets_the_hang(
    adapters: None, made: list[FakeMTB], safe_bound: Callable[[float], None]
) -> None:
    # D19: the hang is on every second open of a process, so `smc doctor` and `smc run`, which
    # open once, never meet it, and need no bound cut.
    with Microscope.open(Profile.load(ROUGH)):
        pass

    assert [fake.login_hangs for fake in made] == [False]


def _page(tmp_path: Path, profile: Profile) -> PlatePage:
    run_doc = tmp_path / "run" / "run.json"
    run_doc.parent.mkdir()
    return PlatePage.closed(profile, run_doc, opener=lambda: Microscope.open(profile))


def _connect(page: PlatePage) -> str:
    page.connect()
    assert page.join(JOIN_S), "the connection did not end"
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


def test_the_hang_on_the_page_is_the_connect_outcomes_diagnosis_and_the_next_connect_works(
    adapters: None,
    tmp_path: Path,
    safe_bound: Callable[[float], None],
    login_waits: list[float],
) -> None:
    profile = Profile.load(ROUGH)
    page = _page(tmp_path, profile)
    try:
        assert _connect(page) == "connect: demo-zeiss-rough connected, 12 devices"
        page.disconnect()
        assert page.join(JOIN_S), "the disconnection did not end"
        assert not page.connected
        safe_bound(HANG_BOUND_S)

        outcome = _connect(page)

        # The page's own Connect outcome carries the diagnosis, and the stand is not connected.
        assert not page.connected
        assert outcome.startswith("connect: CoreError: could not load ")
        assert "MTB STUCK" in outcome
        assert f"did not return within {HANG_BOUND_S:g} s" in outcome
        safe_bound(SAFE_BOUND_S)
        # The next Connect works: the failed open left no session and no thread.
        _join_login_threads()
        assert _connect(page) == "connect: demo-zeiss-rough connected, 12 devices"
        assert page.connected
        assert login_waits == [SAFE_BOUND_S, HANG_BOUND_S, SAFE_BOUND_S]
    finally:
        _let_go_of(page)


def _let_go_of(page: PlatePage) -> None:
    """End the page and release the stand its last Connect opened: ``close()`` never does, and the process's one MTB session would stay held (FM-46)."""
    page.close()
    page.release()
    _join_login_threads()


class RecoveryBlockFlattenedError(AssertionError):
    """The page's Connect outcome has no line of the recovery block on a line of its own (#1102)."""


@pytest.mark.xfail(
    strict=True,
    raises=RecoveryBlockFlattenedError,
    reason="#1102: the page's Connect outcome flattens the line breaks of MTB's recovery block",
)
def test_the_connect_outcome_keeps_the_recovery_blocks_line_breaks(
    adapters: None, tmp_path: Path, safe_bound: Callable[[float], None]
) -> None:
    profile = Profile.load(ROUGH)
    page = _page(tmp_path, profile)
    try:
        # The steps before the claim are plain assertions: one that fails is a red test, not
        # the expected failure that #1102 holds.
        assert _connect(page).startswith("connect: demo-zeiss-rough connected")
        page.disconnect()
        assert page.join(JOIN_S)
        safe_bound(HANG_BOUND_S)

        outcome = _connect(page)

        assert "MTB STUCK" in outcome
        # What the CLI prints: each line of the block on a line of its own, so that the lines
        # can be pasted as they are into PowerShell (the block says so).
        if not any(
            line.startswith("Stop-Process -Name ZISProtocolServerx64")
            for line in outcome.splitlines()
        ):
            raise RecoveryBlockFlattenedError(outcome)
    finally:
        _let_go_of(page)


def _doctor(*args: str) -> tuple[int, str]:
    """``smc doctor`` on a thread joined with a timeout: a login without a bound fails the test, it does not hang the worker."""
    outcome: list[tuple[int, str]] = []

    def run() -> None:
        result = runner.invoke(app, ["doctor", *args])
        outcome.append((result.exit_code, _text(result.output)))

    thread = threading.Thread(target=run, name="test-doctor", daemon=True)
    thread.start()
    thread.join(JOIN_S)
    assert not thread.is_alive(), (
        "smc doctor did not end: the login has no bound (#1039)"
    )
    return outcome[0]


def test_smc_doctor_on_the_rough_stand_prints_each_entry_and_passes_once(
    adapters: None, monkeypatch: pytest.MonkeyPatch, safe_bound: Callable[[float], None]
) -> None:
    monkeypatch.chdir(REPO)  # `-p ...` is a name

    code, output = _doctor("-p", "demo-zeiss-rough")

    assert code == 0, output
    assert "Profile demo-zeiss-rough" in output
    assert "Rough: the Zeiss-shaped demo stand" in output
    lines = output.splitlines()
    for name in (
        "rows-toward-plus-y",
        "xy-restarts-at-power-on",
        "login-hangs",
        "z-frame-in-doubt",
    ):
        line = next(ln for ln in lines if ln.startswith(f"  on   {name}: "))
        # Not wrapped: its source is on the same line (FM-37).
        assert "(measured: " in line
    assert "  not faked yet: " in output
    # After the sample's lines, before the fake MTB's: the plate is what it misbehaves on.
    assert (
        output.index("Sample:") < output.index("Rough:") < output.index("MTB: a fake")
    )
    assert "loads and answers" in output
    # The centre written in the file is not used there, and the expert is told so (D56).
    unused = Profile.load(ROUGH).holder.unused_centre_line
    assert unused
    assert unused in output
    # The kind stand says nothing of it.
    kind, kind_output = _doctor("-p", "demo-zeiss")
    assert kind == 0, kind_output
    assert unused not in kind_output
    assert "Rough:" not in kind_output


def test_smc_doctor_reads_the_keys_of_the_profile_it_is_given_and_says_off_for_one_removed(
    adapters: None, tmp_path: Path, safe_bound: Callable[[float], None]
) -> None:
    # The two entries that are keys of the file (D17) are what the profile says: a copy with
    # the plate's shift removed is not said to misbehave as the shipped one does.
    source = ROUGH.read_text(encoding="utf-8")
    kept = [
        line for line in source.splitlines() if not line.startswith("a1_center_xy_um")
    ]
    assert len(kept) == len(source.splitlines()) - 1
    copy = tmp_path / "demo-zeiss-rough.toml"
    copy.write_text("\n".join(kept) + "\n", encoding="utf-8")
    (tmp_path / "demo-zeiss.cfg").write_bytes(
        (PROFILES / "demo-zeiss.cfg").read_bytes()
    )

    code, output = _doctor("-p", str(copy))

    assert code == 0, output
    assert (
        "  off  xy-restarts-at-power-on: its keys are not in the profile "
        "([sample] a1_center_xy_um)"
    ) in output
    assert "  on   rows-toward-plus-y: " in output
    assert "  on   login-hangs: " in output


def test_smc_doctor_on_a_hung_login_ends_exit_one_with_the_diagnosis_in_the_bound(
    adapters: None,
    monkeypatch: pytest.MonkeyPatch,
    safe_bound: Callable[[float], None],
) -> None:
    # `smc doctor` opens once, so the hang is brought to its first open (D19).
    monkeypatch.chdir(REPO)
    monkeypatch.setattr(rough_stand, "LOGIN_HANGS_EVERY", 1)
    safe_bound(HANG_BOUND_S)

    code, output = _doctor("-p", "demo-zeiss-rough")

    assert code == 1, output
    assert "MTB STUCK" in output
    assert f"did not return within {HANG_BOUND_S:g} s" in output
    # The block's lines are the stand operator's to paste as they are: each on a line of its own.
    lines = [line.strip() for line in output.splitlines()]
    assert any(line.startswith("$svc = Get-Service 'MTBService*'") for line in lines)
    assert any(
        line.startswith("Stop-Process -Name ZISProtocolServerx64") for line in lines
    )
    assert "loads and answers" not in output


def test_doctor_prints_the_rough_zeiss_stand_under_cp1252(
    adapters: None, tmp_path: Path
) -> None:
    # `µ` has a byte in cp1252, and the lines of the catalogue carry it (FM-20, FM-42).
    out = tmp_path / "doctor.txt"
    with out.open("wb") as handle:
        done = subprocess.run(
            [sys.executable, "-m", "smc.cli", "doctor", "-p", str(ROUGH)],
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
    assert (
        "  on   xy-restarts-at-power-on: XY restarted at the stand's last power-on"
        in (text)
    )
    assert "(5.1, 26.8) µm" in text
    # Every line, the last (what is not faked yet) included, arrives as it is built: a
    # character cp1252 cannot encode would come out as `?` and the line would not be found.
    profile = Profile.load(ROUGH)
    assert profile.rough is not None
    for line in rough_lines(profile.rough, profile):
        assert line in text


def test_smc_recipes_check_passes_on_the_rough_zeiss_stand(
    adapters: None, monkeypatch: pytest.MonkeyPatch, safe_bound: Callable[[float], None]
) -> None:
    # As on `demo-zeiss` (#1067): the rough stand sets the holder's centre, so that the walk
    # reaches the first step that meets the shift, and the recipe lacks nothing for it.
    monkeypatch.chdir(REPO)

    result = runner.invoke(
        app,
        ["recipes", "check", PLATE_TO_TIMELAPSE.name, "--profile", "demo-zeiss-rough"],
    )

    output = _text(result.output)
    assert result.exit_code == 0, output
    assert output.strip().splitlines()[-1] == (
        f"\N{CHECK MARK} {PLATE_TO_TIMELAPSE.title}: this stand has what the recipe needs"
    )


def test_a_fake_mtb_stand_with_no_rough_table_never_imports_the_rough_catalogue(
    adapters: None,
) -> None:
    # The branch is the profile's, imported inside it as the sample's is: in a fresh interpreter,
    # since another test may have imported the module already.
    code = (
        "import sys\n"
        "from smc.hardware.microscope import Microscope\n"
        f"stand = Microscope.open({str(DEMO_ZEISS)!r})\n"
        "assert stand.profile.rough is None\n"
        "stand.close()\n"
        "assert 'smc.testing.rough_stand' not in sys.modules, 'imported'\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
