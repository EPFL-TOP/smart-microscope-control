"""The ``Microscope`` facade on the demo devices (design §7, §13; #8).

Most tests open the demo stand exactly as a tool would. The others wrap the
demo core in ``_Spy``, a proxy that records stops and unloads and can make
one device misbehave: a stage that never reports idle, a Z drive that does
not answer, a snap that hangs. The demo devices themselves never do.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import smc.hardware.microscope as microscope_mod
from log_lines import records_of, said
from smc.hardware import Microscope, MicroscopeState
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Camera,
    Channels,
    LightSource,
    ObjectiveTurret,
    Properties,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    CapabilityMissingError,
    CoreError,
    DeviceTimeoutError,
    HardwareError,
    MicroscopeBusyError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.hardware.profile import MicroManagerSection, Profile
from smc.hardware.roles import Role

pytestmark = [pytest.mark.demo, pytest.mark.usefixtures("need_mm")]

LOGGER = "smc.hardware.microscope"
JOIN_S = 5.0


@pytest.fixture
def need_mm(mm_available: bool) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")


@pytest.fixture
def restored_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo what ``open_core`` does to ``PATH`` for the whole process (FM-46)."""
    monkeypatch.setenv("PATH", os.environ["PATH"])


def _profile(*, timeout_ms: int = 60_000) -> Profile:
    data = Profile.demo().model_dump()
    data["micromanager"]["device_timeout_ms"] = timeout_ms
    return Profile.model_validate(data)


class _Spy:
    """The demo core, with stops and unloads recorded and some calls made to misbehave."""

    def __init__(self, core: Any) -> None:
        self._core = core
        self.calls: list[str] = []
        #: Labels that read busy; a stop clears one unless ``sticky``.
        self.busy: set[str] = set()
        self.sticky = False
        self.polled = threading.Event()
        #: When set, ``snapImage`` blocks until it is released.
        self.snap_release: threading.Event | None = None
        self.snap_entered = threading.Event()
        #: Called as each stop is sent, to see what was logged before it.
        self.on_stop: Callable[[], None] = lambda: None
        #: Called once, at the next busy poll: code running inside an action.
        self.on_poll: Callable[[], None] | None = None
        #: How many times the autofocus was switched off.
        self.autofocus_offs = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._core, name)

    def stop(self, label: str) -> None:
        self.on_stop()
        self.calls.append(f"stop {label}")
        if not self.sticky:
            self.busy.discard(label)
        self._core.stop(label)

    def enableContinuousFocus(self, enable: bool) -> None:  # noqa: N802
        # Switching the autofocus off is the emergency stop's first stop (m2
        # §3.11); it is not in ``calls``, which lists the stages' stops.
        if not enable:
            self.on_stop()
            self.autofocus_offs += 1
        self._core.enableContinuousFocus(enable)

    def unloadAllDevices(self) -> None:  # noqa: N802 - MMCore's name
        self.calls.append("unloadAllDevices")
        self._core.unloadAllDevices()

    def deviceBusy(self, label: str) -> bool:  # noqa: N802
        self.polled.set()
        hook, self.on_poll = self.on_poll, None
        if hook is not None:
            hook()
        return label in self.busy or bool(self._core.deviceBusy(label))

    def snapImage(self) -> None:  # noqa: N802
        if self.snap_release is not None:
            self.snap_entered.set()
            self.snap_release.wait(JOIN_S)
        self._core.snapImage()


class _StubCamera:
    """A ``Camera`` that needs no device: what the synthetic sample (#10) plugs in."""

    def snap(self) -> np.ndarray:
        return np.full((2, 3), 7, dtype=np.uint16)

    def exposure_ms(self) -> float:
        return 42.0

    def set_exposure_ms(self, value_ms: float) -> float:
        return value_ms

    def image_shape(self) -> tuple[int, int]:
        return (2, 3)

    def bit_depth(self) -> int:
        return 12

    def pixel_size_um(self) -> float:
        return 0.5


class _Jammed:
    """A stage whose controller does not answer its stop."""

    def __init__(self, halted: Callable[[], bool], axis: str) -> None:
        self._halted = halted
        self._axis = axis
        self.halted_when_stopped: bool | None = None

    def wait(self, timeout_s: float | None = None) -> None:
        pass

    def is_busy(self) -> bool:
        return False

    def stop(self) -> None:
        self.halted_when_stopped = self._halted()
        raise RuntimeError(f"{self._axis} controller not answering")

    def limits_um(self) -> None:
        return None


class _JammedXY(_Jammed):
    def position_um(self) -> XY:
        return XY(0.0, 0.0)

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        return XY(x_um, y_um)

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        return XY(dx_um, dy_um)


class _JammedZ(_Jammed):
    def position_um(self) -> float:
        return 0.0

    def move_to_um(self, z_um: float) -> float:
        return z_um

    def move_by_um(self, dz_um: float, *, force: bool = False) -> float:
        return dz_um


# --- open, roles, capabilities ----------------------------------------------


