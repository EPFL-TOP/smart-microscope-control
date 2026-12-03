"""The cells counted as the scan goes, from the Scan screen, on the demo-sample stand (m5 §27, #716).

The stand is ``demo-sample`` served without a dry run (a dry-run scan takes no frame), its demo
stage's ``Velocity`` raised. A module fixture registers the plate from the sample's references and
lays out B2's fields through the page; each test copies that run document into its own folder,
opens its own stand, builds a view, and drives the Scan screen as a session does: a click is
``button.clicks += 1``, ticks between joins, and the redraw the end of a run asks for (FM-161).

The model is the profile's blob detector (the demo plate's spots), or a wrapper of it put in
place of ``plugin_mod.blob_model`` where a test needs a call that counts, waits or fails: the
worker and the ``cells`` stage resolve the model through that one name, as
``tests/test_cells_live_demo.py`` does. What a test expects is what the same stage computes
with no store (the folder's ``cells/live`` removed), or the design's words written out (FM-45).
Every wait is bounded (FM-44); a detector held on an event is released in ``finally``.
"""

from __future__ import annotations

import dataclasses
import os
import re
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy.typing as npt
import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # noqa: F401  (CI must fail, not skip, when the extra is missing)
else:
    pytest.importorskip("panel")

import smc.ui.controller as controller_module
from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.inference.blobs import BlobDetector
from smc.inference.detector import Detection
from smc.inference.models import ResolvedModel
from smc.inference.served import ServedError
from smc.plugins.cells import plugin as plugin_mod
from smc.plugins.cells.store import LIVE_FOLDER
from smc.plugins.slots import CellsResult, ScanPlanResult, load_cells
from smc.run import RunDocument, StageStatus
from smc.ui.controller import PlatePage
from smc.ui.guide import COUNT_CELLS_DRY, tool_title
from smc.ui.plate_page import PlatePageView

pytestmark = [
    pytest.mark.demo,
    # A failure a handler swallowed fails the test that did not expect it (#277).
    pytest.mark.usefixtures("handler_failures"),
]

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
#: A bound on each wait, never a timing (FM-44): a scan of B2 takes seconds here.
BOUND_S = 120.0
#: How long a held detector waits for its release at most: past every wait of a test.
HELD_S = 60.0
COUNT_THE_CELLS = tool_title("cells")
#: The fields of the result a counting scan and a store-less ``cells`` must share (the cells file
#: is compared on its own): all but ``file``, the lines and the times.
SAME_FIELDS = (
    "model",
    "model_identity",
    "model_runs_on",
    "classes",
    "device",
    "score_threshold",
    "merge_radius_um",
    "frames",
    "counts",
    "merged",
)


def _click(button: Any) -> None:
    button.clicks += 1


