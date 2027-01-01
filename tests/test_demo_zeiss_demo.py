"""The Zeiss-like demo stand opened from its profile: the Zeiss's Python devices over ``FakeMTB`` (m1 §8, #867).

``Microscope.open`` builds the stand from ``profiles/demo-zeiss.toml``, so what these
tests open is what ``smc run``, ``smc ui`` and ``smc doctor`` open with ``-p demo-zeiss``.
The MTB session is the process's one (m4 §6): every opener here closes in a ``finally``,
and the tests of the close prove that a stand leaves none behind, since one that leaked
would make every later Zeiss fake stand of the worker fail with ``MTBSessionError``.
Thresholds sit far from the measured values (plastic 800, a well with its cells 3000).
"""

from __future__ import annotations

import gc
import importlib
import json
import logging
import weakref
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from smc.cli import app
from smc.hardware.backends.zeiss_mtb import session as mtb_session
from smc.hardware.backends.zeiss_mtb.api import MTBSessionError
from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    Channels,
    LightSource,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.errors import AutofocusUnsupportedError, CoreError, HardwareError
from smc.hardware.microscope import Microscope
from smc.hardware.profile import Profile, ZeissSection
from smc.hardware.roles import Role
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.slots import ScanPlanResult
from smc.run import StageStatus
from smc.testing import fake_mtb as fake_mtb_module
from smc.testing.fake_mtb import FakeMTB, fake_mtb_lines
from smc.testing.sample_stand import StandSampleCamera, sample_refs

pytestmark = pytest.mark.demo

PROFILES = Path(__file__).resolve().parents[1] / "profiles"
DEMO_ZEISS_TOML = PROFILES / "demo-zeiss.toml"
DEMO_ZEISS_CFG = PROFILES / "demo-zeiss.cfg"
ZEISS_TOML = PROFILES / "zeiss-observer7.toml"
ZEISS_CFG = PROFILES / "zeiss-observer7.cfg"
#: B4 of the centred 24-well plate: A1 at (-47 500, -28 500) um, as the Zeiss's rows run
#: toward +Y (#1037), 19 mm pitch, three columns across and one row on.
B4_UM = (9500.0, -9500.0)

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})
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


def _session_is_free() -> None:
    """Enter ``use_api_factory`` and leave it: refused with ``MTBSessionError`` while a session is held."""
    with mtb_session.use_api_factory(FakeMTB):
        pass


def test_demo_zeiss_opens_with_the_zeiss_roles_a_one_shot_autofocus_and_the_sample(
    demo_zeiss_microscope: Microscope,
) -> None:
    stand = demo_zeiss_microscope
    zeiss = Profile.load(ZEISS_TOML)

    # The roles the Zeiss profile assigns, on the same device labels.
    assert stand.profile.roles.assign == zeiss.roles.assign
    for role, label in zeiss.roles.assign.items():
        assert stand.roles.get(role) == label
    assert stand.roles.get(Role.camera) == "Camera"
    # One shot at a time: Definite Focus 2 refuses to engage, with nothing sent.
    with pytest.raises(AutofocusUnsupportedError):
        stand.require(Autofocus).engage()
    # The demo camera, with the synthetic plate over its pixels.
    assert isinstance(stand.require(Camera), StandSampleCamera)
    assert stand.profile.microscope.name == "demo-zeiss"
    assert stand.profile.sample is not None
    assert stand.profile.sample.plate == "24-well"


def test_demo_zeiss_frames_are_1200_square_16_bit_and_show_the_24_well_plate(
    demo_zeiss_microscope: Microscope,
) -> None:
    camera = demo_zeiss_microscope.require(Camera)

    at_origin = camera.snap()
    demo_zeiss_microscope.require(XYStage).move_to_um(*B4_UM)
    over_b4 = camera.snap()

    assert at_origin.shape == over_b4.shape == (1200, 1200)
    assert camera.image_shape() == (1200, 1200)
    assert camera.bit_depth() == 16
    # The origin is plastic (800) and B4 a well with its cells (3000): the plate is the 24-well
    # one, whose B4 lies 9.5 mm from the origin (the 96-well plate's would be plastic there).
    assert float(at_origin.mean()) < 1500
    assert float(over_b4.mean()) > 2500