def test_open_demo_resolves_the_five_roles_and_closes() -> None:
    with Microscope.open("demo") as m:
        assert {
            role: m.roles.get(role)
            for role in (
                Role.camera,
                Role.xy_stage,
                Role.focus,
                Role.autofocus,
                Role.shutter,
            )
        } == {
            Role.camera: "Camera",
            Role.xy_stage: "XY",
            Role.focus: "Z",
            Role.autofocus: "Autofocus",
            Role.shutter: "White Light Shutter",
        }
        # m2 §8.6: the demo's LED builds a LightSource with no knob.
        assert m.available() == [
            XYStage,
            ZStage,
            Camera,
            Shutter,
            Autofocus,
            ObjectiveTurret,
            LightSource,
            Channels,
            Properties,
        ]
        assert not m.dry_run
        landed = m.require(XYStage).move_to_um(100, 50)
        assert landed.x_um == pytest.approx(100.0, abs=0.5)
        assert landed.y_um == pytest.approx(50.0, abs=0.5)
        core = m.core
        assert "XY" in core.getLoadedDevices()
    # One connection per stand: every device is released.
    assert list(core.getLoadedDevices()) == ["Core"]
    m.close()  # a second close is harmless


def test_require_returns_the_same_instance_twice() -> None:
    with Microscope.open("demo") as m:
        stage = m.require(XYStage)
        assert isinstance(stage, XYStage)
        assert m.require(XYStage) is stage
        assert m.get(XYStage) is stage
        assert m.require(Properties) is m.require(Properties)


def test_require_missing_role_names_the_role(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "blind.toml"
    path.write_text(
        '[microscope]\nname = "blind"\n\n[roles.exclude]\nshutter = ["shutter"]\n',
        encoding="utf-8",
    )
    with caplog.at_level(logging.WARNING, logger=LOGGER), Microscope.open(path) as m:
        assert not m.has(Shutter)
        assert m.get(Shutter) is None
        assert Shutter not in m.available()
        with pytest.raises(CapabilityMissingError) as info:
            m.require(Shutter)
    assert info.value.role is Role.shutter
    assert "Shutter needs the 'shutter' role" in str(info.value)
    assert "available roles: camera, xy_stage, focus, autofocus" in str(info.value)
    assert "shutter" not in info.value.available
    # FM-13: the configuration's shutter was refused out loud, not silently.
    assert (
        "shutter: the configuration names 'White Light Shutter', which never "
        "fills shutter" in caplog.text
    )


def test_profile_assignment_picks_the_device_the_capability_drives() -> None:
    data = Profile.demo().model_dump()
    data["roles"]["assign"] = {"shutter": "LED Shutter"}
    with Microscope.open(Profile.model_validate(data)) as m:
        assert m.roles.get(Role.shutter) == "LED Shutter"
        assert m.roles.sources[Role.shutter] == "profile"
        m.core.setShutterOpen("White Light Shutter", False)
        m.core.setShutterOpen("LED Shutter", False)
        assert m.require(Shutter).set_open(True) is True
        assert m.core.getShutterOpen("LED Shutter")
        assert not m.core.getShutterOpen("White Light Shutter")


def _profile_with_z_jog(max_z_jog_um: float | None, *, name: str = "zjog") -> Profile:
    data = Profile.demo().model_dump()
    data["microscope"]["name"] = name
    data["safety"]["max_z_jog_um"] = max_z_jog_um
    return Profile.model_validate(data)


def _z_jog_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING and "max_z_jog_um" in record.getMessage()
    ]


def test_open_warns_once_when_the_focus_drive_has_no_max_z_jog_um(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        Microscope.open(_profile_with_z_jog(None, name="nokey")),
    ):
        pass
    assert _z_jog_warnings(caplog) == [
        "profile 'nokey' sets no [safety] max_z_jog_um; Z jogs above 100.0 µm "
        "are refused unless forced (assumed default)"
    ]


def test_open_does_not_warn_when_max_z_jog_um_is_set(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger=LOGGER), Microscope.open("demo"):
        pass
    assert _z_jog_warnings(caplog) == []


def test_open_does_not_warn_about_z_jogs_when_there_is_no_focus_drive(
    caplog: pytest.LogCaptureFixture,
) -> None:
    data = _profile_with_z_jog(None).model_dump()
    data["roles"]["exclude"] = {"focus": ["Z"]}
    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        Microscope.open(Profile.model_validate(data)) as m,
    ):
        # The premise: the exclusion really emptied the role.
        assert m.roles.get(Role.focus) is None
    assert _z_jog_warnings(caplog) == []


def test_profile_max_z_jog_um_reaches_the_z_stage() -> None:
    with Microscope.open(_profile_with_z_jog(5.0)) as m:
        z = m.require(ZStage)
        start = z.position_um()
        with pytest.raises(SafetyRefusedError) as info:
            z.move_by_um(6.0)
        assert info.value.reason == "Z jog 6.0 µm exceeds the Z jog limit of 5.0 µm"
        assert info.value.how_to_force == "pass force=True"
        assert z.position_um() == start
        assert z.move_by_um(5.0) == pytest.approx(start + 5.0, abs=0.5)


