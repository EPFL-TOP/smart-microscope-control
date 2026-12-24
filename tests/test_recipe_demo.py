"""The recipe from the plate to the NIS list, end to end on the demo-sample stand (m5 §28.5, #772).

What the Ti2-E's next visit times as the baseline (ADR-0012 *The time budget*), with the
operator's five answers supplied by the test: the plate chosen and B2, B3 clicked, then a press
of *Run the recipe* at each of the five asks (the plate, the focus at the map objective, B3's
plane, the focus at the scan objective, the fields' choice, #926, #947, #988).
The stand is ``demo-sample`` with the demo stage's
``Velocity`` raised, as ``test_plate_page_forty_walk_demo.py``'s ``Rig`` has it; it is opened by
the page's own Connect, the recipe's first step. The kept calibrations come first, from a
measurement of ``camera-calibration`` at each objective into a scratch run document (a
measurement that succeeds is kept, m3 §30.5); ``SMC_STAND_DATA`` is the test's own folder (the
autouse fixture of ``tests/conftest.py``).

Version 5 (m5 §28.12, #846) registers at the lowest-magnification objective with a usable kept
calibration. ``demo-sample`` as it is has nothing lower than the 10x with a pixel size, so its
walk is version 4's; the walks of a copy that gives the demo turret's ``Objective-2`` a pixel size
of 2.5 µm, with a calibration kept there and the camera turned 30° (so that a map planned without
its own calibration would place its fields wrong), register at ``Objective-2``.

Version 7 (m5 §30.12, #946) ends at the 10x: after the map and the shift, the objects are read
on the map's own frames and the 40x fields chosen among them, with no ask. Version 8 (m5 §34,
#947) stops there for the operator to check the fields on each well before the list is written.
Version 9 (m5 §30.14, #988) asks the focus at the scan objective, in the first well, before the
check of its kept calibration and the shift. Stand-ins run under the collaborator's names here (``recipe_stand_ins``): these walks are about
the stand's steps; ``tests/test_recipe_ten_x_end_demo.py`` runs the algorithms themselves.

The rough stand (#1066, #1070, m1 §8 *The rough demo-sample stand*) is walked too:
``demo-sample-rough`` is ``demo-sample`` over a ``FakeCore`` that misbehaves as the Ti2-E's do,
every misbehaviour that has a fake switched on at once (a late Z read one move in 8, a stale one
in 31, a turn that reads 500 µm, an offset set by a turn, a stop that is refused, a 40x sharp only
near the plane, an offset constant that changes with the plate, a first lock that does not
come...). The end-to-end walk and the two walks that stop and rescan the map run on it as on the
kind stand, with the page's own calls and every assertion unchanged, except where the stand's
operator does something the kind stand's does not need: presses *Lock the autofocus* a second time
when the page says the first did not lock (``_lock_by_hand``), reads B3's plane in a sentence whose
difference from B2's is about 10 µm and not ``+0.0`` (``_to_b3s_plane``), and focuses the 40x by
eye with the Z buttons before answering its question (``_focus_by_eye``). A walk that breaks there
and passes on ``demo-sample`` is a break the recipe has at the Ti2-E: its step is a strict
``xfail`` that names the issue, never a skip.
"""

from __future__ import annotations

import importlib.util
import math
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from recipe_stand_ins import put_the_stand_ins
from smc.hardware import Microscope
from smc.hardware.capabilities import (
    Autofocus,
    FocusReference,
    FocusStabilized,
    FocusStep,
    ObjectiveTurret,
    ZStage,
)
from smc.hardware.errors import SafetyRefusedError
from smc.hardware.profile import Profile
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.goto_well import GotoWellPlugin
from smc.plugins.kept import kept_path, stand_data_root
from smc.plugins.nis_export.format import decode
from smc.plugins.objective_shift import plugin as shift_plugin
from smc.plugins.scan import plugin as scan_plugin
from smc.plugins.slots import (
    NisExportResult,
    ObjectiveShiftResult,
    PlateResult,
    RouteResult,
    ScanPlanResult,
    ScanResult,
    WellPlanesResult,
)
from smc.recipes import (
    LACK_AUTOFOCUS_HOLDS,
    PLATE_TO_NIS,
    lacks_line,
    timeline_summary,
)
from smc.recipes.plate_to_nis import (
    ASK_CHOICE,
    ASK_FOCUS_MAP,
    ASK_FOCUS_SCAN,
    ASK_PLATE_ON,
    CHECK_ON_THE_BENCH,
    CONFIRM_PLANE,
    FOCUS_NOT_LOCKED,
    MAP_AGAIN,
    SHIFT_AGAIN,
    SHIFT_NOT_ON_TEXTURE,
)
from smc.run import AskText, RecipeEvent, RunDocument, StageStatus, write_stage
from smc.run.files import retry_on_permission_error
from smc.testing import FakeCore
from smc.ui import session as session_module
from smc.ui.controller import PlatePage
from smc.ui.guide import (
    MAP_NOT_COPIED,
    RECIPE_DRY_RUN_END,
    calibration_file,
    turret_position,
)

pytestmark = pytest.mark.demo

PROFILES = Path(__file__).resolve().parents[1] / "profiles"
DEMO_SAMPLE = PROFILES / "demo-sample.toml"
ROUGH = PROFILES / "demo-sample-rough.toml"
DEMO_ZEISS = PROFILES / "demo-zeiss.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: The demo turret's third label, given 2.5 µm in the copy of the profile (#846's plan).
LOWER = "Objective-2"
#: Bounded waits (FM-44): the click after the lock maps two wells and writes the list, under a minute.
WAIT_S = 600.0
#: How the outcome of the click that reaches the end starts.
DONE = "Run the recipe: done in "


@pytest.fixture(autouse=True)
def _the_stand_ins(monkeypatch: pytest.MonkeyPatch) -> None:
    """The objects and the fields after the map, by stand-ins under the algorithms' names (#946)."""
    put_the_stand_ins(monkeypatch)


def _ask_parts(map_objective: str, scan_objective: str) -> dict[str, AskText]:
    """The parts of the recipe's five asks, for a stand whose recipe turns to these two objectives.

    The plane of B3 is confirmed at B2's: every well of the shipped demo-sample is at Z 0 (m5
    §30.13 D66), so the sweep finds B3's cells where the lock at B2's offset holds.
    """
    return {
        "plate-on": ASK_PLATE_ON.format(
            turns=f"turns to {map_objective} and later to {scan_objective}, "
            f"turning between {map_objective} and {scan_objective} to measure the "
            "shift between them"
        ),
        "focus-map": ASK_FOCUS_MAP.format(well="B2", map=map_objective),
        "well-plane": CONFIRM_PLANE.format(
            well="B3", map=map_objective, dz="+0.0", first="B2"
        ),
        "focus-scan": ASK_FOCUS_SCAN.format(well="B2", scan=scan_objective),
        "choice": ASK_CHOICE.format(scan=scan_objective),
    }


def _asks(map_objective: str, scan_objective: str) -> dict[str, str]:
    """What the recipe's five asks say as a sentence: the strip's and the timeline's words (m5 §30.15 D100)."""
    return {
        key: parts.sentence()
        for key, parts in _ask_parts(map_objective, scan_objective).items()
    }


ASKS = _asks(TEN, FORTY)


@dataclass(frozen=True)
class Walk:
    """A demo stand the recipe is walked on, and what its profile says that the walk expects (#867).

    The plate and the two objectives are read from the profile, so that a stand's walk is its
    own and not ``demo-sample``'s with other labels; ``chosen`` is what the rule of m3 §33 makes
    of that plate, written out here (never read off the code under test).
    """

    profile: Path
    plate: str
    map_objective: str
    scan_objective: str
    chosen: tuple[str, ...]
    #: Whether the profile has a ``[rough]`` table: the walk meets the Ti2-E's misbehaviours (#1070).
    rough: bool = False

    @classmethod
    def of(cls, path: Path, chosen: tuple[str, ...]) -> Walk:
        loaded = Profile.load(path)
        assert loaded.sample is not None
        assert loaded.recipe.map_objective is not None
        assert loaded.recipe.scan_objective is not None
        return cls(
            path,
            loaded.sample.plate,
            loaded.recipe.map_objective,
            loaded.recipe.scan_objective,
            chosen,
            rough=loaded.rough is not None,
        )

    @property
    def asks(self) -> dict[str, str]:
        return _asks(self.map_objective, self.scan_objective)


#: The corner A1, the opposite corner, then the third well the rule picks (68.5 mm from the
#: nearer of the two on a 96-well plate, as H4 is, and A9 first in the plate's order).
SAMPLE_WALK = Walk.of(DEMO_SAMPLE, ("A1", "H12", "A9"))
#: The rough stand's: the same plate and objectives, so the same wells (#1066).
ROUGH_WALK = Walk.of(ROUGH, ("A1", "H12", "A9"))
#: The first ask when the plate is registered at the lower objective: every turn named (D31).
PLATE_ON_LOWER = ASK_PLATE_ON.format(
    turns=f"turns to {TEN}, to {LOWER} to register the plate, back to {TEN} and later "
    f"to {FORTY}, turning between {TEN} and {FORTY} to measure the shift between them"
).sentence()


