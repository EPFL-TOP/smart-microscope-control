"""``FakeCore.demo_like()`` agrees with the demo it copies (design §8, #9).

Where the fake and the demo disagree, the fake is wrong: a test that passes
on the fake must describe the same stand the demo is. Property *values* may
differ (the demo's shutter starts open on some opens, FM-47); names, flags,
the inventory, the slots and the State labels may not.
"""

from __future__ import annotations

from typing import Any

import pytest
from pymmcore_plus import DeviceType

from smc.hardware.roles import core_roles, devices_from_core
from smc.testing import FakeCore, FakeDevice

pytestmark = pytest.mark.demo


def test_demo_like_inventory_matches_the_demo(demo_core: Any) -> None:
    fake = FakeCore.demo_like()
    assert devices_from_core(fake) == devices_from_core(demo_core)
    assert core_roles(fake) == core_roles(demo_core)
    assert fake.getLoadedDevices() == tuple(demo_core.getLoadedDevices())


def test_demo_like_properties_exist_on_the_demo_with_the_same_read_only_flag(
    demo_core: Any,
) -> None:
    fake = FakeCore.demo_like()
    checked = 0
    for label in fake.getLoadedDevices():
        demo_names = set(demo_core.getDevicePropertyNames(label))
        for name in fake.getDevicePropertyNames(label):
            assert name in demo_names, f"{label}.{name} is not a demo property"
            assert fake.isPropertyReadOnly(label, name) == bool(
                demo_core.isPropertyReadOnly(label, name)
            ), f"{label}.{name}: read-only flags differ"
            checked += 1
    # The loop must have compared something: an empty fake would pass it.
    assert checked >= 30


def test_demo_like_state_labels_match_the_demo(demo_core: Any) -> None:
    fake = FakeCore.demo_like()
    states = [d for d in devices_from_core(fake) if d.type == "State"]
    assert [d.label for d in states] == [
        "Dichroic",
        "Emission",
        "Excitation",
        "Objective",
        "Path",
        "LED",
    ]
    for device in states:
        label = device.label
        assert fake.getStateLabels(label) == tuple(demo_core.getStateLabels(label))
        assert fake.getState(label) == demo_core.getState(label), label
        assert fake.getStateLabel(label) == demo_core.getStateLabel(label), label


def _outcome(call: Any) -> tuple[str, object]:
    """What a call did: its result, or the type and message of what it raised."""
    try:
        return ("returned", call())
    except Exception as exc:
        return (type(exc).__name__, str(exc))


def test_fake_and_demo_agree_on_an_empty_autofocus_slot(demo_core: Any) -> None:
    # FM-87: the continuous-focus calls act on the slot, and with it empty
    # they fail, or not, as MMCore does (m2 §1, measured 2026-10-16).
    fake = FakeCore.demo_like()
    outcomes: list[list[tuple[str, object]]] = []
    for core in (fake, demo_core):
        assert core.getAutoFocusOffset() == 0.0
        core.setAutoFocusDevice("")
        outcomes.append(
            [
                _outcome(core.isContinuousFocusEnabled),
                _outcome(core.isContinuousFocusLocked),
                _outcome(lambda c=core: c.enableContinuousFocus(True)),
                _outcome(lambda c=core: c.enableContinuousFocus(False)),
                _outcome(core.getAutoFocusOffset),
                _outcome(lambda c=core: c.setAutoFocusOffset(1.0)),
            ]
        )
    assert outcomes[0] == outcomes[1]
    assert outcomes[1][2] == ("RuntimeError", "Auto-focus focus device not defined.")


def test_demo_like_config_groups_match_the_demo(demo_core: Any) -> None:
    # m2 §8.8: the groups, their presets and every setting, in order.
    fake = FakeCore.demo_like()

    def groups(core: Any) -> dict[str, dict[str, list[tuple[str, ...]]]]:
        return {
            group: {
                name: [tuple(s) for s in core.getConfigData(group, name)]
                for name in core.getAvailableConfigs(group)
            }
            for group in core.getAvailableConfigGroups()
        }

    assert fake.getAvailableConfigGroups() == tuple(
        demo_core.getAvailableConfigGroups()
    )
    assert groups(fake) == groups(demo_core)
    assert fake.getChannelGroup() == demo_core.getChannelGroup() == "Channel"