def test_an_omitted_max_z_jog_um_reaches_the_z_stage_as_the_assumed_default() -> None:
    with Microscope.open(_profile_with_z_jog(None)) as m:
        z = m.require(ZStage)
        with pytest.raises(SafetyRefusedError) as info:
            z.move_by_um(150.0)
        assert info.value.reason == (
            "Z jog 150.0 µm exceeds the Z jog limit of 100.0 µm "
            "(assumed: the profile sets no [safety] max_z_jog_um)"
        )


def test_override_replaces_a_capability() -> None:
    with Microscope.open("demo") as m:
        assert m.require(Camera).image_shape() == (512, 512)
        stub = _StubCamera()
        m.override(Camera, stub)
        assert m.require(Camera) is stub
        assert m.require(Camera).snap().shape == (2, 3)
        state = m.state()
        assert (state.exposure_ms, state.image_shape, state.pixel_size_um) == (
            42.0,
            (2, 3),
            0.5,
        )
        assert "| 42 ms |" in m.describe()
        with pytest.raises(TypeError, match="object does not implement Camera"):
            m.override(Camera, object())
        assert m.require(Camera) is stub


def test_pixel_size_falls_back_to_the_profile_for_the_current_objective() -> None:
    with Microscope.open("demo") as m:
        # Without MMCore's calibration, only the objective turret can tell.
        for name in m.core.getAvailablePixelSizeConfigs():
            m.core.deletePixelSizeConfig(name)
        camera, props = m.require(Camera), m.require(Properties)
        props.set("Objective", "State", 1)  # "Nikon 10X S Fluor"
        assert camera.pixel_size_um() == pytest.approx(0.65)
        props.set("Objective", "State", 0)  # "Nikon 40X Plan Fluor ELWD"
        assert camera.pixel_size_um() == pytest.approx(0.1625)
        props.set("Objective", "State", 2)  # "Objective-2": not in the profile
        assert camera.pixel_size_um() == 0.0


def test_open_releases_the_stand_when_setup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[Any] = []
    real_open_core = microscope_mod.open_core

    def recording_open_core(config: Path | None, **kwargs: Any) -> Any:
        core = real_open_core(config, **kwargs)
        opened.append(core)
        return core

    def broken(core: Any) -> Any:
        raise RuntimeError("inventory failed")

    monkeypatch.setattr(microscope_mod, "open_core", recording_open_core)
    monkeypatch.setattr(microscope_mod, "devices_from_core", broken)
    with pytest.raises(RuntimeError, match="inventory failed"):
        Microscope.open("demo")
    assert len(opened) == 1
    assert list(opened[0].getLoadedDevices()) == ["Core"]


# --- the profile's adapter search paths (#77) ---------------------------------


def test_open_applies_the_profile_adapter_search_paths(
    tmp_path: Path, restored_path: None
) -> None:
    # The issue's reproduction: the key validated, then nothing used it.
    (tmp_path / "adapters").mkdir()
    path = tmp_path / "stand.toml"
    path.write_text(
        '[microscope]\nname = "stand"\n'
        '[micromanager]\nconfig = ""\nadapter_search_paths = ["adapters"]\n',
        encoding="utf-8",
    )
    profile = Profile.load(path)
    with Microscope.open(path) as m:
        searched = [str(p) for p in m.core.getDeviceAdapterSearchPaths()]
        assert searched[0] == str(profile.adapter_search_dirs()[0])
        # The demo adapters sit behind it, in pymmcore-plus's own directory.
        assert m.roles.get(Role.camera) is not None
    # Decided in design section 7 (#110): closing the stand does not take its
    # folders off PATH. close() unloads the devices itself and never calls
    # close_core, so the pin in test_demo_core.py does not cover this path.
    assert searched[0] in os.environ["PATH"].split(os.pathsep)


def test_open_refuses_a_missing_adapter_dir_from_a_profile_built_in_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restored_path: None
) -> None:
    import pymmcore_plus

    built: list[Any] = []

    class Counting(pymmcore_plus.CMMCorePlus):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(pymmcore_plus, "CMMCorePlus", Counting)
    missing = tmp_path / "not-there"
    # A profile built in code never passes through Profile.load's check.
    profile = Profile.demo().model_copy(
        update={
            "micromanager": MicroManagerSection(adapter_search_paths=[str(missing)])
        }
    )
    with pytest.raises(CoreError) as info:
        Microscope.open(profile)
    assert "[micromanager] adapter_search_paths" in str(info.value)
    assert f"adapter search path is not a directory: {missing}" in str(info.value)
    # No core was built, so no stand connection is left open.
    assert built == []
    # Control: that is only worth something if the stand-in is what a valid
    # open builds.
    with Microscope.open(Profile.demo()):
        pass
    assert len(built) == 1


# --- the core timeout and the lock timeout (FM-10, FM-15) ---------------------


def test_device_timeout_is_set_from_the_profile() -> None:
    with Microscope.open("demo") as m:
        # MMCore's own default is 5000 ms, shorter than a plate traverse.
        assert m.core.getTimeoutMs() == 60_000
    with Microscope.open(_profile(timeout_ms=45_000)) as m:
        assert m.core.getTimeoutMs() == 45_000


