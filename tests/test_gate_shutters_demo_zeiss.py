"""Light off, STOP and the exit close the shutter a failed snap left open, on the real ``UniMMCore`` (m4 §14, #1013).

The ``FakeCore`` tests (``tests/unit/test_gate_shutters.py``) prove the facade's
logic and the two texts; these prove the paths against pymmcore-plus itself and
the Python devices over ``FakeMTB``, where the gap was measured: a snap whose
close failed leaves the TL shutter (``BF``) or the Colibri's LED (``GFP``) open,
and ``smc light off`` and the page's STOP closed the Colibri only. The stand is
the channel copy of ``demo-zeiss`` (``tests/channel_stand.py``), opened as
``tests/test_lit_snap_demo_zeiss.py`` opens it; ``demo-zeiss``'s files stay
untouched. Nothing here moves a real stage or loads a vendor driver.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TypeVar

import pytest

from channel_stand import channel_stand
from smc import drive
from smc.hardware.backends.zeiss_mtb import session as mtb_session
from smc.hardware.capabilities import Camera, Channels
from smc.hardware.errors import HardwareError
from smc.hardware.microscope import Microscope
from smc.testing import fake_mtb as fake_mtb_module
from smc.testing.fake_mtb import FakeMTB
from smc.ui.session import StandSession

pytestmark = pytest.mark.demo

T = TypeVar("T")
#: The device each channel puts in the shutter slot, whose close the test makes fail.
OPENED_BY = {"BF": "TLShutter", "GFP": "Colibri"}
CLOSED_TOO = "the shutter of channel BF"
WAIT_S = 10.0


def _open_channel_stand(
    mm_available: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    dry_run: bool,
) -> Iterator[tuple[Microscope, FakeMTB]]:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    toml = channel_stand(tmp_path)
    made: list[FakeMTB] = []

    class Recorded(FakeMTB):
        def __init__(self, **kwargs: float) -> None:
            super().__init__(**kwargs)
            made.append(self)

    # ``fake_mtb_session`` builds its fake from this module's name at call time.
    monkeypatch.setattr(fake_mtb_module, "FakeMTB", Recorded)
    stand = Microscope.open(toml, dry_run=dry_run)
    try:
        assert len(made) == 1
        yield stand, made[0]
    finally:
        stand.close()


@pytest.fixture
def lit_stand(
    mm_available: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Microscope, FakeMTB]]:
    """The channel copy of ``demo-zeiss`` opened as a tool opens it, with the ``FakeMTB`` that serves it."""
    yield from _open_channel_stand(mm_available, tmp_path, monkeypatch, dry_run=False)


@pytest.fixture
def dry_stand(
    mm_available: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Microscope, FakeMTB]]:
    """The same stand opened in dry run: the gate sends nothing, and a close is still sent."""
    yield from _open_channel_stand(mm_available, tmp_path, monkeypatch, dry_run=True)


@pytest.fixture
def session(
    lit_stand: tuple[Microscope, FakeMTB], tmp_path: Path
) -> Iterator[StandSession]:
    """The page's session over the stand: its STOP and its *Light off*."""
    stand, _ = lit_stand
    held = StandSession(stand, tmp_path / "run.json", entry_points=[])
    try:
        yield held
    finally:
        held.join(WAIT_S)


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


def _leave_open_after_a_snap(
    stand: Microscope,
    fake: FakeMTB,
    monkeypatch: pytest.MonkeyPatch,
    channel: str,
) -> str:
    """Snap on ``channel`` with the gate's close made to fail; the label of the device left open.

    The close is made to fail inside the exposure, so that the open before it
    has been sent: ``BF``'s TL changer refuses its next move, ``GFP``'s lit LED
    fails its next off (cleared after the snap, so that a later close works).
    """
    core = stand.core
    assert stand.require(Channels).select(channel) == channel
    label = OPENED_BY[channel]
    assert core.getShutterDevice() == label

    def fail_the_close() -> None:
        if channel == "BF":
            fake.changers["MTBTLShutter"].fail_next = True
        else:
            for led in fake.colibri.led_list:
                if led.on:
                    led.fail_off = True

    _spy_on_the_exposure(stand, monkeypatch, fail_the_close)
    try:
        with pytest.raises(HardwareError, match="after the exposure failed"):
            stand.require(Camera).snap()
    finally:
        for led in fake.colibri.led_list:
            led.fail_off = False
        fake.changers["MTBTLShutter"].fail_next = False
    # The frame was not returned and the device the gate opened reads open: the gap.
    assert core.getShutterOpen(label) is True
    return label


@pytest.mark.parametrize("channel", ["BF", "GFP"])
def test_light_off_closes_the_shutter_a_failed_snap_left_open(
    lit_stand: tuple[Microscope, FakeMTB],
    monkeypatch: pytest.MonkeyPatch,
    channel: str,
) -> None:
    stand, fake = lit_stand
    label = _leave_open_after_a_snap(stand, fake, monkeypatch, channel)

    result = drive.switch_light(stand, False)

    # The Colibri is the light source and the TL shutter the one besides it.
    assert result == drive.DriveResult(f"light off; closed too: {CLOSED_TOO}")
    assert stand.core.getShutterOpen(label) is False
    assert stand.core.getShutterOpen("TLShutter") is False
    assert fake.colibri.lit() == []
    assert fake.changers["MTBTLShutter"].position() == 2