def _lower_profile(folder: Path) -> Path:
    """A copy of ``demo-sample`` with ``Objective-2`` at 2.5 µm and the camera turned 30° (#846's plan)."""
    text = DEMO_SAMPLE.read_text(encoding="utf-8")
    sized = text.replace(
        'pixel_size_um = { "Nikon 10X S Fluor"',
        f'pixel_size_um = {{ "{LOWER}" = 2.5, "Nikon 10X S Fluor"',
    )
    turned = sized.replace("camera_rotation_deg = 0.0", "camera_rotation_deg = 30.0")
    assert turned.count(LOWER) == 1
    assert "camera_rotation_deg = 30.0" in turned
    path = folder / "demo-sample-lower.toml"
    path.write_text(turned, encoding="utf-8")
    return path


def _open(*, dry_run: bool = False, profile: Path = DEMO_SAMPLE) -> Microscope:
    stand = Microscope.open(Profile.load(profile), dry_run=dry_run)
    # The demo moves at 10 mm/s, and a registration from the walls would take minutes. The fake
    # MTB of demo-zeiss moves at once and has no such stage; the rough Ti2-E's XY travels as the
    # demo's does (m1 §8 D23), so it is hurried too. Only an XY with the property is written.
    if "XY" in stand.core.getLoadedDevices() and stand.core.hasProperty(
        "XY", "Velocity"
    ):
        stand.core.setProperty("XY", "Velocity", "100000")
    return stand


def _keep_calibrations(
    scratch: Path,
    *,
    profile: Path = DEMO_SAMPLE,
    labels: tuple[str, ...] = (FORTY, TEN),
) -> None:
    """A camera calibration measured at each objective, which the stand keeps (m3 §30.5)."""
    entry = load("camera-calibration")
    name = Profile.load(profile).microscope.name
    stand = _open(profile=profile)
    try:
        turret = stand.require(ObjectiveTurret)
        for label in labels:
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
                stand_data_root(), "camera-calibration", name, label
            ).is_file()
    finally:
        stand.close()


@pytest.fixture
def opened(
    request: pytest.FixtureRequest, mm_available: bool, tmp_path: Path
) -> Iterator[list[Microscope]]:
    """The stands the page's Connect opened; each closed after the test. The calibrations are kept first.

    They are the walk's stand's when the test has a ``walk`` (the two stands of #867), else
    ``demo-sample``'s.
    """
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    walk: Walk = (
        request.getfixturevalue("walk")
        if "walk" in request.fixturenames
        else SAMPLE_WALK
    )
    _keep_calibrations(
        tmp_path / "scratch.json",
        profile=walk.profile,
        labels=(walk.scan_objective, walk.map_objective),
    )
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

    def make(*, dry_run: bool = False, profile: Path = DEMO_SAMPLE) -> PlatePage:
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(dry_run=dry_run, profile=profile)
            opened.append(stand)
            return stand

        page = PlatePage.closed(
            Profile.load(profile), run_doc, dry_run=dry_run, opener=opener
        )
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()


def _click(page: PlatePage) -> str:
    page.run_recipe()
    assert page.join(WAIT_S), "the recipe did not end"
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


def _events(page: PlatePage) -> list[RecipeEvent]:
    timeline = RunDocument.load(page.run_doc).recipe
    assert timeline is not None
    return list(timeline.events)


#: What the page's outcome says when *Autofocus on* did not lock (``drive.engage_autofocus``).
LOCK_DID_NOT_COME = "autofocus did not lock"
#: How far from the plane the operator's focus by eye may end, µm: the 40x of the rough stand is
#: sharp within its stated depth of field (3 µm, m1 §8 D7), and a knob turned by eye is not exact.
FOCUS_BY_EYE_WITHIN_UM = 1.5
#: Two reads of Z that agree this closely are the stage's position and not a read that came late (m1 §8 D4).
SETTLED_WITHIN_UM = 0.5
#: The difference B3's plane has from B2's on the rough stand, µm: the lock at B2 ends about 10 µm
#: under the plane (``below_um``), B3's sweep finds it, and the walk measured +9.4 and +9.7 (#1070).
ROUGH_PLANE_DIFFERENCE_UM = (5.0, 15.0)


def _lock_by_hand(page: PlatePage, *, rough: bool = False) -> None:
    """The operator's lock at the 10x's focus, as the drive bar's *Autofocus on* makes it (m5 §28.8 D12).

    On ``demo-sample`` the one press locks, and a press that did not lock is the test's failure
    here: no second press hides a layer that stopped locking at the first. The Ti2-E's first lock
    after a connection does not come (#1045 F19, m1 §8 D12), so on the rough stand (``rough``) the
    first press must say the autofocus did not lock and that it is off, and the operator presses
    the button once more, which must lock; never a third press. In a dry run nothing is locked
    (the press only says what it would do), so the page is not asked to read locked there.
    """
    page.autofocus(True)
    assert page.join(WAIT_S), "the engage did not end"
    refused = LOCK_DID_NOT_COME in (page.status().outcome or "")
    if rough:
        assert refused, ("the rough stand's first lock came", page.status())
        page.autofocus(True)
        assert page.join(WAIT_S), "the second engage did not end"
        refused = LOCK_DID_NOT_COME in (page.status().outcome or "")
    assert not refused, page.status()
    if not page.status().dry_run:
        assert page.status().autofocus_locked is True, page.status()


def _to_b3s_plane(
    page: PlatePage, asks: dict[str, str] = ASKS, *, rough: bool = False
) -> None:
    """The click after the lock at the map objective: it measures B3's plane and asks to confirm it (#926).

    On the rough stand the lock at B2 is the layer's, from the offset law, and ends about
    ``below_um`` under the cells' plane (m1 §8 D13); B3's sweep finds the plane itself, so its
    sentence names a difference of about that size where the kind stand's says ``+0.0``.
    """
    outcome = _click(page)
    if not rough:
        assert outcome == f"Run the recipe: {asks['well-plane']}"
        return
    found = _plane_difference_um(outcome, asks["well-plane"])
    assert found is not None, outcome
    low, high = ROUGH_PLANE_DIFFERENCE_UM
    assert low <= found <= high, outcome


def _plane_difference_um(outcome: str, kind_sentence: str) -> float | None:
    """The signed difference in B3's sentence of the outcome, or ``None`` if the outcome is not that sentence.

    ``kind_sentence`` is the sentence the kind stand's walk reads, ``+0.0`` in it; the same
    words with any difference read to one decimal are the rough stand's.
    """
    pattern = re.escape(f"Run the recipe: {kind_sentence}").replace(
        re.escape("+0.0"), r"([+-]\d+\.\d)"
    )
    matched = re.fullmatch(pattern, outcome)
    return None if matched is None else float(matched.group(1))


def _z_settled(page: PlatePage) -> float:
    """Z as the page reads it once two reads in a row agree: a read that came late is not the stage's position (m1 §8 D4)."""
    last: float | None = None
    for _ in range(8):
        z = page.status().z_um
        assert z is not None, "the page reads no Z"
        if last is not None and abs(z - last) <= SETTLED_WITHIN_UM:
            return z
        last = z
    raise AssertionError("Z never read the same twice in a row")


def _focus_by_eye(page: PlatePage, plane_um: float = 0.0) -> float | None:
    """The operator's focus at the 40x, with the Z buttons: the jog that brings Z to ``plane_um``; ``None`` if it was there already.

    The 40x of the rough stand is sharp only near the plane (m1 §8 D7), and the turn leaves
    Z where the 10x's lock left it, about 10 µm under: the operator reads Z, jogs by the
    difference and looks again, as the question says (*focus up from below to the first sharp
    plane*). The kind stand's 40x is sharp at the plane it turns in, so nothing is pressed
    there.
    """
    z = _z_settled(page)
    if abs(plane_um - z) <= FOCUS_BY_EYE_WITHIN_UM:
        return None
    page.jog_z(plane_um - z)
    assert page.join(WAIT_S), "the jog did not end"
    after = _z_settled(page)
    assert abs(after - plane_um) <= FOCUS_BY_EYE_WITHIN_UM, (z, after, plane_um)
    return plane_um - z


def _save_the_choice(page: PlatePage, asks: dict[str, str] = ASKS) -> str:
    """The three clicks that end the recipe after B3's plane: the one that confirms it (or, after a stop in the map, runs it again) and reaches the question of the focus at the scan objective, the one that answers that and reaches the question of the fields' choice, and the one that answers that by saving the list; the last outcome (#947, #988).

    The answer to the focus question is the focus: the operator brings the 40x to the plane
    with the Z buttons first where it is not sharp there (``_focus_by_eye``).
    """
    assert _click(page) == f"Run the recipe: {asks['focus-scan']}"
    _focus_by_eye(page)
    assert _click(page) == f"Run the recipe: {asks['choice']}"
    return _click(page)