@pytest.mark.wallclock
def test_the_lock_timeout_follows_the_device_timeout(demo_core: Any) -> None:
    spy = _Spy(demo_core)
    spy.snap_release = threading.Event()
    m = Microscope.from_core(spy, _profile(timeout_ms=500))
    assert demo_core.getTimeoutMs() == 500
    camera, shutter = m.require(Camera), m.require(Shutter)
    snapper = threading.Thread(target=camera.snap)
    snapper.start()
    try:
        assert spy.snap_entered.wait(JOIN_S)
        started = time.monotonic()
        with pytest.raises(MicroscopeBusyError) as info:
            shutter.set_auto_shutter(True)
        waited_s = time.monotonic() - started
    finally:
        spy.snap_release.set()
        snapper.join(timeout=JOIN_S)
        m.close()
    assert not snapper.is_alive()
    assert info.value.holder == "camera: snap"
    # 0.5 s, not the Executor's 60 s default.
    assert 0.5 <= waited_s < JOIN_S


# --- dry-run -----------------------------------------------------------------


def test_dry_run_reads_positions_but_never_moves(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        caplog.at_level(logging.INFO, logger=LOGGER),
        Microscope.open("demo", dry_run=True) as m,
    ):
        assert m.dry_run
        xy, z = m.require(XYStage), m.require(ZStage)
        camera, shutter = m.require(Camera), m.require(Shutter)
        props = m.require(Properties)
        start_xy, start_z = xy.position_um(), z.position_um()
        exposure, auto = camera.exposure_ms(), shutter.auto_shutter()
        objective = props.get("Objective", "State")
        other = "2" if objective != "2" else "3"

        assert xy.move_to_um(500.0, 400.0) == XY(500.0, 400.0)
        assert xy.move_by_um(5.0, 5.0) == XY(start_xy.x_um + 5.0, start_xy.y_um + 5.0)
        assert z.move_to_um(12.5) == 12.5
        assert z.move_by_um(-1.0) == start_z - 1.0
        assert camera.set_exposure_ms(exposure + 25.0) == exposure + 25.0
        assert shutter.set_auto_shutter(not auto) is (not auto)
        assert props.set("Objective", "State", other) == other
        assert camera.snap().shape == camera.image_shape()  # acquisitions run

        assert xy.position_um() == start_xy
        assert z.position_um() == start_z
        assert camera.exposure_ms() == exposure
        assert shutter.auto_shutter() is auto
        assert props.get("Objective", "State") == objective
    dry = [msg for msg in caplog.messages if msg.startswith("[dry-run] ")]
    assert dry[0] == "[dry-run] xy_stage: move_to (500.0, 400.0) µm"
    assert len(dry) == 7
    # Nothing was logged as sent.
    sent = ("xy_stage:", "z:", "camera:", "shutter: auto", "property:")
    assert not [msg for msg in caplog.messages if msg.startswith(sent)]


# --- state and describe ------------------------------------------------------


def test_state_survives_one_failing_device(demo_core: Any) -> None:
    spy = _Spy(demo_core)

    def broken(label: str) -> float:
        raise RuntimeError("Z drive not responding")

    spy.getPosition = broken  # type: ignore[method-assign]
    m = Microscope.from_core(spy, Profile.demo())
    try:
        state = m.state()
        line = m.describe()
    finally:
        m.close()
    assert state.z_um is None
    assert len(state.errors) == 1
    assert state.errors[0].startswith(
        "z: HardwareError: focus: getPosition('Z') failed (Z drive not responding)"
    )
    assert state.xy is not None
    assert state.exposure_ms is not None
    assert state.image_shape == (512, 512)
    assert state.shutter_open is not None
    assert state.roles["focus"] == "Z"
    assert "| Z ? |" in line


def test_a_fault_of_the_compiled_core_is_a_hardware_error_chained_from_a_runtime_error(
    demo_microscope: Microscope,
) -> None:
    # The premise of the translator (FM-79), pinned on the real core: every other
    # test makes a Python stand-in raise RuntimeError itself, so a pymmcore whose
    # errors were not RuntimeErrors would leave them all green and the CLI back
    # to "unexpected".
    with pytest.raises(HardwareError) as caught:
        demo_microscope.require(Properties).get("NoSuchDevice", "Name")
    err = caught.value
    assert type(err) is HardwareError
    assert str(err).startswith(
        "properties: getProperty('NoSuchDevice', 'Name') failed ("
    )
    assert type(err.__cause__) is RuntimeError


def test_describe_is_one_status_line() -> None:
    with Microscope.open("demo") as m:
        m.require(XYStage).move_to_um(100.0, 50.0)
        m.require(Camera).set_exposure_ms(25.0)
        m.require(Shutter).set_open(False)
        line = m.describe()
    assert line.startswith("XY (100.0, 50.0) µm | Z ")
    assert line.endswith(" µm | 25 ms | shutter closed | autofocus off")
    assert "\n" not in line