@pytest.fixture(scope="module")
def run_json(mm_available: bool, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The plate registered from the sample's references and B2's fields laid out, through the page."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    folder = tmp_path_factory.mktemp("page-live-cells")
    run_doc = folder / "run.json"
    stand = Microscope.open(Profile.load(DEMO_SAMPLE))
    stand.core.setProperty("XY", "Velocity", "100000")
    page = PlatePage(stand, run_doc)
    try:
        registration = page.view().next_step
        assert registration is not None
        assert registration.plugin == "plate-registration"
        page.run("plate-registration", list(registration.params))
        assert page.join(BOUND_S)
        page.select_text("B2")
        page.run("scan-plan", [*page.page_params("scan-plan"), "coverage=0.25"])
        assert page.join(BOUND_S)
        stages = RunDocument.load(run_doc).stages
        assert stages["scan-plan"].status is StageStatus.done, stages["scan-plan"].error
    finally:
        page.close()
        stand.close()
    return run_doc


@dataclass
class Rig:
    """One test's page, its view, its stand and its run document."""

    page: PlatePage
    view: PlatePageView
    stand: Microscope
    run_doc: Path

    @property
    def folder(self) -> Path:
        return self.run_doc.parent

    @property
    def fields(self) -> int:
        record = RunDocument.load(self.run_doc).stages["scan-plan"]
        assert record.result is not None
        return len(ScanPlanResult.model_validate(record.result).fields)

    def finish(self) -> None:
        """Let the activity end as a session would: ticks, then the redraw the end of a run asks for."""
        started = time.monotonic()
        while not self.page.join(0.01):
            self.view.tick()
            assert time.monotonic() - started < BOUND_S, "the activity did not end"
        self.view.tick()
        self.view.refresh()

    def start_the_scan(self) -> None:
        self.view.show_step("scan")
        self.view.refresh()
        self.view.tick()
        _click(self.view.scan_button)

    def scan(self) -> str:
        """*Start the scan*, to its end; the outcome the strip says."""
        self.start_the_scan()
        self.finish()
        return self.outcome()

    def outcome(self) -> str:
        outcome = self.page.status().outcome
        assert outcome is not None
        return outcome

    def wait_for(self, what: Callable[[], bool], why: str) -> None:
        """Tick until ``what()`` holds: a bounded count of polls (FM-44)."""
        for _ in range(int(BOUND_S / 0.01)):
            self.view.tick()
            if what():
                return
            threading.Event().wait(0.01)
        raise AssertionError(why)

    def stages(self) -> dict[str, Any]:
        return dict(RunDocument.load(self.run_doc).stages)

    def cells_pairs(self) -> list[str]:
        return [*self.page.page_params("cells"), *self.view._typed("cells")]

    def run_cells(self) -> CellsResult:
        """``cells`` from the Results screen's pairs, to its end; its result."""
        self.page.run("cells", self.cells_pairs())
        self.finish()
        outcome = self.outcome()
        assert outcome.startswith(f"{COUNT_THE_CELLS} done in "), outcome
        return _result(self.stages()["cells"])


@pytest.fixture
def make_rig(run_json: Path, tmp_path: Path) -> Iterator[Callable[..., Rig]]:
    """A stand, a page and a view over a copy of ``run.json``; what it opened is closed afterwards."""
    opened: list[tuple[PlatePage, Microscope]] = []

    def make(*, dry_run: bool = False) -> Rig:
        run_doc = tmp_path / "run.json"
        shutil.copy(run_json, run_doc)
        stand = Microscope.open(Profile.load(DEMO_SAMPLE), dry_run=dry_run)
        stand.core.setProperty("XY", "Velocity", "100000")
        page = PlatePage(stand, run_doc)
        opened.append((page, stand))
        view = PlatePageView(page)
        view.show_step("scan")
        view.refresh()
        view.tick()
        return Rig(page, view, stand, run_doc)

    try:
        yield make
    finally:
        for page, stand in opened:
            page.close()
            stand.close()


class _Detector:
    """The blob detector behind a counter, which may wait on its calls or fail its first ones.

    A wrapper and not a mock: the detections are ``BlobDetector``'s own. ``gate`` makes every
    call wait on an event (bounded, ``HELD_S``); ``entered`` is set at the first call;
    ``unreachable`` is how many first calls raise ``ServedError("unreachable", ...)``.
    """

    def __init__(
        self,
        *,
        gate: threading.Event | None = None,
        unreachable: int = 0,
    ) -> None:
        self._inner = BlobDetector()
        self.classes = self._inner.classes
        self.device = self._inner.device
        self.calls = 0
        self.gate = gate
        self.entered = threading.Event()
        self.unreachable = unreachable
        self._lock = threading.Lock()

    def detect(self, frame: npt.NDArray[Any]) -> list[Detection]:
        with self._lock:
            self.calls += 1
            call = self.calls
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(HELD_S)
        if call <= self.unreachable:
            raise ServedError("unreachable", "the model server did not answer")
        return self._inner.detect(frame)


def _install(monkeypatch: pytest.MonkeyPatch, detector: _Detector) -> None:
    """Make ``blob_model`` the wrapper, for the worker and for the stage: one name, one identity."""
    real = plugin_mod.blob_model

    def wrapped() -> ResolvedModel:
        return dataclasses.replace(real(), detector=detector)

    monkeypatch.setattr(plugin_mod, "blob_model", wrapped)


def _result(record: Any) -> CellsResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return CellsResult.model_validate(record.result)


def _detected_while_scanning(rig: Rig) -> list[str]:
    """Tick through the scan's step; every Scan screen's counts line read while the scan ran."""
    seen: list[str] = []
    started = time.monotonic()
    while not rig.page.join(0.01):
        rig.view.tick()
        if rig.page.status().running == "scan" and rig.view.live_cells_text.visible:
            seen.append(rig.view.live_cells_text.object)
        assert time.monotonic() - started < BOUND_S, "the activity did not end"
    rig.view.tick()
    rig.view.refresh()
    return seen


# --- the same cells as a scan followed by cells -----------------------------------------


def test_a_counting_scan_ends_with_the_cells_of_a_scan_followed_by_cells(
    make_rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    detector = _Detector()
    _install(monkeypatch, detector)
    rig = make_rig()
    fields = rig.fields
    assert rig.view.count_cells_check.value is True

    outcome = rig.scan()

    # One activity: the scan, then `cells` with the same pairs (D3, D4).
    assert re.fullmatch(
        rf"Scan done in \d+\.\d s.*; {COUNT_THE_CELLS} done in \d+\.\d s.*", outcome
    ), outcome
    assert detector.calls == fields  # the worker detected every frame, once
    first = _result(rig.stages()["cells"])
    assert detector.calls == fields  # and the stage called the detector for none
    assert any(
        line.startswith(f"{fields} of {fields} frames were detected during the scan")
        and line.endswith("this stage detected none")
        for line in first.assumed
    ), first.assumed
    cells = load_cells(rig.folder, first)
    assert cells  # the demo plate has spots: an empty comparison proves nothing

    shutil.rmtree(rig.folder / LIVE_FOLDER)
    again = rig.run_cells()

    assert (
        detector.calls == 2 * fields
    )  # without the store the stage detects every frame
    assert {k: getattr(first, k) for k in SAME_FIELDS} == {
        k: getattr(again, k) for k in SAME_FIELDS
    }
    assert first.file != again.file
    assert [c.model_dump() for c in cells] == [
        c.model_dump() for c in load_cells(rig.folder, again)
    ]


def test_the_page_says_detected_frames_while_the_scan_runs(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig()
    rig.start_the_scan()
    seen = _detected_while_scanning(rig)
    # At least one line said detected frames while the scan's stage was still going.
    assert any(
        re.match(r"Cells as the scan goes: [1-9]\d* of \d+ frames detected", line)
        for line in seen
    ), seen
    assert rig.outcome().startswith("Scan done in "), rig.outcome()
    # After the activity the worker is kept: its finished counts stay under the scan (D5).
    live = rig.page.status().live
    assert live is not None
    assert live.snapshot.state == "finished"
    assert live.scanning is False
    assert rig.view.live_cells_text.object.startswith(
        f"Cells as the scan goes: {rig.fields} of {rig.fields} frames detected"
    )


# --- STOP, during the scan and during the finish ------------------------------------------


def test_stop_during_the_scan_leaves_the_record_of_today_and_names_the_misses(
    make_rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()
    detector = _Detector(gate=gate)
    _install(monkeypatch, detector)
    rig = make_rig()
    try:
        rig.start_the_scan()
        assert detector.entered.wait(BOUND_S)  # the worker is held in its first call

        def scanning_at_three() -> bool:
            status = rig.page.status()
            progress = status.progress
            return (
                status.running == "scan"
                and progress is not None
                and progress.plugin == "scan"
                and progress.done >= 3
            )

        rig.wait_for(scanning_at_three, "the scan ended before STOP could land")
        rig.view.on_stop()
        rig.finish()
    finally:
        gate.set()

    # The scan's record is what STOP leaves today, and the Scan screen says a stop.
    stages = rig.stages()
    assert stages["scan"].status in (StageStatus.stopped, StageStatus.failed)
    end = rig.page.view().scan_end
    assert end is not None
    assert end.kind == "stopped"
    assert rig.view.scan_end_text.object.startswith("Stopped by STOP")
    assert "cells" not in stages  # `cells` ran only after a scan that ended done
    # The misses are named, STOP's reason in their text.
    live = rig.page.status().live
    assert live is not None
    snapshot = live.snapshot
    assert snapshot.state == "finished"
    assert {m.kind for m in snapshot.missed} == {"unfinished"}
    assert all(m.message.endswith(": stopped") for m in snapshot.missed)
    assert "Missed " in rig.view.live_cells_text.object
    assert "not reached when the scan ended" in rig.view.live_cells_text.object

    # The scan is continued without counting, and `cells` afterwards reads the store and
    # detects the rest.
    rig.page.resume()
    rig.view.count_cells_check.value = False
    rig.view.on_scan_continue()
    rig.finish()
    assert rig.outcome().startswith("Scan done in "), rig.outcome()
    result = rig.run_cells()
    assert result.frames == rig.fields


def test_stop_during_the_finish_leaves_the_scan_done_and_cells_to_run_afterwards(
    make_rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()
    detector = _Detector(gate=gate)
    _install(monkeypatch, detector)
    rig = make_rig()
    try:
        rig.start_the_scan()
        # The scan's step ends and the activity is the counting's: the finish waits for the
        # frames the held detector has not reached (LIVE_FINISH_TIMEOUT_S, 120 s).
        rig.wait_for(
            lambda: rig.page.status().running == "cells",
            "the finish did not start",
        )
        assert rig.page.status().live is not None
        rig.view.on_stop()
        rig.finish()
    finally:
        gate.set()

    stages = rig.stages()
    assert stages["scan"].status is StageStatus.done
    assert "cells" not in stages
    assert rig.outcome().startswith("Scan done in "), rig.outcome()
    assert rig.outcome().endswith(
        "; the cells were not counted to the end (STOP): run Count the cells on the "
        "Results screen"
    ), rig.outcome()
    # A STOP of the counting is not a scan stopped: no end line on the Scan screen.
    assert rig.page.view().scan_end is None
    assert rig.view.scan_end_text.visible is False
    live = rig.page.status().live
    assert live is not None
    assert {m.kind for m in live.snapshot.missed} == {"unfinished"}
    assert all(m.message.endswith(": stopped") for m in live.snapshot.missed)

    rig.page.resume()
    result = rig.run_cells()
    assert result.frames == rig.fields


def test_a_served_model_that_does_not_answer_leaves_the_scan_done_and_says_why(
    make_rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    detector = _Detector(unreachable=3)
    _install(monkeypatch, detector)
    rig = make_rig()

    outcome = rig.scan()

    assert outcome.startswith("Scan done in "), outcome
    assert rig.stages()["scan"].status is StageStatus.done
    live = rig.page.status().live
    assert live is not None
    kinds = {m.kind for m in live.snapshot.missed}
    assert "unreachable" in kinds
    text = rig.view.live_cells_text.object
    # The page says the detection stopped, and why (#716's third criterion).
    assert "the detection stopped after 3 failures in a row" in text, text
    assert "the model server did not answer" in text
    # `cells` ran after it, and detected what the worker missed with the model that answers now.
    assert f"; {COUNT_THE_CELLS} done in " in outcome
    result = _result(rig.stages()["cells"])
    assert result.frames == rig.fields


# --- what counts nothing ----------------------------------------------------------------


def test_a_dry_run_page_counts_nothing(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig(dry_run=True)
    assert rig.view.count_cells_check.disabled is True
    assert rig.view.count_cells_check.value is False
    assert rig.view.count_cells_note.object == COUNT_CELLS_DRY
    outcome = rig.scan()
    assert outcome.startswith("Scan done in "), outcome
    assert not (rig.folder / LIVE_FOLDER).exists()
    # The controller's own refusal to count, when a caller asks anyway (D1).
    rig.page.run("scan", rig.page.page_params("scan"), count_cells=["detector=blobs"])
    rig.finish()
    status = rig.page.status()
    assert status.live is None
    assert status.live_off == COUNT_CELLS_DRY
    assert rig.view.live_cells_text.object == COUNT_CELLS_DRY
    assert not (rig.folder / LIVE_FOLDER).exists()
    assert "cells" not in rig.stages()


def test_cells_settings_that_do_not_parse_scan_without_counting(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig()
    rig.view.tool_fields["cells"]["score_threshold"].value = "2.5"
    outcome = rig.scan()
    assert re.fullmatch(r"Scan done in \d+\.\d s.*", outcome), outcome
    assert COUNT_THE_CELLS not in outcome
    status = rig.page.status()
    assert status.live is None
    assert status.live_off.startswith(
        "Cells are not counted as the scan goes: the cells settings do not parse ("
    ), status.live_off
    assert "score_threshold" in status.live_off
    assert rig.view.live_cells_text.object == status.live_off
    assert not (rig.folder / LIVE_FOLDER).exists()
    assert "cells" not in rig.stages()


# --- the map, and Refresh ------------------------------------------------------------------


def test_the_map_gets_the_workers_cells_then_the_files(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig()
    rig.start_the_scan()
    during: list[int] = []
    started = time.monotonic()
    while not rig.page.join(0.01):
        rig.view.tick()
        if rig.page.status().running == "scan":
            during.append(len(rig.view.plate_map.cells_source.data["x"]))
        assert time.monotonic() - started < BOUND_S, "the activity did not end"
    # The worker's cells were streamed onto the map while the scan's step went.
    assert max(during, default=0) > 0, during
    rig.view.tick()
    rig.view.refresh()
    # After `cells`, the redraw takes the cells file's merged cells, one dot each.
    result = _result(rig.stages()["cells"])
    merged = load_cells(rig.folder, result)
    data = rig.view.plate_map.cells_source.data
    assert list(zip(data["x"], data["y"], strict=True)) == [
        (cell.x_um, cell.y_um) for cell in merged
    ]
    # The file's cells are merged across fields: never more than the worker found.
    live = rig.page.status().live
    assert live is not None
    assert len(merged) <= live.snapshot.cells
    # A tick after it does not stream the worker's cells over the file's.
    rig.view.tick()
    assert len(rig.view.plate_map.cells_source.data["x"]) == len(merged)


def test_the_cells_file_is_read_once_for_every_session(
    make_rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = make_rig()
    rig.scan()
    reads: list[str] = []
    real = controller_module.load_cells

    def counted(run_dir: Path, result: CellsResult) -> Any:
        reads.append(result.file)
        return real(run_dir, result)

    monkeypatch.setattr(controller_module, "load_cells", counted)
    # A second session's view and more redraws of the first: the file is not read again (D7,
    # FM-151), and no tick reads it (FM-145).
    other = PlatePageView(rig.page)
    other.refresh()
    other.tick()
    rig.view.refresh()
    rig.view.tick()
    assert reads == []
    assert len(other.plate_map.cells_source.data["x"]) == len(
        rig.view.plate_map.cells_source.data["x"]
    )
    # A new `cells` record is read once, whoever redraws first.
    rig.run_cells()
    other.refresh()
    rig.view.refresh()
    assert len(reads) == 1


def test_refresh_drops_the_counts(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig()
    rig.scan()
    assert rig.page.status().live is not None
    assert rig.view.live_cells_text.visible is True
    _click(rig.view.refresh_button)
    status = rig.page.status()
    assert status.live is None
    assert status.live_off == ""
    assert rig.view.live_cells_text.visible is False
    # The finish's bound is the controller's, read at the call (D3).
    assert controller_module.LIVE_FINISH_TIMEOUT_S == 120.0
