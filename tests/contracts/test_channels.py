"""The ``Channels`` contract, on every backend (m2 §8.5, §8.8).

**On ``hardware`` no capture is ever run** (it writes the stand's ``.cfg``),
and the only select is of the current channel. The selects of another preset,
the capture and the dry-run case run on ``fake``, ``demo`` and ``demo-zeiss``,
whose channel group is ``Channel``. ``fake`` and ``demo`` start on ``DAPI``;
``demo-zeiss`` starts on no preset (timelapse §4.10 D93).
"""

from __future__ import annotations

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import Channels
from smc.hardware.channels import named_for_channels

#: Two presets of each stand's group: the first is what ``fake`` and ``demo`` start on.
CHANNEL_PAIRS = {"demo-zeiss": ("BF", "GFP")}
DEFAULT_PAIR = ("DAPI", "FITC")


def _pair(backend: str) -> tuple[str, str]:
    return CHANNEL_PAIRS.get(backend, DEFAULT_PAIR)


def _demo_only(backend: str) -> None:
    if backend == "hardware":
        pytest.skip("only the current channel is selected on hardware (m2 §8.8)")


def test_the_group_is_named_for_channels(
    channels: Channels, microscope: Microscope
) -> None:
    group = channels.group()
    assert named_for_channels(group) or group == microscope.profile.channels.group


def test_current_is_a_preset_or_none(channels: Channels) -> None:
    current = channels.current()
    assert current is None or current in channels.names()


def test_selecting_the_current_preset_reads_back(channels: Channels) -> None:
    current = channels.current()
    if current is None:
        pytest.skip("the stand matches no preset")
    assert channels.select(current) == current


def test_selecting_another_preset_and_back(channels: Channels, backend: str) -> None:
    _demo_only(backend)
    first, second = _pair(backend)
    assert channels.current() == (None if backend in CHANNEL_PAIRS else first)
    assert channels.select(second) == second
    assert channels.current() == second
    assert channels.select(first) == first
    assert channels.current() == first


def test_an_unknown_preset_is_refused(channels: Channels) -> None:
    with pytest.raises(ValueError, match=r"has no preset 'smc-no-such-channel'"):
        channels.select("smc-no-such-channel")


def test_dry_run_changes_nothing(dry_channels: Channels, backend: str) -> None:
    _demo_only(backend)
    _, second = _pair(backend)
    start = dry_channels.current()
    assert dry_channels.select(second) == second
    assert dry_channels.current() == start
    assert dry_channels.capture("smc-contract").saved_to is None
    assert "smc-contract" not in dry_channels.names()


def test_a_capture_records_no_objective_and_the_shutter(
    channels: Channels, microscope: Microscope, backend: str
) -> None:
    _demo_only(backend)
    if microscope.profile.config_path() is not None:
        # A capture writes that file, and here it is the repository's own.
        pytest.skip("a capture writes the profile's .cfg, here the repository's own")
    preset = channels.capture("smc-contract")
    devices = [device for device, _, _ in preset.settings]
    assert "Objective" not in devices
    assert ("Core", "Shutter", "White Light Shutter") in preset.settings
    assert preset.saved_to is None
    assert channels.preset("smc-contract") == preset
