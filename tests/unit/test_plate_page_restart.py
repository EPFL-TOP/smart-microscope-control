"""The page after a restart: the plate and the wells the operator chose come back from the run document (m5 §30.10 D33, D34, #892).

The recipe's worker stamps them on the ``answered`` event (``RecipeEvent.plate`` and
``.wells``), because the document holds neither before ``scan-plan`` ran. A restart is a
second ``PlatePage.closed(profile, run_doc, ...)`` over the same file, which reads the plate
and the selection as a new process would (measured in the plan of #892). Each layer is read
where it receives the value: the page's ``plate``, ``plate_chosen`` and ``selection``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from smc.hardware.profile import Profile, SampleSection
from smc.plugins.slots import PlateResult
from smc.run import (
    RecipeEvent,
    StageRecord,
    StageStatus,
    append_recipe_event,
    write_stage,
)
from smc.ui import controller
from smc.ui.controller import PlatePage

T0 = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
DAY = date(2026, 12, 9)


@pytest.fixture(autouse=True)
def _a_fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(controller, "_today", lambda: DAY)


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    folder = tmp_path / "runs"
    folder.mkdir()
    return folder / "run.json"


@pytest.fixture
def restart(run_doc: Path) -> Iterator[Callable[..., PlatePage]]:
    """``restart(profile=...)``: a page built over the run document as it stands; every page is closed afterwards."""
    pages: list[PlatePage] = []

    def make(profile: Profile | None = None) -> PlatePage:
        page = PlatePage.closed(
            Profile.demo() if profile is None else profile,
            run_doc,
            opener=None,
            entry_points=[],
        )
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()


def _sampled(plate: str) -> Profile:
    """The demo's profile with a ``[sample]`` of ``plate``: what the stand's camera images."""
    return Profile.demo().model_copy(update={"sample": SampleSection(plate=plate)})


def _answer(
    run_doc: Path,
    plate: str | None,
    wells: tuple[str, ...] = (),
    *,
    minute: int = 0,
) -> None:
    """An ``answered`` stamp as the recipe's worker writes it, with the choice the page held."""
    append_recipe_event(
        run_doc,
        recipe="plate-to-nis",
        version=1,
        event=RecipeEvent(
            utc=T0 + timedelta(minutes=minute),
            kind="answered",
            step="plate-on",
            action="ask plate-on",
            plate=plate,
            wells=wells,
        ),
    )


def _scan_plan(run_doc: Path, wells: str) -> None:
    """A ``scan-plan`` record as an earlier run left it: its ``wells`` pair is what the page restores."""
    write_stage(
        run_doc,
        StageRecord(
            plugin="scan-plan",
            provides="scan-plan",
            attempt="a0",
            status=StageStatus.done,
            started_utc=T0,
            finished_utc=T0 + timedelta(minutes=1),
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={"wells": wells},
            result=None,
        ),
    )


def _registered(run_doc: Path, plate: str) -> None:
    """A ``plate-registration`` record of ``plate``, as the runner writes it."""
    result = PlateResult(
        plate=plate,
        a1_center_xy_um=(1000.0, -500.0),
        rotation_deg=0.0,
        method="references",
        residual_um=2.0,
        scale_error=0.001,
        n_refs=2,
    )
    write_stage(
        run_doc,
        StageRecord(
            plugin="plate-registration",
            provides="plate",
            attempt="a0",
            status=StageStatus.done,
            started_utc=T0,
            finished_utc=T0 + timedelta(minutes=1),
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={"plate": plate},
            result=result.model_dump(mode="json"),
        ),
    )


def test_a_page_rebuilt_over_the_document_holds_the_plate_and_wells_of_the_latest_answer(
    run_doc: Path, restart: Callable[..., PlatePage]
) -> None:
    # Two answers with other plates and wells than the placeholder's: the latest is the
    # operator's last word, and neither is the 96-well a page with nothing to read starts on.
    _answer(run_doc, "24-well", ("A1",), minute=0)
    _answer(run_doc, "384-well", ("B2", "C3"), minute=5)

    page = restart()

    assert (page.plate, page.plate_chosen) == ("384-well", True)
    assert page.selection == ("B2", "C3")


