"""The times of a finished run, kept on the stand and read back, and never from a run that is not one (m5 §40 D2, D3, #1143).

The finished run is walked once through the operator's tool on the demo stand (the recipe's ten-x
end walk, ``tests/test_recipe_ten_x_end_demo.py``, with its stand-ins); the runs that keep nothing
are the session's own method on a document written by hand, which is what ``_recipe_done`` is given.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from log_lines import records_of

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware.profile import Profile
from smc.plugins.kept import kept_path, stand_data_root
from smc.plugins.kept_times import RecipeTimes, keep_times, read_times
from smc.recipes.plate_to_nis import PLATE_TO_NIS
from smc.recipes.times import smc_seconds
from smc.run import (
    RecipeEvent,
    RunDocument,
    StageRecord,
    StageStatus,
    append_recipe_event,
    write_stage,
)
from smc.ui.controller import PlatePage
from smc.ui.session import _RecipeAt
from smc.ui.tool_page import ToolView
from test_recipe_ten_x_end_demo import (
    WAIT_S,
    _a_sample_the_survey_reads,
    _profile,
    _save_the_list,
    _to_the_choice,
    _to_the_lock,
    make_view,
    stand_in,
)

# No verdict here rests on the machine's disk: 1 TB free (#1199).
pytestmark = pytest.mark.usefixtures("a_disk_with_1_tb_free")

__all__ = ["_a_sample_the_survey_reads", "make_view", "stand_in"]

KEYS = [step.key for step in PLATE_TO_NIS.steps]
T0 = datetime(2026, 12, 24, 9, 0, 0, tzinfo=timezone.utc)


def _store(profile: str) -> Path:
    return kept_path(stand_data_root(), "recipe-times", profile, "plate-to-nis")


def _made_up(profile: str, **changes: object) -> RecipeTimes:
    """Times that no run took, to tell whether a run replaced them."""
    given: dict[str, object] = {
        "profile": profile,
        "recipe": PLATE_TO_NIS.name,
        "recipe_version": PLATE_TO_NIS.version,
        "ended_utc": T0,
        "wells": 5,
        "seconds": dict.fromkeys(KEYS, 7.0),
    }
    given.update(changes)
    return RecipeTimes.model_validate(given)


def _wait_for_step(view: ToolView, step: str) -> None:
    """Wait until the recipe's worker has stamped ``step``."""
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        doc, unreadable = view.page.session.document()
        timeline = None if unreadable is not None else doc.recipe
        if timeline is not None and any(e.step == step for e in timeline.events):
            return
        time.sleep(0.02)
    raise AssertionError(f"the recipe did not reach {step}")


@pytest.mark.demo
def test_a_finished_run_keeps_its_times_for_this_stand(
    make_view: Callable[[Path], ToolView], stand_in: object, tmp_path: Path
) -> None:
    view = make_view(_profile(tmp_path, shifted=False))
    _to_the_lock(view)
    _to_the_choice(view)
    _save_the_list(view)

    timeline = RunDocument.load(view.page.run_doc).recipe
    assert timeline is not None
    assert _store("demo-sample").is_file()
    kept = view.page.session.recipe_times(PLATE_TO_NIS)
    assert kept is not None
    # Every step of the recipe is a key, the wells are those the operator answered with (B2 and
    # B3), and each step's time is what the timeline says smc took.
    assert set(kept.seconds) == set(KEYS)
    assert kept.wells == 2
    assert kept.ended_utc == timeline.events[-1].utc
    seconds = smc_seconds(timeline)
    assert kept.seconds == {key: seconds.get(key, 0.0) for key in KEYS}
    assert sum(kept.seconds.values()) > 0.0

    # The next run of this stand reads them on the first screen, before anything is stamped:
    # this view's own refresh read them after the run ended.
    view.refresh()
    assert view._kept == kept


