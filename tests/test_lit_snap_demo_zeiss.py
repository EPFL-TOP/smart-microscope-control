"""A lit snap on the real ``UniMMCore``: the Colibri over ``FakeMTB`` (m4 §13.7, #862).

The ``FakeCore`` tests (``tests/unit/test_lit_snap.py``) prove the gate's logic;
these prove it against pymmcore-plus itself, where the fact that matters was
measured: MMCore's auto-shutter never opens a Python device, and ``setConfig``
refuses a preset that names one. The stand is a copy of ``demo-zeiss`` with a
``Channel`` group of the test's own, built from ``FakeMTB``'s labels
(``tests/channel_stand.py``); ``demo-zeiss``'s files stay untouched.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TypeVar

import pytest

from channel_stand import channel_stand, fake_labels
from smc.hardware.capabilities import Camera, Channels
from smc.hardware.errors import HardwareError
from smc.hardware.microscope import Microscope
from smc.testing import fake_mtb as fake_mtb_module
from smc.testing.fake_mtb import FakeMTB

pytestmark = pytest.mark.demo

T = TypeVar("T")
STAND_CFG = Path(__file__).resolve().parents[1] / "profiles" / "zeiss-observer7.cfg"


@pytest.fixture
def lit_stand(
    mm_available: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Microscope, FakeMTB]]:
    """The channel copy of ``demo-zeiss`` opened as a tool opens it, with the ``FakeMTB`` that serves it."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    toml = channel_stand(tmp_path)  # reads the labels from its own throwaway open
    made: list[FakeMTB] = []

    class Recorded(FakeMTB):
        def __init__(self, **kwargs: float) -> None:
            super().__init__(**kwargs)
            made.append(self)

    # ``fake_mtb_session`` builds its fake from this module's name at call time.
    monkeypatch.setattr(fake_mtb_module, "FakeMTB", Recorded)
    stand = Microscope.open(toml)
    try:
        assert len(made) == 1
        yield stand, made[0]
    finally:
        stand.close()


def _spy_on_the_exposure(
    stand: Microscope,
    monkeypatch: pytest.MonkeyPatch,
    note: Callable[[], T],
) -> list[T]:
    """Record ``note()`` at each ``snapImage``, then take the exposure as usual."""
    core = stand.core
    seen: list[T] = []
    real = core.snapImage

    def spy() -> None:
        seen.append(note())
        real()

    # Works on a UniMMCore instance (measured at plan time, pymmcore-plus 0.18.1 and 0.19.0).
    monkeypatch.setattr(core, "snapImage", spy)
    return seen


def test_a_snap_opens_the_colibri_before_the_exposure_and_closes_it_after(
    lit_stand: tuple[Microscope, FakeMTB], monkeypatch: pytest.MonkeyPatch
) -> None:
    stand, fake = lit_stand
    core = stand.core
    assert core.getShutterDevice() == "Colibri"
    assert core.getAutoShutter() is True
    # MMCore's own auto-shutter lights nothing here: this is what P2 measured.
    seen = _spy_on_the_exposure(
        stand, monkeypatch, lambda: (len(fake.calls), core.getShutterOpen("Colibri"))
    )
    before = len(fake.calls)

    frame = stand.require(Camera).snap()

    assert frame.shape == (1200, 1200)
    # MTBColibri darkens every LED around the one it lights, so the stand's calls
    # hold many ``set_on False``: the one ``True`` is the open, and the first
    # ``False`` after it is the close.
    switches = [
        (index, call[2])
        for index, call in enumerate(fake.calls)
        if index >= before and call[1] == "set_on"
    ]
    opens = [index for index, on in switches if on]
    assert len(opens) == 1
    opened_at = opens[0]
    closed_at = next(index for index, on in switches if not on and index > opened_at)
    assert len(seen) == 1
    calls_at_exposure, open_at_exposure = seen[0]
    # The open was sent before the exposure started, the close only after it.
    assert opened_at < calls_at_exposure <= closed_at
    assert open_at_exposure is True
    assert core.getShutterOpen("Colibri") is False
    assert fake.colibri.lit() == []


