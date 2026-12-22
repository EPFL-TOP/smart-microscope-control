"""The Micro-Manager backend on the demo devices, labels taken from the core's own slots.

Role resolution (#6) and the facade (#8) do not exist yet, so each test
builds the capability directly from ``core.getXYStageDevice()`` and friends.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from log_lines import said
from smc.hardware.backends.mm import (
    MMCamera,
    MMProperties,
    MMShutter,
    MMXYStage,
    MMZStage,
)
from smc.hardware.capabilities import (
    XY,
    Camera,
    Limits,
    Properties,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    DeviceTimeoutError,
    HardwareError,
    MicroscopeHaltedError,
    MotionInProgressError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.hardware.safety import Executor, Safety

LOGGER = logging.getLogger("smc.hardware.test")


def _executor(*, dry_run: bool = False) -> Executor:
    return Executor(dry_run=dry_run, lock=threading.RLock(), logger=LOGGER)


def _xy(core: Any, *, dry_run: bool = False, **safety: Any) -> MMXYStage:
    safety.setdefault("max_jog_um", 1000.0)
    return MMXYStage(
        core, core.getXYStageDevice(), _executor(dry_run=dry_run), Safety(**safety)
    )


def _z(core: Any, *, dry_run: bool = False, **safety: Any) -> MMZStage:
    safety.setdefault("max_jog_um", 1000.0)
    return MMZStage(
        core, core.getFocusDevice(), _executor(dry_run=dry_run), Safety(**safety)
    )


def _camera(
    core: Any,
    pixel_sizes_um: dict[str, float] | None = None,
    objective: str | None = None,
) -> MMCamera:
    return MMCamera(
        core,
        core.getCameraDevice(),
        _executor(),
        pixel_sizes_um or {},
        lambda: objective,
    )


@pytest.mark.demo
class TestOnDemoDevices:
    def test_xy_move_to_lands_within_half_a_micron(self, demo_core: Any) -> None:
        stage = _xy(demo_core)
        landed = stage.move_to_um(123.0, -45.0)
        assert landed.x_um == pytest.approx(123.0, abs=0.5)
        assert landed.y_um == pytest.approx(-45.0, abs=0.5)
        assert stage.position_um() == landed
        assert not stage.is_busy()

    def test_xy_move_by_is_relative(self, demo_core: Any) -> None:
        stage = _xy(demo_core)
        start = stage.move_to_um(100.0, 200.0)
        landed = stage.move_by_um(10.0, -20.0)
        assert landed.x_um == pytest.approx(start.x_um + 10.0, abs=0.5)
        assert landed.y_um == pytest.approx(start.y_um - 20.0, abs=0.5)

    def test_xy_jog_above_limit_is_refused_and_does_not_move(
        self, demo_core: Any
    ) -> None:
        stage = _xy(demo_core, max_jog_um=50.0)
        start = stage.move_to_um(0.0, 0.0)
        with pytest.raises(SafetyRefusedError):
            stage.move_by_um(60.0, 0.0)
        assert stage.position_um() == start
        landed = stage.move_by_um(60.0, 0.0, force=True)
        assert landed.x_um == pytest.approx(start.x_um + 60.0, abs=0.5)

    def test_xy_absolute_move_outside_soft_limits_is_refused(
        self, demo_core: Any
    ) -> None:
        stage = _xy(demo_core, xy_soft_limits_um=((-100.0, 100.0), (-100.0, 100.0)))
        start = stage.move_to_um(0.0, 0.0)
        with pytest.raises(SafetyRefusedError) as info:
            stage.move_to_um(0.0, 100.5)
        assert info.value.how_to_force == ""
        assert stage.position_um() == start

    def test_xy_relative_move_into_the_soft_limit_is_refused(
        self, demo_core: Any
    ) -> None:
        stage = _xy(demo_core, xy_soft_limits_um=((-100.0, 100.0), (-100.0, 100.0)))
        start = stage.move_to_um(90.0, 0.0)
        with pytest.raises(SafetyRefusedError):
            stage.move_by_um(20.0, 0.0, force=True)
        assert stage.position_um() == start
        assert stage.limits_um() == (Limits(-100.0, 100.0), Limits(-100.0, 100.0))

    def test_xy_dry_run_returns_the_command_and_does_not_move(
        self, demo_core: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        _xy(demo_core).move_to_um(0.0, 0.0)
        before = _xy(demo_core).position_um()
        dry = _xy(demo_core, dry_run=True)
        with caplog.at_level(logging.INFO, logger=LOGGER.name):
            assert dry.move_to_um(500.0, 500.0) == XY(500.0, 500.0)
        assert "[dry-run] xy_stage: move_to (500.0, 500.0) µm" in caplog.messages
        assert dry.move_by_um(5.0, 5.0) == XY(before.x_um + 5.0, before.y_um + 5.0)
        assert dry.position_um() == before

    def test_z_round_trip(
        self, demo_core: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        z = _z(demo_core)
        with caplog.at_level(logging.INFO, logger=LOGGER.name):
            landed = z.move_to_um(12.5)
        assert "z: move_to 12.5 µm" in caplog.messages
        assert landed == pytest.approx(12.5, abs=0.5)
        assert z.position_um() == pytest.approx(landed)
        assert z.move_by_um(-2.5) == pytest.approx(10.0, abs=0.5)
        assert z.limits_um() is None

    def test_z_target_outside_soft_limits_is_refused(self, demo_core: Any) -> None:
        z = _z(demo_core, z_soft_limits_um=(0.0, 100.0))
        start = z.move_to_um(50.0)
        with pytest.raises(SafetyRefusedError):
            z.move_to_um(100.5)
        with pytest.raises(SafetyRefusedError):
            z.move_by_um(60.0)
        assert z.position_um() == pytest.approx(start)
        assert z.limits_um() == Limits(0.0, 100.0)

    def test_z_jog_above_the_limit_is_refused_and_sends_nothing(
        self, demo_core: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        z = _z(demo_core, max_z_jog_um=10.0)
        start = z.move_to_um(0.0)
        caplog.clear()
        with (
            caplog.at_level(logging.INFO, logger=LOGGER.name),
            pytest.raises(SafetyRefusedError) as info,
        ):
            z.move_by_um(11.0)
        assert info.value.how_to_force == "pass force=True"
        assert info.value.reason == "Z jog 11.0 µm exceeds the Z jog limit of 10.0 µm"
        # The guard sits before the action: no action was logged as sent either.
        assert [r.message for r in caplog.records if r.name == LOGGER.name] == []
        assert z.position_um() == pytest.approx(start)

    def test_forced_z_jog_passes_the_jog_guard(self, demo_core: Any) -> None:
        z = _z(demo_core, max_z_jog_um=10.0)
        start = z.move_to_um(0.0)
        assert z.move_by_um(10.0) == pytest.approx(start + 10.0, abs=0.5)  # the limit
        landed = z.move_by_um(-20.0, force=True)
        assert landed == pytest.approx(start - 10.0, abs=0.5)

    def test_z_jog_guard_is_checked_before_the_soft_limits(
        self, demo_core: Any
    ) -> None:
        # Both guards would refuse this jog, so the order is observable (FM-43):
        # the forceable refusal must come first, the soft limit only once forced.
        z = _z(demo_core, max_z_jog_um=10.0, z_soft_limits_um=(-20.0, 20.0))
        start = z.move_to_um(0.0)
        with pytest.raises(SafetyRefusedError) as jog:
            z.move_by_um(50.0)
        assert jog.value.how_to_force == "pass force=True"
        with pytest.raises(SafetyRefusedError) as soft:
            z.move_by_um(50.0, force=True)
        assert soft.value.how_to_force == ""
        assert "outside the soft limits" in soft.value.reason
        assert z.position_um() == pytest.approx(start)

    def test_dry_run_refuses_an_oversized_z_jog(
        self, demo_core: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        z = _z(demo_core, max_z_jog_um=10.0)
        start = z.move_to_um(0.0)
        dry = _z(demo_core, dry_run=True, max_z_jog_um=10.0)
        with caplog.at_level(logging.INFO, logger=LOGGER.name):
            with pytest.raises(SafetyRefusedError) as info:
                dry.move_by_um(50.0)
            assert info.value.how_to_force == "pass force=True"
            # A forced jog is logged and not sent, as in any dry-run.
            assert dry.move_by_um(50.0, force=True) == pytest.approx(start + 50.0)
        assert "[dry-run] z: move_by 50.0 µm to 50.0 µm" in caplog.messages
        assert dry.position_um() == pytest.approx(start)

    @pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
    def test_non_finite_z_jog_is_refused_even_forced_and_sends_nothing(
        self, demo_core: Any, bad: float
    ) -> None:
        z = _z(demo_core)
        start = z.move_to_um(0.0)
        with pytest.raises(SafetyRefusedError) as info:
            z.move_by_um(bad, force=True)
        # The jog guard's own reason: the soft-limit check refuses a non-finite
        # target too, with an empty how_to_force, so that alone proves nothing.
        assert info.value.reason == f"Z jog {bad} µm is not a finite distance"
        assert info.value.how_to_force == ""
        assert z.position_um() == pytest.approx(start)

    def test_halted_stand_with_an_oversized_z_jog_keeps_its_halt(
        self, demo_core: Any
    ) -> None:
        # FM-64: the jog refusal is raised before the action, nothing is sent,
        # and the next action still finds the stand halted.
        executor = _executor()
        z = MMZStage(
            demo_core,
            demo_core.getFocusDevice(),
            executor,
            Safety(max_jog_um=1000.0, max_z_jog_um=10.0),
        )
        executor.halt()
        with pytest.raises(SafetyRefusedError) as info:
            z.move_by_um(50.0)
        assert info.value.reason == "Z jog 50.0 µm exceeds the Z jog limit of 10.0 µm"
        with pytest.raises(MicroscopeHaltedError):
            z.move_by_um(5.0)
        assert executor.halted

    def test_snap_shape_matches_image_shape(self, demo_core: Any) -> None:
        camera = _camera(demo_core)
        frame = camera.snap()
        assert isinstance(frame, np.ndarray)
        assert frame.ndim == 2
        assert frame.shape == camera.image_shape()
        assert camera.bit_depth() > 0

    def test_exposure_round_trip(
        self, demo_core: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        camera = _camera(demo_core)
        with caplog.at_level(logging.INFO, logger=LOGGER.name):
            assert camera.set_exposure_ms(37.0) == pytest.approx(37.0)
        assert "camera: exposure 37.0 ms" in caplog.messages
        assert camera.exposure_ms() == pytest.approx(37.0)

    def test_pixel_size_prefers_the_core_calibration(self, demo_core: Any) -> None:
        # The demo configuration ships pixel-size presets, so MMCore knows it;
        # an unusual value proves it is MMCore's number that comes back.
        demo_core.setPixelSizeUm(demo_core.getCurrentPixelSizeConfig(), 0.37)
        assert demo_core.getPixelSizeUm() == pytest.approx(0.37)
        camera = _camera(demo_core, {"Nikon 10X S Fluor": 99.0}, "Nikon 10X S Fluor")
        assert camera.pixel_size_um() == pytest.approx(0.37)

    def test_pixel_size_falls_back_to_the_objective_map(self, demo_core: Any) -> None:
        for name in demo_core.getAvailablePixelSizeConfigs():
            demo_core.deletePixelSizeConfig(name)
        assert demo_core.getPixelSizeUm() == 0
        sizes = {"Nikon 10X S Fluor": 0.65}
        assert _camera(demo_core, sizes, "Nikon 10X S Fluor").pixel_size_um() == 0.65
        assert _camera(demo_core, sizes, "Nikon 40X Plan Fluor").pixel_size_um() == 0.0
        assert _camera(demo_core, sizes, None).pixel_size_um() == 0.0

    def test_pixel_size_fallback_scales_with_binning(self, demo_core: Any) -> None:
        # MMCore's own value includes binning; the profile map is for binning 1.
        for name in demo_core.getAvailablePixelSizeConfigs():
            demo_core.deletePixelSizeConfig(name)
        demo_core.setProperty(demo_core.getCameraDevice(), "Binning", "2")
        camera = _camera(demo_core, {"Nikon 10X S Fluor": 0.65}, "Nikon 10X S Fluor")
        assert camera.pixel_size_um() == pytest.approx(1.3)

    def test_pixel_size_fallback_divides_by_a_magnifier(self, demo_core: Any) -> None:
        # m2 §8.10, measured 2026-10-20: with the demo's optovar at 1.6x the
        # factor reads 1.6, and MMCore divides its own size by it.
        demo_core.loadDevice("Optovar", "DemoCamera", "DOptovar")
        demo_core.initializeDevice("Optovar")
        demo_core.setProperty("Optovar", "Position", "1.6x")
        camera = _camera(demo_core, {"Nikon 10X S Fluor": 0.65}, "Nikon 10X S Fluor")
        # MMCore's value already includes the factor: 1.0 / 1.6, not divided twice.
        assert demo_core.getPixelSizeUm() == pytest.approx(1.0 / 1.6)
        assert camera.pixel_size_um() == pytest.approx(1.0 / 1.6)
        for name in demo_core.getAvailablePixelSizeConfigs():
            demo_core.deletePixelSizeConfig(name)
        assert demo_core.getPixelSizeUm() == 0
        assert camera.pixel_size_um() == pytest.approx(0.65 / 1.6)

    @pytest.mark.parametrize("bad", [math.nan, math.inf, -0.65, 0.0])
    def test_pixel_size_bad_profile_entry_is_unknown(
        self, demo_core: Any, bad: float, caplog: pytest.LogCaptureFixture
    ) -> None:
        for name in demo_core.getAvailablePixelSizeConfigs():
            demo_core.deletePixelSizeConfig(name)
        camera = _camera(demo_core, {"Nikon 10X S Fluor": bad}, "Nikon 10X S Fluor")
        with caplog.at_level(logging.WARNING, logger="smc.hardware.backends.mm"):
            assert camera.pixel_size_um() == 0.0
        assert "not a positive number" in caplog.text

    @pytest.mark.parametrize("bad", [math.nan, math.inf, -1.0])
    def test_exposure_refuses_non_finite_or_negative(
        self, demo_core: Any, bad: float
    ) -> None:
        camera = _camera(demo_core)
        before = camera.exposure_ms()
        with pytest.raises(ValueError, match="exposure must be finite"):
            camera.set_exposure_ms(bad)
        assert camera.exposure_ms() == before

    @pytest.mark.parametrize(
        ("method", "args"),
        [
            ("snap", ()),
            ("exposure_ms", ()),
            ("set_exposure_ms", (10.0,)),
            ("image_shape", ()),
            ("bit_depth", ()),
            ("pixel_size_um", ()),
        ],
    )
    def test_camera_refuses_when_it_is_not_the_current_camera(
        self, demo_core: Any, method: str, args: tuple[float, ...]
    ) -> None:
        camera = MMCamera(demo_core, "NotTheCamera", _executor(), {}, lambda: None)
        with pytest.raises(HardwareError, match="not the core's current camera"):
            getattr(camera, method)(*args)

    def test_shutter_open_close_and_auto_shutter(
        self, demo_core: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        shutter = MMShutter(demo_core, demo_core.getShutterDevice(), _executor())
        with caplog.at_level(logging.INFO, logger=LOGGER.name):
            assert shutter.set_open(True) is True
            assert shutter.is_open() is True
            assert shutter.set_open(False) is False
        assert shutter.is_open() is False
        assert "shutter: open" in caplog.messages
        assert "shutter: close" in caplog.messages
        assert shutter.set_auto_shutter(False) is False
        assert shutter.auto_shutter() is False
        assert shutter.set_auto_shutter(True) is True
        assert shutter.auto_shutter() is True

    def test_properties_lists_devices_and_refuses_read_only_set(
        self, demo_core: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        props = MMProperties(demo_core, _executor())
        devices = props.devices()
        assert "Core" not in devices
        assert demo_core.getCameraDevice() in devices
        camera = demo_core.getCameraDevice()
        infos = props.describe(camera)
        assert infos
        assert all(i.device == camera for i in infos)

        read_only = next(i for i in infos if i.read_only)
        with pytest.raises(HardwareError, match="read-only"):
            props.set(camera, read_only.name, "anything")
        assert props.get(camera, read_only.name) == read_only.value

        with caplog.at_level(logging.INFO, logger=LOGGER.name):
            assert float(props.set(camera, "Exposure", 25)) == pytest.approx(25.0)
        assert float(props.get(camera, "Exposure")) == pytest.approx(25.0)
        assert f"property: {camera}.Exposure=25" in caplog.messages


class _AlwaysBusyCore:
    """The only MMCore calls ``wait`` makes, with a device that never settles."""

    def __init__(self, timeout_ms: float = 30.0) -> None:
        self.timeout_ms = timeout_ms
        self.polls = 0
        self.stops: list[str] = []

    def deviceBusy(self, label: str) -> bool:  # noqa: N802 - MMCore's name
        self.polls += 1
        if self.polls > 1000:
            # About 10 s of polling: a wait that never expires fails the test
            # instead of hanging the suite (FM-44).
            raise AssertionError("wait() kept polling past any sane deadline")
        return True

    def stop(self, label: str) -> None:
        self.stops.append(label)

    def setXYPosition(self, label: str, x: float, y: float) -> None:  # noqa: N802
        pass

    def getXPosition(self, label: str) -> float:  # noqa: N802
        return 0.0

    def getYPosition(self, label: str) -> float:  # noqa: N802
        return 0.0

    def getTimeoutMs(self) -> float:  # noqa: N802 - MMCore's name
        return self.timeout_ms


class _SteppingCore:
    """A stage that lands on whole micrometres, as a real stepper rounds to its step."""

    def __init__(self) -> None:
        self.xy = (0.0, 0.0)
        self.z = 0.0

    def setXYPosition(self, label: str, x: float, y: float) -> None:  # noqa: N802
        self.xy = (float(round(x)), float(round(y)))

    def getXPosition(self, label: str) -> float:  # noqa: N802
        return self.xy[0]

    def getYPosition(self, label: str) -> float:  # noqa: N802
        return self.xy[1]

    def setPosition(self, label: str, z: float) -> None:  # noqa: N802
        self.z = float(round(z))

    def getPosition(self, label: str) -> float:  # noqa: N802
        return self.z

    def deviceBusy(self, label: str) -> bool:  # noqa: N802
        return False

    def getTimeoutMs(self) -> float:  # noqa: N802
        return 1000.0


def test_moves_return_the_readback_not_the_command() -> None:
    core: Any = _SteppingCore()
    safety = Safety(max_jog_um=100.0)
    assert MMXYStage(core, "XY", _executor(), safety).move_to_um(1.4, -2.6) == XY(
        1.0, -3.0
    )
    assert MMZStage(core, "Z", _executor(), safety).move_to_um(7.6) == 8.0


class _BinningCore:
    """A current camera with no calibration and a given ``Binning`` property."""

    def __init__(self, binning: str | None) -> None:
        self.binning = binning

    def getCameraDevice(self) -> str:  # noqa: N802
        return "Cam"

    def getPixelSizeUm(self) -> float:  # noqa: N802
        return 0.0

    def getMagnificationFactor(self) -> float:  # noqa: N802
        return 1.0

    def hasProperty(self, label: str, name: str) -> bool:  # noqa: N802
        return self.binning is not None

    def getProperty(self, label: str, name: str) -> str:  # noqa: N802
        assert self.binning is not None
        return self.binning


@pytest.mark.parametrize(
    ("binning", "expected"),
    [
        ("1", 0.5),
        ("4", 2.0),
        ("2x2", 1.0),
        ("2X2", 1.0),
        ("1x2", 0.0),
        ("0", 0.0),
        ("abc", 0.0),
        ("2x2x2", 0.0),
        (None, 0.0),
    ],
)
def test_pixel_size_fallback_reads_binning_or_reports_unknown(
    binning: str | None, expected: float, caplog: pytest.LogCaptureFixture
) -> None:
    core: Any = _BinningCore(binning)
    camera = MMCamera(core, "Cam", _executor(), {"10x": 0.5}, lambda: "10x")
    with caplog.at_level(logging.WARNING, logger="smc.hardware.backends.mm"):
        assert camera.pixel_size_um() == pytest.approx(expected)
    # Unknown is said out loud, not just returned as 0.0.
    assert ("cannot be read" in caplog.text) == (expected == 0.0)


class _FaultingFactorCore(_BinningCore):
    """A core whose magnification factor cannot be read."""

    def getMagnificationFactor(self) -> float:  # noqa: N802
        raise RuntimeError("no answer")


def test_an_unreadable_binning_is_reported_before_the_magnification_factor_is_read(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # FM-43: both are wrong, and the step after the binning is observable. The
    # binning comes first, so the answer is 0.0 with its warning only, not the
    # HardwareError of the factor.
    core: Any = _FaultingFactorCore("abc")
    camera = MMCamera(core, "Cam", _executor(), {"10x": 0.5}, lambda: "10x")
    with caplog.at_level(logging.WARNING, logger="smc.hardware.backends.mm"):
        assert camera.pixel_size_um() == 0.0
    assert said(caplog, "smc.hardware.backends.mm") == [
        "camera 'Cam' binning 'abc' cannot be read as one integer factor; the "
        "profile pixel size cannot be scaled, reporting 0.0 (unknown)."
    ]


@pytest.mark.wallclock
def test_wait_times_out_cleanly() -> None:
    core = _AlwaysBusyCore()
    stage = MMXYStage(core, "XY", _executor(), Safety(max_jog_um=1.0))  # type: ignore[arg-type]
    started = time.monotonic()
    with pytest.raises(DeviceTimeoutError, match=r"XY is still busy after 0\.05 s"):
        stage.wait(0.05)
    assert 0.05 <= time.monotonic() - started < 2.0
    assert core.polls > 1
    # §13: wait() is a read; it never stops anything.
    assert core.stops == []
    assert stage.is_busy()


def test_a_move_that_times_out_stops_the_stage_and_a_wait_never_does() -> None:
    core = _AlwaysBusyCore(timeout_ms=30.0)
    executor = _executor()
    stage = MMXYStage(core, "XY", executor, Safety(max_jog_um=1.0))  # type: ignore[arg-type]
    with pytest.raises(DeviceTimeoutError, match="the stop was sent"):
        stage.move_to_um(1.0, 2.0)
    # §13: the action that gives up stops the stage before it raises (FM-17);
    # the stage still reads busy, so the motion outlived its action.
    assert core.stops == ["XY"]
    assert executor.moving() == ("xy_stage XY",)
    with pytest.raises(DeviceTimeoutError, match="stops nothing"):
        stage.wait(0.05)
    assert core.stops == ["XY"]


def test_wait_defaults_to_the_core_timeout() -> None:
    core = _AlwaysBusyCore(timeout_ms=30.0)
    z = MMZStage(core, "Z", _executor(), Safety(max_jog_um=1.0))  # type: ignore[arg-type]
    with pytest.raises(DeviceTimeoutError, match=r"after 0\.03 s"):
        z.wait()


@pytest.mark.parametrize("bad", [math.nan, -1.0])
def test_wait_rejects_a_timeout_that_would_never_expire(bad: float) -> None:
    z = MMZStage(_AlwaysBusyCore(), "Z", _executor(), Safety(max_jog_um=1.0))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timeout_s must be finite"):
        z.wait(bad)


def test_mm_classes_satisfy_the_protocols() -> None:
    core: Any = object()
    safety = Safety(max_jog_um=1.0)
    assert isinstance(MMXYStage(core, "XY", _executor(), safety), XYStage)
    assert isinstance(MMZStage(core, "Z", _executor(), safety), ZStage)
    assert isinstance(MMCamera(core, "Camera", _executor(), {}, lambda: None), Camera)
    assert isinstance(MMShutter(core, "Shutter", _executor()), Shutter)
    assert isinstance(MMProperties(core, _executor()), Properties)
    # The check can fail: a stage is not a camera.
    assert not isinstance(MMXYStage(core, "XY", _executor(), safety), Camera)


# --- Motion, stop and the lock (design §13, #54) -----------------------------

JOIN_S = 5.0


@pytest.mark.demo
class TestMotionOnDemoDevices:
    def test_move_with_wait_leaves_nothing_moving(self, demo_core: Any) -> None:
        executor = _executor()
        safety = Safety(max_jog_um=1000.0)
        xy = MMXYStage(demo_core, demo_core.getXYStageDevice(), executor, safety)
        z = MMZStage(demo_core, demo_core.getFocusDevice(), executor, safety)
        xy.move_to_um(10.0, 20.0)
        z.move_by_um(1.5)
        assert executor.moving() == ()

    def test_stop_reaches_the_demo_stages(
        self, demo_core: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        executor = _executor()
        safety = Safety(max_jog_um=1000.0)
        xy = MMXYStage(demo_core, demo_core.getXYStageDevice(), executor, safety)
        z = MMZStage(demo_core, demo_core.getFocusDevice(), executor, safety)
        with caplog.at_level(logging.WARNING, logger=LOGGER.name):
            xy.stop()
            z.stop()
        assert f"xy_stage {demo_core.getXYStageDevice()}: stop" in caplog.messages
        assert f"z {demo_core.getFocusDevice()}: stop" in caplog.messages
        # A stop before a move is called does not cancel it.
        landed = xy.move_to_um(50.0, 50.0)
        assert landed.x_um == pytest.approx(50.0, abs=0.5)
        xy.wait()
        assert executor.moving() == ()

    def test_properties_set_on_a_state_device_waits_and_reads_back(
        self, demo_core: Any
    ) -> None:
        executor = _executor()
        props = MMProperties(demo_core, executor)
        assert props.set("Objective", "State", 2) == "2"
        assert props.get("Objective", "State") == "2"
        assert executor.moving() == ()

    def test_callback_snap_during_a_turret_change_is_refused(
        self, demo_core: Any
    ) -> None:
        # #68, finding 1: pymmcore-plus emits propertyChanged synchronously
        # inside setProperty, in the thread of the set. A UI handler that
        # snapped a preview there re-entered the lock, and the snap ran while
        # the turret was changing.
        executor = _executor()
        props = MMProperties(demo_core, executor)
        camera = MMCamera(
            demo_core, demo_core.getCameraDevice(), executor, {}, lambda: None
        )
        seen: list[object] = []

        def on_property_changed(device: str, name: str, value: object) -> None:
            if device != "Dichroic":
                return
            try:
                camera.snap()
                seen.append("snapped")
            except MotionInProgressError as exc:
                seen.append(exc.moving)

        target = "1" if props.get("Dichroic", "State") != "1" else "0"
        demo_core.events.propertyChanged.connect(on_property_changed)
        try:
            assert props.set("Dichroic", "State", target) == target
        finally:
            demo_core.events.propertyChanged.disconnect(on_property_changed)
        assert seen, "the handler never ran inside the set"
        assert set(seen) == {("Dichroic",)}
        assert executor.moving() == ()


class _MovingCore:
    """A stage that stays busy until the test releases it, and a camera.

    The demo stages report idle at once, so no guard test can rely on them
    being busy (#54 plan).
    """

    def __init__(self) -> None:
        self.xy = (0.0, 0.0)
        self.z = 0.0
        self.turret = "0"
        self.shutter_open = False
        self.moving = False
        self.release = threading.Event()
        self.polled = threading.Event()
        self.stops: list[str] = []
        self.commands: list[str] = []
        self.snaps = 0
        self.stop_clears = True  # False: a stage that ignores its stop
        self.timeout_ms = 30_000.0

    def _start(self, what: str) -> None:
        self.commands.append(what)
        self.moving = True

    def setXYPosition(self, label: str, x: float, y: float) -> None:  # noqa: N802
        self.xy = (x, y)
        self._start(f"xy {x} {y}")

    def getXPosition(self, label: str) -> float:  # noqa: N802
        return self.xy[0]

    def getYPosition(self, label: str) -> float:  # noqa: N802
        return self.xy[1]

    def setPosition(self, label: str, z: float) -> None:  # noqa: N802
        self.z = z
        self._start(f"z {z}")

    def getPosition(self, label: str) -> float:  # noqa: N802
        return self.z

    def isPropertyReadOnly(self, device: str, name: str) -> bool:  # noqa: N802
        return False

    def getDeviceType(self, device: str) -> int:  # noqa: N802
        from pymmcore_plus import DeviceType

        return int(DeviceType.State if device == "Turret" else DeviceType.XYStage)

    def setProperty(self, device: str, name: str, value: object) -> None:  # noqa: N802
        if device == "Turret":
            self.turret = str(value)
            self._start(f"turret {value}")
        else:
            self.commands.append(f"{device}.{name}={value}")

    def getProperty(self, device: str, name: str) -> str:  # noqa: N802
        return self.turret if device == "Turret" else "1"

    def setShutterOpen(self, label: str, open_: bool) -> None:  # noqa: N802
        self.shutter_open = open_

    def getShutterOpen(self, label: str) -> bool:  # noqa: N802
        return self.shutter_open

    def deviceBusy(self, label: str) -> bool:  # noqa: N802
        self.polled.set()
        if self.moving and self.release.is_set():
            self.moving = False
        return self.moving

    def stop(self, label: str) -> None:
        self.stops.append(label)
        if self.stop_clears:
            self.moving = False

    def getTimeoutMs(self) -> float:  # noqa: N802
        return self.timeout_ms

    def getCameraDevice(self) -> str:  # noqa: N802
        return "Cam"

    def snapImage(self) -> None:  # noqa: N802
        self.snaps += 1

    def getImage(self) -> np.ndarray:  # noqa: N802
        return np.zeros((4, 4), dtype=np.uint16)


def _moving_stand(
    core: _MovingCore, executor: Executor
) -> tuple[MMXYStage, MMZStage, MMProperties, MMShutter, MMCamera]:
    safety = Safety(max_jog_um=100.0)
    return (
        MMXYStage(core, "XY", executor, safety),  # type: ignore[arg-type]
        MMZStage(core, "Z", executor, safety),  # type: ignore[arg-type]
        MMProperties(core, executor),  # type: ignore[arg-type]
        MMShutter(core, "Shutter", executor),  # type: ignore[arg-type]
        MMCamera(core, "Cam", executor, {}, lambda: None),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("kind", ["xy", "z", "turret"])
@pytest.mark.wallclock
def test_while_an_action_waits_reads_and_closing_get_through_and_actions_are_refused(
    kind: str,
) -> None:
    # §13: the action holds the lock through its wait and readback. A long
    # lock timeout proves the refusal is immediate, not a lock timeout.
    core = _MovingCore()
    executor = Executor(
        dry_run=False, lock=threading.RLock(), logger=LOGGER, lock_timeout_s=60.0
    )
    xy, z, props, shutter, camera = _moving_stand(core, executor)
    act: dict[str, Callable[[], object]] = {
        "xy": lambda: xy.move_by_um(5.0, 0.0),
        "z": lambda: z.move_by_um(2.0),
        "turret": lambda: props.set("Turret", "State", 2),
    }
    result: list[object] = []
    mover = threading.Thread(target=lambda: result.append(act[kind]()))
    mover.start()
    try:
        assert core.polled.wait(JOIN_S)
        started = time.monotonic()
        with pytest.raises(MotionInProgressError):
            camera.snap()
        with pytest.raises(MotionInProgressError):
            shutter.set_open(True)
        with pytest.raises(MotionInProgressError):
            xy.move_by_um(1.0, 0.0)  # its anchor would be a mid-move position
        refused_in_s = time.monotonic() - started
        assert xy.position_um() == XY(*core.xy)  # a read gets through
        assert shutter.set_open(False) is False  # so does closing the shutter
        assert mover.is_alive()  # ... while the action still waits
    finally:
        core.release.set()
        mover.join(timeout=JOIN_S)
    assert not mover.is_alive()
    assert refused_in_s < JOIN_S
    assert core.snaps == 0
    assert len(core.commands) == 1  # only the waiting action's command
    assert result == [{"xy": XY(5.0, 0.0), "z": 2.0, "turret": "2"}[kind]]
    assert executor.moving() == ()


def test_a_relative_move_reads_its_anchor_inside_its_action() -> None:
    # #59 finding 10: move_by read the anchor before the guard, so after
    # another caller's move it computed its target from a stale position.
    core = _MovingCore()
    core.release.set()  # moves end at the first poll
    executor = _executor()
    xy = MMXYStage(core, "XY", executor, Safety(max_jog_um=100.0))  # type: ignore[arg-type]
    entered, release = threading.Event(), threading.Event()

    def hung_snap() -> None:
        entered.set()
        release.wait(JOIN_S)

    holder = threading.Thread(
        target=lambda: executor.acquire("camera: snap", hung_snap)
    )
    holder.start()
    assert entered.wait(JOIN_S)
    result: list[XY] = []
    mover = threading.Thread(target=lambda: result.append(xy.move_by_um(5.0, 0.0)))
    mover.start()
    mover.join(timeout=0.2)  # queued behind the snap
    core.xy = (100.0, 0.0)  # the stage moved meanwhile
    release.set()
    holder.join(timeout=JOIN_S)
    mover.join(timeout=JOIN_S)
    assert not holder.is_alive()
    assert not mover.is_alive()
    assert result == [XY(105.0, 0.0)]


def test_a_device_type_pymmcore_plus_does_not_know_is_not_a_motion() -> None:
    core = _MovingCore()
    core.moving = True
    core.getDeviceType = lambda device: 9999  # type: ignore[method-assign]
    executor = _executor()
    props = MMProperties(core, executor)  # type: ignore[arg-type]
    assert props.set("Gadget", "Mode", 1) == "1"
    assert core.commands == ["Gadget.Mode=1"]
    assert executor.moving() == ()


def test_a_stage_property_is_not_a_motion() -> None:
    # #59 finding 6: Properties.set('XY', 'Speed', …) became a motion that
    # blocked, then stopped, the operator's joystick move.
    core = _MovingCore()
    core.moving = True  # the joystick is moving the stage
    executor = _executor()
    props = MMProperties(core, executor)  # type: ignore[arg-type]
    assert props.set("XY", "Speed", 3) == "1"
    assert core.commands == ["XY.Speed=3"]
    assert core.stops == []
    assert executor.moving() == ()


def _outlived_move(core: _MovingCore, stage: MMXYStage) -> None:
    """A move whose action gave up while the stage, deaf to its stop, kept moving."""
    core.timeout_ms, core.stop_clears = 30.0, False
    with pytest.raises(DeviceTimeoutError, match="the stop was sent"):
        stage.move_to_um(10.0, 0.0)
    core.timeout_ms, core.stop_clears = 30_000.0, True
    assert core.moving


def test_closing_the_shutter_is_never_refused_and_opening_is() -> None:
    core = _MovingCore()
    executor = _executor()
    xy, _, _, shutter, _ = _moving_stand(core, executor)
    _outlived_move(core, xy)
    core.shutter_open = True
    assert shutter.set_open(False) is False
    with pytest.raises(MotionInProgressError):
        shutter.set_open(True)
    executor.halt()
    core.shutter_open = True
    assert shutter.set_open(False) is False
    with pytest.raises(MicroscopeHaltedError):
        shutter.set_open(True)
    assert core.shutter_open is False


class _RacingShutterCore(_MovingCore):
    """A shutter whose open is overtaken by a close from another caller."""

    def __init__(self) -> None:
        super().__init__()
        self.race: Callable[[], object] | None = None
        self.shutter_commands: list[bool] = []

    def setShutterOpen(self, label: str, open_: bool) -> None:  # noqa: N802
        if open_ and self.race is not None:
            race, self.race = self.race, None
            race()  # the close reaches the device first ...
        self.shutter_commands.append(open_)
        super().setShutterOpen(label, open_)  # ... then the open lands


@pytest.mark.parametrize("halted", [False, True])
def test_close_during_open_is_resent_and_the_open_raises(halted: bool) -> None:
    # #59 second review, finding 12: an open past its halt check could land
    # after an emergency close, and the shutter ended open.
    core = _RacingShutterCore()
    executor = _executor()
    shutter = MMShutter(core, "Shutter", executor)  # type: ignore[arg-type]

    def emergency_close() -> None:
        if halted:
            executor.halt()
        assert shutter.set_open(False) is False

    core.race = emergency_close
    with pytest.raises(MicroscopeHaltedError if halted else HardwareError) as info:
        shutter.set_open(True)
    assert core.shutter_commands == [False, True, False]
    assert core.shutter_open is False
    assert shutter.is_open() is False
    if not halted:
        assert "`shutter: close` was requested while it was being sent" in str(
            info.value
        )


def test_snap_after_a_move_that_outlived_its_action_is_refused_until_it_settles() -> (
    None
):
    core = _MovingCore()
    executor = _executor()
    stage = MMXYStage(core, "XY", executor, Safety(max_jog_um=100.0))  # type: ignore[arg-type]
    camera = MMCamera(core, "Cam", executor, {}, lambda: None)  # type: ignore[arg-type]
    _outlived_move(core, stage)
    with pytest.raises(MotionInProgressError, match="xy_stage XY"):
        camera.snap()
    assert core.snaps == 0
    core.release.set()
    stage.wait()  # a read: it sees the stage idle and drops the registration
    assert executor.moving() == ()
    assert camera.snap().shape == (4, 4)
    assert core.snaps == 1


def test_state_device_stuck_busy_is_released_by_resume(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # #59 second review, finding 4: a State device still busy after a
    # Properties.set timeout stayed registered for good, and neither stop()
    # nor resume() released it.
    core = _TurretCore(busy_polls=10**9)
    core.getTimeoutMs = lambda: 50.0  # type: ignore[method-assign]
    executor = _executor()
    props = MMProperties(core, executor)  # type: ignore[arg-type]
    with pytest.raises(DeviceTimeoutError, match="cannot be stopped from smc"):
        props.set("Turret", "State", 2)
    assert executor.moving() == ("Turret",)
    with pytest.raises(MotionInProgressError, match="resume"):
        props.set("Turret", "State", 1)
    with caplog.at_level(logging.WARNING, logger=LOGGER.name):
        executor.resume()
    assert "Turret: no longer tracked as moving (resume)" in caplog.text
    assert executor.moving() == ()
    core.busy_polls = core.busy_left = 0  # the operator checked: it has settled
    assert props.set("Turret", "State", 1) == "1"


def test_stop_during_a_move_ends_the_waiting_move() -> None:
    core = _MovingCore()
    executor = _executor()
    stage = MMXYStage(core, "XY", executor, Safety(max_jog_um=100.0))  # type: ignore[arg-type]
    errors: list[BaseException] = []

    def move() -> None:
        try:
            stage.move_to_um(10.0, 0.0)
        except BaseException as exc:
            errors.append(exc)

    mover = threading.Thread(target=move)
    mover.start()
    assert core.polled.wait(JOIN_S)
    stage.stop()
    mover.join(timeout=JOIN_S)
    assert not mover.is_alive()
    assert len(errors) == 1
    assert isinstance(errors[0], MotionStoppedError)
    assert core.stops == ["XY"]


class _TurretCore:
    """A ``State`` device that reports busy for a few polls after each set."""

    def __init__(self, busy_polls: int = 3) -> None:
        self.value = "0"
        self.busy_polls = busy_polls
        self.busy_left = 0
        self.polls = 0

    def isPropertyReadOnly(self, device: str, name: str) -> bool:  # noqa: N802
        return False

    def getDeviceType(self, device: str) -> int:  # noqa: N802
        from pymmcore_plus import DeviceType

        return int(DeviceType.State)

    def setProperty(self, device: str, name: str, value: object) -> None:  # noqa: N802
        self.value = str(value)
        self.busy_left = self.busy_polls

    def getProperty(self, device: str, name: str) -> str:  # noqa: N802
        return self.value

    def deviceBusy(self, device: str) -> bool:  # noqa: N802
        self.polls += 1
        if self.busy_left > 0:
            self.busy_left -= 1
            return True
        return False

    def getTimeoutMs(self) -> float:  # noqa: N802
        return 30_000.0


def test_properties_set_on_a_state_device_waits_until_idle() -> None:
    core = _TurretCore(busy_polls=3)
    executor = _executor()
    props = MMProperties(core, executor)  # type: ignore[arg-type]
    assert props.set("Turret", "State", 2) == "2"
    assert core.busy_left == 0  # it waited for the device, not just the command
    assert core.polls >= 4
    assert executor.moving() == ()


def test_properties_set_times_out_without_a_stop_on_a_state_device() -> None:
    core = _TurretCore(busy_polls=10**9)
    core.getTimeoutMs = lambda: 50.0  # type: ignore[method-assign]
    props = MMProperties(core, _executor())  # type: ignore[arg-type]
    with pytest.raises(DeviceTimeoutError, match="cannot be stopped from smc"):
        props.set("Turret", "State", 2)
