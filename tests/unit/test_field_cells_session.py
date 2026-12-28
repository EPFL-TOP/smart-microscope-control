"""The session and the cells of the editor's frame: what is written, what is refused, when the model ends (m5 §41, #1075).

On ``FakeCore``'s stand at the editor's choice, with a scripted detector in the place of
``resolve_model``: the frames are the stand's own, and a click names a point of them.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile
from test_field_editor_session import (
    B2,
    WAIT_S,
    _at_the_choice,
    _done,
    _record,
    _route,
    _visit,
    _xy_moves,
    core,
    stand,
)

from smc.hardware import Microscope
from smc.hardware.capabilities import XY, XYStage
from smc.inference.detector import Detection
from smc.inference.errors import ModelError
from smc.plugins.cells import propose
from smc.plugins.cells.plugin import CellsParams
from smc.plugins.cells.store import frame_digest
from smc.plugins.errors import PluginRunError
from smc.run import RunDocument, RunDocumentError, write_stage
from smc.run.files import AtomicWriteError
from smc.testing import FakeCore, StubDetector, stub_model
from smc.ui import session as session_module
from smc.ui.field_cells import (
    CHOSEN_AGAIN,
    FRAME_OFF_FIELD,
    NO_LIVE_CELLS,
    NOT_YET,
    OFF_FRAME,
    FieldCells,
)
from smc.ui.field_editor import FRAME_CHANGED, OFF_FIELD
from smc.ui.session import StandSession

__all__ = ["core", "stand"]  # the fixtures, imported for pytest to find them

#: Not square and not on the diagonal, so that rows and columns exchanged show.
BOXES = [
    Detection(100.0, 120.0, 200.0, 180.0, "single", 0.93),
    Detection(300.0, 320.0, 350.0, 390.0, "doublet", 0.81),
]


class _Detector(StubDetector):
    """The boxes of a test, or what the test says to do instead of answering."""

    def __init__(self) -> None:
        super().__init__(default=BOXES)
        self.fail = ""
        self.hold: threading.Event | None = None

    def detect(self, frame: Any) -> list[Detection]:
        if self.hold is not None:
            assert self.hold.wait(WAIT_S), "nobody released the detector"
        if self.fail:
            raise ModelError(self.fail)
        return super().detect(frame)


@pytest.fixture
def detector(monkeypatch: pytest.MonkeyPatch) -> _Detector:
    found = _Detector()
    monkeypatch.setattr(
        propose,
        "resolve_model",
        lambda params, **kwargs: stub_model(found, name="cell-classes-v2"),
    )
    return found


@pytest.fixture
def session(
    stand: Microscope, tmp_path: Path, detector: _Detector
) -> Iterator[StandSession]:
    held = StandSession(stand, _at_the_choice(tmp_path), entry_points=[])
    held.start_cells()
    try:
        yield held
    finally:
        if detector.hold is not None:
            detector.hold.set()
        held.join(WAIT_S)
        proposer = held._cells_proposer
        held.close()
        if proposer is not None:
            assert proposer.wait_ended(WAIT_S)


def _classes(
    session: StandSession,
    accept: Callable[[FieldCells], bool] = lambda c: c.proposal.state != "looking",
) -> FieldCells:
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        cells = session.field_cells()
        if cells is not None and accept(cells):
            return cells
        time.sleep(0.005)
    raise AssertionError(f"the classes never came: {session.field_cells()}")


def _seen(session: StandSession, name: str) -> int:
    """Visit ``name`` and wait for its classes; the frame's number."""
    _visit(session, name)
    _classes(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.frame_number is not None
    return visit.frame_number


def _checks(tmp_path: Path) -> list[Any]:
    return list(RunDocument.load(tmp_path / "run.json").cells_checks)


def _frames(tmp_path: Path) -> list[Path]:
    return sorted(tmp_path.rglob("*.tif"))


def test_the_first_change_keeps_the_frame_once(
    session: StandSession, tmp_path: Path, detector: _Detector
) -> None:
    number = _seen(session, "B2_r001")
    before = len(_frames(tmp_path))
    assert _checks(tmp_path) == [], "a proposal nobody touched is not written"
    frame = session.frame()
    assert frame is not None
    assert frame.number == number
    visit = session.field_visit()
    assert visit is not None

    assert session.click_cell(150.0, 150.0, frame_number=number) == ""
    assert session.click_cell(150.0, 150.0, frame_number=number) == ""
    assert session.accept_cells(frame_number=number) == ""

    (check,) = _checks(tmp_path)
    assert check.field == "B2_r001"
    assert check.well == "B2"
    assert check.proposal.plugin == "route"
    assert check.pixel_size_um == pytest.approx(frame.pixel_size_um)
    assert check.stage_um == pytest.approx(frame.xy_um)
    assert check.image_shape_px == frame.image.shape
    assert check.model == "cell-classes-v2"
    assert check.identity == stub_model(_Detector()).identity
    assert check.device == detector.device
    assert check.runs_on == f"local:{detector.device}"
    assert check.channel == visit.channel
    assert check.taken_utc == frame.taken_utc
    params = CellsParams.model_validate({})
    assert check.score_threshold == params.score_threshold
    assert check.max_overlap == params.max_overlap
    assert check.classes == ("single", "doublet", "debris")
    assert [c.box_px for c in check.proposed] == [
        (100.0, 120.0, 200.0, 180.0),
        (300.0, 320.0, 350.0, 390.0),
    ]
    assert [c.label for c in check.proposed] == ["single", "doublet"]
    assert [(c.cell, c.to) for c in check.changes] == [(0, "doublet"), (0, "debris")]
    assert check.accepted_utc is not None
    assert len(_frames(tmp_path)) == before + 1, "one file a frame judged"
    assert check.frame.startswith("cells/checked/")
    kept = tifffile.imread(tmp_path / check.frame)
    assert (kept == frame.image).all()
    assert check.frame_sha256 == frame_digest(frame.image)
    shown = session.field_cells()
    assert shown is not None
    assert shown.check == check


def test_a_frame_judged_after_the_list_was_saved_names_the_list_s_proposal(
    session: StandSession, tmp_path: Path
) -> None:
    # *Save* writes fields-edit's record, which provides ``route`` too: the check names
    # the proposal the edits are made on, never the saved list.
    saved = _record("fields-edit", _route(), 5).model_copy(update={"provides": "route"})
    write_stage(tmp_path / "run.json", saved)
    number = _seen(session, "B2_r001")

    assert session.accept_cells(frame_number=number) == ""

    (check,) = _checks(tmp_path)
    assert (check.proposal.plugin, check.proposal.attempt) == ("route", "route-1")


def test_a_change_takes_the_acceptance_back(
    session: StandSession, tmp_path: Path
) -> None:
    # A frame accepted untouched is written; a click off every cell then adds one.
    number = _seen(session, "B2_r001")
    assert session.accept_cells(frame_number=number) == ""
    (first,) = _checks(tmp_path)
    assert first.changes == ()
    assert first.accepted_utc is not None

    assert session.click_cell(50.0, 400.0, frame_number=number) == ""

    (check,) = _checks(tmp_path)
    assert check.accepted_utc is None
    assert check.frame == first.frame
    assert [(c.cell, c.to, c.at_px) for c in check.changes] == [
        (2, "single", (50.0, 400.0))
    ]


def test_each_refusal_writes_and_moves_nothing(
    session: StandSession, tmp_path: Path, core: FakeCore, detector: _Detector
) -> None:
    number = _seen(session, "B2_r001")
    files = _frames(tmp_path)
    moves = len(_xy_moves(core))

    assert session.click_cell(150.0, 150.0, frame_number=number - 1) == FRAME_CHANGED
    assert session.accept_cells(frame_number=number + 1) == FRAME_CHANGED
    assert session.click_cell(-1.0, 150.0, frame_number=number) == OFF_FRAME
    assert session.click_cell(150.0, 512.5, frame_number=number) == OFF_FRAME

    session.live(True)
    assert session.click_cell(150.0, 150.0, frame_number=number) == NO_LIVE_CELLS
    assert session.accept_cells(frame_number=number) == NO_LIVE_CELLS
    session.live(False)
    _done(session)

    # A field's activity going, held at its frame.
    frame = session.frame()
    assert frame is not None
    release = threading.Event()
    black = np.zeros(frame.image.shape, frame.image.dtype)

    def held(x_um: float, y_um: float, z_um: float) -> Any:
        assert release.wait(WAIT_S), "nobody released the camera"
        return black

    core.frame_source = held
    session.visit_field("B2_r000")
    said = session.click_cell(150.0, 150.0, frame_number=number)
    release.set()
    _done(session)
    assert said == "field is running: judge the cells when it ends"

    assert _checks(tmp_path) == []
    assert _frames(tmp_path) == files
    assert len(_xy_moves(core)) == moves + 1


def test_the_refusals_before_the_classes_are_there(
    session: StandSession, tmp_path: Path, core: FakeCore, detector: _Detector
) -> None:
    detector.hold = threading.Event()
    _visit(session, "B2_r001")
    visit = session.field_visit()
    assert visit is not None
    assert visit.frame_number is not None

    assert session.click_cell(150.0, 150.0, frame_number=visit.frame_number) == NOT_YET
    assert session.accept_cells(frame_number=visit.frame_number) == NOT_YET
    detector.hold.set()
    _classes(session)
    detector.fail = "no model server answered"
    session.retake_field()
    _done(session)
    _classes(session, lambda c: c.proposal.state == "failed")
    visit = session.field_visit()
    assert visit is not None
    assert visit.frame_number is not None

    refused = session.accept_cells(frame_number=visit.frame_number)

    assert refused == "No classes: no model server answered"
    assert _checks(tmp_path) == []


def test_a_point_off_every_field_is_not_judged(
    session: StandSession, tmp_path: Path
) -> None:
    session.visit_point("B2", B2[0] - 150.0, B2[1] + 40.0)
    _done(session)
    _classes(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.name is None, visit
    assert visit.frame_number is not None

    assert session.accept_cells(frame_number=visit.frame_number) == OFF_FIELD
    assert _checks(tmp_path) == []


@pytest.mark.parametrize(
    ("name", "error", "words"),
    [
        (
            "write_cells_check",
            RunDocumentError(Path("run.json"), "the document is not ours"),
            "the cells were not written: the document is not ours",
        ),
        (
            "write_atomically",
            AtomicWriteError(OSError(28, "No space left on device")),
            "the frame was not kept: ",
        ),
    ],
)
def test_a_document_that_cannot_be_written_leaves_no_file(
    session: StandSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    error: Exception,
    words: str,
) -> None:
    number = _seen(session, "B2_r001")
    files = _frames(tmp_path)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(session_module, name, refuse)

    said = session.click_cell(150.0, 150.0, frame_number=number)

    assert said.startswith(words), said
    assert _frames(tmp_path) == files
    shown = session.field_cells()
    assert shown is not None
    assert shown.check is None, "a change not written is not shown"


def _refused_rename(
    monkeypatch: pytest.MonkeyPatch, refuses: Callable[[Path], bool]
) -> None:
    """``os.replace`` onto a target ``refuses`` says, refused as a locked file is on Windows."""
    real = os.replace

    def replace(source: Any, target: Any) -> None:
        if refuses(Path(target)):
            raise PermissionError(13, "Access is denied")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)


def test_a_frame_that_could_not_be_renamed_leaves_nothing_behind(
    session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    number = _seen(session, "B2_r001")
    _refused_rename(monkeypatch, lambda target: target.suffix == ".tif")

    for _ in range(2):  # each retry has its own name, and none stays
        said = session.click_cell(150.0, 150.0, frame_number=number)
        assert said.startswith("the frame was not kept: Access is denied"), said
        assert "smc-tmp" not in said

    assert list((tmp_path / "cells" / "checked").iterdir()) == []
    assert _checks(tmp_path) == []


def test_a_document_kept_aside_keeps_the_frame_it_names(
    session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    number = _seen(session, "B2_r001")
    _refused_rename(monkeypatch, lambda target: target.name == "run.json")

    said = session.click_cell(150.0, 150.0, frame_number=number)

    assert said.startswith("the cells were not written: run.json could not"), said
    assert "click again" in said
    (copy,) = tmp_path.glob("*.smc-tmp")
    (entry,) = json.loads(copy.read_text(encoding="utf-8"))["cells_checks"]
    assert (tmp_path / entry["frame"]).is_file()
    assert _checks(tmp_path) == []


def test_choose_again_keeps_the_checks(
    session: StandSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # And a field seen again says it was checked before, on another frame.
    number = _seen(session, "B2_r001")
    assert session.accept_cells(frame_number=number) == ""
    checks = _checks(tmp_path)
    monkeypatch.setattr(session, "run", lambda name, pairs, *, page=None: None)

    session.choose_again(400.0, drop_edits=True)

    assert _checks(tmp_path) == checks
    _seen(session, "B2_r002")
    other = session.field_cells()
    assert other is not None
    assert not other.before
    assert other.check is None
    _seen(session, "B2_r001")
    again = session.field_cells()
    assert again is not None
    assert again.before
    assert again.check is None


def test_a_live_frame_is_not_given_to_the_model(
    session: StandSession, detector: _Detector
) -> None:
    number = _seen(session, "B2_r001")
    calls = len(detector.seen)

    session.live(True)
    deadline = time.monotonic() + WAIT_S
    while (frame := session.frame()) is None or frame.number <= number + 1:
        assert time.monotonic() < deadline, "Live took no frame"
        time.sleep(0.01)
    session.live(False)
    _done(session)

    assert len(detector.seen) == calls
    shown = session.field_cells()
    assert shown is not None
    assert shown.proposal.number == number


def test_the_proposer_ends_at_disconnect_at_a_new_plate_and_at_close(
    stand: Microscope, tmp_path: Path, detector: _Detector
) -> None:
    held = StandSession(stand, _at_the_choice(tmp_path), entry_points=[])
    try:
        held.start_cells()
        first = held._cells_proposer
        assert first is not None
        assert not first.ended
        held.start_cells()
        assert held._cells_proposer is first, "one is enough"

        held.new_run(tmp_path / "next" / "run.json")
        assert first.ended
        assert held._cells_proposer is None
        assert first.wait_ended(WAIT_S)

        held.start_cells()
        second = held._cells_proposer
        assert second is not None
        held.disconnect()
        _done(held)
        assert second.ended
        assert held._cells_proposer is None

        held.start_cells()
        third = held._cells_proposer
        assert third is not None
    finally:
        held.close()
    assert third.ended
    assert third.wait_ended(WAIT_S)
    held.start_cells()
    assert held._cells_proposer is None, "a closed page starts nothing"


def test_a_field_after_the_model_was_let_go_gets_it_again(
    session: StandSession,
) -> None:
    # A Disconnect closes it and leaves the editor open: the next field gets classes.
    _seen(session, "B2_r001")
    first = session._cells_proposer
    session._close_cells()  # what a Disconnect does

    _seen(session, "B2_r002")

    assert session._cells_proposer is not None
    assert session._cells_proposer is not first


def test_a_session_the_walk_never_asked_loads_no_model(
    stand: Microscope, tmp_path: Path, detector: _Detector
) -> None:
    held = StandSession(stand, _at_the_choice(tmp_path), entry_points=[])
    try:
        _visit(held, "B2_r001")
        assert held._cells_proposer is None
    finally:
        held.close()


def test_close_stops_before_it_waits_for_the_lock(session: StandSession) -> None:
    # A slow write of the run document holds ``_lock``: the stop goes out all the same (FM-70).
    session.live(True)
    current = session._current_run
    assert current is not None
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with session._lock:
            held.set()
            release.wait(WAIT_S)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert held.wait(WAIT_S)
    closing = threading.Thread(target=session.close, daemon=True)
    closing.start()
    stopped = current[1].wait(5.0)
    release.set()
    closing.join(WAIT_S)
    holder.join(WAIT_S)

    assert stopped, "close() waited for the lock before the stop"
    assert not closing.is_alive()


def test_a_model_that_cannot_be_resolved_is_said_of_every_field(
    session: StandSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(params: Any, **kwargs: Any) -> Any:
        raise PluginRunError("cells", "no weights; put them in the models folder")

    monkeypatch.setattr(propose, "resolve_model", refuse)

    for name in ("B2_r001", "B2_r002"):
        _seen(session, name)
        cells = session.field_cells()
        assert cells is not None
        assert cells.proposal.problem == "no weights; put them in the models folder"

    ended = session._cells_proposer
    session.start_cells()
    assert session._cells_proposer is not ended, "the walk starts it again"


# --- a frame that is not the field's, or of a list chosen again (m5 §43 D1, D2) -----------------


def _retake(session: StandSession) -> int:
    """``T``: the frame taken where the stage is, with its classes; the frame's number."""
    session.retake_field()
    _done(session)
    _classes(session)
    visit = session.field_visit()
    assert visit is not None
    assert visit.name is not None
    assert visit.frame_number is not None
    return visit.frame_number


def _choose_again(tmp_path: Path, attempt: str) -> None:
    """A new ``route`` record, as *Choose again* on another tab or a run from the bench writes."""
    record = _record("route", _route(), 6).model_copy(update={"attempt": attempt})
    write_stage(tmp_path / "run.json", record)


def test_a_frame_taken_away_from_its_field_is_not_judged(
    session: StandSession, stand: Microscope, tmp_path: Path
) -> None:
    _seen(session, "B2_r001")
    files = _frames(tmp_path)
    # The stand's joystick: T then takes the frame where the stage is and keeps the name.
    stand.require(XYStage).move_by_um(50.0, 0.0)
    number = _retake(session)
    refused = FRAME_OFF_FIELD.format(name="B2_r001")

    assert session.click_cell(150.0, 150.0, frame_number=number) == refused
    assert session.accept_cells(frame_number=number) == refused
    assert _checks(tmp_path) == []
    assert _frames(tmp_path) == files

    number = _seen(session, "B2_r001")
    assert session.accept_cells(frame_number=number) == ""


def test_a_frame_taken_at_its_field_is_judged(
    session: StandSession, stand: Microscope
) -> None:
    _seen(session, "B2_r001")
    stand.require(XYStage).move_by_um(0.5, 0.0)
    assert session.accept_cells(frame_number=_retake(session)) == ""

    session.add_field_here()
    _done(session)
    _classes(session)
    added = session.field_visit()
    assert added is not None
    assert added.name == "B2_a001"
    assert added.frame_number is not None
    assert session.accept_cells(frame_number=added.frame_number) == ""


def test_a_frame_of_a_visit_that_stopped_short_is_not_judged(
    session: StandSession,
    stand: Microscope,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    xy = stand.require(XYStage)
    real = xy.move_to_um

    def short(x_um: float, y_um: float) -> XY:
        landed = real(x_um, y_um)
        return XY(landed.x_um - 3.0, landed.y_um)

    monkeypatch.setattr(xy, "move_to_um", short)
    session.visit_field("B2_r001")
    _done(session)
    _classes(session)
    visit = session.field_visit()
    assert visit is not None
    assert "no edit was written" in visit.problem
    assert visit.frame_number is not None, "the frame is taken"

    refused = session.accept_cells(frame_number=visit.frame_number)

    assert refused == FRAME_OFF_FIELD.format(name="B2_r001")
    assert _checks(tmp_path) == []


def test_a_frame_of_a_list_chosen_again_is_not_judged(
    session: StandSession, tmp_path: Path
) -> None:
    number = _seen(session, "B2_r001")
    files = _frames(tmp_path)
    _choose_again(tmp_path, "route-2")

    assert session.accept_cells(frame_number=number) == CHOSEN_AGAIN
    assert _checks(tmp_path) == []
    assert _frames(tmp_path) == files, "the frame written for the refusal is removed"

    number = _seen(session, "B2_r001")
    assert session.accept_cells(frame_number=number) == ""
    (check,) = _checks(tmp_path)
    assert check.proposal.attempt == "route-2"


def test_a_frame_taken_again_after_the_list_was_chosen_again_is_not_judged(
    session: StandSession, tmp_path: Path
) -> None:
    _seen(session, "B2_r001")
    _choose_again(tmp_path, "route-2")

    # T takes the old visit's field where the stage stands: still the old list's field.
    number = _retake(session)

    assert session.accept_cells(frame_number=number) == CHOSEN_AGAIN
    assert session.click_cell(150.0, 150.0, frame_number=number) == CHOSEN_AGAIN
    assert _checks(tmp_path) == []


def test_a_frame_judged_before_the_list_was_chosen_again_keeps_its_proposal(
    session: StandSession, tmp_path: Path
) -> None:
    number = _seen(session, "B2_r001")
    assert session.accept_cells(frame_number=number) == ""
    _choose_again(tmp_path, "route-2")

    assert session.click_cell(150.0, 150.0, frame_number=number) == ""

    (check,) = _checks(tmp_path)
    assert check.proposal.attempt == "route-1"
    assert check.changes
