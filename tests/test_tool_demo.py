"""The operator's tool walked from the closed stand to the NIS list on the demo-sample stand (m5 §30, #782).

``tests/test_recipe_demo.py`` is the recipe's walk with the controller's own calls; this is the
same recipe with the tool's page in front of it: the operator's four presses of the one button
(the plate, the focus map, the focus at the scan objective, the choice of the fields), the wells
tapped on the map, the lock pressed on the focus screen, and what each screen draws
between them. What it asserts that no unit test can is that the screen does not flicker while the
worker runs (the worker's activity is named for each action, not for the recipe: ``going`` is
inferred from the timeline, ``smc.ui.tool``), and that the list for NIS is offered as a link at the
end. The stand is ``demo-sample`` with the demo stage's ``Velocity`` raised, as the recipe's walk
has it; the kept calibrations are measured first (a measurement that succeeds is kept, m3 §30.5).
After the map and the focus at the scan objective (version 9, m5 §30.14), the recipe reads the
objects and chooses the fields with the collaborator's algorithms (m5 §30.12): stand-ins run
under their names here (``recipe_stand_ins``), and
``tests/test_recipe_ten_x_end_demo.py`` runs the algorithms themselves.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from recipe_stand_ins import StandInDetector, put_the_stand_ins

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.data.draw import Canvas
from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.api import Progress
from smc.plugins.kept import kept_path, stand_data_root
from smc.plugins.scan import plugin as scan_plugin
from smc.recipes.plate_to_nis import (
    ASK_FOCUS_MAP,
    ASK_FOCUS_SCAN,
    ASK_PLATE_ON,
    CONFIRM_PLANE,
    NO_WELLS,
    NO_Z,
)
from smc.run import RecipeEvent, RunDocument, StageStatus
from smc.ui.controller import PlatePage
from smc.ui.guide import RECIPE_DRY_RUN_END, SCAN_HALTED
from smc.ui.plate_drawing import MapFlips
from smc.ui.plate_page import plate_drawing
from smc.ui.session import StandSession
from smc.ui.tool import (
    LABEL_CONNECT,
    LABEL_FOCUSED,
    LABEL_NEW_PLATE,
    LABEL_PLATE_ON,
    LABEL_SAVE_LIST,
    LABEL_TRY_AGAIN,
)
from smc.ui.tool_page import FRAMES_VIEW, NO_WELLS_YET, WELL_VIEW, ToolView
from smc.ui.well_mosaic import MOSAIC_MAX_PX, WellMosaics

pytestmark = pytest.mark.demo

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: Bounded waits (FM-44): the press after the lock maps two wells and writes the list, under a minute.
WAIT_S = 600.0
#: The day the next plates' folders are named for: read once, never twice (#858, D12).
DAY = date(2026, 12, 9)


@pytest.fixture(autouse=True)
def _a_fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("smc.ui.controller._today", lambda: DAY)


@pytest.fixture(autouse=True)
def stand_in(monkeypatch: pytest.MonkeyPatch) -> StandInDetector:
    """The objects and the fields after the map, by stand-ins under the algorithms' names (#946)."""
    return put_the_stand_ins(monkeypatch)


def _open(*, dry_run: bool = False) -> Microscope:
    stand = Microscope.open(Profile.load(DEMO_SAMPLE), dry_run=dry_run)
    # The demo moves at 10 mm/s, and a registration from the walls would take minutes.
    stand.core.setProperty("XY", "Velocity", "100000")
    return stand


def _keep_calibrations(scratch: Path) -> None:
    """A camera calibration measured at each objective, which the stand keeps (m3 §30.5)."""
    entry = load("camera-calibration")
    stand = _open()
    try:
        turret = stand.require(ObjectiveTurret)
        for label in (FORTY, TEN):
            turret.select(label, confirm=True)
            record = run_plugin(
                entry.plugin,
                stand,
                parse_params(entry.plugin.Params, []),
                scratch,
                plugin_version=entry.version,
            )
            assert record.status is StageStatus.done, record.error
            assert kept_path(
                stand_data_root(), "camera-calibration", "demo-sample", label
            ).is_file()
    finally:
        stand.close()


@pytest.fixture
def opened(mm_available: bool, tmp_path: Path) -> Iterator[list[Microscope]]:
    """The stands the page's Connect opened; each closed after the test. The calibrations are kept first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json")
    found: list[Microscope] = []
    try:
        yield found
    finally:
        for stand in found:
            stand.close()


@pytest.fixture
def make_page(
    opened: list[Microscope], tmp_path: Path
) -> Iterator[Callable[..., PlatePage]]:
    pages: list[PlatePage] = []

    def make(*, dry_run: bool = False, over: Path | None = None) -> PlatePage:
        """A page over a new run document, or over ``over``: the same document a process that restarted finds."""
        run_doc = tmp_path / "run" / "run.json" if over is None else over
        if over is None:
            run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(dry_run=dry_run)
            opened.append(stand)
            return stand

        page = PlatePage.closed(
            Profile.load(DEMO_SAMPLE), run_doc, dry_run=dry_run, opener=opener
        )
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()


@dataclass(frozen=True)
class Sample:
    """What the going screen showed at one tick of a press (m5 §30.8): the scan's count, the zoom's marks and well, the image's title."""

    screen: str
    running: str | None
    done: int | None
    marks: int
    framed: str | None
    title: str
    #: The right half's view the radio said at the tick (m5 §30.11 D45): *Frames* until the map's
    #: scan ends, *Well* from then on.
    right: str = ""