@pytest.mark.demo
def test_a_stopped_run_keeps_the_last_finished_runs_times(
    make_view: Callable[[Path], ToolView], stand_in: object, tmp_path: Path
) -> None:
    keep_times(_made_up("demo-sample"))
    before = _store("demo-sample").read_bytes()
    view = make_view(_profile(tmp_path, shifted=False))
    _to_the_lock(view)

    view.on_button()
    # STOP once the worker is past the answer: at once it would race the worker's own first
    # checks, which read a halted stand's autofocus as not locked and leave the question.
    _wait_for_step(view, "calibrate-map")
    view.page.stop()
    assert view.page.join(WAIT_S), "the stopped recipe did not end"
    view.tick()

    timeline = RunDocument.load(view.page.run_doc).recipe
    assert timeline is not None
    assert timeline.events[-1].how == "stopped"
    assert _store("demo-sample").read_bytes() == before


# --- the runs that keep nothing (the session's own method, on a document written by hand) ---


@pytest.fixture
def closed_page(tmp_path: Path) -> Iterator[Callable[..., PlatePage]]:
    """A closed page over the demo's profile, ``dry_run`` or not: the session's own method needs no stand."""
    pages: list[PlatePage] = []

    def make(*, dry_run: bool = False) -> PlatePage:
        folder = tmp_path / f"run{len(pages)}"
        folder.mkdir()
        page = PlatePage.closed(Profile.demo(), folder / "run.json", dry_run=dry_run)
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()
            page.release()


def _finished(page: PlatePage) -> None:
    """The document of a run that ended: each step with one action of a second or so, and the answer that holds two wells."""
    second = 0

    def stamp(
        kind: str, step: str, action: str | None = None, **fields: object
    ) -> None:
        nonlocal second
        second += 1
        append_recipe_event(
            page.run_doc,
            recipe=PLATE_TO_NIS.name,
            version=PLATE_TO_NIS.version,
            event=RecipeEvent.model_validate(
                {
                    "utc": T0 + timedelta(seconds=second),
                    "kind": kind,
                    "step": step,
                    "action": action,
                    **fields,
                }
            ),
        )

    stamp("asked", "plate-on", "ask plate-on", text="Put the plate on.")
    stamp("answered", "plate-on", "ask plate-on", plate="96", wells=["B2", "B3"])
    for key in KEYS:
        stamp("started", key)
        stamp("started", key, "work")
        stamp("ended", key, "work", how="done")
        stamp("ended", key, how="done")


def _done(page: PlatePage) -> str:
    """The session's end of a finished recipe: the line it leaves, and what it keeps."""
    timeline = RunDocument.load(page.run_doc).recipe
    assert timeline is not None
    return page.session._recipe_done(PLATE_TO_NIS, _RecipeAt(), timeline)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The lines of level ``WARNING`` and above that smc's own loggers wrote."""
    return [
        record.getMessage()
        for record in records_of(caplog, "smc")
        if record.levelno >= logging.WARNING
    ]


def _listen(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="smc.ui.session")
    caplog.clear()


def test_a_run_on_a_stand_keeps_the_times_of_each_step(
    closed_page: Callable[..., PlatePage], caplog: pytest.LogCaptureFixture
) -> None:
    page = closed_page()
    _finished(page)
    _listen(caplog)

    _done(page)

    kept = read_times(
        profile="demo", recipe=PLATE_TO_NIS.name, recipe_version=PLATE_TO_NIS.version
    )
    assert kept is not None
    assert kept.wells == 2
    assert set(kept.seconds) == set(KEYS)
    assert all(value > 0.0 for value in kept.seconds.values())
    assert _warnings(caplog) == []


def test_a_dry_run_keeps_no_time_and_reads_none(
    closed_page: Callable[..., PlatePage], caplog: pytest.LogCaptureFixture
) -> None:
    keep_times(_made_up("demo"))
    before = _store("demo").read_bytes()
    page = closed_page(dry_run=True)
    _finished(page)
    _listen(caplog)

    assert page.session.recipe_times(PLATE_TO_NIS) is None
    _done(page)

    assert _store("demo").read_bytes() == before
    # A dry run keeps none by rule: there is nothing to explain.
    assert _warnings(caplog) == []


def _write_a_record(page: PlatePage, plugin: str, *, dry_run: bool) -> None:
    write_stage(
        page.run_doc,
        StageRecord(
            plugin=plugin,
            provides=plugin,
            attempt="a1",
            status=StageStatus.done,
            started_utc=T0,
            finished_utc=T0,
            profile="demo",
            dry_run=dry_run,
            smc_version="0",
            params={},
        ),
    )


