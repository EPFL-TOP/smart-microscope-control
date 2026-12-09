"""The page's *Change objective* lowers Z first and caps the new objective, on the demo devices (m2 §15, #776).

At session 7 (#737) every turn of the objective went through a console ``z move``
first. The demo profile is given a height (10.0 µm) and ``z_away_from_sample``,
and the turn runs through ``PlatePage.objective`` as the page's button runs it.
The demo moves no Z on a turn (measured): the stand's step is 0, so Z comes back
where it was. With a plate registered under the 10X at 30.0 µm and
``[focus_plane]`` putting the 40X's glass plane under it, the 40X is capped
there. The demo's Z refuses a negative target ("Position out of range (103)",
measured), so every Z here is positive. Texts are written here (FM-124).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pymmcore_plus import CMMCorePlus

from smc.hardware import Microscope
from smc.hardware.capabilities import ZStage
from smc.hardware.profile import FocusPlaneSection, Profile, SafetySection
from smc.plugins.slots import PlateResult
from smc.run import (
    RunDocument,
    RunDocumentError,
    StageRecord,
    StageStatus,
    write_stage,
)
from smc.ui.controller import PlatePage

pytestmark = pytest.mark.demo

TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: The Z plate-walls ran at under the 10X, in the seeded plate (µm).
FOCUS_Z_UM = 30.0
START_Z_UM = 50.0


def _profile() -> Profile:
    demo = Profile.demo()
    safety = SafetySection.model_validate(
        {
            **demo.safety.model_dump(),
            "z_away_from_sample": "decreasing",
            "turret_turn_z_um": 10.0,
        }
    )
    return demo.model_copy(
        update={
            "safety": safety,
            "focus_plane": FocusPlaneSection(
                glass_under_focus_of={FORTY: TEN}, measured="test"
            ),
        }
    )


def _seed_plate(path: Path) -> None:
    """A ``plate`` record under the 10X with its focus, as plate-walls would leave it."""
    plate = PlateResult.model_validate(
        {
            "plate": "96-well",
            "a1_center_xy_um": (0.0, 0.0),
            "rotation_deg": 0.0,
            "method": "wall-images",
            "residual_um": None,
            "scale_error": None,
            "n_refs": 0,
            "objective": TEN,
            "focus_z_um": FOCUS_Z_UM,
        }
    )
    then = datetime(2026, 12, 4, 9, 30, tzinfo=timezone.utc)
    write_stage(
        path,
        StageRecord(
            plugin="plate-walls",
            provides="plate",
            attempt="a1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=plate.model_dump(mode="json"),
        ),
    )


@pytest.fixture
def stand(demo_core: CMMCorePlus) -> Iterator[Microscope]:
    microscope = Microscope.from_core(demo_core, _profile())
    try:
        z = microscope.require(ZStage)
        z.move_to_um(START_Z_UM)
        assert z.position_um() == pytest.approx(START_Z_UM)
        yield microscope
    finally:
        microscope.close()


def _turn(stand: Microscope, run_doc: Path) -> str:
    page = PlatePage(stand, run_doc)
    try:
        page.objective(FORTY, confirm=True)
        assert page.join(30.0)
        return page.status().outcome
    finally:
        page.close()


def test_a_turn_from_the_page_lowers_z_and_brings_it_back(
    stand: Microscope, tmp_path: Path
) -> None:
    outcome = _turn(stand, tmp_path / "run.json")
    assert outcome.startswith(
        f"objective set: objective {FORTY!r}; Z went down to 10.00 µm for the turn "
        "and came back by the stand's own step: from 50.00 to 50.00 µm (+0.00 µm)"
    )
    assert "registration" not in outcome  # no plate: no ceiling
    assert stand.require(ZStage).position_um() == pytest.approx(START_Z_UM)


def test_a_turn_from_the_page_caps_the_40x_at_the_registrations_focus(
    stand: Microscope, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    _seed_plate(run_doc)
    outcome = _turn(stand, run_doc)
    assert outcome.startswith(
        f"objective set: objective {FORTY!r}; Z went down to 10.00 µm for the turn "
        "and came back by the stand's own step: from 50.00 to 50.00 µm (+0.00 µm); "
        f"then down to 30.00 µm, the registration's focus under {TEN!r}: the "
        f"profile's [focus_plane] puts the glass plane under {FORTY!r} under it"
    )
    assert stand.require(ZStage).position_um() == pytest.approx(FOCUS_Z_UM)


def test_the_ceiling_is_built_when_the_turn_runs_not_when_it_is_clicked(
    stand: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The registration the ceiling comes from may be written between the click and the
    # worker's read (a run in the same session): the ceiling is built from the run
    # document as the turn runs. A page that built it at the click kept the plate it
    # saw then, and no test of the page's turn said so (m2 §15.10, the deferred test of
    # #792). The run document holds no plate at the click; the first read from a thread
    # other than the main one finds it written.
    run_doc = tmp_path / "run.json"
    real = RunDocument.load_or_new.__func__  # type: ignore[attr-defined]
    seen: list[str] = []
    written: list[bool] = []

    def spy(cls: type[RunDocument], path: Path) -> RunDocument:
        seen.append(threading.current_thread().name)
        if threading.current_thread() is not threading.main_thread() and not written:
            # First, for the write below reads the document through this very spy.
            written.append(True)
            _seed_plate(run_doc)
        return real(cls, path)  # type: ignore[no-any-return]

    page = PlatePage(stand, run_doc)
    try:
        assert not run_doc.exists()
        monkeypatch.setattr(RunDocument, "load_or_new", classmethod(spy))
        page.objective(FORTY, confirm=True)
        assert page.join(30.0)
        outcome = page.status().outcome
    finally:
        monkeypatch.undo()
        page.close()

    # The write came from the turn's own thread, so the click saw no plate.
    assert written == [True]
    assert any(name != "MainThread" for name in seen)
    assert (
        f"then down to 30.00 µm, the registration's focus under {TEN!r}: the "
        f"profile's [focus_plane] puts the glass plane under {FORTY!r} under it"
    ) in outcome
    assert stand.require(ZStage).position_um() == pytest.approx(FOCUS_Z_UM)


def test_a_run_document_that_cannot_be_read_is_said_not_taken_for_no_plate(
    stand: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A file held by a sync client or an antivirus (FM-24): the turn runs, uncapped,
    # and the outcome says the check did not run (adversarial review of #776).
    run_doc = tmp_path / "run.json"
    _seed_plate(run_doc)
    page = PlatePage(stand, run_doc)
    try:

        def held(cls: type[RunDocument], path: Path) -> RunDocument:
            raise RunDocumentError(Path("run.json"), "held by another program")

        monkeypatch.setattr(RunDocument, "load_or_new", classmethod(held))
        page.objective(FORTY, confirm=True)
        assert page.join(30.0)
        outcome = page.status().outcome
    finally:
        monkeypatch.undo()
        page.close()
    assert outcome.endswith(
        "(+0.00 µm); not checked against the registration's focus: the run document "
        "could not be read (run.json: held by another program)"
    )
    assert stand.require(ZStage).position_um() == pytest.approx(START_Z_UM)
