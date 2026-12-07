"""The tool spike's model: what both prototypes share, so that only the views differ (#781, ADR-0012).

Framework-free on purpose: it imports no Panel, no NiceGUI and no ``smc.ui.plate_page``,
``smc.ui.plate_map`` or ``smc.ui.image_view`` (a test bars them). The model is the bench's
controller, ``PlatePage.over(StandSession)``, and the recipe is the first six steps of
``PLATE_TO_NIS`` as a recipe of their own; neither prototype holds stand state.

Throwaway: ``spikes/tool/`` is deleted by #782's work once the owner has chosen.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.kept import kept_path, stand_data_root
from smc.recipes import PLATE_TO_NIS
from smc.recipes.shape import Recipe, next_position
from smc.run import StageStatus
from smc.ui.controller import PageStatus, PlatePage
from smc.ui.session import StandSession

log = logging.getLogger("spike.tool")

#: The pages ``make_page`` made, in order: a NiceGUI test runs the app's file with ``runpy``
#: and reads the page it built from here.
made: list[PlatePage] = []

#: The repository's own demo-sample profile, by absolute path: a bare name is looked up in the
#: working directory and in ``$SMC_PROFILES``, where an operator's file could shadow it.
DEMO_SAMPLE = Path(__file__).resolve().parents[2] / "profiles" / "demo-sample.toml"

#: The first six steps of the plate-to-NIS recipe: the stand, the plate, the turn to the 10x,
#: the focus, the camera's kept calibration and the registration. Its own name, so that the
#: spike's run document is never one of ``plate-to-nis``.
SPIKE_RECIPE = Recipe(
    name="tool-spike",
    version=1,
    title="The tool spike: the plate and its registration",
    steps=PLATE_TO_NIS.steps[:6],
)

Screen = Literal["plate", "registration", "done"]

#: Which screen each step belongs to; a step not named here is a ``registration`` one.
PLATE_STEPS = ("stand", "plate-on")

#: The ``demo-sample`` demo XY moves at 10 mm/s: a registration from the walls would take
#: minutes, as ``tests/test_recipe_demo.py`` found. The raised velocity is the demo's, never a
#: real stage's.
DEMO_XY_VELOCITY = "100000"

#: The label of the one next button, by where the recipe stands (``next_label``).
LABEL_CONNECT = "Connect the stand"
LABEL_PLATE_ON = "The plate is on: next"
LABEL_FOCUSED = "In focus: register the plate"
LABEL_GO_ON = "Go on"


def demo_opener() -> Microscope:
    """The demo-sample stand with its XY velocity raised, as ``tests/test_recipe_demo.py`` opens it."""
    stand = Microscope.open(Profile.load(DEMO_SAMPLE))
    stand.core.setProperty("XY", "Velocity", DEMO_XY_VELOCITY)
    return stand


def keep_register_calibration() -> None:
    """Measure ``camera-calibration`` at the 10x into the stand's store, unless it holds one.

    What ``tests/test_recipe_demo.py::_keep_calibrations`` does for one objective: the recipe's
    ``calibrate-register`` step reuses the kept calibration (m3 §30.6) and an expert measures it
    on a real stand. The store is ``SMC_STAND_DATA``'s, which the spike sets to a folder of its
    own before it calls this, so that it never writes into ``~/.smc``.

    Raises:
        RuntimeError: The calibration did not end ``done``; the plugin's own words follow.
    """
    profile = Profile.load(DEMO_SAMPLE)
    label = profile.recipe.register_objective
    if label is None:
        raise RuntimeError(
            "the demo-sample profile names no [recipe] register_objective"
        )
    kept = kept_path(
        stand_data_root(), "camera-calibration", profile.microscope.name, label
    )
    if kept.is_file():
        return
    entry = load("camera-calibration")
    stand = demo_opener()
    try:
        stand.require(ObjectiveTurret).select(label, confirm=True)
        with tempfile.TemporaryDirectory(
            prefix="smc-tool-spike-calibration-"
        ) as scratch:
            record = run_plugin(
                entry.plugin,
                stand,
                parse_params(entry.plugin.Params, []),
                Path(scratch) / "scratch.json",
                plugin_version=entry.version,
            )
    finally:
        stand.close()
    if record.status is not StageStatus.done:
        raise RuntimeError(
            f"the calibration at {label} ended {record.status}: {record.error}"
        )
    log.info("kept the camera calibration at %s in %s", label, kept)


def make_page(run_doc: Path | None = None) -> PlatePage:
    """One ``PlatePage`` over a closed ``StandSession`` of the demo-sample stand, the 96-well plate chosen.

    One page for the process, built before the server starts: every tab gets a view over it
    (FM-146, FM-151). ``run_doc`` is ``SMC_SPIKE_RUN_DOC`` or a new folder's ``run.json`` when
    none is given. The stand's store is ``SMC_STAND_DATA`` when it is set, else a new folder,
    set in the environment. Either way the 10x's calibration is kept there when the store
    lacks it: a service's environment (``docs/ui/service.md``) sets ``SMC_STAND_DATA`` to a
    folder that holds none of the demo's, and the recipe would stop at ``calibrate-register``
    for good. The entry is the demo-sample's own and is never overwritten.
    """
    if run_doc is None:
        named = os.environ.get("SMC_SPIKE_RUN_DOC", "").strip()
        run_doc = (
            Path(named)
            if named
            else Path(tempfile.mkdtemp(prefix="smc-tool-spike-run-")) / "run.json"
        )
        log.info("the spike's run document is %s", run_doc)
    if not os.environ.get("SMC_STAND_DATA", "").strip():
        os.environ["SMC_STAND_DATA"] = tempfile.mkdtemp(prefix="smc-tool-spike-stand-")
        log.info("the spike's stand data is %s", os.environ["SMC_STAND_DATA"])
    keep_register_calibration()
    run_doc.parent.mkdir(parents=True, exist_ok=True)
    session = StandSession.closed(
        Profile.load(DEMO_SAMPLE), run_doc, opener=demo_opener
    )
    page = PlatePage.over(session)
    page.choose_plate("96-well")
    made.append(page)
    return page


def position_key(page: PlatePage) -> str | None:
    """The key of the recipe's next step, read from the run document; ``None`` once every step is done."""
    doc, _unreadable = page.session.document()
    position = next_position(SPIKE_RECIPE, doc.recipe)
    return None if position is None else SPIKE_RECIPE.steps[position.step].key