def test_state_reports_moving_and_halted(demo_core: Any) -> None:
    spy = _Spy(demo_core)
    spy.busy.add("XY")
    spy.sticky = True  # the stage never reports idle, even after its stop
    m = Microscope.from_core(spy, _profile(timeout_ms=100))
    try:
        state = m.state()
        assert isinstance(state, MicroscopeState)
        assert (state.moving, state.halted) == ((), False)
        assert "moving" not in m.describe()
        with pytest.raises(DeviceTimeoutError, match="the stop was sent"):
            m.require(XYStage).move_to_um(10.0, 0.0)
        assert m.state().moving == ("xy_stage XY",)
        assert m.describe().endswith("| moving: xy_stage XY")
        m.stop()
        state = m.state()
        assert state.halted
        assert state.moving == ("xy_stage XY",)  # a stop that did not take
        assert m.describe().endswith("| moving: xy_stage XY | HALTED")
        m.resume()
        assert not m.state().halted
        assert m.state().moving == ()
    finally:
        spy.busy.clear()
        m.close()


# --- stop, resume, close -----------------------------------------------------


def test_stop_halts_then_resume_allows_moves() -> None:
    with Microscope.open("demo") as m:
        xy, z = m.require(XYStage), m.require(ZStage)
        camera, shutter = m.require(Camera), m.require(Shutter)
        props = m.require(Properties)
        before = xy.move_to_um(0.0, 0.0)
        m.stop()
        refused: dict[str, Callable[[], object]] = {
            "move_to": lambda: xy.move_to_um(10.0, 10.0),
            "move_by": lambda: xy.move_by_um(1.0, 0.0),
            "z": lambda: z.move_by_um(1.0),
            "snap": camera.snap,
            "exposure": lambda: camera.set_exposure_ms(20.0),
            "open": lambda: shutter.set_open(True),
            "auto_shutter": lambda: shutter.set_auto_shutter(False),
            "property": lambda: props.set("Objective", "State", 2),
        }
        for name, action in refused.items():
            with pytest.raises(MicroscopeHaltedError):
                action()
            assert m.state().halted, name
        assert xy.position_um() == before  # reads still run ...
        assert shutter.set_open(False) is False  # ... and the light can be cut
        m.resume()
        landed = xy.move_to_um(10.0, 10.0)
    assert landed.x_um == pytest.approx(10.0, abs=0.5)


@pytest.mark.parametrize(
    ("jammed_axis", "other_stop", "named", "not_named"),
    [
        ("XY", "stop Z", "XYStage 'XY'", "ZStage"),
        ("Z", "stop XY", "ZStage 'Z'", "XYStage"),
    ],
)
def test_stop_continues_past_a_failing_stage_and_reports_it(
    demo_core: Any, jammed_axis: str, other_stop: str, named: str, not_named: str
) -> None:
    spy = _Spy(demo_core)
    m = Microscope.from_core(spy, Profile.demo())

    def halted() -> bool:
        return m.state().halted

    try:
        if jammed_axis == "XY":
            jammed: _Jammed = _JammedXY(halted, "XY")
            m.override(XYStage, jammed)
        else:
            jammed = _JammedZ(halted, "Z")
            m.override(ZStage, jammed)
        with pytest.raises(HardwareError) as info:
            m.stop()
        assert m.state().halted
    finally:
        m.close()
    assert jammed.halted_when_stopped is True  # halted before the stops
    assert spy.calls[0] == other_stop  # the other stage was still stopped
    message = str(info.value)
    assert (
        f"the emergency stop failed for {named} "
        f"(RuntimeError('{jammed_axis} controller not answering'))" in message
    )
    assert not_named not in message


@pytest.mark.parametrize(
    ("failure", "raised", "message"),
    [
        (
            RuntimeError("XY controller missing"),
            HardwareError,
            "failed for XYStage 'XY' (RuntimeError('XY controller missing'))",
        ),
        (KeyboardInterrupt(), KeyboardInterrupt, ""),  # a second Ctrl-C
    ],
    ids=["error", "interrupt"],
)
def test_stop_continues_past_a_stage_that_cannot_be_built(
    demo_core: Any,
    monkeypatch: pytest.MonkeyPatch,
    failure: BaseException,
    raised: type[BaseException],
    message: str,
) -> None:
    # Adversarial review of #8's fix round: the stop builds a stage nobody
    # asked for yet, and a failure there skipped the stages after it.
    spy = _Spy(demo_core)
    m = Microscope.from_core(spy, Profile.demo())

    def unbuildable(*args: Any) -> Any:
        raise failure

    monkeypatch.setattr(microscope_mod, "MMXYStage", unbuildable)
    try:
        with pytest.raises(raised) as info:
            m.stop()
    finally:
        m.close()
    assert spy.calls[0] == "stop Z"
    assert message in str(info.value)


def test_stop_during_a_move_ends_it(demo_core: Any) -> None:
    spy = _Spy(demo_core)
    spy.busy.add("XY")  # moving until stopped
    m = Microscope.from_core(spy, Profile.demo())
    errors: list[BaseException] = []

    def move() -> None:
        try:
            m.require(XYStage).move_to_um(10.0, 0.0)
        except BaseException as exc:
            errors.append(exc)

    mover = threading.Thread(target=move)
    mover.start()
    try:
        assert spy.polled.wait(JOIN_S)
        assert m.state().moving == ("xy_stage XY",)
        m.stop()
        mover.join(timeout=JOIN_S)
        assert not mover.is_alive()
    finally:
        spy.busy.clear()
        mover.join(timeout=JOIN_S)
        m.close()
    assert len(errors) == 1
    assert isinstance(errors[0], MotionStoppedError)
    assert spy.calls[:2] == ["stop XY", "stop Z"]