def _sample(view: ToolView) -> Sample:
    assert view.state is not None
    # The status the tick drew from, not a second read of the page: a second read may be a
    # field ahead of the tick that framed the zoom, and the sample would pair a count with a
    # well that was framed from the count before (#911).
    status = view._status
    assert status is not None
    progress = status.progress
    return Sample(
        screen=view.state.screen,
        running=status.running,
        done=progress.done
        if progress is not None and progress.plugin == "scan"
        else None,
        marks=len(view.well_map.imaged_source.data["x"]),
        framed=view.well_map.framed_well,
        title=str(view.image_view.figure.title.text),
        right=str(view.right_view.value),
    )


#: How many of a scan's first reports the pace holds, one tick each: the frames the going
#: screen draws then are as many, and the test asks for more than ten of them.
_FIELDS_HELD_FIRST = 12
#: How long the pace holds the scan's worker for a tick at the most (FM-44): a tick of a
#: loaded runner is seconds, and a hold that no tick ends lets the scan go on and the
#: assertions say what was not seen.
_HOLD_S = 60.0


class ScanPace:
    """Holds the scan's worker at some of its reports until a tick has drawn them, so that what a test sees of the scan does not depend on how fast the runner ticks (#941).

    A sample taken on the test's own timer meets the scan wherever the ticks fall. The 40x
    scan's 1058 fields go by in about 50 s and a tick of a loaded Windows runner can be
    seconds long: the scan's last reports came between two ticks, and the zoom's marks read
    900 (``main``) and 309 (#939) against a floor of 1000. The reports held are the first
    ``_FIELDS_HELD_FIRST`` (their frames, and the zoom on the first well), the one before the
    last and the last (the zoom on the second well, and its marks at the scan's end). The
    worker is paused inside the report, after the page holds the count, and goes on when a
    tick has sampled a count at least as far (``sampled``): no sleep, no retry, one event.
    ``let_go`` ends every hold for good, and ``_press`` calls it when it ends, whatever
    way it ends.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        #: The counts the worker was held at, in order, the ones whose hold ran out
        #: (``_HOLD_S``: no tick ended it), and the scan's own total.
        self.held: list[int] = []
        self.ran_out: list[int] = []
        self.total: int | None = None
        self._holding: int | None = None
        self._open = False
        self._release = threading.Event()
        real = StandSession._on_progress
        pace = self

        def paced(session: StandSession, progress: Progress) -> None:
            real(session, progress)
            pace._hold(progress)

        monkeypatch.setattr(StandSession, "_on_progress", paced)

    def _hold(self, progress: Progress) -> None:
        """On the worker, after the page took the report: wait for a tick to sample it, when it is one the pace holds."""
        total = progress.total
        if progress.plugin != "scan" or total is None or self._open:
            return
        self.total = total
        done = progress.done
        held_here = 1 <= done <= _FIELDS_HELD_FIRST or done >= total - 1
        if done in self.held or not held_here:
            return
        self.held.append(done)
        self._release.clear()
        if self._open:
            # ``let_go`` came between the check above and the clear: its set is erased, and
            # nothing would end this hold before ``_HOLD_S`` (a press that failed).
            return
        self._holding = done
        if not self._release.wait(_HOLD_S):
            self.ran_out.append(done)

    def unseen(self, samples: list[Sample]) -> list[int]:
        """The counts the worker was held at that no tick drew as the scan's own: none."""
        drawn = {s.done for s in samples if s.running == "scan"}
        return [done for done in self.held if done not in drawn]

    def sampled(self, sample: Sample) -> None:
        """On the test's thread, after a tick: let the worker go on when the tick showed the count it is held at."""
        holding = self._holding
        if holding is not None and sample.done is not None and sample.done >= holding:
            self._holding = None
            self._release.set()

    def let_go(self) -> None:
        """End the hold and every later one: the press is over, or failed."""
        self._open = True
        self._holding = None
        self._release.set()


def _held_at(total: int) -> list[int]:
    """The counts the pace is to hold a scan of ``total`` fields at, spelled out so that the tests do not take them from the pace's own rule: the first twelve, the next to last and the last."""
    return [*range(1, 13), total - 1, total]