def screen_now(page: PlatePage) -> Screen:
    """The screen the recipe's position draws: ``plate`` up to the plate's ask, ``registration`` after it, ``done``."""
    key = position_key(page)
    if key is None:
        return "done"
    return "plate" if key in PLATE_STEPS else "registration"


def next_label(page: PlatePage) -> str | None:
    """What the one next button says, or ``None`` once the recipe is done (there is no back)."""
    key = position_key(page)
    if key is None:
        return None
    if not page.connected:
        return LABEL_CONNECT
    if key == "plate-on":
        return LABEL_PLATE_ON
    if key == "focus-register":
        return LABEL_FOCUSED
    return LABEL_GO_ON


def strip_text(status: PageStatus) -> str:
    """The strip's one line: where the stage is, the objective, the autofocus, and what is going or how it ended."""
    if not status.connected:
        return "stand closed" + (
            "" if status.outcome is None else f": {status.outcome}"
        )
    xy = (
        "?"
        if status.xy_um is None
        else f"({status.xy_um[0]:.0f}, {status.xy_um[1]:.0f})"
    )
    z = "?" if status.z_um is None else f"{status.z_um:.1f}"
    line = f"XY {xy} um   Z {z} um   {status.objective or '?'}   {status.autofocus}"
    if status.running is not None:
        return f"{line}   running: {status.running}"
    return line if status.outcome is None else f"{line}   {status.outcome}"


def recipe_text(status: PageStatus) -> str:
    """The recipe's own line, ``status().recipe.text``, or nothing before the first click."""
    return "" if status.recipe is None else status.recipe.text


def wells_text(page: PlatePage) -> str:
    """The wells chosen, in click order."""
    return (
        "wells chosen: " + ", ".join(page.selection)
        if page.selection
        else "no well chosen"
    )


def registered_line(page: PlatePage) -> str:
    """The registration's result from the page's view: ``registered``, the tool that made it, and its card's lines.

    The wording is not judged: it is the card's own text.
    """
    view = page.view()
    if view.registered is None or view.registered_by is None:
        return "not registered"
    card = view.cards.get(view.registered_by)
    lines = () if card is None else card.lines
    return "\n".join([f"registered by {view.registered_by}", *lines[:6]])


@dataclass(frozen=True, slots=True)
class MeterWindow:
    """One window of the frame meter: what views drew, and what the process spent doing it."""

    started_at: float  # wall clock, epoch seconds
    ended_at: float
    drawn_per_s: float
    distinct_per_s: float
    cpu_percent: float


class FrameMeter:
    """Counts the frames the views draw and the CPU the process spends, per window (default 10 s).

    ``pushed(number)`` is called each time a view draws a frame. At the end of each window it
    logs on ``spike.tool`` at INFO: ``frames drawn per s``, ``distinct frame numbers per s`` and
    ``cpu %`` (``time.process_time()``'s delta over the wall delta, times 100, so every thread of
    the process counts, Live's worker included). Called from the server's callbacks, one thread
    in Panel and the event loop in NiceGUI, and read by ``snapshot()`` from anywhere: a lock.
    """

    def __init__(
        self,
        window_s: float = 10.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        cpu_clock: Callable[[], float] = time.process_time,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._window_s = window_s
        self._clock = clock
        self._cpu_clock = cpu_clock
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._begin(clock(), cpu_clock(), wall_clock())
        self._last: MeterWindow | None = None

    def _begin(self, now: float, cpu: float, wall: float) -> None:
        self._started = now
        self._started_cpu = cpu
        self._started_wall = wall
        self._drawn = 0
        self._numbers: set[int] = set()

    def pushed(self, number: int) -> None:
        """A view drew frame ``number``; closes the window when it is over."""
        with self._lock:
            self._drawn += 1
            self._numbers.add(number)
            now = self._clock()
            if now - self._started >= self._window_s:
                self._close(now)

    def _close(self, now: float) -> None:
        elapsed = now - self._started
        cpu = self._cpu_clock()
        wall = self._wall_clock()
        window = MeterWindow(
            started_at=self._started_wall,
            ended_at=wall,
            drawn_per_s=self._drawn / elapsed,
            distinct_per_s=len(self._numbers) / elapsed,
            cpu_percent=100.0 * (cpu - self._started_cpu) / elapsed,
        )
        self._last = window
        log.info(
            "frames drawn per s=%.1f distinct frame numbers per s=%.1f cpu %%=%.1f "
            "t0=%.2f t1=%.2f",
            window.drawn_per_s,
            window.distinct_per_s,
            window.cpu_percent,
            window.started_at,
            window.ended_at,
        )
        self._begin(now, cpu, wall)

    def snapshot(self) -> MeterWindow | None:
        """The last window's numbers, ``None`` before the first closes."""
        with self._lock:
            return self._last