def test_the_colibri_starts_on_an_led_and_lights_for_a_snap(
    demo_zeiss_microscope: Microscope,
) -> None:
    stand = demo_zeiss_microscope
    core = stand.core

    assert core.getProperty("Colibri", "LED") == "475nm"
    assert stand.require(Camera).snap().shape == (1200, 1200)
    shutter = stand.require(Shutter)
    shutter.set_open(True)
    assert shutter.is_open()
    shutter.set_open(False)
    # The .cfg's line is what lights it: with no LED chosen the Colibri refuses (m4 §7.6).
    core.setProperty("Colibri", "LED", "None")
    with pytest.raises(HardwareError, match="no LED is selected"):
        shutter.set_open(True)
    assert stand.require(LightSource) is not None


def test_demo_zeiss_has_the_zeiss_cfgs_channels(
    demo_zeiss_microscope: Microscope,
) -> None:
    # timelapse §4.10 D93: the Zeiss's two presets, their keys in their order, with the same
    # values (the shutter, the Colibri's LED and intensity, the turrets' positions, these under
    # FakeMTB's labels). The synthetic plate reads no channel: both show the same picture, so a
    # wrong cube would show in no image.
    fake_labels = {
        "none": "none (1)",
        "38 HE Green Fluorescent Prot": "38 HE eGFP",
        "100% L": "Sideport 100% Left",
    }
    zeiss: dict[str, list[tuple[str, str, str]]] = {}
    for line in ZEISS_CFG.read_text(encoding="utf-8").splitlines():
        if line.startswith("#py ConfigGroup,Channel,"):
            _, _, preset, device, prop, value = line.split(",")
            zeiss.setdefault(preset, []).append((device, prop, value))
    assert list(zeiss) == ["BF", "GFP"]
    channels = demo_zeiss_microscope.require(Channels)

    assert channels.names() == list(zeiss)
    for name, wanted in zeiss.items():
        settings = channels.preset(name).settings
        assert list(settings) == [
            (device, prop, fake_labels.get(value, value))
            for device, prop, value in wanted
        ], name
    # The stand opens on none of them, and reads back what is selected.
    assert channels.current() is None
    for name in ("GFP", "BF"):
        assert channels.select(name) == name


def test_learn_then_stabilize_brings_z_back_after_a_move(
    demo_zeiss_microscope: Microscope,
) -> None:
    autofocus = demo_zeiss_microscope.require(Autofocus)
    z = demo_zeiss_microscope.require(ZStage)
    start_um = z.position_um()
    # The fake's focus starts on the sample's plane, not at its own 1000 um (profile [fake_mtb]).
    assert start_um == pytest.approx(0.0, abs=0.01)

    autofocus.learn_reference()
    z.move_by_um(-2.0)
    assert z.position_um() == pytest.approx(start_um - 2.0, abs=0.01)
    autofocus.stabilize_now()

    assert z.position_um() == pytest.approx(start_um, abs=0.01)


def test_closing_demo_zeiss_leaves_no_mtb_session(mm_available: bool) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    stand = Microscope.open(DEMO_ZEISS_TOML)
    try:
        with pytest.raises(MTBSessionError):
            _session_is_free()
    finally:
        stand.close()

    _session_is_free()


