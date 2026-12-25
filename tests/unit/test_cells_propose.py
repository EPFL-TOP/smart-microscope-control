"""The cell model beside the field editor: one thread and the latest frame only (m5 §41 D1 to D3, #1075).

Threads meet on events, never on a sleep: a detector held on an event lets a test say what the
proposer does while a call is in flight (FM-44).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest

from smc.inference.detector import Detection
from smc.inference.errors import ModelError
from smc.plugins.cells import propose
from smc.plugins.cells.plugin import CellsParams
from smc.plugins.cells.propose import FrameProposal, FrameProposer
from smc.plugins.errors import PluginRunError
from smc.testing import StubDetector, stub_model

WAIT_S = 10.0
BOX = Detection(1.0, 2.0, 5.0, 6.0, "single", 0.93)


def _frame(key: int, shape: tuple[int, int] = (16, 16)) -> npt.NDArray[np.uint16]:
    return np.full(shape, key, dtype=np.uint16)


def _until(
    proposer: FrameProposer, accept: Callable[[FrameProposal], bool]
) -> FrameProposal:
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        found = proposer.proposal()
        if found is not None and accept(found):
            return found
        time.sleep(0.005)
    raise AssertionError(f"the proposal never came: {proposer.proposal()}")


class _Held(StubDetector):
    """A detector whose call for a key waits for that key's release."""

    def __init__(self, *keys: int, **kwargs: Any) -> None:
        super().__init__(default=[BOX], **kwargs)
        self.entered = {key: threading.Event() for key in keys}
        self.release = {key: threading.Event() for key in keys}

    def detect(self, frame: npt.NDArray[Any]) -> list[Detection]:
        key = int(frame[0, 0])
        if key in self.entered:
            self.entered[key].set()
            assert self.release[key].wait(WAIT_S), f"nobody released frame {key}"
        return super().detect(frame)


def _use(monkeypatch: pytest.MonkeyPatch, detector: StubDetector) -> list[Any]:
    """``resolve_model`` gives ``detector``; the calls it got, as (shape, pixel size)."""
    calls: list[Any] = []

    def resolve(
        params: CellsParams,
        *,
        frame_shape_px: tuple[int, int],
        frame_um_per_px: float,
    ) -> Any:
        calls.append((frame_shape_px, frame_um_per_px))
        return stub_model(detector, name="cell-classes-v2")

    monkeypatch.setattr(propose, "resolve_model", resolve)
    return calls


@pytest.fixture
def make() -> Iterator[Callable[[], FrameProposer]]:
    made: list[FrameProposer] = []

    def build() -> FrameProposer:
        proposer = FrameProposer(CellsParams()).start()
        made.append(proposer)
        return proposer

    yield build
    for proposer in made:
        proposer.close()
        assert proposer.wait_ended(WAIT_S), "a proposer's thread did not end"