def test_stop_from_inside_a_capability_lookup_stops_and_returns(
    demo_core: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review of #8 (FM-70): a Ctrl-C handler that calls stop() can run while
    # its own thread is inside has()/require()/state(), holding the capability
    # cache's lock. With a plain Lock it hung there for ever, and no stop went
    # out. Here the "handler" runs while the XY stage itself is being built.
    spy = _Spy(demo_core)
    m = Microscope.from_core(spy, Profile.demo())
    real_xy_stage = microscope_mod.MMXYStage
    built: list[Any] = []
    handled = threading.Event()

    def xy_stage(*args: Any) -> Any:
        if not handled.is_set():
            handled.set()
            m.stop()  # on this thread, inside the lookup
        stage = real_xy_stage(*args)
        built.append(stage)
        return stage

    monkeypatch.setattr(microscope_mod, "MMXYStage", xy_stage)
    returned: list[object] = []
    errors: list[BaseException] = []

    def lookup() -> None:
        try:
            returned.append(m.require(XYStage))
        except BaseException as exc:
            errors.append(exc)

    # A thread with a join timeout, so a deadlock fails instead of hanging (FM-44).
    looker = threading.Thread(target=lookup, daemon=True)
    looker.start()
    try:
        looker.join(timeout=JOIN_S)
        assert not looker.is_alive(), "stop() deadlocked inside a capability lookup"
        assert errors == []
        assert spy.calls == ["stop XY", "stop Z"]
        assert m.state().halted
        # The handler's lookup built the stage first; that one is kept, so the
        # stage the stop reached is the one every caller gets.
        assert len(built) == 2
        assert returned == [built[0]]
        assert m.require(XYStage) is built[0]
    finally:
        m.close()


def test_emergency_stop_sends_every_stop_before_any_log_line(
    demo_core: Any, caplog: pytest.LogCaptureFixture
) -> None:
    # #76 (FM-62): the halt's line, then the XY stop's, were written before
    # the Z stop went out, so a blocked console held the Z stop back.
    spy = _Spy(demo_core)
    m = Microscope.from_core(spy, Profile.demo())
    counts: list[int] = []
    try:
        m.require(XYStage)
        m.require(ZStage)
        with caplog.at_level(logging.DEBUG, logger=LOGGER):
            caplog.clear()
            spy.on_stop = lambda: counts.append(len(records_of(caplog, LOGGER)))
            m.stop()
    finally:
        m.close()
    # The autofocus switch-off, then the two stages, all before any line.
    assert counts == [0, 0, 0]
    assert spy.autofocus_offs == 1
    assert said(caplog, LOGGER)[:4] == [
        "microscope: halted",
        "autofocus: disengage",
        "xy_stage XY: stop",
        "z Z: stop",
    ]


class _BlockedConsole(logging.Handler):
    """A console whose first write blocks until released (a QuickEdit selection).

    Not named ``release``: up to Python 3.12 ``Handler.handle`` calls
    ``self.release()`` to drop its lock, so an ``Event`` of that name made the
    stop thread die with ``TypeError`` on the 3.10 and 3.11 jobs (#142).
    """

    def __init__(self) -> None:
        super().__init__()
        self.entered, self.unblock = threading.Event(), threading.Event()
        self._first = True

    def emit(self, record: logging.LogRecord) -> None:
        if self._first:
            self._first = False
            self.entered.set()
            self.unblock.wait(JOIN_S)


def test_emergency_stop_is_not_held_up_by_a_blocked_log_handler(
    demo_core: Any,
) -> None:
    # #76, the issue's reproduction: a log call that blocks held back every
    # stop that came after its line, while the stage kept moving.
    spy = _Spy(demo_core)
    m = Microscope.from_core(spy, Profile.demo())
    m.require(XYStage)
    m.require(ZStage)
    console = _BlockedConsole()
    logger = logging.getLogger(LOGGER)
    logger.addHandler(console)
    stop_raised: list[BaseException] = []

    def stop() -> None:
        # A thread that dies is a warning at best: the test must fail on it.
        try:
            m.stop()
        except BaseException as exc:
            stop_raised.append(exc)

    stopper = threading.Thread(target=stop, daemon=True)
    try:
        stopper.start()
        assert console.entered.wait(JOIN_S)
        sent_while_blocked = list(spy.calls)
    finally:
        console.unblock.set()
        logger.removeHandler(console)
        stopper.join(timeout=JOIN_S)
    assert not stopper.is_alive()
    m.close()
    assert sent_while_blocked == ["stop XY", "stop Z"]
    assert stop_raised == []


def test_closing_the_demo_facade_frees_its_core_without_the_cyclic_collector(
    no_cyclic_gc: None, caplog: pytest.LogCaptureFixture
) -> None:
    # #142, on the real core (what `smc doctor` exits with): MMCore's pool
    # threads live until the CMMCorePlus is destroyed, and a core that only the
    # cyclic collector frees is destroyed during interpreter finalization.
    # pymmcore-plus logs "Initialized core %s" at DEBUG with the core as the
    # argument, and pytest keeps every LogRecord with its arguments: without
    # this level the test would find the core held by pytest, not by our code.
    # Profile.demo(), not "demo": no demo.toml of the working directory.
    caplog.set_level(logging.INFO, logger="pymmcore-plus")
    microscope = Microscope.open(Profile.demo())
    microscope.require(XYStage).move_to_um(10.0, 5.0)
    microscope.require(Camera).snap()
    microscope.require(Autofocus).engage()
    # With the autofocus on, a Z move is a compound: suspend, move, relock.
    microscope.require(ZStage).move_to_um(1.0)
    microscope.state()
    microscope.close()
    alive = {"facade": weakref.ref(microscope), "core": weakref.ref(microscope.core)}
    del microscope
    assert {name: ref() is not None for name, ref in alive.items()} == {
        "facade": False,
        "core": False,
    }


def _in_a_registry_section(m: Microscope, call: Callable[[], object]) -> list[object]:
    """Run ``call`` in a thread that holds the registry lock, as a Ctrl-C handler may.

    Returns what it raised, if anything. The thread is known to have ended
    before this returns, so a caller may then close the facade, which takes
    the registry lock through ``moving()`` (FM-44).
    """
    errors: list[object] = []

    def handler_inside_a_section() -> None:
        try:
            with m._executor._registry_lock:
                call()
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=handler_inside_a_section, daemon=True)
    thread.start()
    thread.join(timeout=JOIN_S)
    assert not thread.is_alive(), "deadlocked on the registry lock"
    return errors