def test_fake_and_demo_agree_on_the_config_group_calls(demo_core: Any) -> None:
    fake = FakeCore.demo_like()
    outcomes: list[list[tuple[str, object]]] = []
    for core in (fake, demo_core):
        outcomes.append(
            [
                _outcome(lambda c=core: tuple(c.getAvailableConfigs("Nope"))),
                _outcome(lambda c=core: c.getConfigData("Channel", "Nope")),
                _outcome(lambda c=core: c.setConfig("Channel", "Nope")),
                _outcome(lambda c=core: c.deleteConfig("Channel", "Nope")),
                _outcome(lambda c=core: c.setChannelGroup("Nope")),
                _outcome(lambda c=core: c.setStateLabel("Objective", "Nope")),
                _outcome(lambda c=core: c.setConfig("Channel-Multiband", "FITC")),
                _outcome(lambda c=core: (c.getShutterDevice(), c.getStateLabel("LED"))),
                # defineConfig merges, and a group outlives its last preset.
                _outcome(
                    lambda c=core: c.defineConfig(
                        "Channel", "Cy5", "LED", "Label", "385nm"
                    )
                ),
                _outcome(
                    lambda c=core: [tuple(s) for s in c.getConfigData("Channel", "Cy5")]
                ),
                _outcome(lambda c=core: c.deleteConfig("Objective", "10X")),
                _outcome(lambda c=core: c.deleteConfig("Objective", "20X")),
                _outcome(lambda c=core: c.deleteConfig("Objective", "40X")),
                _outcome(lambda c=core: tuple(c.getAvailableConfigGroups())),
            ]
        )
    assert outcomes[0] == outcomes[1]
    assert outcomes[1][7] == ("returned", ("LED Shutter", "470nm"))


def test_fake_and_demo_agree_on_the_autofocus_offset_and_lock(demo_core: Any) -> None:
    fake = FakeCore.demo_like()
    seen: list[tuple[object, ...]] = []
    for core in (fake, demo_core):
        core.enableContinuousFocus(True)
        locked = (core.isContinuousFocusEnabled(), core.isContinuousFocusLocked())
        core.setAutoFocusOffset(12.5)
        offset = core.getAutoFocusOffset()
        core.enableContinuousFocus(False)
        seen.append((locked, offset, core.getAutoFocusOffset()))
    assert seen[0] == seen[1] == ((True, True), 12.5, 12.5)


def test_magnification_factor_is_the_product_of_the_magnifiers(
    demo_core: Any,
) -> None:
    # m2 §8.10, measured 2026-10-20: the demo has no Magnifier (1.0); one
    # DOptovar at 1.6x reads 1.6, and two read 2.56 (MMCore multiplies them).
    fake = FakeCore.demo_like(
        extra_devices=[
            FakeDevice("Optovar", DeviceType.Magnifier, "DemoCamera", "DOptovar"),
            FakeDevice("Optovar2", DeviceType.Magnifier, "DemoCamera", "DOptovar"),
        ]
    )
    assert demo_core.getMagnificationFactor() == 1.0
    assert FakeCore.demo_like().getMagnificationFactor() == 1.0
    # The fake's two optovars have no entry yet, so they read 1.0 as well.
    assert fake.getMagnificationFactor() == 1.0
    seen: list[float] = []
    for label in ("Optovar", "Optovar2"):
        demo_core.loadDevice(label, "DemoCamera", "DOptovar")
        demo_core.initializeDevice(label)
        # Position is set after initialisation; "High Position Magnification"
        # is a pre-init property.
        demo_core.setProperty(label, "Position", "1.6x")
        fake.magnification[label] = 1.6
        assert fake.getMagnificationFactor() == pytest.approx(
            demo_core.getMagnificationFactor()
        )
        seen.append(demo_core.getMagnificationFactor())
    assert seen == [pytest.approx(1.6), pytest.approx(2.56)]


def test_the_rough_stands_pixel_size_equals_the_real_demos_at_every_turret_position(
    demo_core: Any,
) -> None:
    # m1 §8 D8, measured 2026-12-21 (#1070): the demo reads 0.25 µm per pixel at the
    # 40x, 1.0 at the 10x, 0.5 at the 20x and 0.0 at the other three positions, where
    # demo_like() reads 1.0 at all six. The rough stand's core follows the turret.
    from smc.hardware.profile import RoughSection
    from smc.testing.rough_stand import rough_core

    rough = rough_core(RoughSection(like="nikon-ti2"))
    plain = FakeCore.demo_like()
    labels = tuple(demo_core.getStateLabels("Objective"))
    assert len(labels) == 6
    demo_reads: list[float] = []
    for label in labels:
        demo_core.setStateLabel("Objective", label)
        rough.setStateLabel("Objective", label)
        plain.setStateLabel("Objective", label)
        demo_reads.append(float(demo_core.getPixelSizeUm()))
        assert rough.getPixelSizeUm() == pytest.approx(demo_reads[-1]), label
        # The plain copy is the one that is wrong, and stays so: tests read its 1.0.
        assert plain.getPixelSizeUm() == 1.0
    # The loop compared real scales, not six zeros.
    assert sorted(demo_reads) == [0.0, 0.0, 0.0, 0.25, 0.5, 1.0]