def _press(
    view: ToolView,
    samples: list[Sample] | None = None,
    pace: ScanPace | None = None,
) -> list[str]:
    """Press the one button and tick while the worker runs; the screens drawn, in order, with no repeat.

    A screen other than the going one that shows between two actions of the recipe is a
    flicker the operator would see: a button to press while the recipe still runs. The frame
    tick runs too, as the page's callback does, and ``samples`` receives what each tick showed;
    ``pace`` (which needs ``samples``) holds the scan's worker until a tick has sampled it,
    and is let go whatever way the press ends, the click's own tick included.
    """
    assert pace is None or samples is not None
    try:
        view.on_button()
        assert view.state is not None
        seen = [view.state.screen]
        deadline = time.monotonic() + WAIT_S
        while not view.page.join(0.05):
            view.tick()
            view.frame_tick()
            assert view.state is not None
            if samples is not None:
                samples.append(_sample(view))
                if pace is not None:
                    pace.sampled(samples[-1])
                    # A hold that no tick ended says so at once, with its own words, and not
                    # after the deadline with the recipe's.
                    assert not pace.ran_out, f"no tick drew the count of {pace.ran_out}"
            if view.state.screen != seen[-1]:
                seen.append(view.state.screen)
            assert time.monotonic() < deadline, "the recipe did not end"
    finally:
        if pace is not None:
            pace.let_go()
    view.tick()
    assert view.state is not None
    if view.state.screen != seen[-1]:
        seen.append(view.state.screen)
    return seen


def _scan_frames(samples: list[Sample]) -> set[str]:
    """The scan's frames the going screen drew, by their titles (``scan B3_0005: ...``)."""
    return {
        s.title for s in samples if s.screen == "going" and s.title.startswith("scan ")
    }


def _scan_marks(samples: list[Sample]) -> list[int]:
    """The zoom's marks at each tick at which the scan ran."""
    return [s.marks for s in samples if s.running == "scan"]


def _marks_off_the_count(samples: list[Sample]) -> list[Sample]:
    """The ticks of the scan at which the zoom's marks were not the scan's count: the marks are drawn from the status the tick read (m5 §30.8 D17), so none."""
    return [
        s
        for s in samples
        if s.running == "scan" and s.done is not None and s.marks != s.done
    ]


#: The zoom is on the scan's well from the first field the scan reports (m5 §30.9 D25, #911).
#: It followed the stage's readback, which the status serves from a thread of its own and is a
#: field or two behind the scan's count (§30.8.1): the first fields were seen with the zoom on
#: a well the stage crossed on its way (#888 counted from the third field, #911 from the
#: first). The scan's own report is never late.
_SETTLED_DONE = 1


def _zoom_wells(samples: list[Sample]) -> list[str | None]:
    """The wells the zoom framed while the scan imaged its fields, in order, with no repeat."""
    wells: list[str | None] = []
    scanning = [
        s.framed
        for s in samples
        if s.running == "scan" and s.done is not None and s.done >= _SETTLED_DONE
    ]
    for framed in scanning:
        if not wells or wells[-1] != framed:
            wells.append(framed)
    return wells


def _tap(view: ToolView, well: str) -> None:
    drawing = plate_drawing(view.page.view(), label=None, frame_wells=())
    x_um, y_um = next(w for w in drawing.wells if w.name == well).center_um
    view.on_tap(SimpleNamespace(x=x_um, y=y_um))


def _report(done: int, total: int = 72, plugin: str = "scan") -> Progress:
    return Progress(plugin, done, total, f"B3_{done:04d}")


def _tick_that_showed(done: int | None) -> Sample:
    return Sample(
        screen="going",
        running="scan",
        done=done,
        marks=done or 0,
        framed=None,
        title="",
    )


def _hold_on_a_thread(pace: ScanPace, progress: Progress) -> threading.Thread:
    """``pace._hold`` as the scan's worker calls it, on a thread; returned once the worker is held or has gone on."""
    worker = threading.Thread(target=pace._hold, args=(progress,), daemon=True)
    worker.start()
    deadline = time.monotonic() + 10.0
    while worker.is_alive() and pace._holding != progress.done:
        assert time.monotonic() < deadline, "the worker neither held nor went on"
        time.sleep(0.001)
    return worker