def test_the_registered_plate_beats_the_answers_and_the_answers_beats_the_profiles_sample(
    run_doc: Path, restart: Callable[..., PlatePage]
) -> None:
    sampled = _sampled("96-well")
    _answer(run_doc, "384-well", ("B2",))

    # No registration: the answer is the plate, and it counts as chosen.
    page = restart(sampled)
    assert (page.plate, page.plate_chosen) == ("384-well", True)
    assert page.selection == ("B2",)

    # A registration of another plate is what is on the stage: it wins, and the wells of
    # the plate it displaced are not the page's.
    _registered(run_doc, "24-well")
    page = restart(sampled)
    assert (page.plate, page.plate_chosen) == ("24-well", True)
    assert page.selection == ()


def test_an_answer_with_no_plate_leaves_the_profiles_sample_the_plate(
    run_doc: Path, restart: Callable[..., PlatePage]
) -> None:
    _answer(run_doc, None)

    page = restart(_sampled("24-well"))

    assert (page.plate, page.plate_chosen) == ("24-well", True)
    assert page.selection == ()


def test_scan_plans_wells_beat_the_answers(
    run_doc: Path, restart: Callable[..., PlatePage]
) -> None:
    _answer(run_doc, "96-well", ("B2", "C3"))
    _scan_plan(run_doc, "D4,D5")

    page = restart()

    assert page.plate == "96-well"
    assert page.selection == ("D4", "D5")


def test_wells_of_another_plate_than_the_pages_or_off_the_plate_are_dropped_with_a_log_line(
    run_doc: Path,
    restart: Callable[..., PlatePage],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The registered plate is the page's; the answer named another one, so its wells are
    # names of a plate this page did not take: B2 is a well of both, and is not kept.
    _registered(run_doc, "96-well")
    _answer(run_doc, "384-well", ("B2",))
    assert restart().selection == ()

    # An answer for the page's own plate naming a well it does not have: none, and one line.
    _answer(run_doc, "96-well", ("B2", "Z99"), minute=1)
    with caplog.at_level(logging.INFO, logger=controller.__name__):
        page = restart()

    assert page.plate == "96-well"
    assert page.selection == ()
    said = [r.getMessage() for r in caplog.records if "Z99" in r.getMessage()]
    assert len(said) == 1
    assert "the answered wells" in said[0]


def test_a_document_written_before_the_fields_gives_what_it_gave(
    run_doc: Path, restart: Callable[..., PlatePage]
) -> None:
    # An answer with no choice (what every document written before the fields holds) reads
    # as it did: the plate the profile's sample names and the wells scan-plan gave.
    _answer(run_doc, None)
    _scan_plan(run_doc, "B2")

    page = restart(_sampled("24-well"))

    assert (page.plate, page.plate_chosen) == ("24-well", True)
    assert page.selection == ("B2",)

    # And with nothing named at all: the placeholder, which nobody chose, and no wells.
    other = run_doc.parent / "other" / "run.json"
    other.parent.mkdir()
    _answer(other, None)
    bare = PlatePage.closed(Profile.demo(), other, opener=None, entry_points=[])
    try:
        assert (bare.plate, bare.plate_chosen) == ("96-well", False)
        assert bare.selection == ()
    finally:
        bare.close()


def test_a_plate_the_answer_names_that_useq_does_not_know_is_dropped(
    run_doc: Path, restart: Callable[..., PlatePage]
) -> None:
    # The document is data (FM-125): a hand-edited plate key must not reach the page.
    _answer(run_doc, "96-well", ("B2",), minute=0)
    _answer(run_doc, "7-well", ("A1",), minute=1)

    page = restart()

    assert (page.plate, page.plate_chosen) == ("96-well", True)
    assert page.selection == ("B2",)


def test_a_new_plate_keeps_the_plate_type_and_restores_no_wells(
    run_doc: Path, restart: Callable[..., PlatePage]
) -> None:
    _answer(run_doc, "384-well", ("B2", "C3"))
    page = restart()
    assert page.selection == ("B2", "C3")

    page.new_plate()

    assert (page.plate, page.plate_chosen) == ("384-well", True)
    assert page.selection == ()
