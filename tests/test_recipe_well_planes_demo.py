"""The recipe's map on a plate whose wells are at their own planes: each well confirmed, then mapped at its own offset (m5 §30.13, #926).

The stand is ``well_planes_stand``'s variant of ``demo-sample``: B2's cells at 0, B3's at +15 µm,
and a lock that follows the offset at 10 units/µm (D66, D67). The page is the plate page the
tool drives, walked as ``test_recipe_demo`` walks it, with its stand-ins after the map: what this
proves that the plugin's own tests cannot is that the recipe asks the operator in B3 between the
lock and the map's scan, that the scan then engages each well at the offset measured there, and
that a STOP in that scan is continued with no second question.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import Autofocus
from smc.hardware.profile import Profile
from smc.plugins.scan import plugin as scan_plugin
from smc.plugins.slots import ScanResult, WellPlanesCheckpoint, WellPlanesResult
from smc.plugins.well_planes.plugin import WellPlanesParams, WellPlanesPlugin
from smc.recipes.plate_to_nis import ASK_FOCUS_AGAIN
from smc.run import RecipeEvent, RunDocument, StageStatus
from smc.ui.controller import PlatePage
from smc.ui.session import FOCUS_AGAIN_REFUSED
from test_recipe_demo import (
    ASKS,
    FORTY,
    TEN,
    WAIT_S,
    _keep_calibrations,
    _lock_by_hand,
    _open,
    _the_stand_ins,  # noqa: F401  # the autouse fixture: the stand-ins after the map
)
from well_planes_stand import PLANES_UM, variant

pytestmark = pytest.mark.demo

#: How far a frame of the map may be from its well's plane: the sweep's 2 µm step, as the
#: plugin's own tests allow the plane itself one (``PLANE_TOLERANCE_UM``).
FRAME_TOLERANCE_UM = 2.0
#: How the question of B3's plane starts: its headline, then its steps and, last, the measured
#: difference in its why (m5 §30.15 D101).
B3_ASKED = (
    f"Run the recipe: Check the focus in B3 at {TEN}: look at the cells with Live; "
)


@pytest.fixture
def make_page(mm_available: bool, tmp_path: Path) -> Iterator[Callable[[], PlatePage]]:
    """The plate page over a new run document on the variant, its calibrations kept first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    profile = variant(tmp_path)
    _keep_calibrations(tmp_path / "scratch.json", profile=profile, labels=(FORTY, TEN))
    opened: list[Microscope] = []
    pages: list[PlatePage] = []

    def make() -> PlatePage:
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(profile=profile)
            opened.append(stand)
            return stand

        page = PlatePage.closed(Profile.load(profile), run_doc, opener=opener)
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in opened:
            stand.close()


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


def _asked(page: PlatePage) -> list[str | None]:
    return [e.action for e in _events(page) if e.kind == "asked"]


def _to_the_lock(page: PlatePage, wells: str) -> None:
    """The plate's question, ``wells`` clicked, the focus at the 10x and the operator's lock in the first."""
    assert _click(page) == f"Run the recipe: {ASKS['plate-on']}"
    page.choose_plate("96-well")
    page.select_text(wells)
    assert _click(page) == f"Run the recipe: {ASKS['focus-map']}"
    _lock_by_hand(page)


def _map_frames_off_their_planes(page: PlatePage) -> list[tuple[str, float | None]]:
    """Each frame of the kept map that is not within ``FRAME_TOLERANCE_UM`` of its well's plane."""
    mapped = ScanResult.model_validate(
        RunDocument.load(page.focus_map_path).stages["scan"].result
    )
    assert mapped.frames
    return [
        (frame.well, frame.z_um)
        for frame in mapped.frames
        if frame.z_um is None
        or abs(frame.z_um - PLANES_UM.get(frame.well, 0.0)) > FRAME_TOLERANCE_UM
    ]