def test_the_pace_holds_a_report_until_a_tick_has_sampled_a_count_at_least_as_far(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The rule that makes what a test sees independent of the tick's speed: a tick whose status
    # was read before the worker reached the report (a count behind, or none) lets nothing go.
    pace = ScanPace(monkeypatch)
    worker = _hold_on_a_thread(pace, _report(3))

    pace.sampled(_tick_that_showed(2))
    pace.sampled(_tick_that_showed(None))
    worker.join(0.3)
    assert worker.is_alive()

    pace.sampled(_tick_that_showed(3))
    worker.join(10.0)
    assert not worker.is_alive()
    assert pace.held == [3]
    assert pace.ran_out == []


def test_the_pace_holds_the_first_twelve_fields_and_the_last_two_of_a_scan_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pace = ScanPace(monkeypatch)

    for done in range(1, 73):
        worker = _hold_on_a_thread(pace, _report(done))
        if worker.is_alive():
            pace.sampled(_tick_that_showed(done))
        worker.join(10.0)
        assert not worker.is_alive()
    # The same count reported again (a message of the scan's own) is not held twice, and
    # another plugin's report is not held at all.
    _hold_on_a_thread(pace, _report(1)).join(10.0)
    _hold_on_a_thread(pace, _report(72, plugin="cells")).join(10.0)

    assert pace.held == _held_at(72)
    assert pace.total == 72


def test_a_hold_that_no_tick_ends_runs_out_and_is_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    pace = ScanPace(monkeypatch)

    worker = _hold_on_a_thread(pace, _report(5))
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.ran_out == [5]


def test_let_go_ends_the_hold_that_waits_and_every_later_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pace = ScanPace(monkeypatch)
    worker = _hold_on_a_thread(pace, _report(3))

    pace.let_go()
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.ran_out == []
    # Every later report goes by: the worker of a press that failed runs on to its end.
    _hold_on_a_thread(pace, _report(4)).join(10.0)
    assert pace.held == [3]


def test_a_let_go_that_comes_between_the_check_and_the_clear_is_not_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The windows reviewer's interleaving (#941): ``let_go`` sets the event after the worker
    # checked that the pace was open and before it cleared the event, and the clear would
    # erase the set. Forced here by a clear that lets go first.
    pace = ScanPace(monkeypatch)

    class LetGoThenClear(threading.Event):
        def clear(self) -> None:
            pace.let_go()
            super().clear()

    pace._release = LetGoThenClear()
    worker = threading.Thread(target=pace._hold, args=(_report(3),), daemon=True)
    worker.start()
    worker.join(10.0)

    assert not worker.is_alive()


def test_the_tool_walks_the_recipe_with_five_answers_and_a_link_to_the_nis_list(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    view = ToolView(page)
    view.tick()
    assert view.button.label == LABEL_CONNECT
    assert view.state is not None
    assert view.state.screen == "plate"

    # 1. The stand is closed: the first press runs the recipe's own first step, which opens
    # it, and the recipe asks for the plate.
    assert _press(view) == ["going", "plate"]
    assert page.connected
    assert view.button.label == LABEL_PLATE_ON
    assert view.lead.object == ASK_PLATE_ON.format(
        turns=f"turns to {TEN} and later to {FORTY}, turning between {TEN} and "
        f"{FORTY} to measure the shift between them"
    )
    # No well is chosen: the press says so and runs nothing.
    assert view.button.disabled
    view.on_button()
    assert view.message.object == NO_WELLS_YET
    assert not page.status().running

    # 2. The wells are tapped on the map. The profile's [sample] names the plate, so it is
    # not the page's placeholder (a stand with no [sample] makes the operator name it).
    assert page.plate_chosen
    _tap(view, "B2")
    _tap(view, "B3")
    assert page.selection == ("B2", "B3")
    assert not view.button.disabled
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "focus-map"
    assert view.lead.object == ASK_FOCUS_MAP.format(well="B2", map=TEN)
    assert view.button.label == LABEL_FOCUSED
    assert view.lock_button.visible
    assert view.right.visible
    assert view.layout.visible

    # 3. The operator locks the autofocus by hand (the screen's button) and goes on: the
    # registration and B3's plane, measured at B2's offset, which the operator confirms in B3
    # with the lock button at hand (m5 §30.13 D61, D63).
    view.lock_button.clicks += 1
    assert page.join(WAIT_S), "the engage did not end"
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "well-plane B3"
    assert view.lead.object == CONFIRM_PLANE.format(
        well="B3", map=TEN, dz="+0.0", first="B2"
    )
    assert view.button.label == LABEL_FOCUSED
    assert view.lock_button.visible
    # 3 bis. The map, then the turn to the scan objective and the question of its focus in the
    # first well (m5 §30.14 D71), with no lock button: the lock is the map's.
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "focus-scan"
    assert view.lead.object == ASK_FOCUS_SCAN.format(well="B2", scan=FORTY)
    assert view.button.label == LABEL_FOCUSED
    assert not view.lock_button.visible
    # 3 ter. The focus at the scan objective is answered: the check, the shift, the objects and
    # the fields, and the one question left is the choice of the fields (m5 §34).
    assert _press(view) == ["going", "choice"]
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("choice", "choice")
    assert view.choice_button.label == LABEL_SAVE_LIST
    assert not view.choice_button.disabled
    assert view.choice_column.visible
    assert not view.left.visible
    # 4. The list is written from the choice as it stands, and the screen is done.
    assert _press(view) == ["going", "done"]
    doc = RunDocument.load(page.run_doc)
    exported: Any = doc.stages["nis-export"].result
    assert exported is not None
    # smc scans nothing at the 40x: the one scan is the map's.
    assert doc.stages["scan"].params["autofocus"] == "required"
    assert not view.button.visible
    assert view.done_line.object.startswith("Done in ")
    # Each answer is one operator action in ``timeline_summary``: the plate's, the two focuses',
    # B3's plane and the choice's, the press of *Save* (m5 §34, §30.14, §30.13).
    assert view.done_line.object.endswith(" min, 5 operator actions.")
    # What the list does not carry, under the time (D57): the shift was measured.
    assert view.done_notes.object == NO_Z.format(scan=FORTY)
    assert 'href="/run-files/' in view.done_link.object
    assert str(exported["file"]) in view.done_link.object
    assert view.message.object == ""

    # 5. The next plate (#858): the done screen's own button makes the next run document, the
    # stand stays held with the kept calibrations, and the plate's question is on the screen.
    old = page.run_doc
    served = Path(str(exported["file"])).as_posix()
    assert page.run_file(served) == (old.parent / served).resolve()
    assert view.new_plate_button.label == LABEL_NEW_PLATE
    first_plate = old.read_bytes()

    view.new_plate_button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not stop at the new plate's question"
    view.tick()

    new = old.parent / f"plate-{DAY.isoformat()}-1" / "run.json"
    assert page.run_doc == new
    assert page.connected
    assert old.read_bytes() == first_plate
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("plate", "plate-on")
    assert view.lead.object == ASK_PLATE_ON.format(
        turns=f"turns to {TEN} and later to {FORTY}, turning between {TEN} and "
        f"{FORTY} to measure the shift between them"
    )
    assert view.wells_line.object == "No well chosen yet."
    # The last plate's list is not served for this one, and its map is not this plate's.
    assert page.run_file(served) is None
    assert page.kept_focus_map() is None
    # One press, with a well tapped, reaches the map's focus question at the map objective on
    # the new document: the kept calibrations stand, nothing of the stand is measured again.
    _tap(view, "B2")
    assert _press(view) == ["going", "focus"]
    assert view.state.ask == "focus-map"
    assert view.lead.object == ASK_FOCUS_MAP.format(well="B2", map=TEN)
    assert page.connected
    assert "camera-calibration" not in RunDocument.load(new).stages
    assert old.read_bytes() == first_plate


def _events(page: PlatePage) -> list[RecipeEvent]:
    timeline = RunDocument.load(page.run_doc).recipe
    assert timeline is not None
    return list(timeline.events)


def _to_the_lock_at_the_ten(view: ToolView) -> None:
    """The tool's first two presses and the operator's lock: the next press registers the plate and maps it."""
    assert _press(view) == ["going", "plate"]
    _tap(view, "B2")
    _tap(view, "B3")
    assert _press(view) == ["going", "focus"]
    view.lock_button.clicks += 1
    assert view.page.join(WAIT_S), "the engage did not end"


def _to_b3s_plane(view: ToolView) -> None:
    """The press after the lock: the registration and B3's plane, to its confirmation; the next press maps (#926)."""
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "well-plane B3"


def test_the_going_screen_of_the_maps_scan_draws_its_frames_marks_its_fields_and_frames_its_wells(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The owner after session 9 (#888): "during the scan we do not see the images; it should
    # zoom on the well in question; the scanned tiles do not appear as done during the scan".
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    samples: list[Sample] = []
    # The scan lasts about 7 s on the demo, a few ticks of a loaded runner: the pace holds the
    # worker at its first fields and its last two until a tick has drawn them (#941).
    pace = ScanPace(monkeypatch)

    # The press runs to the question of the scan objective's focus, after the map (m5 §30.14).
    assert _press(view, samples, pace) == ["going", "focus"]

    assert pace.total is not None
    assert pace.held == _held_at(pace.total)
    assert pace.ran_out == []
    assert pace.unseen(samples) == []
    assert len(_scan_frames(samples)) > 10
    marks = _scan_marks(samples)
    # The count only grows while the scan runs, step by step, to the plan's last field (72).
    assert marks == sorted(marks)
    assert len(set(marks)) >= 5
    assert _marks_off_the_count(samples) == []
    assert pace.total >= 60
    assert max(marks) == pace.total
    # The zoom is on the well of the fields the ticks drew: B3 first (the scan's order), then
    # B2. The held worker gives the stage's readback time to settle, so the readback's lag
    # behind the scan's count (#911) is pinned by the walk, whose long scan the pace does not
    # hold between its reports, and by the unit test of ``progress_field``, not by this test.
    assert _zoom_wells(samples) == ["B3", "B2"]


def test_a_stop_in_the_maps_scan_is_the_ended_screen_and_try_again_continues_the_scan_after_resume(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §28.10 D20 and §30: STOP in the map's 10x scan, at the start of the second well it
    # visits. The tool shows the step that stopped with *Try again*; a press before *Resume*
    # says to press it and writes nothing; after it the same button continues the scan from
    # its checkpoint (FM-172), and the first well visited is not scanned again.
    real = scan_plugin._check_well
    pressed: dict[str, PlatePage] = {}
    calls: list[str] = []

    def stop_at_the_second_well(camera: Any, plan: Any, stand: Any, at: str) -> None:
        calls.append(at)
        starts = [call for call in calls if call.startswith(" at well ")]
        page = pressed.get("page")
        if (
            page is not None
            and starts
            and at.startswith(" at well ")
            and at != starts[0]
        ):
            del pressed["page"]
            page.stop()
        real(camera, plan, stand, at)

    monkeypatch.setattr(scan_plugin, "_check_well", stop_at_the_second_well)
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    pressed["page"] = page

    screens = _press(view)

    assert "page" not in pressed  # the STOP was pressed, once
    assert screens[0] == "going"
    assert screens[-1] == "ended"
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "map")
    assert view.button.label == LABEL_TRY_AGAIN
    assert "Scan stopped" in view.ended_outcome.object
    assert view.resume_button.visible
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    assert stopped.status is StageStatus.stopped
    first = calls[0].removeprefix(" at well ")
    assert stopped.checkpoint is not None
    assert stopped.checkpoint["wells_done"] == [first]

    # Before Resume: the press says so, and writes nothing.
    stamps = len(_events(page))
    view.button.clicks += 1
    assert view.message.object == SCAN_HALTED
    assert len(_events(page)) == stamps

    # After Resume: the same button continues the scan and the recipe goes on to the question
    # of the scan objective's focus (m5 §30.14).
    view.resume_button.clicks += 1
    assert not page.status().halted
    samples: list[Sample] = []
    assert _press(view, samples)[-1] == "focus"
    # The continued scan's marks start from the checkpoint's well (36 of the 72 fields), never
    # from 0: the page's count adds the checkpoint's fields back (m5 §30.8 D17).
    drawn = [m for m in _scan_marks(samples) if m > 0]
    assert drawn, "no field was marked during the continued scan"
    assert drawn[0] >= 36, drawn[:5]
    assert calls.count(f" at the end of well {first}") == 1, calls
    scans = [
        e.how
        for e in _events(page)
        if e.step == "map" and e.action == "scan" and e.kind == "ended"
    ]
    assert scans == ["stopped", "done"]


def _plate_to_done(view: ToolView) -> None:
    """The plate's question is on the screen; the wells are tapped and the two presses end the dry run at its done screen."""
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("plate", "plate-on")
    _tap(view, "B2")
    _tap(view, "B3")
    assert _press(view) == ["going", "focus"]
    view.lock_button.clicks += 1
    assert view.page.join(WAIT_S), "the engage did not end"
    assert _press(view) == ["going", "done"]


def test_two_plates_in_a_row_through_the_tool_each_have_their_own_run_document_and_timeline(
    make_page: Callable[..., PlatePage],
) -> None:
    # #858: the service is not restarted between two plates. A dry run, so that three plates are
    # quick: each has its own run document in a dated folder beside the first, its own timeline
    # (the same steps, its own stamps) and its own scan record, and the first is left as it was.
    page = make_page(dry_run=True)
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    assert _press(view) == ["going", "done"]
    first = page.run_doc
    plates = [first]

    for number in (1, 2):
        before = [path.read_bytes() for path in plates]
        view.new_plate_button.clicks += 1
        assert page.join(WAIT_S), "the recipe did not stop at the plate's question"
        view.tick()
        assert (
            page.run_doc
            == first.parent / f"plate-{DAY.isoformat()}-{number}" / "run.json"
        )
        assert page.connected
        assert view.message.object == ""
        # The question is on the screen after one press, with the turns it names (FM-14).
        assert view.lead.object == ASK_PLATE_ON.format(
            turns=f"turns to {TEN} and later to {FORTY}, turning between {TEN} and "
            f"{FORTY} to measure the shift between them"
        )
        _plate_to_done(view)
        plates.append(page.run_doc)
        # Nothing a later plate did touched an earlier plate's document.
        assert [path.read_bytes() for path in plates[:-1]] == before

    assert [path.parent.name for path in plates[1:]] == [
        f"plate-{DAY.isoformat()}-1",
        f"plate-{DAY.isoformat()}-2",
    ]
    documents = [RunDocument.load(path) for path in plates]
    timelines = [document.recipe for document in documents]
    assert all(timeline is not None for timeline in timelines)
    started = [
        [
            (event.step, event.utc)
            for event in timeline.events
            if event.kind == "started" and event.action is None
        ]
        for timeline in timelines
        if timeline is not None
    ]
    # The same steps in the same order, each plate stamped at its own time.
    assert [[step for step, _ in plate] for plate in started] == [
        [step for step, _ in started[0]]
    ] * 3
    assert started[0][0][1] < started[1][0][1] < started[2][0][1]
    scans = [document.stages["scan"] for document in documents]
    assert all(scan.status is StageStatus.done for scan in scans)
    # Each plate's scan is its own: it started after the last plate's ended, so that the first
    # plate's is never taken for the second's.
    first_end, second_end = scans[0].finished_utc, scans[1].finished_utc
    assert first_end is not None
    assert second_end is not None
    assert scans[1].started_utc > first_end
    assert scans[2].started_utc > second_end


def test_a_dry_run_from_the_tool_ends_at_the_done_screen_after_the_map_and_says_why(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page(dry_run=True)
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)

    # A dry run takes no frame, so it keeps no map and the 40x scan's map would refuse: the
    # recipe ends after the map, and the tool says so with nothing left to press.
    assert _press(view) == ["going", "done"]

    assert not view.button.visible
    expected = RECIPE_DRY_RUN_END.format(scan=FORTY)
    # The recipe's words with a capital and, on a finished screen, a full stop (#911).
    assert view.done_line.object == expected[:1].upper() + expected[1:] + "."
    assert view.done_link.object == ""
    # A finished screen: the real done screen's own button, which starts the next plate.
    assert view.new_plate_button.visible
    assert not view.resume_button.visible


def test_a_restart_at_the_focus_question_goes_on_to_the_dry_runs_end_with_the_wells_chosen_before(
    make_page: Callable[..., PlatePage], opened: list[Microscope]
) -> None:
    # m5 §30.10 D33, D34 (#892): the service restarted (a PC's night update, a crash) at the
    # focus map's question. The run document held the wells nowhere before `scan-plan` ran, so
    # the page that came back had none and the map step ended `click the wells to scan on the
    # map`, with only *Try again* to press: the same line again.
    page = make_page(dry_run=True)
    view = ToolView(page)
    view.tick()
    assert _press(view) == ["going", "plate"]
    _tap(view, "B2")
    _tap(view, "C3")
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "focus-map"
    run_doc = page.run_doc
    # The answer to the plate's question carries what the operator had chosen.
    [answer] = [e for e in _events(page) if e.kind == "answered"]
    assert (answer.plate, answer.wells) == ("96-well", ("B2", "C3"))

    # The process ends and a new one starts over the same run document: a page, a session, a
    # stand that is closed until the operator presses.
    page.close()
    opened.pop().close()
    again = make_page(dry_run=True, over=run_doc)
    assert not again.connected
    assert (again.plate, again.plate_chosen) == ("96-well", True)
    assert again.selection == ("B2", "C3")
    reopened = ToolView(again)
    reopened.tick()
    assert reopened.state is not None
    assert (reopened.state.screen, reopened.state.ask) == ("focus", "focus-map")
    assert reopened.button.label == LABEL_CONNECT
    assert reopened.wells_line.object == "Wells chosen: B2, C3"

    # Connect, the operator's lock, and the press that goes on: the map's step lays the fields
    # of the wells chosen before the restart and the dry run ends where it always does.
    reopened.on_button()
    assert again.join(WAIT_S), "the stand did not open"
    reopened.tick()
    assert reopened.button.label == LABEL_FOCUSED
    reopened.lock_button.clicks += 1
    assert again.join(WAIT_S), "the engage did not end"
    assert _press(reopened) == ["going", "done"]

    assert reopened.message.object == ""
    document = RunDocument.load(run_doc)
    assert document.stages["scan-plan"].params["wells"] == "B2,C3"
    # No step ended on the line a restart used to end the map on (the plate's own question,
    # which asks for the wells in other words, is no end).
    assert not [e for e in _events(again) if e.kind == "ended" and NO_WELLS in e.text]
    assert {e.how for e in _events(again) if e.kind == "ended"} == {"done"}


def _data_point(
    canvas: Canvas, flips: MapFlips, x_um: float, y_um: float
) -> tuple[float, float]:
    """Where a stage point is on the drawn well, in the view's data (the picture's pixels times the canvas's scale): a click there is a click on that point."""
    scale = canvas.um_per_px
    col = (x_um - canvas.x_min_um) / scale
    row = (canvas.y_max_um - y_um) / scale
    if flips.x:
        col = canvas.width_px - col
    if flips.y:
        row = canvas.height_px - row
    return col * scale, row * scale


def test_the_maps_scan_ends_with_the_well_on_the_right_half(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §30.11 D37, D45 to D47 (#927): the map's 10x scan builds each well's mosaic as its
    # frames arrive; the right half shows the frames until the scan ends, then the well once,
    # sent 2000 px wide, with each well in the select; a click on a field opens its frame and
    # *Back to the well* returns; and every well is a PNG recorded in the run document. Since
    # version 9 the recipe stops after the turn to the scan objective, at the question of its
    # focus (m5 §30.14 D71): the well is on the right half beside that question.
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    samples: list[Sample] = []
    pace = ScanPace(monkeypatch)

    assert _press(view, samples, pace) == ["going", "focus"]

    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("focus", "focus-scan")
    _the_well_on_the_right_half(view, page, samples)
    # The question answered, the recipe waits at the choice of the fields: the list is the
    # operator's *Save* (m5 §34).
    assert _press(view)[-1] == "choice"
    assert view.state.screen == "choice"


def _the_well_on_the_right_half(
    view: ToolView, page: PlatePage, samples: list[Sample]
) -> None:
    """What the right half holds once the map's scan has ended, and what a click on it does."""
    # While the scan counted fields the right half was the frames; the switch is the end's.
    counted = [s for s in samples if s.done is not None]
    last = max(s.done for s in counted if s.done is not None)
    assert last >= 60
    assert {s.right for s in counted if s.done is not None and s.done < last} == {
        FRAMES_VIEW
    }
    assert view.right_view.visible
    assert view.right_view.value == WELL_VIEW
    mosaics = page.mosaics()
    assert mosaics is not None
    assert mosaics.ended() == "done"
    assert set(mosaics.wells()) == {"B2", "B3"}
    assert view.mosaic_well.visible
    assert set(view.mosaic_well.options.values()) == {"B2", "B3"}
    # The zoom's well when the scan ended: the second well the scan imaged (the zoom is on
    # B3 and then B2, as the going screen's own test has it).
    assert view.mosaic_well.value == "B2"
    well_title = str(view.image_view.figure.title.text)
    assert re.fullmatch(
        r"B2: (\d+) of \1 fields; click a field to open its frame", well_title
    ), well_title
    sent = view.image_view.source.data["image"][0]
    assert sent.dtype == np.uint8
    assert sent.shape[1] == MOSAIC_MAX_PX
    assert not view.mosaic_back.visible

    # Each well is a PNG and a record of the run document, at the place D42 says.
    doc = RunDocument.load(page.run_doc)
    assert sorted(record.well for record in doc.mosaics) == ["B2", "B3"]
    for record in doc.mosaics:
        assert record.file.startswith("scan/")
        assert record.file.endswith(f"/mosaic/{record.well}.png")
        assert (page.run_doc.parent / record.file).is_file()
        assert record.missing == ()
        assert len(record.fields) == len(set(f.name for f in record.fields))

    # A click on a field opens its frame whole, and *Back to the well* the well again.
    record = next(r for r in doc.mosaics if r.well == "B2")
    picture = mosaics.picture("B2")
    assert picture is not None
    field = record.fields[0]
    x, y = _data_point(picture.canvas, view._flips(), field.x_um, field.y_um)
    height, width = record.image_shape_px

    view.on_mosaic_tap(x, y)

    assert str(view.image_view.figure.title.text).startswith(
        f"{field.name} at full resolution: {width} x {height} "
    )
    assert view.image_view.source.data["image"][0].shape == (height, width)
    assert view.mosaic_back.visible
    view.mosaic_back.clicks += 1
    assert str(view.image_view.figure.title.text) == well_title
    assert not view.mosaic_back.visible


def test_after_a_stop_in_the_maps_scan_and_try_again_every_well_is_whole_and_recorded(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §30.11 D48 (#927): a STOP *inside* the second well. The first well was finished, so
    # it is recorded and its picture kept; the second is not recorded, since the checkpoint
    # does not hold it and the resume scans it again. After *Resume* and *Try again* the scan
    # ends done, the first well is the stopped run's own (its record is not written again),
    # and the second is whole and recorded.
    real_put = WellMosaics.put
    pressed: dict[str, PlatePage] = {}
    labels: list[str] = []

    def stop_in_the_second_well(self: WellMosaics, shown: Any) -> None:
        real_put(self, shown)
        labels.append(str(shown.label))
        page = pressed.get("page")
        first = labels[0].split("_")[0]
        in_the_second = [label for label in labels if label.split("_")[0] != first]
        if page is not None and len(in_the_second) == 4:
            del pressed["page"]
            page.stop()

    monkeypatch.setattr(WellMosaics, "put", stop_in_the_second_well)
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    pressed["page"] = page

    screens = _press(view)

    assert "page" not in pressed  # the STOP was pressed, once
    assert screens[-1] == "ended"
    first = labels[0].split("_")[0]
    stopped = RunDocument.load(page.run_doc)
    assert stopped.stages["scan"].status is StageStatus.stopped
    # Only the finished well is recorded; the one the stop interrupted is not.
    assert [record.well for record in stopped.mosaics] == [first]
    first_record = stopped.mosaics[0]
    assert first_record.missing == ()

    view.resume_button.clicks += 1
    assert not page.status().halted
    # The scan ends and the recipe waits at the question of the scan objective's focus (m5
    # §30.14).
    assert _press(view)[-1] == "focus"

    done = RunDocument.load(page.run_doc)
    assert sorted(record.well for record in done.mosaics) == ["B2", "B3"]
    # The first well is the stopped run's own: read back, never written again.
    assert next(r for r in done.mosaics if r.well == first) == first_record
    mosaics = page.mosaics()
    assert mosaics is not None
    assert mosaics.ended() == "done"
    for record in done.mosaics:
        assert record.missing == ()
        assert len(record.fields) == len(set(f.name for f in record.fields))
        assert (page.run_doc.parent / record.file).is_file()
        picture = mosaics.picture(record.well)
        assert picture is not None
        assert not picture.imaging
        assert picture.placed == picture.planned == len(record.fields)
    # The right half goes to the well once the resumed scan ends, as after a scan with no stop.
    assert view.right_view.value == WELL_VIEW
    assert set(view.mosaic_well.options.values()) == {"B2", "B3"}