def test_the_pages_light_off_closes_the_tl_shutter_and_names_its_channel(
    lit_stand: tuple[Microscope, FakeMTB],
    session: StandSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stand, fake = lit_stand
    _leave_open_after_a_snap(stand, fake, monkeypatch, "BF")

    session.light(False)
    assert session.join(WAIT_S)

    outcome = session.status().outcome
    assert outcome == f"light off: light off; closed too: {CLOSED_TOO}"
    assert "TLShutter" not in outcome
    assert stand.core.getShutterOpen("TLShutter") is False


def test_light_off_in_dry_run_closes_the_tl_shutter_too(
    dry_stand: tuple[Microscope, FakeMTB],
) -> None:
    stand, fake = dry_stand
    # A dry snap opens nothing and `select("BF")` leaves the slot on the Colibri,
    # so the TL shutter is opened by hand through the core, as a bench script or
    # a process that was killed leaves it (m4 §14.1 fact 1).
    stand.core.setShutterOpen("TLShutter", True)
    assert fake.changers["MTBTLShutter"].position() == 1

    result = drive.switch_light(stand, False)

    assert result == drive.DriveResult(
        f"light off; closed too: {CLOSED_TOO} "
        "(dry run: switching off is sent all the same)"
    )
    assert stand.core.getShutterOpen("TLShutter") is False
    assert fake.changers["MTBTLShutter"].position() == 2


@pytest.mark.parametrize("channel", ["BF", "GFP"])
def test_the_pages_stop_closes_the_shutter_a_failed_snap_left_open(
    lit_stand: tuple[Microscope, FakeMTB],
    session: StandSession,
    monkeypatch: pytest.MonkeyPatch,
    channel: str,
) -> None:
    stand, fake = lit_stand
    label = _leave_open_after_a_snap(stand, fake, monkeypatch, channel)

    session.stop()

    note = session.status().stop_note
    assert note is not None
    # The refusal's text first (this stand's stages refuse a stop), then the closes.
    assert note.startswith("the stand is halted (Resume clears the halt)")
    # In the core's device order (m4 §14.2 D1): the TL shutter is loaded first.
    assert note.endswith(f" Closed: {CLOSED_TOO}, shutter/light_source.")
    # The refusal's text ends with a full stop already: one space, never `..`.
    assert ".." not in note
    assert "TLShutter" not in note
    assert "Colibri" not in note
    assert stand.core.getShutterOpen(label) is False
    assert fake.colibri.lit() == []
    assert fake.changers["MTBTLShutter"].position() == 2


def test_stop_during_a_lit_exposure_closes_the_tl_shutter(
    lit_stand: tuple[Microscope, FakeMTB],
    session: StandSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stand, _ = lit_stand
    core = stand.core
    assert stand.require(Channels).select("BF") == "BF"
    inside, release = threading.Event(), threading.Event()
    timed_out: list[bool] = []
    real = core.snapImage

    def held() -> None:
        inside.set()
        # Only the test's own release lets the exposure go on: a STOP that waited
        # for the snap (it took the microscope lock) would have the bound run out
        # first, and the shutter would be closed by the snap itself (FM-70).
        timed_out.append(not release.wait(WAIT_S))
        real()

    monkeypatch.setattr(core, "snapImage", held)
    outcome: list[str] = []

    def snap() -> None:
        try:
            stand.require(Camera).snap()
            outcome.append("frame")
        except (
            Exception
        ) as exc:  # kept as text: no traceback outlives the thread (FM-98)
            outcome.append(f"{type(exc).__name__}: {exc}")

    snapper = threading.Thread(target=snap, name="held-snap", daemon=True)
    snapper.start()
    try:
        assert inside.wait(WAIT_S)
        # The gate opened the TL shutter before the exposure it is held in.
        assert core.getShutterOpen("TLShutter") is True

        session.stop()

        # STOP closed it under the exposure, before the snap is released.
        assert core.getShutterOpen("TLShutter") is False
        assert snapper.is_alive()
    finally:
        release.set()
        snapper.join(WAIT_S)
    assert not snapper.is_alive()
    assert timed_out == [False]
    assert core.getShutterOpen("TLShutter") is False
    assert len(outcome) == 1


@pytest.mark.parametrize("channel", ["BF", "GFP"])
def test_the_exit_handler_closes_the_shutter_a_failed_snap_left_open(
    lit_stand: tuple[Microscope, FakeMTB],
    monkeypatch: pytest.MonkeyPatch,
    channel: str,
) -> None:
    # Not changed by #1013 (m4 §14 D7): the process's exit already darkens both
    # devices through the darkeners they register with the MTB session (§8.3).
    stand, fake = lit_stand
    _leave_open_after_a_snap(stand, fake, monkeypatch, channel)
    left_open = (
        fake.changers["MTBTLShutter"].position() == 1 or fake.colibri.lit() != []
    )
    assert left_open

    mtb_session.shared()._close_at_exit()

    assert fake.changers["MTBTLShutter"].position() == 2
    assert fake.colibri.lit() == []
    stand.close()
    assert stand.unload_error is None
