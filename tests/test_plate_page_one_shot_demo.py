"""The plate page on a stand whose autofocus holds focus one shot at a time: nothing to switch on (m4 §11.9, #583).

``demo-zeiss`` is the Zeiss's own Python devices over ``FakeMTB``: Definite Focus 2, which
refuses ``engage()``. The page offered *Autofocus on* there, a button that always failed, and
its notes advised locking the autofocus again. Now *Autofocus on* is disabled with its reason,
a click that gets through is an outcome of the session and starts nothing (Panel calls the
handler of a disabled button, FM-169), and the lock notes say nothing: ``autofocus_locked`` is
``None``, as on a stand with no autofocus.

The fake's own knobs are reachable only on ``zeiss_fake_microscope``: the periodic mode that
another MTB client switched on is set there.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.drive import ONE_SHOT_AUTOFOCUS
from smc.hardware import Microscope
from smc.hardware.capabilities import Autofocus
from smc.hardware.profile import Profile
from smc.run import RunDocument
from smc.testing import fake_mtb as fake_mtb_module
from smc.testing.fake_mtb import FakeMTB
from smc.testing.fixtures import demo_zeiss_toml
from smc.ui.controller import PlatePage
from smc.ui.guide import SCAN_NEEDS_A_LOCK
from smc.ui.plate_page import PlatePageView
from smc.ui.session import StandSession

pytestmark = [
    # A failure a handler swallowed fails the test that did not expect it (#277).
    pytest.mark.usefixtures("handler_failures"),
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
]

#: A bound for a slow CI runner, never a wait for something that must happen (FM-44).
WAIT_S = 30.0
ENGAGE_OUTCOME = "autofocus engage: " + ONE_SHOT_AUTOFOCUS


def _click(button: Any) -> None:
    """What a click raises: Panel calls the handler of a disabled button as well (FM-169)."""
    button.clicks += 1


@pytest.mark.demo
def test_the_bench_disables_autofocus_on_with_its_reason_on_a_one_shot_autofocus(
    demo_zeiss_microscope: Microscope, tmp_path: Path
) -> None:
    page = PlatePage(demo_zeiss_microscope, tmp_path / "run.json")
    try:
        view = PlatePageView(page)
        view.tick()

        assert view.autofocus_on_button.disabled
        # Off switches the periodic mode off, a safe call: it stays available.
        assert not view.autofocus_off_button.disabled
        assert view.drive_note.object == "autofocus: " + ONE_SHOT_AUTOFOCUS
    finally:
        page.close()


def _refused_and_nothing_started(page: PlatePage) -> None:
    """A click on the disabled *Autofocus on*, then the controller's call: the outcome, and no activity."""
    view = PlatePageView(page)
    view.tick()
    assert view.autofocus_on_button.disabled
    ended = page.activities_ended

    _click(view.autofocus_on_button)

    status = page.status()
    assert status.outcome == ENGAGE_OUTCOME
    assert status.running is None
    assert page.activities_ended == ended
    # The same from the controller: the guard is the session's, not the widget's.
    page.clear_outcome()
    assert page.status().outcome is None
    page.autofocus(True)
    assert page.status().outcome == ENGAGE_OUTCOME
    assert page.status().running is None
    assert page.activities_ended == ended


@pytest.mark.demo
def test_a_click_on_the_disabled_autofocus_on_is_an_outcome_and_starts_nothing(
    demo_zeiss_microscope: Microscope, tmp_path: Path
) -> None:
    # FM-169: the browser draws ``disabled``, and the click can arrive all the same, so
    # the session's ``lacks`` is the guard.
    page = PlatePage(demo_zeiss_microscope, tmp_path / "run.json")
    try:
        _refused_and_nothing_started(page)
    finally:
        page.close()


@pytest.mark.demo
def test_a_click_on_the_disabled_autofocus_on_is_refused_in_a_dry_run_too(
    mm_available: bool, tmp_path: Path
) -> None:
    # FM-182: a dry run sends nothing, and the refusal is made all the same: it is the
    # autofocus's kind, not a state the stand reads. The page connects its own dry-run stand.
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    page = PlatePage.closed(
        Profile.load(demo_zeiss_toml()), tmp_path / "run.json", dry_run=True
    )
    try:
        page.connect()
        assert page.join(WAIT_S), "connect did not end"
        assert page.connected, page.status().outcome
        _refused_and_nothing_started(page)
    finally:
        page.close()
        page.release()