def _broken_copy(folder: Path) -> Path:
    """A copy of the profile whose ``.cfg`` names a Python device class that does not exist."""
    cfg = DEMO_ZEISS_CFG.read_text(encoding="utf-8")
    broken = cfg.replace("MTBDefiniteFocus", "MTBNoSuchDevice")
    assert broken != cfg
    (folder / "demo-zeiss.cfg").write_text(broken, encoding="utf-8")
    path = folder / "demo-zeiss.toml"
    path.write_text(DEMO_ZEISS_TOML.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def test_a_failed_open_of_demo_zeiss_leaves_no_mtb_session(
    mm_available: bool, tmp_path: Path
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    broken = _broken_copy(tmp_path)

    # The open must fail, or the test would prove nothing about a failed one.
    stands: list[Microscope] = []
    try:
        with pytest.raises(HardwareError):
            stands.append(Microscope.open(broken))
    finally:
        for unexpected in stands:
            unexpected.close()

    _session_is_free()
    # And a stand that opens after it is served as usual.
    with Microscope.open(DEMO_ZEISS_TOML) as stand:
        assert stand.require(Camera).image_shape() == (1200, 1200)


def _renamed(profile: Profile, name: str) -> Profile:
    """``profile`` under another name: a second stand of the same files, told apart in a message."""
    return profile.model_copy(
        update={"microscope": profile.microscope.model_copy(update={"name": name})}
    )


def _refused_open(profile: Profile) -> tuple[str, str]:
    """The message and the cause's type of the ``CoreError`` that ``Microscope.open(profile)`` raises.

    Text only: an exception kept in a local would hold its traceback, and with it the
    frames that hold the stand (FM-98). The open must be refused, or the test fails.
    """
    stands: list[Microscope] = []
    try:
        try:
            stands.append(Microscope.open(profile))
        except CoreError as exc:
            return str(exc), type(exc.__cause__).__name__
    finally:
        for unexpected in stands:
            unexpected.close()
    pytest.fail("the open was not refused")


def test_a_second_open_is_refused_with_a_core_error_that_names_the_open_stand(
    demo_zeiss_microscope: Microscope,
) -> None:
    first = demo_zeiss_microscope
    second = _renamed(Profile.load(DEMO_ZEISS_TOML), "demo-zeiss-second")

    message, cause = _refused_open(second)

    # `smc` prints a HardwareError as its own line; an MTBSessionError (a RuntimeError of the
    # Zeiss backend) read "unexpected MTBSessionError ... file an issue" (#902).
    assert message.startswith(
        "demo-zeiss-second: cannot open: the stand 'demo-zeiss' is open and holds this "
        "process's one MTB session"
    )
    assert message.endswith("close it first, or open this stand in another process")
    assert cause == "MTBSessionError"
    # Refused before anything was loaded: the first stand is untouched.
    assert first.require(Camera).snap().shape == (1200, 1200)
    assert first.require(ZStage).position_um() == pytest.approx(0.0, abs=0.01)


def test_a_fake_stand_opened_beside_a_tests_fake_block_says_no_stand_holds_it(
    mm_available: bool,
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    with mtb_session.use_api_factory(FakeMTB):
        message, cause = _refused_open(Profile.load(DEMO_ZEISS_TOML))

    assert message.startswith(
        "demo-zeiss: cannot open: this process already holds an MTB session"
    )
    assert "no [fake_mtb] stand holds it: a Zeiss stand's login" in message
    assert message.endswith("open this stand in another process")
    assert cause == "MTBSessionError"
    _session_is_free()


def _naming_the_mtb(how: str) -> Profile:
    """A profile without ``[fake_mtb]`` that names an MTB, one way at a time, as a real Zeiss profile does."""
    demo = Profile.load(DEMO_ZEISS_TOML)
    # The two keys are tried over the demo configuration (no `.cfg`, so no Python device), so
    # that each rule refuses alone; the `.cfg` rule over a `.cfg` and no key.
    no_cfg = demo.micromanager.model_copy(update={"config": ""})
    if how == "mtb_api_dll":
        return demo.model_copy(
            update={
                "fake_mtb": None,
                "micromanager": no_cfg,
                "zeiss": ZeissSection(mtb_api_dll=str(PROFILES / "MTBApi.dll")),
            }
        )
    if how == "mtb_runtime_config":
        return demo.model_copy(
            update={
                "fake_mtb": None,
                "micromanager": no_cfg,
                "zeiss": ZeissSection(mtb_runtime_config=str(PROFILES / "rt.json")),
            }
        )
    if how == "cfg_with_mtb_devices":
        return demo.model_copy(update={"fake_mtb": None})
    assert how == "zeiss-observer7"
    return Profile.load(ZEISS_TOML)


@pytest.mark.parametrize(
    "how",
    ["mtb_api_dll", "mtb_runtime_config", "cfg_with_mtb_devices", "zeiss-observer7"],
)
def test_a_held_fake_is_not_served_to_a_profile_that_names_an_mtb(
    demo_zeiss_microscope: Microscope, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    # A [fake_mtb] stand that is never closed leaves its fake as the process's MTB session, and
    # the Python devices of the next stand log in to whatever `session.shared()` holds (#902).
    first = demo_zeiss_microscope
    other = _naming_the_mtb(how)
    handed_over: list[Profile] = []
    monkeypatch.setattr(
        MICROSCOPE_MODULE, "_hand_over_mtb_settings", handed_over.append
    )

    message, cause = _refused_open(other)

    assert message.startswith(
        f"{other.microscope.name}: cannot open: this profile names an MTB"
    )
    assert "the fake MTB of the stand 'demo-zeiss', which is open" in message
    assert message.endswith(
        "the fake would be served as this stand's MTB. Close 'demo-zeiss' first, or open "
        "this stand in another process"
    )
    assert cause == "NoneType"
    # Refused before `_hand_over_mtb_settings`: with the session held its setters only warn
    # and change nothing, so the DLL and the runtime read the same either way, and a spy is
    # what tells the order.
    assert handed_over == []
    assert first.require(Camera).snap().shape == (1200, 1200)


def test_an_unreadable_cfg_is_refused_while_a_fake_holds_the_session(
    demo_zeiss_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A .cfg that exists and cannot be read for a moment (a scanner, a sync client) must not
    # pass the guard: `open_core` would read it a moment later and serve the fake to it.
    def held_by_a_scanner(config: Path) -> bool:
        raise PermissionError("held by a scanner")

    monkeypatch.setattr(MICROSCOPE_MODULE, "declares_mtb_devices", held_by_a_scanner)

    message, cause = _refused_open(_naming_the_mtb("cfg_with_mtb_devices"))

    assert (
        "cannot be read to tell whether it names an MTB (held by a scanner)" in message
    )
    assert "the fake MTB of the stand 'demo-zeiss'" in message
    assert cause == "PermissionError"
    assert demo_zeiss_microscope.require(Camera).snap().shape == (1200, 1200)


def test_a_missing_cfg_is_left_to_open_core_while_a_fake_holds_the_session(
    demo_zeiss_microscope: Microscope,
) -> None:
    # Nothing can be served from a file that is not there: the open ends with its own message.
    missing = _naming_the_mtb("cfg_with_mtb_devices").model_copy(
        update={
            "micromanager": Profile.load(DEMO_ZEISS_TOML).micromanager.model_copy(
                update={"config": "no-such-stand.cfg"}
            )
        }
    )

    message, _ = _refused_open(missing)

    assert message.startswith("configuration not found: ")
    assert "no-such-stand.cfg" in message
    assert demo_zeiss_microscope.require(Camera).snap().shape == (1200, 1200)


def test_a_tests_own_fake_block_is_still_served_to_a_profile_that_names_an_mtb(
    mm_available: bool,
) -> None:
    # The positive control: the refusal is of a held `[fake_mtb]` stand only. A test's own
    # `use_api_factory` block serves a profile whose `.cfg` has MTB devices through
    # `Microscope.open`, as `zeiss_fake_microscope` does through `from_core`.
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    other = _naming_the_mtb("cfg_with_mtb_devices")

    with mtb_session.use_api_factory(FakeMTB):
        stand = Microscope.open(other)
        try:
            assert stand.require(ZStage).position_um() == pytest.approx(
                1000.0, abs=0.01
            )
        finally:
            stand.close()


def test_the_holder_is_forgotten_when_its_stand_closes_or_its_open_fails(
    mm_available: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What a profile that names an MTB meets after the stand is gone is its own open, not the
    # refusal: `open_core` is patched to stop it at a sentinel, so that no login is made.
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    other = _naming_the_mtb("cfg_with_mtb_devices")

    def sentinel(*args: object, **kwargs: object) -> None:
        raise RuntimeError("stopped before the core")

    def meets_the_sentinel() -> None:
        with monkeypatch.context() as patch:
            patch.setattr(MICROSCOPE_MODULE, "open_core", sentinel)
            with pytest.raises(RuntimeError, match="stopped before the core"):
                Microscope.open(other)

    Microscope.open(DEMO_ZEISS_TOML).close()
    meets_the_sentinel()

    stands: list[Microscope] = []
    try:
        with pytest.raises(HardwareError):
            stands.append(Microscope.open(_broken_copy(tmp_path)))
    finally:
        for unexpected in stands:
            unexpected.close()
    meets_the_sentinel()


def test_a_stand_in_dropped_without_close_is_no_longer_a_holder() -> None:
    # A facade that is dropped without `close()` releases the session when the collector frees
    # its stack (measured), and the holder must go with it: a flag only `close()` cleared
    # refused a real profile on a free session. The block is entered directly (no core is
    # built, so no relay is left attached to a core the collector frees, FM-179).
    stacks = [MICROSCOPE_MODULE._enter_stand_in(Profile.load(DEMO_ZEISS_TOML))]
    try:
        assert MICROSCOPE_MODULE._held_by() == "demo-zeiss"
        with pytest.raises(MTBSessionError):
            _session_is_free()

        stacks.clear()
        gc.collect()

        assert MICROSCOPE_MODULE._held_by() is None
        _session_is_free()
    finally:
        for stack in stacks:
            MICROSCOPE_MODULE._leave_stand_in(stack, "demo-zeiss")


def test_a_late_close_does_not_erase_the_holder_of_the_stand_opened_since() -> None:
    # Stand A's block has released the session, and its `finally` has not run yet: stand B
    # opens in that window. A's late clear must not erase B's name, or a profile that names
    # an MTB would be served B's fake.
    demo = Profile.load(DEMO_ZEISS_TOML)
    stack_a = MICROSCOPE_MODULE._enter_stand_in(demo)
    assert stack_a is not None
    stack_a.close()
    stack_b = MICROSCOPE_MODULE._enter_stand_in(_renamed(demo, "demo-zeiss-b"))
    assert stack_b is not None
    try:
        MICROSCOPE_MODULE._leave_stand_in(stack_a, "demo-zeiss")

        assert MICROSCOPE_MODULE._held_by() == "demo-zeiss-b"
    finally:
        MICROSCOPE_MODULE._leave_stand_in(stack_b, "demo-zeiss-b")

    assert MICROSCOPE_MODULE._held_by() is None
    _session_is_free()


def test_a_failed_real_logins_dll_state_survives_a_fake_stand(
    mm_available: bool,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A real login that failed after the DLL loaded leaves `_dll_loaded` set (.NET keeps the
    # assembly), and the DLL and runtime it was given. The fake stand names none, loads none:
    # its open and its close leave all three, and say nothing about a DLL (FM-315, #902).
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    dll = PROFILES / "MTBApi.dll"
    config = PROFILES / "MTBService.runtimeconfig.json"
    monkeypatch.setattr(mtb_session, "_dll_loaded", True)
    monkeypatch.setattr(mtb_session, "_api_dll", dll)
    monkeypatch.setattr(mtb_session, "_runtime_config", config)
    caplog.set_level(logging.WARNING, logger="smc.hardware.zeiss_mtb")

    Microscope.open(DEMO_ZEISS_TOML).close()

    assert mtb_session._dll_loaded is True
    assert mtb_session._api_dll == dll
    assert mtb_session._runtime_config == config
    assert "MTB already runs on" not in caplog.text


def test_an_open_whose_facade_cannot_be_built_leaves_no_mtb_session(
    mm_available: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The other half of a failed open: the core loaded, the roles did not resolve. The core is
    # closed and the fake logged out after it, and the open's own error is the one raised.
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")

    def refuses(cls: type[Microscope], *args: Any, **kwargs: Any) -> Microscope:
        raise RuntimeError("no facade for this core")

    monkeypatch.setattr(Microscope, "from_core", classmethod(refuses))
    stands: list[Microscope] = []
    try:
        with pytest.raises(RuntimeError, match="no facade for this core"):
            stands.append(Microscope.open(DEMO_ZEISS_TOML))
    finally:
        for unexpected in stands:
            unexpected.close()

    _session_is_free()


@pytest.fixture
def fake_that_will_not_log_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """``fake_mtb_session`` logs out as it does, then raises: a failing exit of the stand-in's block."""
    real = fake_mtb_module.fake_mtb_session

    @contextmanager
    def failing(section: Any) -> Iterator[FakeMTB]:
        try:
            with real(section) as fake:
                yield fake
        finally:
            raise RuntimeError("the fake would not log out")

    monkeypatch.setattr(fake_mtb_module, "fake_mtb_session", failing)


def test_a_failing_exit_of_the_fake_is_logged_and_never_replaces_the_opens_error(
    mm_available: bool,
    tmp_path: Path,
    fake_that_will_not_log_out: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # FM-49: a cleanup that fails while the stand is already failing reports itself and lets the
    # first error through, or the operator reads the logout and not the .cfg that is broken.
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    broken = _broken_copy(tmp_path)
    caplog.set_level(logging.ERROR, logger="smc.hardware.microscope")
    stands: list[Microscope] = []

    try:
        with pytest.raises(HardwareError):
            stands.append(Microscope.open(broken))
    finally:
        for unexpected in stands:
            unexpected.close()

    assert "demo-zeiss: leaving the fake MTB failed" in caplog.text
    _session_is_free()


def test_a_failing_exit_of_the_fake_is_logged_when_the_stand_closes(
    mm_available: bool,
    fake_that_will_not_log_out: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    caplog.set_level(logging.ERROR, logger="smc.hardware.microscope")
    stand = Microscope.open(DEMO_ZEISS_TOML)

    stand.close()

    assert "demo-zeiss: leaving the fake MTB failed" in caplog.text
    _session_is_free()


def test_an_interrupt_in_the_detach_still_logs_the_fake_out(
    mm_available: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    real = MICROSCOPE_MODULE.detach_callbacks
    calls: list[int] = []

    def interrupted_once(core: object) -> None:
        # The detach itself runs: a second Ctrl-C lands after it, in the same `finally`.
        real(core)
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt

    monkeypatch.setattr(MICROSCOPE_MODULE, "detach_callbacks", interrupted_once)
    stand = Microscope.open(DEMO_ZEISS_TOML)
    try:
        # No `as`: the ExceptionInfo would hold the traceback, and so the core.
        with pytest.raises(KeyboardInterrupt):
            stand.close()

        # The fake was logged out all the same: a later stand of the process is served.
        _session_is_free()
    finally:
        stand.close()
    assert calls == [1, 1]


def test_a_dropped_demo_zeiss_facade_and_core_are_freed_by_the_cyclic_collector(
    mm_available: bool, no_cyclic_gc: None, caplog: pytest.LogCaptureFixture
) -> None:
    """After ``close()`` nothing of ours holds the facade or the core for good: ``gc.collect()`` frees both.

    Not "without the cyclic collector" (FM-92's test of the other stands, and what #867's plan
    asked for): no unicore stand can be freed by reference counting alone with pymmcore-plus
    0.18.1, ``zeiss_fake_microscope``'s included. ``UniMMCore.loadDevice`` tries the C++
    ``loadDevice`` first, which raises, and falls back to the Python device; the ten
    exceptions of a Zeiss ``.cfg`` keep their tracebacks, whose frames hold the core and,
    by ``f_back``, the frame of ``Microscope.open`` and so the facade (FM-325; Plan
    deviation on #867). What a ``[fake_mtb]`` stand could add is a holder that outlives the cycle (a
    module global, the MTB session, the stand-in's block), and that is what this finds.
    """
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    # pymmcore-plus logs "Initialized core %s" at DEBUG with the core as the argument, and
    # pytest keeps every LogRecord with its arguments: the level is raised for the test to
    # find the core held by our code, not by pytest.
    caplog.set_level(logging.INFO, logger="pymmcore-plus")
    caplog.set_level(logging.INFO, logger="smc")
    stand = Microscope.open(DEMO_ZEISS_TOML)
    try:
        stand.require(XYStage).move_to_um(*B4_UM)
        stand.require(Camera).snap()
        stand.require(Autofocus).learn_reference()
        stand.require(ZStage).move_by_um(-2.0)
        stand.require(Autofocus).stabilize_now()
        stand.state()
    finally:
        stand.close()
    alive = {"facade": weakref.ref(stand), "core": weakref.ref(stand.core)}
    del stand
    gc.collect()

    assert {name: ref() is not None for name, ref in alive.items()} == {
        "facade": False,
        "core": False,
    }


def test_the_suggested_coverage_lays_at_most_25_fields_in_a_well_at_the_forty(
    demo_zeiss_microscope: Microscope, tmp_path: Path
) -> None:
    # What [suggest.scan-plan] promises (a well takes seconds at the 40x): measured with the
    # tool, so that a pixel size, a plate or a coverage that drifts turns this red and the plate
    # page does not suggest a 47 x 47 grid.
    profile = demo_zeiss_microscope.profile
    assert profile.sample is not None
    suggestion = profile.suggest["scan-plan"]
    run_doc = tmp_path / "run.json"
    registration = load("plate-registration")
    # The wells where the stand draws them: its rows run toward +Y (#1037).
    refs = json.dumps(
        [ref.model_dump() for ref in sample_refs(profile.sample, mirrored=True)]
    )
    registered = run_plugin(
        registration.plugin,
        demo_zeiss_microscope,
        parse_params(
            registration.plugin.Params,
            [f"plate={profile.sample.plate}", f"refs={refs}"],
        ),
        run_doc,
        plugin_version=registration.version,
    )
    assert registered.status is StageStatus.done, registered.error
    planning = load("scan-plan")

    planned = run_plugin(
        planning.plugin,
        demo_zeiss_microscope,
        parse_params(
            planning.plugin.Params,
            [
                *suggestion.params,
                "wells=B2",
                f"objective={profile.recipe.scan_objective}",
            ],
        ),
        run_doc,
        plugin_version=planning.version,
    )

    assert planned.status is StageStatus.done, planned.error
    plan = ScanPlanResult.model_validate(planned.result)
    assert plan.objective == profile.recipe.scan_objective
    assert 1 < len(plan.fields) <= 25


def _pydevice_lines(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("#py pyDevice,")
    ]


def test_demo_zeiss_cfg_has_the_zeiss_cfgs_python_devices() -> None:
    # The demo follows the stand: a device added to zeiss-observer7.cfg fails this until the
    # demo's has it too (#862 carries such a change over).
    assert _pydevice_lines(DEMO_ZEISS_CFG) == _pydevice_lines(ZEISS_CFG)
    assert len(_pydevice_lines(DEMO_ZEISS_CFG)) == 10
    # unicore reads the file as cp1252 on Windows: ASCII only (m4 section 10).
    DEMO_ZEISS_CFG.read_bytes().decode("ascii")


def test_the_doctors_lines_about_the_fake_fit_a_cp1252_stream() -> None:
    # A redirected doctor on Windows writes cp1252 with strict errors (FM-20).
    section = Profile.load(DEMO_ZEISS_TOML).fake_mtb
    assert section is not None

    lines = fake_mtb_lines(section)

    assert lines
    for line in lines:
        line.encode("cp1252")
    assert "not the Zeiss stand's" in lines[0]
    assert "0 µm" in lines[1]


def test_doctor_passes_on_demo_zeiss_and_says_mtb_is_the_fake(
    mm_available: bool,
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")

    result = runner.invoke(app, ["doctor", "-p", str(DEMO_ZEISS_TOML)])

    assert result.exit_code == 0, result.output
    assert "Profile demo-zeiss" in result.output
    assert "demo-zeiss loads and answers." in result.output
    # The fake's lines follow the role table and the sample's, and come before the state line.
    assert "MTB: a fake in Python (smc.testing.fake_mtb)" in result.output
    assert result.output.index(
        "Sample: a synthetic 24-well plate"
    ) < result.output.index("MTB: a fake in Python")
    assert result.output.index("MTB: a fake in Python") < result.output.index(
        "shutter closed"
    )
    # And no session is left behind by the command.
    _session_is_free()
