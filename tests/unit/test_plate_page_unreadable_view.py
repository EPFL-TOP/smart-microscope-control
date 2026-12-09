"""The bench says a run document it cannot read, and heals once it reads (m5 §30.10 D35, #892).

A run document a sync client holds, or one a hand-edit left half written, gives an empty view
and the line ``run document: ... is not valid JSON`` in the problems. Measured on ``main``: the
line and the empty view stayed after the file was mended, because nothing the tick compares
changes with a file (FM-145): the operator had to click a well. The tick now reads the document,
and only the document, while the view says it could not (``PlateView.unreadable``), and builds
the view again when it reads; a view that had no problem reads no file at all.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware.profile import Profile
from smc.run import RunDocument
from smc.ui.controller import PlatePage
from smc.ui.plate_page import PlatePageView

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    pytest.mark.usefixtures("handler_failures"),
]

BROKEN = "{ not json"
NOT_JSON = "is not valid JSON"


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


@pytest.fixture
def bench(run_doc: Path) -> Iterator[Callable[[], PlatePageView]]:
    """``bench()``: a bench over a page with no stand (``PlatePage.closed``) and the run document as it stands."""
    pages: list[PlatePage] = []

    def make() -> PlatePageView:
        page = PlatePage.closed(Profile.demo(), run_doc, opener=None, entry_points=[])
        pages.append(page)
        return PlatePageView(page)

    try:
        yield make
    finally:
        for page in pages:
            page.close()


def _mend(run_doc: Path) -> None:
    """The file reads again: an empty document, as a sync client lets go of it."""
    run_doc.write_text(RunDocument.new().model_dump_json(), encoding="utf-8")


def _count(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> list[int]:
    """Count the calls of ``owner.name`` (the real one still runs)."""
    calls: list[int] = []
    real = getattr(owner, name)

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, spy)
    return calls


def test_the_bench_reads_a_run_document_again_once_it_reads(
    bench: Callable[[], PlatePageView], run_doc: Path
) -> None:
    run_doc.write_text(BROKEN, encoding="utf-8")
    view = bench()
    view.tick()

    # The bench says why its view is empty.
    assert view._view is not None
    assert view._view.unreadable is not None
    assert NOT_JSON in view._view.unreadable
    assert NOT_JSON in view.problems_text.object
    assert "run document:" in view.problems_text.object

    _mend(run_doc)
    view.tick()

    # No click, no change of a well: the file reads, so the line is gone and the view is the
    # document's.
    assert NOT_JSON not in view.problems_text.object
    assert "run document:" not in view.problems_text.object
    assert view._view.unreadable is None
    # And it stays healed: a document that reads is never put back by a later tick.
    view.tick()
    assert "run document:" not in view.problems_text.object


def test_while_it_cannot_be_read_a_tick_reads_the_document_and_not_the_view(
    bench: Callable[[], PlatePageView],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_doc.write_text(BROKEN, encoding="utf-8")
    view = bench()
    view.tick()
    views = _count(monkeypatch, view.page, "view")
    reads = _count(monkeypatch, view.page.session, "document")

    for _ in range(3):
        view.tick()

    # The view is the expensive read (every slot, every card): it is rebuilt when the file
    # reads, never while it cannot. The document is read once for each tick (D35).
    assert views == []
    assert len(reads) == 3
    assert view._view is not None
    assert view._view.unreadable is not None

    _mend(run_doc)
    view.tick()

    assert len(views) == 1


def test_a_tick_reads_no_file_when_the_view_had_no_problem(
    bench: Callable[[], PlatePageView],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-145: a tick that read a file at every callback would read it for as long as the
    # page is open. A view that read its document has nothing to heal.
    _mend(run_doc)
    view = bench()
    view.tick()
    assert view._view is not None
    assert view._view.unreadable is None
    views = _count(monkeypatch, view.page, "view")
    reads = _count(monkeypatch, view.page.session, "document")

    for _ in range(3):
        view.tick()

    assert views == []
    assert reads == []


def test_a_document_that_is_still_unreadable_keeps_its_line_and_its_view(
    bench: Callable[[], PlatePageView], run_doc: Path
) -> None:
    run_doc.write_text(BROKEN, encoding="utf-8")
    view = bench()
    view.tick()
    first = view._view

    for _ in range(3):
        view.tick()

    assert view._view is first
    assert NOT_JSON in view.problems_text.object