@pytest.mark.demo
def test_the_lock_notes_are_silent_on_a_one_shot_autofocus(
    demo_zeiss_microscope: Microscope, tmp_path: Path
) -> None:
    page = PlatePage(demo_zeiss_microscope, tmp_path / "run.json")
    try:
        # Not ``False``, which is "off, and a lock can be taken again" (m5 §20 D1).
        assert page.status().autofocus_locked is None
        view = PlatePageView(page)
        # ``required`` is the value the note speaks of when the autofocus reads off.
        view.tool_fields["scan"]["autofocus"].value = "required"
        view.tick()
        assert view.scan_lock_text.object != SCAN_NEEDS_A_LOCK
        assert view.scan_lock_text.object == ""
    finally:
        page.close()


def test_a_periodic_mode_left_on_is_not_a_lock_and_switching_off_works(
    zeiss_fake_microscope: Microscope, fake_mtb: FakeMTB, tmp_path: Path
) -> None:
    # Another MTB client's periodic mode: the stand reads it as engaged and locked (the
    # strip reads ``autofocus locked``), but it is no lock a tool or a note may speak of.
    fake_mtb.stabilizer.periodic_on = True
    page = PlatePage(zeiss_fake_microscope, tmp_path / "run.json")
    try:
        assert zeiss_fake_microscope.require(Autofocus).is_engaged() is True
        status = page.status()
        assert status.autofocus == "autofocus locked"
        assert status.autofocus_locked is None

        view = PlatePageView(page)
        view.tick()
        # On is not offered; Off is, and it works.
        assert view.autofocus_on_button.disabled
        assert not view.autofocus_off_button.disabled
        _click(view.autofocus_off_button)
        assert page.join(WAIT_S), "Autofocus off did not end"

        assert page.status().outcome == "autofocus disengage: autofocus off"
        assert fake_mtb.stabilizer.periodic_on is False
    finally:
        page.close()


def _ran(page: PlatePage, plugin: str, params: list[str]) -> str:
    """Run ``plugin`` from the page and wait for it; its outcome."""
    page.run(plugin, params)
    assert page.join(WAIT_S), f"{plugin} did not end"
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


@pytest.mark.demo
def test_the_scans_refusal_on_the_page_names_the_benchs_autofocus_off(
    mm_available: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #1115: the page holds the stand, so ``smc autofocus disengage`` cannot be run. The
    # operator's tool scans with no *Autofocus off* of its own, so the bench is named. The
    # run document keeps the layer's words, which are the CLI's.
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    made: list[FakeMTB] = []

    class Recorded(FakeMTB):
        def __init__(self, **kwargs: float) -> None:
            super().__init__(**kwargs)
            made.append(self)

    # ``fake_mtb_session`` builds its fake from this module's name at call time.
    monkeypatch.setattr(fake_mtb_module, "FakeMTB", Recorded)
    run_doc = tmp_path / "run.json"
    page = PlatePage.closed(Profile.load(demo_zeiss_toml()), run_doc)
    try:
        page.connect()
        assert page.join(WAIT_S), "connect did not end"
        assert page.connected, page.status().outcome
        page.select_text("A1, B2")
        registration = page.view().next_step
        assert registration is not None
        assert registration.plugin == "plate-registration"
        _ran(page, "plate-registration", list(registration.params))
        _ran(page, "scan-plan", [*page.page_params("scan-plan"), "coverage=0.09"])
        # Another MTB client switches periodic stabilisation on: after the connect, whose
        # initialisation switches it off.
        made[-1].stabilizer.periodic_on = True

        outcome = _ran(page, "scan", page.page_params("scan"))

        assert outcome.startswith("Scan failed: ")
        assert outcome.endswith(
            "press Autofocus off on the bench, then run the scan again"
        )
        assert "smc autofocus" not in outcome
        record = RunDocument.load(run_doc).stages["scan"]
        assert record.error is not None
        assert "switch it off with smc autofocus disengage" in record.error
    finally:
        page.close()
        page.release()


@pytest.mark.demo
def test_an_engage_that_gets_through_names_the_z_buttons(
    demo_zeiss_microscope: Microscope,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The page's own guard refuses first (above). Past it, the layer's refusal names
    # ``smc z move``, which cannot be run while the page holds the stand.
    monkeypatch.setattr(StandSession, "autofocus_engage_lacks", lambda self: None)
    page = PlatePage(demo_zeiss_microscope, tmp_path / "run.json")
    try:
        page.autofocus(True)
        assert page.join(WAIT_S), "Autofocus on did not end"

        outcome = page.status().outcome
        assert outcome is not None
        assert outcome.startswith("autofocus engage: AutofocusUnsupportedError: ")
        assert outcome.endswith("focus with the Z buttons, or by hand")
        assert "smc z move" not in outcome
    finally:
        page.close()
