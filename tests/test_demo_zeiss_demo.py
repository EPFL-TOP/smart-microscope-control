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
import logging
import weakref
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from smc.cli import app
from smc.hardware.backends.zeiss_mtb import session as mtb_session
from smc.hardware.backends.zeiss_mtb.api import MTBSessionError
from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    LightSource,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.errors import AutofocusUnsupportedError, HardwareError
from smc.hardware.microscope import Microscope
from smc.hardware.profile import Profile
from smc.hardware.roles import Role
from smc.testing.fake_mtb import FakeMTB, fake_mtb_lines
from smc.testing.sample_stand import StandSampleCamera

pytestmark = pytest.mark.demo

PROFILES = Path(__file__).resolve().parents[1] / "profiles"
DEMO_ZEISS_TOML = PROFILES / "demo-zeiss.toml"
DEMO_ZEISS_CFG = PROFILES / "demo-zeiss.cfg"
ZEISS_TOML = PROFILES / "zeiss-observer7.toml"
ZEISS_CFG = PROFILES / "zeiss-observer7.cfg"
#: B4 of the centred 24-well plate: A1 at (-47 500, 28 500) um, 19 mm pitch, three
#: columns across and one row down.
B4_UM = (9500.0, 9500.0)

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})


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
    with pytest.raises(MTBSessionError):
        _session_is_free()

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
    with pytest.raises(HardwareError):
        Microscope.open(broken)

    _session_is_free()
    # And a stand that opens after it is served as usual.
    with Microscope.open(DEMO_ZEISS_TOML) as stand:
        assert stand.require(Camera).image_shape() == (1200, 1200)


def test_a_second_open_while_one_is_open_is_refused_and_the_first_still_works(
    demo_zeiss_microscope: Microscope, mm_available: bool
) -> None:
    first = demo_zeiss_microscope

    with pytest.raises(MTBSessionError):
        Microscope.open(DEMO_ZEISS_TOML)

    # Refused before anything was loaded: the first stand is untouched.
    assert first.require(Camera).snap().shape == (1200, 1200)
    assert first.require(ZStage).position_um() == pytest.approx(0.0, abs=0.01)


def test_an_interrupt_in_the_detach_still_logs_the_fake_out(
    mm_available: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    microscope_module = importlib.import_module("smc.hardware.microscope")
    real = microscope_module.detach_callbacks
    calls: list[int] = []

    def interrupted_once(core: object) -> None:
        # The detach itself runs: a second Ctrl-C lands after it, in the same `finally`.
        real(core)
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt

    monkeypatch.setattr(microscope_module, "detach_callbacks", interrupted_once)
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
    by ``f_back``, the frame of ``Microscope.open`` and so the facade (Plan deviation on
    #867). What a ``[fake_mtb]`` stand could add is a holder that outlives the cycle (a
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
    stand.require(XYStage).move_to_um(*B4_UM)
    stand.require(Camera).snap()
    stand.require(Autofocus).learn_reference()
    stand.require(ZStage).move_by_um(-2.0)
    stand.require(Autofocus).stabilize_now()
    stand.state()
    stand.close()
    alive = {"facade": weakref.ref(stand), "core": weakref.ref(stand.core)}
    del stand
    gc.collect()

    assert {name: ref() is not None for name, ref in alive.items()} == {
        "facade": False,
        "core": False,
    }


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
