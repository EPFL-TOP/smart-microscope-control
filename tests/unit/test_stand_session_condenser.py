"""The stand session's condenser: its status field, its drive action and its choices (m5 §31, #745).

No Panel and no page: ``StandSession`` over ``FakeCore``, with a stub condenser put on the
facade by ``override`` where a test must see which label arrived, and the real device (a State
device ``Condenser`` on the fake, as ``test_drive.py`` builds it for the layer) where the layer's
own words, a halt or a dry run are the point. Texts are asserted whole (FM-45); threads meet on
``Event`` and every wait is bounded (FM-44).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import numpy as np
import pytest
from pymmcore_plus import CMMCorePlus, DeviceType

import smc.ui.session as session_module
from smc.hardware import Microscope
from smc.hardware.capabilities import Camera, Condenser
from smc.hardware.profile import CondenserSection, Profile
from smc.testing import FakeCore, FakeDevice, FakeProperty
from smc.ui.guide import CONDENSER_ACTIVITY, NOT_CONNECTED
from smc.ui.session import StandSession

TEN_X = "Nikon 10X S Fluor"
FORTY_X = "Nikon 40X Plan Fluor ELWD"
TWENTY_X = "Nikon 20X Plan Fluor ELWD"
LABELS = ("1-OPEN", "2-Ph1", "3-", "4-", "5-", "6-Shutter", "7-N2")
MAP = {TEN_X: "2-Ph1", FORTY_X: "7-N2"}

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0


class StubCondenser:
    """The four methods of ``Condenser``, recording what it is asked; ``current`` and ``labels`` may fail.

    ``select`` turns to the label it is given when it is one of ``labels`` and says what it
    reads afterwards, as the device does; an unknown label is a ``ValueError`` as the layer's.
    """

    def __init__(
        self,
        *,
        at: str = "1-OPEN",
        labels: tuple[str, ...] = LABELS,
        mapped: dict[str, str] | None = None,
    ) -> None:
        self.at = at
        self._labels = labels
        self.mapped = dict(MAP) if mapped is None else mapped
        self.selected: list[str] = []
        self.current_fails = False
        self.labels_fail = False
        self.labels_error = "the condenser did not answer"
        self.labels_calls = 0

    def labels(self) -> list[str]:
        self.labels_calls += 1
        if self.labels_fail:
            raise RuntimeError(self.labels_error)
        return list(self._labels)

    def current(self) -> str:
        if self.current_fails:
            raise RuntimeError("did not answer")
        return self.at

    def select(self, label: str) -> str:
        self.selected.append(label)
        if label not in self._labels:
            raise ValueError(f"condenser has no position {label!r}")
        self.at = label
        return self.at

    def for_objective(self, objective: str) -> str | None:
        return self.mapped.get(objective)


class FrameCamera:
    """A camera that gives one frame; with ``block`` the snap waits for ``release`` (every wait bounded)."""

    def __init__(self, *, block: bool = False) -> None:
        self.frame = np.arange(60, dtype=np.uint16).reshape(6, 10)
        self._block = block
        self.entered = threading.Event()
        self.release = threading.Event()

    def snap(self) -> np.ndarray:
        self.entered.set()
        if self._block:
            assert self.release.wait(WAIT_S), "the test never released the snap"
        return self.frame

    def exposure_ms(self) -> float:
        return 5.0

    def set_exposure_ms(self, value_ms: float) -> float:
        return value_ms

    def image_shape(self) -> tuple[int, int]:
        return (6, 10)

    def bit_depth(self) -> int:
        return 16

    def pixel_size_um(self) -> float:
        return 0.65


def _condensed(*, dry_run: bool = False) -> Microscope:
    """The demo-like stand with a State device ``Condenser`` at ``1-OPEN`` and the map of the 10x and the 40x."""
    device = FakeDevice(
        "Condenser",
        DeviceType.State,
        properties={
            "State": FakeProperty("0"),
            "Label": FakeProperty("1-OPEN", allowed=LABELS),
        },
        state_labels=LABELS,
    )
    profile = Profile.demo().model_copy(
        update={"condenser": CondenserSection(for_objective=dict(MAP), measured="test")}
    )
    return Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like(extra_devices=(device,))),
        profile,
        dry_run=dry_run,
    )


def _fake(microscope: Microscope) -> FakeCore:
    return cast("FakeCore", microscope.core)


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


@pytest.fixture
def stub() -> StubCondenser:
    return StubCondenser()


@pytest.fixture
def session(
    fake_microscope: Microscope, stub: StubCondenser, run_doc: Path
) -> Iterator[StandSession]:
    """A session over the fake stand with the stub as its condenser."""
    fake_microscope.override(Condenser, stub)
    held = StandSession(fake_microscope, run_doc, entry_points=[])
    try:
        yield held
    finally:
        held.close()


@pytest.fixture
def real(run_doc: Path) -> Iterator[StandSession]:
    """A session over the fake stand with the real State device ``Condenser`` (not a dry run)."""
    microscope = _condensed()
    held = StandSession(microscope, run_doc, entry_points=[])
    try:
        yield held
    finally:
        held.close()
        microscope.close()


@pytest.fixture(autouse=True)
def _live_without_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed frame ends live at once: these tests are about a press, not about live's retries."""
    monkeypatch.setattr(session_module, "LIVE_SNAP_RETRIES", 0)