def test_a_run_with_a_dry_runs_record_keeps_no_time(
    closed_page: Callable[..., PlatePage], caplog: pytest.LogCaptureFixture
) -> None:
    page = closed_page()
    _finished(page)
    # Two dry ones, written out of order, beside one of the stand's: the line names the dry
    # ones only, sorted.
    _write_a_record(page, "scan", dry_run=True)
    _write_a_record(page, "focus", dry_run=False)
    _write_a_record(page, "cells", dry_run=True)
    _listen(caplog)

    _done(page)

    assert not _store("demo").exists()
    said = _warnings(caplog)
    assert len(said) == 1
    assert "the time each step took was not kept" in said[0]
    assert "the run document holds a dry run's record (cells, scan)" in said[0]


def test_a_run_whose_document_cannot_be_read_keeps_no_time(
    closed_page: Callable[..., PlatePage],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The session answers an unreadable document with an empty one, which holds no dry run's
    # record: nothing says the run was a stand's, so no time is kept (FM-24).
    page = closed_page()
    _finished(page)
    monkeypatch.setattr(
        page.session,
        "document",
        lambda: (RunDocument.new(), "held by a sync client:\ntry again"),
    )
    _listen(caplog)

    _done(page)

    assert not _store("demo").exists()
    said = _warnings(caplog)
    assert len(said) == 1
    assert "the time each step took was not kept" in said[0]
    assert (
        "the run document cannot be read: held by a sync client: try again" in said[0]
    )


def test_a_dry_run_whose_document_cannot_be_read_says_nothing_of_times(
    closed_page: Callable[..., PlatePage],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    page = closed_page(dry_run=True)
    _finished(page)
    monkeypatch.setattr(
        page.session,
        "document",
        lambda: (RunDocument.new(), "held by a sync client"),
    )
    _listen(caplog)

    _done(page)

    assert _warnings(caplog) == []


def test_a_store_that_cannot_be_written_leaves_the_recipe_done(
    closed_page: Callable[..., PlatePage],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    writable = closed_page()
    _finished(writable)
    expected = _done(writable)
    # A file where the store's folder must be: nothing can be written under it.
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("SMC_STAND_DATA", str(blocker))
    page = closed_page()
    _finished(page)
    caplog.set_level(logging.WARNING, logger="smc.ui.session")
    caplog.clear()

    outcome = _done(page)

    assert outcome == expected
    warnings = [r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "was not kept" in warnings[0].getMessage()


def test_kept_times_of_other_steps_are_not_used(
    closed_page: Callable[..., PlatePage],
) -> None:
    page = closed_page()
    keep_times(_made_up("demo", seconds={"stand": 1.0, "a-step-of-old": 2.0}))
    assert page.session.recipe_times(PLATE_TO_NIS) is None

    keep_times(_made_up("demo"))
    assert page.session.recipe_times(PLATE_TO_NIS) == _made_up("demo")


def test_times_of_another_version_are_not_used(
    closed_page: Callable[..., PlatePage],
) -> None:
    page = closed_page()
    keep_times(_made_up("demo", recipe_version=PLATE_TO_NIS.version - 1))

    assert page.session.recipe_times(PLATE_TO_NIS) is None


def test_a_kept_file_that_cannot_be_used_is_none_and_logged_once(
    closed_page: Callable[..., PlatePage], caplog: pytest.LogCaptureFixture
) -> None:
    page = closed_page()
    path = keep_times(_made_up("demo"))
    path.write_bytes(path.read_bytes()[:30])
    caplog.set_level(logging.WARNING, logger="smc.ui.session")
    caplog.clear()

    assert page.session.recipe_times(PLATE_TO_NIS) is None
    assert page.session.recipe_times(PLATE_TO_NIS) is None

    said = [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno >= logging.WARNING
    ]
    assert len(said) == 1
    assert "recipe-times:demo/plate-to-nis: not JSON" in said[0]


def test_a_relative_store_folder_is_none_and_not_an_error(
    closed_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    page = closed_page()
    monkeypatch.setenv("SMC_STAND_DATA", "stand-data")

    assert page.session.recipe_times(PLATE_TO_NIS) is None