def test_a_snap_with_no_led_chosen_is_refused_before_the_exposure(
    lit_stand: tuple[Microscope, FakeMTB], monkeypatch: pytest.MonkeyPatch
) -> None:
    stand, fake = lit_stand
    core = stand.core
    core.setProperty("Colibri", "LED", "None")
    seen = _spy_on_the_exposure(stand, monkeypatch, lambda: "exposed")

    with pytest.raises(HardwareError, match="no LED is selected") as refused:
        stand.require(Camera).snap()

    # Named as the shutter's fault, and the exposure never started.
    assert str(refused.value).startswith("shutter: setShutterOpen('Colibri', True)")
    assert seen == []
    assert fake.colibri.lit() == []


def test_a_bf_then_a_gfp_channel_change_the_slot_the_led_and_the_cube(
    lit_stand: tuple[Microscope, FakeMTB],
) -> None:
    stand, _ = lit_stand
    core = stand.core
    labels = fake_labels()
    channels = stand.require(Channels)
    assert channels.names() == ["BF", "GFP"]

    assert channels.select("BF") == "BF"
    assert core.getShutterDevice() == "TLShutter"
    assert core.getProperty("Colibri", "LED") == "None"
    assert core.getProperty("Reflector", "Label") == labels.reflector_bf
    assert core.getProperty("Sideport", "Label") == labels.sideport
    assert channels.current() == "BF"

    assert channels.select("GFP") == "GFP"
    assert core.getShutterDevice() == "Colibri"
    assert core.getProperty("Colibri", "LED") == labels.led
    # The preset says 10; the Colibri reads it as a float (FM-100).
    assert float(core.getProperty("Colibri", "Intensity")) == 10.0
    assert core.getProperty("Reflector", "Label") == labels.reflector_gfp
    assert channels.current() == "GFP"


def test_going_from_gfp_back_to_bf_leaves_no_led_chosen_and_the_tl_shutter_in_the_slot(
    lit_stand: tuple[Microscope, FakeMTB], monkeypatch: pytest.MonkeyPatch
) -> None:
    stand, fake = lit_stand
    core = stand.core
    channels = stand.require(Channels)
    channels.select("GFP")

    assert channels.select("BF") == "BF"

    assert core.getProperty("Colibri", "LED") == "None"
    assert core.getShutterDevice() == "TLShutter"
    assert core.getProperty("Reflector", "Label") == fake_labels().reflector_bf
    # And a snap under BF lights the TL shutter for the exposure, not the Colibri.
    seen = _spy_on_the_exposure(
        stand,
        monkeypatch,
        lambda: (core.getShutterOpen("TLShutter"), core.getShutterOpen("Colibri")),
    )
    stand.require(Camera).snap()
    assert seen == [(True, False)]
    assert core.getShutterOpen("TLShutter") is False
    assert fake.colibri.lit() == []


def test_the_stands_own_channel_lines_load_on_the_real_core_with_their_values_intact(
    mm_available: bool, tmp_path: Path
) -> None:
    # The values of ``zeiss-observer7.cfg`` carry spaces and a percent sign
    # ("100% L", "38 HE Green Fluorescent Prot"): the loader of pymmcore-plus
    # must keep them whole, or a channel would name a label the stand lacks and
    # fail only there. ``FakeMTB`` lacks these labels, so they are read, not
    # applied (a select needs the stand's own devices).
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    stand_lines = [
        line
        for line in STAND_CFG.read_text(encoding="utf-8").splitlines()
        if line.startswith("#py ConfigGroup,")
    ]
    expected: dict[str, list[tuple[str, str, str]]] = {}
    for line in stand_lines:
        _, _group, preset, device, prop, value = line.removeprefix("#py ").split(",")
        expected.setdefault(preset, []).append((device, prop, value))
    assert set(expected) == {"BF", "GFP"}

    toml = channel_stand(tmp_path, lines=stand_lines)
    with Microscope.open(toml) as stand:
        channels = stand.require(Channels)
        assert channels.names() == ["BF", "GFP"]
        for name, settings in expected.items():
            assert list(channels.preset(name).settings) == settings