def test_stop_from_inside_a_registry_section_stops_and_returns(demo_core: Any) -> None:
    # #76 (FM-70): a Ctrl-C handler runs on the main thread, between two of
    # its bytecodes. With the registry lock a plain Lock, a handler that
    # called stop() while that thread was inside a registry section (every
    # move enters one) hung in halt(), and no stop went out.
    spy = _Spy(demo_core)
    m = Microscope.from_core(spy, Profile.demo())
    errors = _in_a_registry_section(m, m.stop)
    try:
        assert errors == []
        assert spy.calls == ["stop XY", "stop Z"]
        assert m.state().halted
    finally:
        m.close()


def test_close_stops_the_stages_when_something_moves(
    demo_core: Any, caplog: pytest.LogCaptureFixture
) -> None:
    # §13: a move that timed out while the stage still reads busy is a motion
    # that outlived its action.
    spy = _Spy(demo_core)
    spy.busy.add("XY")
    spy.sticky = True
    m = Microscope.from_core(spy, _profile(timeout_ms=100))
    with pytest.raises(DeviceTimeoutError, match="the stop was sent"):
        m.require(XYStage).move_to_um(10.0, 0.0)
    assert m.state().moving == ("xy_stage XY",)
    spy.calls.clear()
    caplog.clear()
    logged_before_stop: list[int] = []
    spy.on_stop = lambda: logged_before_stop.append(len(records_of(caplog, LOGGER)))
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        m.close()
    assert spy.calls == ["stop XY", "stop Z", "unloadAllDevices"]
    # Each stop the stand took, by name, never "the stages were stopped" (#206).
    assert (
        "close: xy_stage XY still moving; stopped: autofocus Autofocus off, "
        "xy_stage XY, z Z"
    ) in caplog.messages
    # FM-62 (#76): every stop went out before any line, its own included; the
    # autofocus switch-off is the first of them (m2 §3.11).
    assert logged_before_stop == [0, 0, 0]
    assert spy.autofocus_offs == 1


@pytest.mark.wallclock
def test_close_during_a_move_stops_it_instead_of_waiting_for_it(
    demo_core: Any,
) -> None:
    # The mover holds the lock for its whole traverse (up to 10 s here); close
    # must not wait that long for it.
    spy = _Spy(demo_core)
    spy.busy.add("XY")  # moving until stopped
    m = Microscope.from_core(spy, _profile(timeout_ms=10_000))
    errors: list[BaseException] = []

    def move() -> None:
        try:
            m.require(XYStage).move_to_um(10.0, 0.0)
        except BaseException as exc:
            errors.append(exc)

    mover = threading.Thread(target=move)
    mover.start()
    try:
        assert spy.polled.wait(JOIN_S)
        started = time.monotonic()
        m.close()
        closed_in_s = time.monotonic() - started
        mover.join(timeout=JOIN_S)
        assert not mover.is_alive()
    finally:
        spy.busy.clear()
        mover.join(timeout=JOIN_S)
    assert closed_in_s < JOIN_S
    assert len(errors) == 1
    assert isinstance(errors[0], MotionStoppedError)
    assert spy.calls == ["stop XY", "stop Z", "unloadAllDevices"]


