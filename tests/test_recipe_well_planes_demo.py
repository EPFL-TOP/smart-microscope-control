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
from smc.hardware.profile import Profile
from smc.plugins.scan import plugin as scan_plugin
from smc.plugins.slots import ScanResult, WellPlanesCheckpoint, WellPlanesResult
from smc.run import RecipeEvent, RunDocument, StageStatus
from smc.ui.controller import PlatePage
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
#: How the question of B3's plane starts: its words follow the measured difference.
B3_ASKED = f"Run the recipe: smc focused B3 at {TEN}, +"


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