def _wait_for(predicate: Callable[[], bool], what: str, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        assert time.monotonic() < deadline, f"{what} not seen within {timeout_s} s"
        time.sleep(0.005)


def _pressed(session: StandSession, label: str) -> str:
    """Press and wait for the activity to end; its outcome."""
    session.condenser(label)
    assert session.join(WAIT_S), "the press did not end"
    outcome = session.status().outcome
    assert outcome is not None
    return outcome


# --- the status ------------------------------------------------------------------------------


def test_status_carries_the_condenser_reading_and_none_without_one(
    session: StandSession,
    stub: StubCondenser,
    fake_microscope: Microscope,
    run_doc: Path,
) -> None:
    assert session.status().condenser == "1-OPEN"
    stub.at = "7-N2"
    assert session.status().condenser == "7-N2"
    # An empty position is a label, not an absence (FM-125).
    stub.at = ""
    assert session.status().condenser == ""
    # A stand with no condenser, and a session whose stand is closed: nothing to show.
    plain = FakeCore.demo_like()
    bare = Microscope.from_core(cast("CMMCorePlus", plain), Profile.demo())
    try:
        without = StandSession(bare, run_doc.with_name("bare.json"), entry_points=[])
        try:
            assert without.status().condenser is None
        finally:
            without.close()
    finally:
        bare.close()
    closed = StandSession.closed(
        Profile.demo(), run_doc.with_name("closed.json"), entry_points=[]
    )
    try:
        status = closed.status()
        assert (status.connected, status.condenser) == (False, None)
    finally:
        closed.close()


def test_a_condenser_that_cannot_be_read_gives_no_label_and_a_problem(
    session: StandSession, stub: StubCondenser
) -> None:
    stub.current_fails = True
    status = session.status()
    assert status.condenser is None
    # The facade's own line for a read that failed, kept as text (FM-98).
    assert "condenser: RuntimeError: did not answer" in status.problems


# --- the press ---------------------------------------------------------------------------------


def test_a_press_sends_the_label_and_says_where_the_condenser_is(
    session: StandSession, stub: StubCondenser
) -> None:
    outcome = _pressed(session, "2-Ph1")
    assert stub.selected == ["2-Ph1"]
    # The layer's words as they are, behind the action's name; the 10x's own position is
    # the one set, so there is no clause about the profile's.
    assert outcome == "condenser set: condenser '2-Ph1'"
    assert session.status().condenser == "2-Ph1"


def test_the_condenser_outcome_begins_with_the_activitys_name(
    session: StandSession, stub: StubCondenser
) -> None:
    # The tool's line routes by this prefix (display only): renaming the action or the
    # constant fails here and in the routing's own test.
    assert _pressed(session, "7-N2").startswith(CONDENSER_ACTIVITY + ": ")
    assert CONDENSER_ACTIVITY == "condenser set"


def test_a_press_that_the_stand_did_not_honour_says_so_and_the_reading_stays(
    session: StandSession, stub: StubCondenser
) -> None:
    # A condenser that reads another position than the one asked: the layer says "although".
    stub.select = lambda label: stub.at  # type: ignore[method-assign]
    outcome = _pressed(session, "7-N2")
    assert outcome == (
        "condenser set: condenser '1-OPEN', although '7-N2' was asked; the profile's "
        f"position for objective '{TEN_X}' is '2-Ph1'"
    )
    assert session.status().condenser == "1-OPEN"


def test_a_press_while_another_activity_runs_is_refused_with_its_name(
    session: StandSession, stub: StubCondenser, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    session.snap()
    try:
        assert camera.entered.wait(WAIT_S)
        with pytest.raises(RuntimeError, match=r"^snap is running$"):
            session.condenser("2-Ph1")
    finally:
        camera.release.set()
    assert session.join(WAIT_S)
    assert stub.selected == []


def test_a_press_during_live_runs_between_two_frames_and_live_goes_on(
    session: StandSession, stub: StubCondenser, fake_microscope: Microscope
) -> None:
    fake_microscope.override(Camera, FrameCamera())
    session.live(True)
    try:
        _wait_for(lambda: session.frame() is not None, "a first frame")
        before = session.activities_ended
        session.condenser("2-Ph1")
        _wait_for(
            lambda: session.status().outcome == "condenser set: condenser '2-Ph1'",
            "the press's outcome",
        )
        assert session.is_live
        assert session.status().running == "live"
        # Handed to the live worker: not an activity of its own.
        assert session.activities_ended == before
        assert stub.selected == ["2-Ph1"]
    finally:
        session.live(False)
    assert session.join(WAIT_S)
    outcome = session.status().outcome
    assert outcome is not None
    # Live's own line keeps the last action's outcome (m5 §6.3).
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; condenser set: condenser '2-Ph1'",
        outcome,
    ), outcome


def test_a_press_waiting_at_stop_is_dropped_and_never_sent(
    session: StandSession, stub: StubCondenser, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    session.live(True)
    try:
        assert camera.entered.wait(WAIT_S)
        session.condenser("2-Ph1")
        session.stop()
    finally:
        camera.release.set()
    assert session.join(WAIT_S)
    outcome = session.status().outcome
    assert outcome is not None
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; condenser set was not run", outcome
    ), outcome
    # Never sent: a press that waited behind STOP must not turn a condenser after it.
    assert stub.selected == []


def test_a_second_press_while_one_waits_is_refused(
    session: StandSession, stub: StubCondenser, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    session.live(True)
    try:
        assert camera.entered.wait(WAIT_S)
        session.condenser("2-Ph1")
        with pytest.raises(RuntimeError, match=r"^condenser set is waiting$"):
            session.condenser("7-N2")
    finally:
        camera.release.set()
    try:
        _wait_for(
            lambda: session.status().outcome == "condenser set: condenser '2-Ph1'",
            "the one press's outcome",
        )
    finally:
        session.live(False)
    assert session.join(WAIT_S)
    # One press, not two: a refused click is never queued.
    assert stub.selected == ["2-Ph1"]


def test_an_unknown_label_is_an_outcome_not_a_raise(real: StandSession) -> None:
    outcome = _pressed(real, "nope")
    # The layer's refusal, as one line of text behind the action's name (FM-98).
    assert outcome.startswith(
        "condenser set: ValueError: condenser 'Condenser' has no position 'nope'; "
        "its labels are: "
    ), outcome
    assert "\n" not in outcome
    assert real.status().condenser == "1-OPEN"


def test_a_stand_without_a_condenser_says_it_lacks_one(
    fake_microscope: Microscope, run_doc: Path
) -> None:
    held = StandSession(fake_microscope, run_doc, entry_points=[])
    try:
        threads = threading.active_count()
        held.condenser("2-Ph1")
        status = held.status()
        assert status.outcome == "condenser set: this stand has no Condenser"
        assert status.running is None
        assert threading.active_count() == threads
    finally:
        held.close()


def test_a_closed_stand_says_it_is_not_connected(run_doc: Path) -> None:
    closed = StandSession.closed(Profile.demo(), run_doc, entry_points=[])
    try:
        closed.condenser("2-Ph1")
        assert closed.status().outcome == f"condenser set: {NOT_CONNECTED}"
    finally:
        closed.close()


def test_a_halted_stand_refuses_and_says_so(real: StandSession) -> None:
    microscope = real._stand()
    real.stop()
    assert microscope.state().halted
    _fake(microscope).log.clear()
    outcome = _pressed(real, "2-Ph1")
    assert outcome.startswith("condenser set: MicroscopeHaltedError: "), outcome
    # Nothing was sent to the device, and the reading is where it was.
    assert [line for line in _fake(microscope).log if line.startswith("setState")] == []
    assert microscope.require(Condenser).current() == "1-OPEN"


def test_in_dry_run_nothing_is_sent_and_the_outcome_says_what_it_would_set(
    run_doc: Path,
) -> None:
    microscope = _condensed(dry_run=True)
    held = StandSession(microscope, run_doc, entry_points=[])
    try:
        _fake(microscope).log.clear()
        outcome = _pressed(held, "7-N2")
        sent = list(_fake(microscope).log)
        reading = held.status().condenser
    finally:
        held.close()
        microscope.close()
    assert outcome == (
        "condenser set: [dry-run] would set the condenser to '7-N2'; it is at "
        f"'1-OPEN'; the profile's position for objective '{TEN_X}' is '2-Ph1'"
    )
    assert [line for line in sent if line.startswith("set")] == []
    # The strip keeps the reading: nothing moved.
    assert reading == "1-OPEN"


# --- the choices -------------------------------------------------------------------------------


def test_the_labels_are_the_condensers_and_empty_without_one_or_closed(
    session: StandSession,
    stub: StubCondenser,
    fake_microscope: Microscope,
    run_doc: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert session.condenser_labels() == LABELS
    bare = Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like()), Profile.demo()
    )
    try:
        held = StandSession(bare, run_doc.with_name("bare.json"), entry_points=[])
        try:
            with caplog.at_level(logging.WARNING, logger="smc.ui"):
                assert held.condenser_labels() == ()
            # No condenser is no fault: nothing is read and nothing is logged, or every
            # Connect of every stand but the Ti2-E would write a warning (FM-62).
            assert _failed_reads(caplog) == []
        finally:
            held.close()
    finally:
        bare.close()
    closed = StandSession.closed(
        Profile.demo(), run_doc.with_name("closed.json"), entry_points=[]
    )
    try:
        assert closed.condenser_labels() == ()
    finally:
        closed.close()


def test_the_labels_keep_the_order_the_condenser_gives_them(
    fake_microscope: Microscope, run_doc: Path
) -> None:
    # The select's order is the operator's map of the turret: neither sorted nor reversed
    # (a lexicographic sort would put '10-X' before '2-Ph1'); an empty label is kept.
    given = ("2-Ph1", "10-X", "", "1-OPEN")
    fake_microscope.override(Condenser, StubCondenser(labels=given))
    held = StandSession(fake_microscope, run_doc, entry_points=[])
    try:
        assert held.condenser_labels() == given
    finally:
        held.close()


def test_a_facade_that_answers_none_for_the_capability_is_no_condenser(
    session: StandSession,
    fake_microscope: Microscope,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # ``get`` is the one question: a stand where ``has`` was stubbed to say yes for a
    # capability the list does not name must not draw a row for a condenser it has not.
    fake_microscope.get = lambda capability: None  # type: ignore[method-assign,assignment]
    with caplog.at_level(logging.WARNING, logger="smc.ui"):
        assert session.condenser_labels() == ()
    assert _failed_reads(caplog) == []
    assert session.condenser_for_objective(FORTY_X) is None


def _failed_reads(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The warnings of a failing read of the condenser's positions, as they were written."""
    return [
        r.getMessage()
        for r in caplog.records
        if "condenser: its positions could not be read" in r.getMessage()
    ]


def test_a_failing_read_of_the_labels_logs_once_per_streak(
    session: StandSession, stub: StubCondenser, caplog: pytest.LogCaptureFixture
) -> None:
    def lines() -> list[str]:
        return [
            r.getMessage()
            for r in caplog.records
            if r.name in ("smc.ui", "smc.ui.session")
            and "condenser: its positions could not be read" in r.getMessage()
        ]

    stub.labels_fail = True
    with caplog.at_level(logging.WARNING, logger="smc.ui"):
        for _ in range(3):
            assert session.condenser_labels() == ()
        assert lines() == [
            "condenser: its positions could not be read: RuntimeError: the "
            "condenser did not answer"
        ]
        # A read that succeeds ends the streak: the next failure is news again.
        stub.labels_fail = False
        assert session.condenser_labels() == LABELS
        stub.labels_fail = True
        assert session.condenser_labels() == ()
        assert len(lines()) == 2


def test_a_failing_read_logs_its_message_on_one_line(
    session: StandSession, stub: StubCondenser, caplog: pytest.LogCaptureFixture
) -> None:
    # A vendor error can carry a stack text: a record of several lines breaks every
    # reader of the log that takes one line for one event (FM-98).
    stub.labels_fail = True
    stub.labels_error = "first line\n  second line\r\nthird"
    with caplog.at_level(logging.WARNING, logger="smc.ui"):
        assert session.condenser_labels() == ()
    assert _failed_reads(caplog) == [
        "condenser: its positions could not be read: RuntimeError: "
        "first line second line third"
    ]


def test_a_new_connect_starts_a_new_streak_of_a_failing_read(
    run_doc: Path, caplog: pytest.LogCaptureFixture
) -> None:
    stub = StubCondenser()
    stub.labels_fail = True

    def opener() -> Microscope:
        microscope = Microscope.from_core(
            cast("CMMCorePlus", FakeCore.demo_like()), Profile.demo()
        )
        microscope.override(Condenser, stub)
        return microscope

    held = StandSession(opener(), run_doc, opener=opener, entry_points=[])

    def lines() -> int:
        return len(
            [
                r
                for r in caplog.records
                if "condenser: its positions could not be read" in r.getMessage()
            ]
        )

    try:
        with caplog.at_level(logging.WARNING, logger="smc.ui"):
            assert held.condenser_labels() == ()
            assert held.condenser_labels() == ()
            assert lines() == 1
            # A stand that is let go and opened again has not failed yet: its first
            # failure is news, and a streak that went on would have said nothing.
            held.disconnect()
            assert held.join(WAIT_S)
            assert held.condenser_labels() == ()
            held.connect()
            assert held.join(WAIT_S)
            assert held.connected
            assert held.condenser_labels() == ()
            assert lines() == 2
    finally:
        held.close()


def test_condenser_for_objective_reads_the_profile_only(
    session: StandSession,
    stub: StubCondenser,
    fake_microscope: Microscope,
    run_doc: Path,
) -> None:
    assert session.condenser_for_objective(FORTY_X) == "7-N2"
    assert session.condenser_for_objective(TEN_X) == "2-Ph1"
    # The profile names none for the 20x: the confirmation then says nothing of the condenser.
    assert session.condenser_for_objective(TWENTY_X) is None
    # A halted stand still answers: the answer is the profile's, no device is read.
    session.stop()
    assert fake_microscope.state().halted
    _fake(fake_microscope).log.clear()
    assert session.condenser_for_objective(FORTY_X) == "7-N2"
    assert list(_fake(fake_microscope).log) == []
    # A stub whose answer raises is no position.
    stub.for_objective = lambda objective: 1 / 0  # type: ignore[method-assign,return-value]
    assert session.condenser_for_objective(FORTY_X) is None
    closed = StandSession.closed(
        Profile.demo(), run_doc.with_name("closed.json"), entry_points=[]
    )
    try:
        assert closed.condenser_for_objective(FORTY_X) is None
    finally:
        closed.close()


def test_condenser_for_objective_in_dry_run_names_the_profiles_position_without_a_device_call(
    run_doc: Path,
) -> None:
    microscope = _condensed(dry_run=True)
    held = StandSession(microscope, run_doc, entry_points=[])
    try:
        _fake(microscope).log.clear()
        assert held.condenser_for_objective(FORTY_X) == "7-N2"
        assert held.condenser_for_objective(TWENTY_X) is None
        assert list(_fake(microscope).log) == []
    finally:
        held.close()
        microscope.close()