def test_two_wells_ask_b3s_plane_and_map_each_well_at_its_own(
    make_page: Callable[[], PlatePage],
) -> None:
    page = make_page()
    _to_the_lock(page, "B2,B3")

    asked = _click(page)

    # The plane B3's sweep found, 15 µm above B2's: the operator confirms it in B3 (D61).
    assert asked.startswith(B3_ASKED), asked
    # The question is in parts on the timeline, its difference signed in the why (D100, D101).
    parts = _events(page)[-1].ask
    assert parts is not None
    assert parts.headline == f"Check the focus in B3 at {TEN}"
    assert parts.steps[0] == "look at the cells with Live"
    assert parts.why.startswith(f"smc focused B3 at {TEN}, +")
    assert parts.why.endswith("µm from B2's plane.")
    record = RunDocument.load(page.run_doc).stages["well-planes"]
    assert record.status is StageStatus.failed
    assert record.checkpoint is not None
    saved = WellPlanesCheckpoint.model_validate(record.checkpoint)
    assert (saved.asked_well, saved.asked) == ("B3", "confirm")
    assert saved.dz_um is not None
    assert abs(saved.dz_um - PLANES_UM["B3"]) <= FRAME_TOLERANCE_UM

    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"

    # Three answers before the scan objective's: the plate, the lock and B3's plane.
    assert _asked(page) == [
        "ask plate-on",
        "ask focus-map",
        "ask well-plane B3",
        "ask focus-scan",
    ]
    doc = RunDocument.load(page.run_doc)
    planes = WellPlanesResult.model_validate(doc.stages["well-planes"].result)
    assert [(p.well, p.source) for p in planes.planes] == [
        ("B2", "reference"),
        ("B3", "sweep"),
    ]
    assert doc.stages["scan"].params["well_offsets"] == {
        p.well: p.pfs_offset for p in planes.planes
    }
    # Every frame of the map at its own well's plane: B3's 15 µm above B2's (D62).
    assert _map_frames_off_their_planes(page) == []


def test_one_well_is_asked_nothing_more_and_mapped_at_the_operators_lock(
    make_page: Callable[[], PlatePage],
) -> None:
    page = make_page()
    _to_the_lock(page, "B2")

    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"

    assert _asked(page) == ["ask plate-on", "ask focus-map", "ask focus-scan"]
    doc = RunDocument.load(page.run_doc)
    planes = WellPlanesResult.model_validate(doc.stages["well-planes"].result)
    assert [(p.well, p.source) for p in planes.planes] == [("B2", "reference")]
    assert list(doc.stages["scan"].params["well_offsets"]) == ["B2"]
    assert _map_frames_off_their_planes(page) == []