def test_put_returns_while_the_model_is_held(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    detector = _Held(1)
    _use(monkeypatch, detector)
    proposer = make()

    proposer.put(7, _frame(1), pixel_size_um=0.25)

    assert detector.entered[1].wait(WAIT_S)
    looking = proposer.proposal()
    assert looking is not None
    assert (looking.number, looking.state) == (7, "looking")
    detector.release[1].set()
    done = _until(proposer, lambda p: p.state == "done")
    assert done.number == 7
    assert done.model == "cell-classes-v2"
    assert done.identity
    assert done.runs_on == "local:cpu"
    assert done.device == "cpu"
    assert done.classes == ("single", "doublet", "debris")
    assert done.cells == (BOX,)
    assert done.seconds >= 0.0
    assert done.after_s >= done.seconds


def test_only_the_latest_frame_waits(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    detector = _Held(1)
    _use(monkeypatch, detector)
    proposer = make()
    proposer.put(1, _frame(1), pixel_size_um=0.25)
    assert detector.entered[1].wait(WAIT_S)

    proposer.put(2, _frame(2), pixel_size_um=0.25)
    proposer.put(3, _frame(3), pixel_size_um=0.25)
    detector.release[1].set()

    assert _until(proposer, lambda p: p.state == "done").number == 3
    assert detector.seen == [1, 3]


def test_a_late_answer_is_dropped(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    detector = _Held(1, 2)
    _use(monkeypatch, detector)
    proposer = make()
    proposer.put(1, _frame(1), pixel_size_um=0.25)
    assert detector.entered[1].wait(WAIT_S)
    proposer.put(2, _frame(2), pixel_size_um=0.25)

    detector.release[1].set()

    # The call for frame 2 began, so frame 1's answer was already handled: it is not shown.
    assert detector.entered[2].wait(WAIT_S)
    now = proposer.proposal()
    assert now is not None
    assert (now.number, now.state) == (2, "looking")
    detector.release[2].set()
    assert _until(proposer, lambda p: p.state == "done").number == 2


def test_the_model_is_resolved_once_and_again_only_for_another_frame(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    calls = _use(monkeypatch, StubDetector(default=[BOX]))
    proposer = make()

    for number, shape, pixel in (
        (1, (16, 16), 0.25),
        (2, (16, 16), 0.25),
        (3, (16, 24), 0.25),
        (4, (16, 24), 0.5),
    ):
        proposer.put(number, _frame(number, shape), pixel_size_um=pixel)
        _until(proposer, lambda p, n=number: (p.number, p.state) == (n, "done"))

    assert calls == [((16, 16), 0.25), ((16, 24), 0.25), ((16, 24), 0.5)]


def test_a_model_that_cannot_be_resolved_ends_it_with_its_reason(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    def refuse(params: CellsParams, **kwargs: Any) -> Any:
        raise PluginRunError("cells", "no model at x; put x.pth there")

    monkeypatch.setattr(propose, "resolve_model", refuse)
    proposer = make()

    proposer.put(1, _frame(1), pixel_size_um=0.25)

    failed = _until(proposer, lambda p: p.state == "failed")
    assert failed.problem == "no model at x; put x.pth there"
    assert proposer.wait_ended(WAIT_S)
    assert proposer.ended
    # The next frame's line says the same, at once, though nothing runs.
    proposer.put(2, _frame(2), pixel_size_um=0.25)
    again = proposer.proposal()
    assert again is not None
    assert (again.number, again.state, again.problem) == (2, "failed", failed.problem)


def test_a_failed_call_is_said_and_the_next_frame_is_tried(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    def fail_the_first(key: int) -> None:
        if key == 1:
            raise ModelError("the server did not answer in 60 s")

    _use(monkeypatch, StubDetector(default=[BOX], on_frame=fail_the_first))
    proposer = make()

    proposer.put(1, _frame(1), pixel_size_um=0.25)
    failed = _until(proposer, lambda p: p.state == "failed")
    assert failed.problem == "the server did not answer in 60 s"
    assert not proposer.ended

    proposer.put(2, _frame(2), pixel_size_um=0.25)
    assert _until(proposer, lambda p: p.state == "done").number == 2


def test_a_label_the_model_has_not_fails_the_frame(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    detector = StubDetector(default=[Detection(1.0, 2.0, 5.0, 6.0, "blob", 0.9)])
    _use(monkeypatch, detector)
    proposer = make()

    proposer.put(1, _frame(1), pixel_size_um=0.25)

    assert "'blob'" in _until(proposer, lambda p: p.state == "failed").problem


def test_the_boxes_of_one_cell_are_suppressed(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    two = [
        Detection(1.0, 1.0, 11.0, 11.0, "single", 0.6),
        Detection(1.0, 1.0, 11.0, 11.0, "doublet", 0.9),
    ]
    _use(monkeypatch, StubDetector(default=two))
    proposer = make()

    proposer.put(1, _frame(1), pixel_size_um=0.25)

    assert _until(proposer, lambda p: p.state == "done").cells == (two[1],)


def test_three_failures_in_a_row_end_it_and_a_success_resets_the_count(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    bad = {1, 2, 4, 5, 6}

    def maybe_fail(key: int) -> None:
        if key in bad:
            raise ModelError(f"call {key} failed")

    detector = StubDetector(default=[BOX], on_frame=maybe_fail)
    _use(monkeypatch, detector)
    proposer = make()

    for number in range(1, 6):
        proposer.put(number, _frame(number), pixel_size_um=0.25)
        _until(proposer, lambda p, n=number: p.number == n and p.state != "looking")
    assert not proposer.ended, "two failures, a success, two failures"
    proposer.put(6, _frame(6), pixel_size_um=0.25)

    ended = _until(proposer, lambda p: p.number == 6 and p.state == "failed")
    assert proposer.wait_ended(WAIT_S)
    assert ended.problem == "3 calls failed in a row, the last: call 6 failed"


def test_a_frame_is_read_only_to_the_detector(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[], FrameProposer]
) -> None:
    seen: list[bool] = []

    class Writes(StubDetector):
        def detect(self, frame: npt.NDArray[Any]) -> list[Detection]:
            seen.append(bool(frame.flags.writeable))
            return super().detect(frame)

    _use(monkeypatch, Writes(default=[BOX]))
    proposer = make()

    proposer.put(1, _frame(1), pixel_size_um=0.25)

    _until(proposer, lambda p: p.state == "done")
    assert seen == [False]


def test_close_does_not_wait_for_a_call_in_flight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    detector = _Held(1)
    _use(monkeypatch, detector)
    proposer = FrameProposer(CellsParams()).start()
    proposer.put(1, _frame(1), pixel_size_um=0.25)
    assert detector.entered[1].wait(WAIT_S)

    proposer.close()

    assert proposer.ended
    assert not proposer.wait_ended(0.05), "the call is still held"
    detector.release[1].set()
    assert proposer.wait_ended(WAIT_S)
    # Its answer is dropped, and nothing is taken after close.
    kept = proposer.proposal()
    assert kept is not None
    assert kept.state == "looking"
    proposer.put(2, _frame(2), pixel_size_um=0.25)
    assert proposer.proposal() == kept