def _to_the_list(page: PlatePage, walk: Walk = SAMPLE_WALK) -> str:
    """The six clicks: the stand, the plate and B2, B3 clicked, the focus and the lock at the 10x, B3's plane confirmed, the focus at the 40x, the fields' choice, then the list; the last outcome."""
    asks = walk.asks
    assert _click(page) == f"Run the recipe: {asks['plate-on']}"
    assert page.connected
    page.choose_plate(walk.plate)
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {asks['focus-map']}"
    _lock_by_hand(page, rough=walk.rough)
    _to_b3s_plane(page, asks, rough=walk.rough)
    outcome = _click(page)
    assert outcome == f"Run the recipe: {asks['focus-scan']}", outcome
    _focus_by_eye(page)
    outcome = _click(page)
    assert outcome == f"Run the recipe: {asks['choice']}", outcome
    return _click(page)


def _turns(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every label the page's turn body is asked for, in order: the turns that were sent."""
    turned: list[str] = []
    original = session_module.StandSession._turn_body

    def counted(self: Any, label: str, *, confirm: bool) -> Any:
        turned.append(label)
        return original(self, label, confirm=confirm)

    monkeypatch.setattr(session_module.StandSession, "_turn_body", counted)
    return turned


def _ended_text(page: PlatePage, step: str, action: str) -> list[str]:
    return [
        e.text
        for e in _events(page)
        if e.step == step and e.action == action and e.kind == "ended"
    ]


#: The stands the walk runs on (#867): the Nikon-shaped demo. The Zeiss-shaped one is not walked
#: here: this recipe has the operator lock the autofocus and engages it for the map's scan,
#: which Definite Focus 2 cannot do, so it is refused on it before its first step (#868,
#: ``test_the_recipe_is_refused_on_demo_zeiss_before_its_first_step``). The time-lapse recipe is
#: walked on it, at the operator's focus, in ``test_recipe_timelapse_demo.py`` (#1067).
WALKS = [
    pytest.param(SAMPLE_WALK, id="demo-sample"),
    pytest.param(ROUGH_WALK, id="demo-sample-rough"),
]


@pytest.fixture(params=WALKS)
def walk(request: pytest.FixtureRequest) -> Walk:
    walk: Walk = request.param
    return walk


def _fake_core(stand: Microscope) -> FakeCore:
    """The rough stand's ``FakeCore``, whose ``log`` is what the walk sent it, in order."""
    core = stand.core
    assert isinstance(core, FakeCore), type(core)
    return core


def test_the_recipe_runs_from_connect_to_the_nis_file_with_five_answers(
    walk: Walk,
    opened: list[Microscope],
    make_page: Callable[..., PlatePage],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # demo-sample as it is: Objective-2 has no pixel size, so there is no lower objective and
    # version 5 runs version 4's plugins, turns and stops (m5 §28.12 D26, #846's AC2). The
    # stand's plate and objectives are its profile's (#867).
    ten, forty = walk.map_objective, walk.scan_objective
    turned = _turns(monkeypatch)
    page = make_page(profile=walk.profile)

    outcome = _to_the_list(page, walk)

    doc = RunDocument.load(page.run_doc)
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    file = page.run_doc.parent / exported.file
    assert outcome.startswith(DONE), outcome
    assert outcome.endswith(f" min, 5 operator actions: {file}"), outcome
    # The turret turned only to the 40x, after the 10x: the 10x was in place for the map,
    # the registration and the map's return.
    assert turned in ([forty], [ten, forty]), turned
    assert _ended_text(page, "register-objective", "turn register") == [
        f"objective set: {ten} already in place; the map's objective: no lower "
        "objective has a pixel size"
    ]
    assert _ended_text(page, "calibrate-map", "camera-calibration") == [
        f"Camera calibration: not needed: the plate is registered at {ten}, whose "
        "calibration the registration measures"
    ]
    # No calibration document of the 10x's position: the map's calibration is the run
    # document's, the registration's (D32).
    labels = page.session.turret_reading()[1]
    ten_position = turret_position(labels, ten)
    assert ten_position is not None
    assert not (page.calibrations_folder / calibration_file(ten_position)).exists()
    # The seventeen steps, each ended done once; the five answers are the operator's actions.
    timeline = doc.recipe
    assert timeline is not None
    assert (timeline.recipe, timeline.version) == ("plate-to-nis", 11)
    summary = timeline_summary(timeline)
    assert [step.step for step in summary.steps] == [s.key for s in PLATE_TO_NIS.steps]
    assert len(summary.steps) == 17
    assert all(step.ends == ("done",) for step in summary.steps), summary.steps
    assert summary.operator_actions == 5
    # The focus at the scan objective is asked between the map and the check that follows it
    # (m5 §30.14 D71): the check and the shift run in the plane the operator chose. B3's plane
    # is confirmed in the map's step, before its scan (m5 §30.13 D61).
    asked = [e.action for e in _events(page) if e.kind == "asked"]
    assert asked == [
        "ask plate-on",
        "ask focus-map",
        "ask well-plane B3",
        "ask focus-scan",
        "ask choice",
    ]
    # The map's scan engages each well at its own offset, the one well-planes measured there
    # (m5 §30.13 D62): B2's is the operator's lock, B3's the one confirmed.
    planes = WellPlanesResult.model_validate(doc.stages["well-planes"].result)
    assert [plane.well for plane in planes.planes] == ["B2", "B3"]
    assert [plane.source for plane in planes.planes] == ["reference", "sweep"]
    assert doc.stages["scan"].params["well_offsets"] == {
        plane.well: plane.pfs_offset for plane in planes.planes
    }
    order = [e.step for e in _events(page) if e.kind == "started" and e.action is None]
    assert order.index("focus-scan") == order.index("scan-objective") + 1
    assert order.index("calibrate-scan") == order.index("focus-scan") + 1
    # The step drives to the first well clicked before it asks: the operator focuses there, not
    # over the map's last field (FM-207, FM-287).
    in_the_step = [
        (e.kind, e.action)
        for e in _events(page)
        if e.step == "focus-scan" and e.action is not None
    ]
    assert in_the_step[:3] == [
        ("started", "goto-well"),
        ("ended", "goto-well"),
        ("asked", "ask focus-scan"),
    ], in_the_step
    assert len(_ended_text(page, "focus-scan", "goto-well")) == 1
    assert summary.total_minutes is not None
    assert all(step.minutes >= step.operator_minutes >= 0 for step in summary.steps)
    # The registration's wells are smc's (m5 §28.2 D3, m3 §33): no reference was given, and
    # the wells measured are the rule's for the stand's plate, not turned, with the holder at
    # the origin and no soft limits: ``walk.chosen`` (the 96-well plate's are its corner A1,
    # the opposite corner H12, then A9). The wells clicked, B2 and B3, are the wells scanned
    # only.
    walls = doc.stages["plate-walls"]
    assert walls.status is StageStatus.done
    plate = PlateResult.model_validate(walls.result)
    assert plate.method == "wall-images"
    assert plate.objective == ten
    assert walls.params["refs"] == []
    assert plate.walls is not None
    assert plate.walls.chosen is True
    assert plate.walls.passed_over == ()
    assert [ref.well for ref in plate.refs] == list(walk.chosen)
    # The one scan is the map's, of the wells clicked, at the 10x: smc scans nothing at the
    # 40x (m5 §30.12 D50).
    plan = doc.stages["scan-plan"]
    assert plan.params["objective"] == ten
    assert plan.params["wells"] == "B2,B3"
    assert doc.stages["camera-calibration"].result is not None
    assert doc.stages["camera-calibration"].result["objective"] == ten
    assert doc.stages["cells"].status is StageStatus.done
    # The focus map: the 10x scan of the wells clicked under the lock, kept by the page
    # (m5 §25 D1), every frame locked (FM-154).
    kept = page.focus_map_path
    assert kept.is_file()
    mapped = RunDocument.load(kept)
    map_plan = ScanPlanResult.model_validate(mapped.stages["scan-plan"].result)
    assert map_plan.objective == ten
    assert sorted(map_plan.wells) == ["B2", "B3"]
    map_scan = ScanResult.model_validate(mapped.stages["scan"].result)
    assert map_scan.objective == ten
    assert {frame.well for frame in map_scan.frames} == {"B2", "B3"}
    assert all(frame.focus == "locked" for frame in map_scan.frames)
    # The run document's scan is that map's, and the objects were read on its frames.
    scan = doc.stages["scan"]
    assert scan.params["autofocus"] == "required"
    assert scan.attempt == mapped.stages["scan"].attempt
    assert doc.stages["cells"].params["detector"] == "dark-objects"
    # The list decodes, one point per stop of the route, in the route's order, and holds
    # stops in both wells (criterion 2).
    routed = RouteResult.model_validate(doc.stages["route"].result)
    assert routed.objective == forty
    points: Any = decode(file.read_bytes())
    stops = sorted(routed.positions, key=lambda stop: stop.order)
    assert [point.name for point in points] == [
        f"xy{place:03d}_{stop.name}" for place, stop in enumerate(stops, start=1)
    ]
    assert {stop.well for stop in stops} == {"B2", "B3"}
    # What the hardware session reports: the seventeen steps and the four actions.
    script = _recipe_times()
    assert script.main([str(page.run_doc)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "recipe plate-to-nis v11"
    rows = [line for line in printed[2:-2] if not line.startswith(" ")]
    assert [line.split()[0] for line in rows] == [s.key for s in PLATE_TO_NIS.steps]
    assert " min, asks answered: 5 (" in printed[-2]
    # A run with no failure has no recovery: the wall time is the steps' and what lies between them.
    assert printed[-1].startswith("wall: ")
    assert " + 0.0 recovering from a failure + " in printed[-1]
    # Where the scan's time went, under its step (m3 §31.5, #815): the 10x map's, the one scan.
    map_line = map_scan.timing_line()
    assert map_line is not None
    under = {
        row.split()[0]: printed[printed.index(row) + 1]
        for row in rows
        if row.split()[0] == "map"
    }
    assert under == {"map": f"  {map_line}"}
    assert sum(1 for line in printed if "own time" in line) == 1
    if walk is ROUGH_WALK:
        # The walk set Z often enough to owe the late read (every 8th set) and the stale one
        # (every 31st), D4 of m1 §8 (measured at 32 Z moves on 2026-12-18). That the stand
        # was rough is the unit tests' (tests/unit/test_rough_stand.py): this only shows
        # that a sweep of that length went through it.
        [stand] = opened
        z_sets = sum(
            1 for line in _fake_core(stand).log if line.startswith("setPosition('Z'")
        )
        assert z_sets >= 31, z_sets
        # The lock of the layer at B2 reads the offset the first plate's constant gives: the
        # law is Z = -1179.7 µm - 66.0 µm + 0.1575 µm per unit x offset, and the lock ends
        # about 10 µm under the plane, so (-10.1 + 1179.7 + 66.0) / 0.1575 = 7845 (#1047).
        assert planes.planes[0].pfs_offset == pytest.approx(7845, abs=10)


def _nothing_stamped(run_doc: Path) -> bool:
    """Whether the run holds no timeline and no stage: a refused recipe leaves the document as it found it (D5)."""
    if not run_doc.exists():
        return True
    document = RunDocument.load(run_doc)
    return document.recipe is None and not document.stages


def test_the_recipe_is_refused_on_demo_zeiss_before_its_first_step(
    make_page: Callable[..., PlatePage], opened: list[Microscope]
) -> None:
    # #868, m5 §35 D5: the Zeiss-shaped stand's autofocus focuses one shot at a time, and the
    # recipe locks it for the map's scan. The press opens the stand, judges the recipe's needs
    # on it and refuses with the stand's words: no step is stamped, nothing is measured and
    # the turret stays where the stand opened it. (It used to run to its seventh step and fail
    # there with AutofocusUnsupportedError.)
    reference = _open(profile=DEMO_ZEISS)
    try:
        at_open = reference.require(ObjectiveTurret).current()
    finally:
        reference.close()
    assert at_open is not None
    page = make_page(profile=DEMO_ZEISS)

    outcome = _click(page)

    assert outcome == (
        f"Run the recipe: {lacks_line(PLATE_TO_NIS.title, (LACK_AUTOFOCUS_HOLDS,))}"
    )
    assert page.connected
    assert len(opened) == 1
    assert _nothing_stamped(page.run_doc)
    assert page.session.turret_reading()[0] == at_open
    # The page offers choosing again: the timeline is not stamped, so the recipe is not fixed.
    assert _click(page) == outcome


def _recipe_times() -> ModuleType:
    """``scripts/dev/recipe_times.py``, loaded as ``tests/test_dev_point.py`` loads ``point.py``."""
    path = Path(__file__).resolve().parents[1] / "scripts" / "dev" / "recipe_times.py"
    spec = importlib.util.spec_from_file_location("recipe_times_demo", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_a_missing_kept_calibration_stops_at_calibrate_scan_and_the_next_click_resumes_there(
    make_page: Callable[..., PlatePage],
) -> None:
    kept = kept_path(stand_data_root(), "camera-calibration", "demo-sample", FORTY)
    aside = kept.with_name(kept.name + ".aside")
    # Retried as the writers retry a replace: the file was written a moment ago (FM-24).
    retry_on_permission_error(lambda: kept.rename(aside))
    page = make_page()
    _to_the_lock_at_the_ten(page)
    _to_b3s_plane(page)
    # The turn to the scan objective asks its focus before the check (m5 §30.14 D71).
    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"

    outcome = _click(page)

    title = f"The camera at {FORTY}"
    assert outcome.startswith(f"Run the recipe stopped at {title}: "), outcome
    # The plugin's own words, which name the expert (D4), then what to do on the tool (D72).
    assert (
        f"no camera calibration is kept for demo-sample at {FORTY}: an expert runs "
        "camera-calibration there, on a field with cells"
    ) in outcome
    assert outcome.endswith(
        "; on this tool, ask an expert to do that on the bench, then press Try again"
    )
    # The step ends with the recipe's words and its action with the plugin's alone (D72).
    [action_said] = _ended_text(page, "calibrate-scan", "camera-calibration")
    assert "no camera calibration is kept for demo-sample at" in action_said
    assert "press Try again" not in action_said
    [step_said] = [
        e.text
        for e in _events(page)
        if e.step == "calibrate-scan" and e.action is None and e.kind == "ended"
    ]
    assert step_said == CHECK_ON_THE_BENCH.format(words=action_said)
    walls_attempt = RunDocument.load(page.run_doc).stages["plate-walls"].attempt

    # Put back, the next click resumes at that step: no ask, no registration again. The wells
    # emptied after it stop the recipe at the next step, the shift's (m3 §34 D9), which is
    # all this test needs.
    retry_on_permission_error(lambda: aside.rename(kept))
    page.select_text("")
    outcome = _click(page)

    assert outcome == (
        f"Run the recipe stopped at The shift between {TEN} and {FORTY}: Objective shift: "
        "click the wells to scan on the map"
    )
    events = _events(page)
    calibrated = [e for e in events if e.step == "calibrate-scan" and e.action is None]
    assert [(e.kind, e.how) for e in calibrated] == [
        ("started", None),
        ("ended", "failed"),
        ("started", None),
        ("ended", "done"),
    ]
    assert sum(1 for e in events if e.kind == "asked") == 4
    assert [e.action for e in events if e.action == "plate-walls"] == [
        "plate-walls",
        "plate-walls",
    ]
    assert RunDocument.load(page.run_doc).stages["plate-walls"].attempt == walls_attempt
    held = page.calibrations_folder / "position-1.json"
    calibration = RunDocument.load(held).stages["camera-calibration"]
    assert calibration.status is StageStatus.done
    assert calibration.result is not None
    assert calibration.result["objective"] == FORTY


def test_a_dry_run_recipe_ends_after_the_map_and_says_why(
    make_page: Callable[..., PlatePage], capsys: pytest.CaptureFixture[str]
) -> None:
    page = make_page(dry_run=True)
    assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASKS['focus-map']}"

    # A dry run takes no frame, so it keeps no map and no object can be read on it: it ends
    # after the map, with D14's line naming what needs the stand (m5 §28.8, §30.12).
    outcome = _click(page)

    assert outcome == (
        "Run the recipe: a dry run ends after the focus map: it takes no frame, so the "
        f"map, the shift to {FORTY}, the objects, the {FORTY} fields and the list need the "
        "stand"
    )
    assert outcome == f"Run the recipe: {RECIPE_DRY_RUN_END.format(scan=FORTY)}"
    doc = RunDocument.load(page.run_doc)
    # The registration is plate-registration from the same references (D9).
    assert doc.stages["plate-registration"].status is StageStatus.done
    assert "plate-walls" not in doc.stages
    # The map's 10x scan ran as a dry run, and nothing was kept as the map.
    assert doc.stages["scan"].status is StageStatus.done
    assert doc.stages["scan"].dry_run is True
    assert (
        ScanPlanResult.model_validate(doc.stages["scan-plan"].result).objective == TEN
    )
    assert not page.focus_map_path.exists()
    for stage in ("cells", "density", "route", "report", "nis-export"):
        assert stage not in doc.stages
    # Nothing of the steps after the map is in the timeline: a dry run makes none.
    keys = [s.key for s in PLATE_TO_NIS.steps]
    made = {e.step for e in _events(page)}
    assert made <= set(keys[: keys.index("map") + 1])
    assert "map" in made
    # A dry run keeps no copy of the map and has no scan step yet, so the script reads no
    # record: the table prints as it always did and nothing goes to stderr. What a record
    # with no timing does is pinned by test_dev_recipe_times.py, on documents built by hand
    # (#815).
    assert _recipe_times().main([str(page.run_doc)]) == 0
    printed = capsys.readouterr()
    assert "own time" not in printed.out
    assert any(line.startswith("map ") for line in printed.out.splitlines())
    assert printed.err == ""


class _RefusesUntilLocked:
    """The demo's autofocus, whose engage the layer refuses until the operator locked by hand (m5 §28.8 D13).

    The demo engages at any offset (it locked at Connect with no lock before), so the
    refusal of a stand that engages only at an offset seen locked is put in here. Every
    method of the ``Autofocus`` Protocol delegates: ``Microscope.override`` checks it.
    """

    def __init__(self, inner: Autofocus) -> None:
        self._inner = inner
        self.seen = False

    def lock_by_hand(self) -> None:
        self.seen = True
        assert self._inner.engage()

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        if not self.seen:
            raise SafetyRefusedError(
                "the autofocus engages only at an offset seen locked with this "
                "objective, and none was"
            )
        return self._inner.engage(timeout_s, first_lock=first_lock)

    def can_engage(self) -> bool:
        return self._inner.can_engage()

    def is_engaged(self) -> bool:
        return self._inner.is_engaged()

    def is_locked(self) -> bool:
        return self._inner.is_locked()

    def is_in_range(self) -> bool | None:
        return self._inner.is_in_range()

    def disengage(self) -> None:
        self._inner.disengage()

    def offset_native(self) -> float:
        return self._inner.offset_native()

    def set_offset_native(self, value: float) -> float:
        return self._inner.set_offset_native(value)

    def offset_by_native(self, delta: float, *, force: bool = False) -> float:
        return self._inner.offset_by_native(delta, force=force)

    def offset_unit(self) -> str:
        return self._inner.offset_unit()

    def offset_limits_native(self) -> tuple[float, float] | None:
        return self._inner.offset_limits_native()

    def focus_by_um(self, dz_um: float, *, force: bool = False) -> FocusStep:
        return self._inner.focus_by_um(dz_um, force=force)

    def learn_reference(self) -> FocusReference:
        return self._inner.learn_reference()

    def stabilize_now(self, reference: FocusReference | None = None) -> FocusStabilized:
        return self._inner.stabilize_now(reference)


def test_a_recipe_whose_operator_did_not_lock_stops_at_the_map_and_goes_on_once_locked(
    make_page: Callable[..., PlatePage], opened: list[Microscope]
) -> None:
    page = make_page()
    assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
    [stand] = opened
    inner = stand.require(Autofocus)
    autofocus = _RefusesUntilLocked(inner)
    stand.override(Autofocus, autofocus)
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASKS['focus-map']}"
    # The answer needs a lock read at the map objective (m5 §28.13 D86), and one is read; the
    # layer has seen no offset of the operator's all the same (the stand connected again
    # since, say), so it refuses the engage at the head of the map's step (m5 §28.10 D20),
    # and the recipe stops there with its words and the one thing to do (D13, D87).
    assert inner.engage() is True

    outcome = _click(page)

    assert outcome == (
        f"Run the recipe stopped at The focus map at {TEN}: autofocus engage: lock the "
        f"autofocus on the cells in B2 at {TEN} by hand, then press Try again; the "
        "stand said: the autofocus engages only at an offset seen locked with this "
        "objective, and none was"
    )
    assert not page.focus_map_path.exists()

    # Locked by hand, the next click runs the step again from its GoTo and goes on past it,
    # to the list: no ask again, no registration again.
    autofocus.lock_by_hand()
    _to_b3s_plane(page)
    assert _save_the_choice(page).startswith(DONE)

    events = _events(page)
    mapped = [e for e in events if e.step == "map" and e.action is None]
    assert [(e.kind, e.how) for e in mapped] == [
        ("started", None),
        ("ended", "failed"),
        ("started", None),
        ("ended", "done"),
    ]
    actions = [
        (e.action, e.how)
        for e in events
        if e.step == "map" and e.kind == "ended" and e.action is not None
    ]
    # Each restart of the map turns back to the map objective first, here already in place.
    # well-planes ends asking for B3's plane, the ask drives there, and the click that
    # confirms it goes on from well-planes (#926).
    assert actions == [
        ("turn map", "done"),
        ("goto-well", "done"),
        ("engage", "failed"),
        ("turn map", "done"),
        ("goto-well", "done"),
        ("engage", "done"),
        ("well-planes", "failed"),
        ("goto-well", "done"),
        ("well-planes", "done"),
        ("scan-plan", "done"),
        ("scan", "done"),
    ]
    # One run of plate-walls, started and ended.
    assert [e.kind for e in events if e.action == "plate-walls"] == ["started", "ended"]
    assert sum(1 for e in events if e.kind == "asked") == 5
    assert page.focus_map_path.is_file()


def _to_the_lock_at_the_ten(page: PlatePage, *, rough: bool = False) -> None:
    """The first two clicks, then the operator's lock at the 10x: the next click registers and maps."""
    assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASKS['focus-map']}"
    _lock_by_hand(page, rough=rough)


#: The stands the two walks that stop and rescan the map run on: the kind one and the rough one
#: (#1066). Indirect, so that it replaces the fixture's own params and `opened` keeps the
#: calibrations under the walk's stand.
BOTH_STANDS = pytest.mark.parametrize(
    "walk",
    [SAMPLE_WALK, ROUGH_WALK],
    ids=["demo-sample", "demo-sample-rough"],
    indirect=True,
)


@BOTH_STANDS
def test_a_map_scan_whose_copy_was_not_kept_is_scanned_again_by_the_next_click(
    walk: Walk, make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §28.10 D21, D22 (#814, acceptance 1): the 10x scan ends done and its copy is refused
    # (FM-296, a program holds the file); the step says so and what the next click does, and
    # that click, the cause gone, scans again with no bench tool.
    real = session_module.write_atomically

    def refused(path: Path, data: bytes, *args: Any, **kwargs: Any) -> Any:
        if path.name.endswith("focus-map.json"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, data, *args, **kwargs)

    monkeypatch.setattr(session_module, "write_atomically", refused)
    page = make_page(profile=walk.profile)
    _to_the_lock_at_the_ten(page, rough=walk.rough)
    _to_b3s_plane(page, rough=walk.rough)

    outcome = _click(page)

    not_copied = MAP_NOT_COPIED.format(register=TEN, file=page.focus_map_path.name)
    assert page.focus_map_path.name == "run.focus-map.json"
    assert outcome == (
        f"Run the recipe stopped at The focus map at {TEN}: {not_copied}; "
        f"{MAP_AGAIN.format(well='B2')}"
    )
    assert not page.focus_map_path.exists()
    first = RunDocument.load(page.run_doc).stages["scan"]
    assert first.status is StageStatus.done

    # The cause gone, the next click locks again in B2 and scans again: a new attempt.
    monkeypatch.setattr(session_module, "write_atomically", real)
    assert _save_the_choice(page).startswith(DONE)

    record = RunDocument.load(page.run_doc).stages["scan"]
    assert record.attempt != first.attempt
    kept = RunDocument.load(page.focus_map_path).stages["scan"]
    assert kept.attempt == record.attempt
    assert kept.finished_utc == record.finished_utc
    scans = [
        e
        for e in _events(page)
        if e.step == "map" and e.action == "scan" and e.kind == "ended"
    ]
    assert [e.how for e in scans] == ["done", "done"]
    assert not scans[1].text.startswith("Scan: already done"), scans[1].text
    # The fields the step made are taken; the drive and the lock run again. The wells' planes
    # are taken too: no question again (#926).
    actions = [
        (e.action, e.how)
        for e in _events(page)
        if e.step == "map" and e.kind == "ended" and e.action is not None
    ]
    assert actions == [
        ("turn map", "done"),
        ("goto-well", "done"),
        ("engage", "done"),
        ("well-planes", "failed"),
        ("goto-well", "done"),
        ("well-planes", "done"),
        ("scan-plan", "done"),
        ("scan", "done"),
        ("turn map", "done"),
        ("goto-well", "done"),
        ("engage", "done"),
        ("well-planes", "done"),
        ("scan-plan", "done"),
        ("scan", "done"),
    ]
    assert [e.action for e in _events(page) if e.kind == "asked"].count(
        "ask well-plane B3"
    ) == 1


@BOTH_STANDS
def test_a_map_stopped_in_its_scan_locks_again_and_continues_after_resume(
    walk: Walk,
    make_page: Callable[..., PlatePage],
    opened: list[Microscope],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m5 §28.10 D20, D23 (#814, acceptance 2): STOP in the map's 10x scan, at the start of the
    # second well it visits, switches the autofocus off. The click before Resume says to press
    # it; the click after it locks again in B2 and continues the scan from its checkpoint
    # (FM-172), with no lock by hand: the first well visited is not scanned again.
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
    page = make_page(profile=walk.profile)
    _to_the_lock_at_the_ten(page, rough=walk.rough)
    _to_b3s_plane(page, rough=walk.rough)
    pressed["page"] = page

    outcome = _click(page)

    title = f"The focus map at {TEN}"
    assert outcome == f"Run the recipe stopped at {title}: Scan stopped", outcome
    assert "page" not in pressed  # the STOP was pressed, once
    [stand] = opened
    assert stand.require(Autofocus).is_locked() is False
    if walk is ROUGH_WALK:
        # The stop was sent to a stand whose stages refuse it (m2 §11.8, the profile's
        # stop_refused_by): the scan ended stopped all the same, which is what this
        # walk has to show on the rough stand.
        fake = _fake_core(stand)
        assert any(line.startswith("stop(") for line in fake.log), (
            "the STOP never reached the rough stand's stage"
        )
        assert fake.stop_refused == {"XY", "Z"}
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    assert stopped.status is StageStatus.stopped
    # The first well visited is done and in the checkpoint: a resume continues after it.
    first = calls[0].removeprefix(" at well ")
    assert stopped.checkpoint is not None
    assert stopped.checkpoint["wells_done"] == [first]

    # Before Resume: the drive at the head of the step says what to do.
    assert _click(page) == (
        f"Run the recipe stopped at {title}: Go to failed: the microscope was stopped; "
        "press Resume to continue"
    )

    # After Resume, with no lock by hand: the step locks again in B2 and continues the scan.
    page.resume()
    assert _save_the_choice(page).startswith(DONE)

    mapped = ScanResult.model_validate(
        RunDocument.load(page.focus_map_path).stages["scan"].result
    )
    assert {frame.well for frame in mapped.frames} == {"B2", "B3"}
    assert all(frame.focus == "locked" for frame in mapped.frames)
    # Continued, not scanned afresh: the first well's end was checked once, before the STOP.
    assert calls.count(f" at the end of well {first}") == 1, calls
    scans = [
        (e.how, e.text)
        for e in _events(page)
        if e.step == "map" and e.action == "scan" and e.kind == "ended"
    ]
    assert [how for how, _text in scans] == ["stopped", "done"]


#: The rough stand only: its walks are the operator's answers to what is rough there (#1070).
ROUGH_ONLY = pytest.mark.parametrize(
    "walk", [ROUGH_WALK], ids=["demo-sample-rough"], indirect=True
)


@ROUGH_ONLY
def test_the_rough_stand_refuses_go_on_after_a_refused_lock_until_the_second_press(
    walk: Walk, make_page: Callable[..., PlatePage], opened: list[Microscope]
) -> None:
    # m1 §8 D12, D14 (#1045 F19): the layer's first lock does not come on the Ti2-E; the page
    # says so, the autofocus is off, and the recipe's *go on* refuses with its own words until
    # the operator presses *Lock the autofocus* again (what the stand's operator did).
    asks = walk.asks
    page = make_page(profile=walk.profile)
    assert _click(page) == f"Run the recipe: {asks['plate-on']}"
    page.choose_plate(walk.plate)
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {asks['focus-map']}"

    page.autofocus(True)
    assert page.join(WAIT_S), "the engage did not end"

    refused_lock = page.status().outcome or ""
    assert LOCK_DID_NOT_COME in refused_lock, refused_lock
    assert page.status().autofocus_locked is False
    [stand] = opened
    assert stand.require(Autofocus).is_engaged() is False
    # *Go on* with no lock read: the recipe says what is missing and does not map.
    outcome = _click(page)
    assert outcome == "Run the recipe: " + FOCUS_NOT_LOCKED.format(
        why="the autofocus does not read locked", well="B2", map=walk.map_objective
    )
    assert not page.focus_map_path.exists()

    page.autofocus(True)
    assert page.join(WAIT_S), "the second engage did not end"

    assert LOCK_DID_NOT_COME not in (page.status().outcome or "")
    assert page.status().autofocus_locked is True
    # The second press is the lock the recipe went on from: B3's plane is asked.
    _to_b3s_plane(page, asks, rough=True)


@ROUGH_ONLY
def test_the_walk_on_the_second_plate_reaches_the_nis_file(
    walk: Walk,
    make_page: Callable[..., PlatePage],
    tmp_path: Path,
) -> None:
    # m1 §8 D10, D12 (#1047): the plate on the stage moves the Ti2-E's offset constant by -66
    # or +57 µm, so the same lock reads another offset; the layer's two locks follow it from
    # the profile's law and the recipe reaches the list on either plate. The copy of the
    # profile takes the second (+57 µm) with the plate and everything else the same.
    text = ROUGH.read_text(encoding="utf-8")
    second = text.replace("\nplate = 1\n", "\nplate = 2\n")
    assert second.count("\nplate = 2\n") == 1
    copy = tmp_path / "demo-sample-rough-plate-2.toml"
    copy.write_text(second, encoding="utf-8")
    page = make_page(profile=copy)

    outcome = _to_the_list(page, Walk.of(copy, walk.chosen))

    assert outcome.startswith(DONE), outcome
    doc = RunDocument.load(page.run_doc)
    planes = WellPlanesResult.model_validate(doc.stages["well-planes"].result)
    [b2, b3] = planes.planes
    assert (b2.well, b2.source) == ("B2", "reference")
    # The lock of the layer ends about 10 µm under the plane (below_um): the law is Z =
    # -1179.7 µm + shift + 0.1575 µm per unit x offset, so at Z -10.1 µm the offset is
    # (-10.1 + 1179.7 - 57.0) / 0.1575 = 7064 on this plate, and 7845 on the first (-66 µm).
    assert b2.pfs_offset == pytest.approx(7064, abs=10), b2.pfs_offset
    assert b3.pfs_offset == pytest.approx(7064 + 9.5 / 0.1575, abs=40), b3.pfs_offset


@ROUGH_ONLY
def test_the_walk_that_does_not_focus_the_40x_stops_at_calibrate_scan_and_goes_on_after_the_focus(
    walk: Walk, make_page: Callable[..., PlatePage]
) -> None:
    # m1 §8 D7, D14 (#1049 F11, F15): the rough stand's 40x is sharp only near the plane, so an
    # operator who answers its question without focusing leaves the camera check an image it
    # cannot take for the focus (the plugin's own words, which the recipe says), and the
    # answer after the focus goes on.
    asks = walk.asks
    page = make_page(profile=walk.profile)
    _to_the_lock_at_the_ten(page, rough=True)
    _to_b3s_plane(page, asks, rough=True)
    assert _click(page) == f"Run the recipe: {asks['focus-scan']}"
    # Left where the 10x's lock left it, about 10 µm under the plane: blurred at the 40x.
    assert _z_settled(page) < -FOCUS_BY_EYE_WITHIN_UM

    outcome = _click(page)

    title = f"The camera at {walk.scan_objective}"
    assert outcome.startswith(f"Run the recipe stopped at {title}: "), outcome
    assert "the check could not read this field" in outcome
    assert outcome.endswith(
        "; on this tool, ask an expert to do that on the bench, then press Try again"
    )
    assert [e.action for e in _events(page) if e.kind == "asked"] == [
        "ask plate-on",
        "ask focus-map",
        "ask well-plane B3",
        "ask focus-scan",
    ]
    # The operator focuses, as the question said, and the next click runs the check again,
    # in the plane, and goes on to the fields' choice with no ask again.
    assert _focus_by_eye(page) is not None
    assert _click(page) == f"Run the recipe: {asks['choice']}"
    assert _click(page).startswith(DONE)

    calibrated = [
        (e.kind, e.how)
        for e in _events(page)
        if e.step == "calibrate-scan" and e.action is None
    ]
    assert calibrated == [
        ("started", None),
        ("ended", "failed"),
        ("started", None),
        ("ended", "done"),
    ]
    assert sum(1 for e in _events(page) if e.kind == "asked") == 5


@ROUGH_ONLY
@pytest.mark.parametrize("offset", [0.0, 3000.0], ids=["floor", "unseen"])
def test_the_rough_stands_dry_run_recipe_ends_after_the_map(
    walk: Walk,
    make_page: Callable[..., PlatePage],
    opened: list[Microscope],
    offset: float,
) -> None:
    # #1132: the rough stand declares engage_drives_z_to_offset, as the Ti2-E does, and a dry
    # run locks nothing by hand, so the map's engage, which only repeats a lock, refused every
    # dry run there (at the offset's floor, or at an offset never seen locked) before the
    # recipe's own end (m2 §12.15 D35, m5 §28.13 D87).
    asks = walk.asks
    page = make_page(dry_run=True, profile=walk.profile)
    assert _click(page) == f"Run the recipe: {asks['plate-on']}"
    page.choose_plate(walk.plate)
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {asks['focus-map']}"
    [stand] = opened
    core = _fake_core(stand)
    core.setAutoFocusOffset(offset)
    z_before = stand.require(ZStage).position_um()
    core.log.clear()

    outcome = _click(page)

    end = RECIPE_DRY_RUN_END.format(scan=walk.scan_objective)
    assert outcome == f"Run the recipe: {end}"
    [engaged] = [
        e
        for e in _events(page)
        if e.step == "map" and e.action == "engage" and e.kind == "ended"
    ]
    assert engaged.how == "done"
    assert engaged.text.endswith(
        "; a real run goes on only from a lock made by hand in B2"
    )
    assert stand.require(ZStage).position_um() == z_before
    assert stand.require(Autofocus).is_engaged() is False
    assert "enableContinuousFocus(True)" not in core.log


# --- the registration at a lower objective (m5 §28.12, #846) --------------------------------


@pytest.fixture
def lower(opened: list[Microscope], tmp_path: Path) -> Path:
    """The copy of ``demo-sample`` with ``Objective-2`` at 2.5 µm, every objective's calibration kept with it."""
    profile = _lower_profile(tmp_path)
    _keep_calibrations(
        tmp_path / "scratch-lower.json", profile=profile, labels=(FORTY, LOWER, TEN)
    )
    return profile


def _to_the_lock_at_the_ten_from_the_lower(page: PlatePage) -> None:
    """The first two clicks with every turn named, then the operator's lock at the 10x."""
    assert _click(page) == f"Run the recipe: {PLATE_ON_LOWER}"
    page.choose_plate("96-well")
    page.select_text("B2,B3")
    assert _click(page) == f"Run the recipe: {ASKS['focus-map']}"
    _lock_by_hand(page)


def test_the_recipe_registers_at_the_lowest_calibrated_objective_and_maps_at_the_ten(
    make_page: Callable[..., PlatePage],
    lower: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # #846's AC3: registered at the lower objective, then mapped at the 10x and the fields
    # chosen for the 40x; the plate's record names the objective and its measured pixel size.
    turned = _turns(monkeypatch)
    page = make_page(profile=lower)
    _to_the_lock_at_the_ten_from_the_lower(page)
    _to_b3s_plane(page)

    outcome = _save_the_choice(page)

    assert outcome.startswith(DONE), outcome
    doc = RunDocument.load(page.run_doc)
    timeline = doc.recipe
    assert timeline is not None
    summary = timeline_summary(timeline)
    assert all(step.ends == ("done",) for step in summary.steps), summary.steps
    # The operator answered exactly five asks: the plate, the 10x's focus, B3's plane, the
    # 40x's focus and the fields.
    assert summary.operator_actions == 5
    assert [e.action for e in _events(page) if e.kind == "asked"] == [
        "ask plate-on",
        "ask focus-map",
        "ask well-plane B3",
        "ask focus-scan",
        "ask choice",
    ]
    # The turns: to the lower objective, back to the 10x, then the 40x.
    assert turned[-3:] == [LOWER, TEN, FORTY], turned
    # The turn's line says why that objective, after the layer's own words (the demo's
    # condenser has no position for it, D35), with the kept calibration's measured size.
    [why] = _ended_text(page, "register-objective", "turn register")
    assert why.startswith(f"objective set: objective {LOWER!r}; "), why
    found = re.search(
        r"; the lowest magnification with a usable kept camera calibration "
        r"\(([0-9.]+) µm per pixel\)$",
        why,
    )
    assert found is not None, why
    assert float(found.group(1)) == pytest.approx(2.5, rel=0.03)
    # The plate, registered at the lower objective with its measured pixel size (m3 §17.10 D3).
    walls = doc.stages["plate-walls"]
    plate = PlateResult.model_validate(walls.result)
    assert plate.objective == LOWER
    assert plate.walls is not None
    assert plate.walls.pixel_size_um == pytest.approx(2.5, rel=0.03)
    # The map at the 10x, planned from the 10x's own position document, never from the
    # profile's size and rotation 0 (the camera is turned 30°).
    labels = page.session.turret_reading()[1]
    ten_position = turret_position(labels, TEN)
    assert ten_position is not None
    ten_document = page.calibrations_folder / calibration_file(ten_position)
    held = RunDocument.load(ten_document).stages["camera-calibration"]
    assert held.result is not None
    assert held.result["objective"] == TEN
    kept = page.focus_map_path
    mapped = RunDocument.load(kept)
    map_plan_record = mapped.stages["scan-plan"]
    assert map_plan_record.params["objective"] == TEN
    assert Path(map_plan_record.params["calibration"]).name == ten_document.name
    map_plan = ScanPlanResult.model_validate(map_plan_record.result)
    assert map_plan.objective == TEN
    assert not [
        line
        for line in map_plan.assumed
        if line.startswith(("no camera calibration for", "camera calibration not used"))
    ], map_plan.assumed
    map_scan = ScanResult.model_validate(mapped.stages["scan"].result)
    assert map_scan.objective == TEN
    assert all(frame.focus == "locked" for frame in map_scan.frames)
    # The run document's one scan is that map, and the fields are the 40x's.
    assert doc.stages["scan"].attempt == mapped.stages["scan"].attempt
    assert RouteResult.model_validate(doc.stages["route"].result).objective == FORTY


def test_a_stop_in_the_map_scan_after_a_registration_at_the_lower_objective_resumes_under_the_lock(
    make_page: Callable[..., PlatePage],
    lower: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # STOP in the map scan's second well, then Resume and a click: the step turns nothing (the
    # 10x is in place), locks with no lock by hand, and continues the scan from its checkpoint.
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
    page = make_page(profile=lower)
    _to_the_lock_at_the_ten_from_the_lower(page)
    _to_b3s_plane(page)
    pressed["page"] = page

    outcome = _click(page)

    title = f"The focus map at {TEN}"
    assert outcome == f"Run the recipe stopped at {title}: Scan stopped", outcome
    assert PlateResult.model_validate(
        RunDocument.load(page.run_doc).stages["plate-walls"].result
    ).objective == (LOWER)
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    assert stopped.status is StageStatus.stopped
    first = calls[0].removeprefix(" at well ")
    assert stopped.checkpoint is not None
    assert stopped.checkpoint["wells_done"] == [first]
    turned = _turns(monkeypatch)

    page.resume()
    assert _save_the_choice(page).startswith(DONE)

    # Nothing turned before the 40x: the map's turn found the 10x in place.
    assert turned == [FORTY], turned
    assert _ended_text(page, "map", "turn map")[-1] == (
        f"objective set: {TEN} already in place"
    )
    assert _ended_text(page, "map", "engage")[-1].startswith("autofocus engage: ")
    record = RunDocument.load(page.focus_map_path).stages["scan"]
    # Continued, not scanned afresh: the first well's end checked once, and the frames taken
    # before the STOP are the scan's own, where and at the Z they were taken (a resume is a new
    # attempt of the runner that continues the checkpoint).
    assert calls.count(f" at the end of well {first}") == 1, calls
    mapped = ScanResult.model_validate(record.result)
    assert {frame.well for frame in mapped.frames} == {"B2", "B3"}
    assert all(frame.focus == "locked" for frame in mapped.frames)
    before = {
        (frame["well"], frame["x_um"], frame["y_um"], frame["z_um"])
        for frame in stopped.checkpoint["frames"]
    }
    after = {(f.well, f.x_um, f.y_um, f.z_um) for f in mapped.frames}
    assert before, stopped.checkpoint
    assert before <= after


def test_a_map_restart_with_the_lower_objective_in_place_turns_back_first(
    make_page: Callable[..., PlatePage],
    lower: Path,
    opened: list[Microscope],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m5 §28.12 D31: a restart of map after something left another objective in place turns
    # to the map objective before its GoTo. The map fails on its copy refused (§28.10's test),
    # the operator turns to the lower objective by hand, and the next click turns back.
    real = session_module.write_atomically

    def refused(path: Path, data: bytes, *args: Any, **kwargs: Any) -> Any:
        if path.name.endswith("focus-map.json"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, data, *args, **kwargs)

    monkeypatch.setattr(session_module, "write_atomically", refused)
    page = make_page(profile=lower)
    _to_the_lock_at_the_ten_from_the_lower(page)
    _to_b3s_plane(page)

    outcome = _click(page)

    assert outcome.startswith(f"Run the recipe stopped at The focus map at {TEN}: ")
    [stand] = opened
    stand.require(ObjectiveTurret).select(LOWER, confirm=True)
    monkeypatch.setattr(session_module, "write_atomically", real)
    turned = _turns(monkeypatch)

    assert _save_the_choice(page).startswith(DONE)

    assert turned[:1] == [TEN], turned
    restart = [
        (e.action, e.how, e.text)
        for e in _events(page)
        if e.step == "map" and e.kind == "ended" and e.action is not None
    ]
    # The first pass asked for B3's plane and went on from well-planes (#926): the restart is
    # the last six, the wells' planes taken from the first pass with no question again.
    second = restart[-6:]
    assert [(action, how) for action, how, _text in second] == [
        ("turn map", "done"),
        ("goto-well", "done"),
        ("engage", "done"),
        ("well-planes", "done"),
        ("scan-plan", "done"),
        ("scan", "done"),
    ]
    assert [(action, how) for action, how, _text in restart[:-6]] == [
        ("turn map", "done"),
        ("goto-well", "done"),
        ("engage", "done"),
        ("well-planes", "failed"),
        ("goto-well", "done"),
        ("well-planes", "done"),
        ("scan-plan", "done"),
        ("scan", "done"),
    ]
    # A turn, not "already in place": the layer's line, the condenser following.
    assert second[0][2].startswith(f"objective set: objective {TEN!r}"), second[0][2]
    assert page.focus_map_path.is_file()


# --- the shift between the map and the scan objectives (m3 §34, #924) -----------------------

TEN_SHIFT_UM = (5.0, -2.5)
FORTY_SHIFT_UM = (21.0, -42.5)
#: The 40x's shift from the 10x, written out: (21.0 - 5.0, -42.5 + 2.5).
EXPECTED_SHIFT_UM = (16.0, -40.0)


def _shifted_profile(folder: Path) -> Path:
    """A copy of ``demo-sample`` whose 10x and 40x image the plate shifted (``[sample] objective_shift_um``)."""
    text = DEMO_SAMPLE.read_text(encoding="utf-8")
    line = next(
        line for line in text.splitlines() if line.startswith("# objective_shift_um")
    )
    shifted = text.replace(
        line,
        f'objective_shift_um = {{ "{TEN}" = [{TEN_SHIFT_UM[0]}, {TEN_SHIFT_UM[1]}], '
        f'"{FORTY}" = [{FORTY_SHIFT_UM[0]}, {FORTY_SHIFT_UM[1]}] }}',
    )
    path = folder / "demo-sample-shifted.toml"
    path.write_text(shifted, encoding="utf-8")
    loaded = Profile.load(path)
    assert loaded.sample is not None
    assert loaded.sample.objective_shift_um == {
        TEN: TEN_SHIFT_UM,
        FORTY: FORTY_SHIFT_UM,
    }
    return path


def test_the_recipe_measures_the_shift_and_the_list_is_moved_by_it(
    make_page: Callable[..., PlatePage], tmp_path: Path
) -> None:
    # m3 §34 D9, D10: the step measures the plate's shift between the 10x and the 40x on B2
    # and B3, and keeps it in the run document. Version 7's positions are found at the 10x
    # (m5 §30.12 D55), so nis-export adds the shift to every one of them.
    page = make_page(profile=_shifted_profile(tmp_path))

    outcome = _to_the_list(page)

    assert outcome.startswith(DONE), outcome
    doc = RunDocument.load(page.run_doc)
    record = doc.stages["objective-shift"]
    assert record.status is StageStatus.done, record.error
    assert record.params["origin"] == TEN
    assert record.params["target"] == FORTY
    assert record.params["wells"] == ["B2", "B3"]
    shift = ObjectiveShiftResult.model_validate(record.result)
    assert shift.problem is None, shift.problem
    assert shift.shift_xy_um is not None
    assert math.dist(shift.shift_xy_um, EXPECTED_SHIFT_UM) < 2.0, shift.shift_xy_um
    assert [well.well for well in shift.wells] == ["B2", "B3"]
    # The scan objective in place at the end, and the stage back in the first well clicked
    # (the step's GoTo), where the operator focused.
    gone = _ended_text(page, "shift", "goto-well")
    assert len(gone) == 1
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    assert exported.offset_um == pytest.approx(shift.shift_xy_um)
    routed = RouteResult.model_validate(doc.stages["route"].result)
    assert routed.objective == FORTY
    points: Any = decode((page.run_doc.parent / exported.file).read_bytes())
    stops = sorted(routed.positions, key=lambda stop: stop.order)
    assert len(points) == len(stops)
    for point, stop in zip(points, stops, strict=True):
        assert point.x_um == pytest.approx(stop.x_um + shift.shift_xy_um[0])
        assert point.y_um == pytest.approx(stop.y_um + shift.shift_xy_um[1])


def test_a_stop_in_the_shift_step_is_measured_again_by_the_next_click_and_the_objects_are_not_reached(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # m3 §34 D12: a STOP ends the run where it is, with no checkpoint; the step ends stopped,
    # the objects are not read, and the next click after Resume measures afresh (a new
    # attempt) and the recipe goes on to the list.
    real = shift_plugin.wall_here
    pressed: dict[str, PlatePage] = {}

    def stop_at_the_first_frame_here(*args: Any, **kwargs: Any) -> Any:
        page = pressed.pop("page", None)
        if page is not None:
            page.stop()
        return real(*args, **kwargs)

    monkeypatch.setattr(shift_plugin, "wall_here", stop_at_the_first_frame_here)
    page = make_page()
    _to_the_lock_at_the_ten(page)
    _to_b3s_plane(page)
    # The click that confirms B3's plane maps the wells and asks the focus at the scan
    # objective (#926, #988); the one that answers it turns to the 40x, checks its calibration
    # and measures the shift.
    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"
    pressed["page"] = page

    outcome = _click(page)

    title = f"The shift between {TEN} and {FORTY}"
    assert outcome.startswith(f"Run the recipe stopped at {title}: "), outcome
    assert "page" not in pressed  # the STOP was pressed, once
    doc = RunDocument.load(page.run_doc)
    stopped = doc.stages["objective-shift"]
    assert stopped.status is StageStatus.stopped
    assert "scan-plan" in doc.stages  # the map's
    assert "cells" not in doc.stages
    assert not any(e.step == "objects" for e in _events(page))

    page.resume()
    # The focus is answered: the click measures again and reaches the choice, the next saves.
    assert _click(page) == f"Run the recipe: {ASKS['choice']}"
    outcome = _click(page)

    assert outcome.startswith(DONE), outcome
    doc = RunDocument.load(page.run_doc)
    measured = doc.stages["objective-shift"]
    assert measured.status is StageStatus.done
    assert measured.attempt != stopped.attempt
    runs = [
        e.how
        for e in _events(page)
        if e.step == "shift" and e.action == "objective-shift" and e.kind == "ended"
    ]
    assert runs == ["stopped", "done"]


def _age_the_shift(run_doc: Path) -> bool:
    """Rewrite the document's shift as the code of before #1043 wrote it, the walls' value of session 10; ``False`` without one."""
    record = RunDocument.load(run_doc).stages.get("objective-shift")
    if record is None or record.result is None:
        return False
    result = {k: v for k, v in record.result.items() if k != "measured_from"}
    result["shift_xy_um"] = [-48.1, 51.2]
    write_stage(run_doc, record.model_copy(update={"result": result}))
    return True


def test_a_resumed_plate_whose_shift_was_read_on_the_walls_is_measured_again(
    make_page: Callable[..., PlatePage],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m3 §34.10 D24: the shift step left open after its measure (here the check after its GoTo
    # refuses it, a step that ended done is not opened again), its record as the code of before
    # #1043 wrote it. The restart measures it again instead of taking it as already done, and
    # says why while it measures, on the line the going screen draws (FM-381).
    page = make_page(profile=_shifted_profile(tmp_path))
    aged: list[bool] = []
    real_goto = GotoWellPlugin.run

    def goto_then_age_the_shift(
        self: Any, microscope: Any, params: Any, ctx: Any
    ) -> Any:
        result = real_goto(self, microscope, params, ctx)
        if not aged and _age_the_shift(page.run_doc):
            aged.append(True)
        return result

    lines: list[str] = []
    real_shift = shift_plugin.ObjectiveShiftPlugin.run

    def shift_reading_the_line(
        self: Any, microscope: Any, params: Any, ctx: Any
    ) -> Any:
        recipe = page.status().recipe
        assert recipe is not None
        lines.append(recipe.text)
        return real_shift(self, microscope, params, ctx)

    monkeypatch.setattr(GotoWellPlugin, "run", goto_then_age_the_shift)
    monkeypatch.setattr(
        shift_plugin.ObjectiveShiftPlugin, "run", shift_reading_the_line
    )
    _to_the_lock_at_the_ten(page)
    _to_b3s_plane(page)
    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"

    outcome = _click(page)

    title = f"The shift between {TEN} and {FORTY}"
    again = SHIFT_AGAIN.format(words=SHIFT_NOT_ON_TEXTURE)
    assert outcome == f"Run the recipe stopped at {title}: {again}"
    assert aged == [True]
    first = RunDocument.load(page.run_doc).stages["objective-shift"]

    # The next press measures again and goes on to the choice; the one after saves the list.
    assert _click(page) == f"Run the recipe: {ASKS['choice']}"
    measured = RunDocument.load(page.run_doc).stages["objective-shift"]
    assert measured.attempt != first.attempt
    shift = ObjectiveShiftResult.model_validate(measured.result)
    assert shift.measured_from == "texture"
    assert shift.shift_xy_um is not None
    assert math.dist(shift.shift_xy_um, EXPECTED_SHIFT_UM) < 2.0, shift.shift_xy_um
    said = f"{SHIFT_NOT_ON_TEXTURE}; "
    head = f"Step 13 of 17, {title}: "
    assert lines == [
        f"{head}objective-shift\N{HORIZONTAL ELLIPSIS}",
        f"{head}{said}objective-shift\N{HORIZONTAL ELLIPSIS}",
    ]
    ended = _ended_text(page, "shift", "objective-shift")
    assert len(ended) == 2
    assert SHIFT_NOT_ON_TEXTURE not in ended[0]
    assert ended[1].startswith(said), ended[1]

    outcome = _click(page)

    assert outcome.startswith(DONE), outcome
    doc = RunDocument.load(page.run_doc)
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    assert exported.offset_um == pytest.approx(shift.shift_xy_um)