def test_a_stop_in_the_maps_scan_is_continued_at_each_wells_offset_with_no_question_again(
    make_page: Callable[[], PlatePage],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # STOP at the start of the second well the scan visits (as test_recipe_demo's): the click
    # after Resume locks again in B2, takes the planes already measured, and continues the
    # scan from its checkpoint, each well still at its own offset (FM-172, D65).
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
    _to_the_lock(page, "B2,B3")
    assert _click(page).startswith(B3_ASKED)
    pressed["page"] = page

    outcome = _click(page)

    assert outcome == f"Run the recipe stopped at The focus map at {TEN}: Scan stopped"
    assert "page" not in pressed
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    assert stopped.status is StageStatus.stopped
    measured = RunDocument.load(page.run_doc).stages["well-planes"]
    assert measured.status is StageStatus.done

    page.resume()
    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"

    # B3's plane was asked once, and well-planes ran no second time after the STOP.
    assert _asked(page).count("ask well-plane B3") == 1
    assert (
        RunDocument.load(page.run_doc).stages["well-planes"].attempt == measured.attempt
    )
    assert _map_frames_off_their_planes(page) == []
    # The continued scan is the stopped one's, not a new one: the first well is not scanned again.
    first = calls[0].removeprefix(" at well ")
    assert calls.count(f" at the end of well {first}") == 1, calls


# --- a focus again (m5 §30.13.8, #1046) ---------------------------------------------------

#: How far under B2's cells the operator's wrong first focus is (the Ti2-E's C3 was 56 µm
#: under, session 10): four locked moves of 10 µm, each within the offset's jog of 100 units.
LOW_UM = 40.0


def _turn_the_knob(page: PlatePage, dz_um: float) -> None:
    """The knob under the lock: locked moves of at most 10 µm each, as the stand's own knob does."""
    autofocus = page.session._stand().require(Autofocus)
    steps = round(abs(dz_um) / 10.0)
    for _ in range(steps):
        autofocus.focus_by_um(dz_um / steps)


def _locked(page: PlatePage) -> bool:
    return page.session._stand().require(Autofocus).is_locked()


def _drive_found_it_in(page: PlatePage, well: str) -> bool:
    """Whether the drive before the latest question found the stage in ``well`` on the registered plate, and moved nothing (D93)."""
    drive = RunDocument.load(page.run_doc).stages["goto-well"]
    assert drive.params is not None
    assert drive.result is not None
    return drive.params.get("unless_inside") is True and drive.result["assumed"][0] == (
        f"the stage was already in {well}: nothing moved, and the autofocus was left as it was"
    )


def _focus_again(page: PlatePage) -> str:
    page.focus_first_again()
    assert page.join(WAIT_S), "the focus again did not end"
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


def test_the_question_in_b3_finds_the_lock_still_on(
    make_page: Callable[[], PlatePage],
) -> None:
    # F8 (Ti2-E 2026-12-15): the drive before the question switched the lock off in the well
    # the step had just locked in; with unless_inside it moves nothing and leaves it on.
    page = make_page()
    _to_the_lock(page, "B2,B3")

    assert _click(page).startswith(B3_ASKED)

    assert _drive_found_it_in(page, "B3")
    assert _locked(page)


def test_a_wrong_first_focus_is_focused_again_from_the_tool_and_each_well_mapped_at_its_plane(
    make_page: Callable[[], PlatePage],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The walk of the issue (F11): a first focus 40 µm under B2's cells, B3 asked at the edge
    # of its sweep, *Focus B2 again*, the knob turned in B2 under the lock, B3 measured again.
    # The wrong focus is made as well-planes starts its first run, after the calibrations the
    # click runs first: the synthetic plate's calibration reads no field 40 µm out of focus.
    page = make_page()
    _to_the_lock(page, "B2,B3")
    real_run = WellPlanesPlugin.run
    runs: list[WellPlanesParams] = []

    def low_at_the_first_run(
        plugin: WellPlanesPlugin, microscope: Any, params: Any, ctx: Any
    ) -> Any:
        if not runs:
            _turn_the_knob(page, -LOW_UM)
        runs.append(params)
        return real_run(plugin, microscope, params, ctx)

    monkeypatch.setattr(WellPlanesPlugin, "run", low_at_the_first_run)

    asked = _click(page)

    assert asked.startswith(
        f"Run the recipe: Focus on the cells in B3 at {TEN}: lock the autofocus; "
    ), asked
    assert "smc found no sharp plane of cells in B3" in asked
    assert "the cells are likely higher up" in asked
    # The timeline holds the question in parts, with the edge side in the why (D100, D96).
    parts = _events(page)[-1].ask
    assert parts is not None
    assert parts.headline == f"Focus on the cells in B3 at {TEN}"
    assert parts.steps == (
        "lock the autofocus",
        "turn the focus knob until the cells are sharp",
    )
    assert "the cells are likely higher up" in parts.why

    again = _focus_again(page)

    assert again == "Run the recipe: " + (
        ASK_FOCUS_AGAIN.format(first="B2", map=TEN).sentence()
    )
    assert _drive_found_it_in(page, "B2")
    assert _locked(page)
    saved = WellPlanesCheckpoint.model_validate(
        RunDocument.load(page.run_doc).stages["well-planes"].checkpoint
    )
    assert saved.refocus
    # B3's question was set aside, not answered: no stamp of an answer for it.
    events = _events(page)
    assert [e.kind for e in events if e.step == "map"].count("answered") == 0

    _turn_the_knob(page, LOW_UM)
    assert _click(page).startswith(B3_ASKED)
    assert _click(page) == f"Run the recipe: {ASKS['focus-scan']}"

    assert _asked(page) == [
        "ask plate-on",
        "ask focus-map",
        "ask well-plane B3",
        "ask well-plane B2",
        "ask well-plane B3",
        "ask focus-scan",
    ]
    doc = RunDocument.load(page.run_doc)
    planes = WellPlanesResult.model_validate(doc.stages["well-planes"].result)
    assert [(p.well, p.source) for p in planes.planes] == [
        ("B2", "reference"),
        ("B3", "sweep"),
    ]
    assert [p.well for p in planes.replaced] == ["B2"]
    # refocus_first was the press's run's only: the resumes after it ran with the recipe's own
    # pairs, so an answer is never taken for a second focus again (D90).
    assert [params.refocus_first for params in runs] == [False, True, False, False]
    assert _map_frames_off_their_planes(page) == []


def test_three_wells_after_a_focus_again_are_each_asked_again(
    make_page: Callable[[], PlatePage],
) -> None:
    # An answer given before the focus again does not stand: B3's, confirmed from the wrong
    # reference, is asked again from the new one (D94, ask_after's restart).
    page = make_page()
    _to_the_lock(page, "B2,B3,B4")

    assert _click(page).startswith(B3_ASKED)
    assert "B4" in _click(page)
    assert _focus_again(page).startswith(
        "Run the recipe: Focus on the cells in B2 again, at"
    )

    assert _click(page).startswith(B3_ASKED)
    assert "B4" in _click(page)

    assert _asked(page) == [
        "ask plate-on",
        "ask focus-map",
        "ask well-plane B3",
        "ask well-plane B4",
        "ask well-plane B2",
        "ask well-plane B3",
        "ask well-plane B4",
    ]


def test_focus_again_is_refused_at_the_first_wells_own_question_and_before_the_map(
    make_page: Callable[[], PlatePage],
) -> None:
    page = make_page()
    _to_the_lock(page, "B2,B3")
    before = _events(page)

    assert _focus_again(page) == FOCUS_AGAIN_REFUSED
    assert _events(page) == before

    assert _click(page).startswith(B3_ASKED)
    assert _focus_again(page).startswith(
        "Run the recipe: Focus on the cells in B2 again, at"
    )
    before = _events(page)

    assert _focus_again(page) == FOCUS_AGAIN_REFUSED
    assert _events(page) == before