def test_close_never_raises_because_a_stop_failed(
    demo_core: Any, caplog: pytest.LogCaptureFixture
) -> None:
    spy = _Spy(demo_core)
    spy.busy.add("XY")
    spy.sticky = True
    m = Microscope.from_core(spy, _profile(timeout_ms=100))
    with pytest.raises(DeviceTimeoutError):
        m.require(XYStage).move_to_um(10.0, 0.0)

    def broken(label: str) -> None:
        raise RuntimeError(f"{label} does not answer")

    spy.stop = broken  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        m.close()
    assert list(demo_core.getLoadedDevices()) == ["Core"]
    stop_failed = [m for m in caplog.messages if m.startswith("close: the stop failed")]
    assert len(stop_failed) == 2
    assert "xy_stage: stop('XY') failed (XY does not answer)" in stop_failed[0]
    assert "focus: stop('Z') failed (Z does not answer)" in stop_failed[1]


def test_close_from_inside_an_action_stops_but_does_not_unload(
    demo_core: Any,
) -> None:
    # Adversarial review of #8: a Ctrl-C handler that calls close() runs on
    # the thread whose move is waiting. Unloading there pulled the devices
    # from under that move, which raised a bare RuntimeError from MMCore.
    spy = _Spy(demo_core)
    spy.busy.add("XY")  # moving until stopped
    m = Microscope.from_core(spy, _profile(timeout_ms=10_000))
    spy.on_poll = m.close  # runs inside the move's wait, holding the lock
    with pytest.raises(HardwareError) as info:
        m.require(XYStage).move_to_um(10.0, 0.0)
    assert type(info.value) is HardwareError
    assert "close() was called from inside an action on this thread" in str(info.value)
    assert spy.calls[:2] == ["stop XY", "stop Z"]  # the move was stopped ...
    assert "unloadAllDevices" not in spy.calls  # ... and nothing was unloaded
    assert m.state().moving == ()
    m.close()  # once the action has returned, close releases the stand
    assert spy.calls[-1] == "unloadAllDevices"


def test_close_from_inside_a_registry_section_stops_and_unloads(
    demo_core: Any,
) -> None:
    # #76 (FM-70), the close path: a Ctrl-C handler that calls close() while
    # its thread is inside a registry section still stops what moves, then
    # unloads (no action holds the microscope lock).
    spy = _Spy(demo_core)
    spy.busy.add("XY")
    spy.sticky = True
    m = Microscope.from_core(spy, _profile(timeout_ms=100))
    with pytest.raises(DeviceTimeoutError, match="the stop was sent"):
        m.require(XYStage).move_to_um(10.0, 0.0)
    assert m.state().moving == ("xy_stage XY",)
    spy.calls.clear()
    errors = _in_a_registry_section(m, m.close)
    assert errors == []
    assert spy.calls == ["stop XY", "stop Z", "unloadAllDevices"]


@pytest.mark.wallclock
def test_close_behind_a_hung_snap_fails_with_a_diagnosis(demo_core: Any) -> None:
    spy = _Spy(demo_core)
    spy.snap_release = threading.Event()
    m = Microscope.from_core(spy, _profile(timeout_ms=500))
    snapper = threading.Thread(target=m.require(Camera).snap)
    snapper.start()
    try:
        assert spy.snap_entered.wait(JOIN_S)
        started = time.monotonic()
        with pytest.raises(MicroscopeBusyError) as info:
            m.close()
        waited_s = time.monotonic() - started
        assert "unloadAllDevices" not in spy.calls
    finally:
        spy.snap_release.set()
        snapper.join(timeout=JOIN_S)
    assert not snapper.is_alive()
    # Bounded by the lock timeout (0.5 s), well before the snap would end.
    # close() makes one timed acquire, and on Windows that wait can return a
    # fraction of a millisecond before its timeout (FM-44): held_s 0.4994.
    assert info.value.at_least
    assert 0.45 <= info.value.held_s <= waited_s < 2.5
    m.close()  # the snap is over: the retry unloads
    assert spy.calls[-1] == "unloadAllDevices"
    m.close()  # and a third close is a no-op
    assert spy.calls.count("unloadAllDevices") == 1


def test_a_close_whose_unload_fails_is_told_by_unload_error_and_does_not_raise(
    demo_core: Any, caplog: pytest.LogCaptureFixture
) -> None:
    # #305, m1 §7: close() logs a failed unload and returns, so a second close()
    # is a no-op; the plate page's Disconnect needs the text to tell the operator
    # that the stand may still be held.
    spy = _Spy(demo_core)
    m = Microscope.from_core(spy, Profile.demo())
    assert m.unload_error is None

    def broken() -> None:
        raise RuntimeError("unload: no answer")

    spy.unloadAllDevices = broken  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        m.close()
    assert m.unload_error == "RuntimeError('unload: no answer')"
    assert any("unloading the devices failed" in line for line in caplog.messages)
    m.close()  # a no-op, and it keeps what it knew
    assert m.unload_error == "RuntimeError('unload: no answer')"


def test_a_close_that_unloads_leaves_unload_error_empty(demo_core: Any) -> None:
    m = Microscope.from_core(_Spy(demo_core), Profile.demo())
    m.close()
    assert m.unload_error is None
    assert list(demo_core.getLoadedDevices()) == ["Core"]
