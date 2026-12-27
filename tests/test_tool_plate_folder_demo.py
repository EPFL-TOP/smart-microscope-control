"""The plate's folder chosen from the tool, walked to the NIS list on the demo-sample stand (m5 §33, #950).

``tests/unit/test_tool_page_folder.py`` drives the row over a fake stand; this is the row in
front of the real recipe: the stand is held, the operator types a folder on the plate screen,
presses *Use this folder*, and the recipe is walked to the list as ``tests/test_tool_demo.py``
walks it. What it asserts that no unit test can is where the files of a plate really go: every
file the walk writes (the frames, the mosaics, the focus map, the list for NIS-Elements and the
run document itself) is in the chosen folder and none is in the folder the page was opened on;
that the longest path a write makes is inside what the Windows length check assumes
(``RECIPE_LONGEST_PATH_CHARS``, which fails here when a plugin writes a longer one); that the
bytes written are inside the estimate the row quoted; that a STOP in the map's scan and
*Try again* go on in the chosen folder from the checkpoint; and that the next plate is made
beside the chosen folder and not in it.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from recipe_stand_ins import put_the_stand_ins

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.scan import plugin as scan_plugin
from smc.recipes.plate_to_nis import ASK_PLATE_ON
from smc.run import AskText, RunDocument, StageStatus
from smc.run.files import temporary_path
from smc.ui.controller import PlatePage
from smc.ui.plate_folder import (
    RECIPE_LONGEST_PATH_CHARS,
    estimate_bytes,
    human_bytes,
)
from smc.ui.tool import LABEL_TRY_AGAIN
from smc.ui.tool_page import ToolView
from test_tool_demo import (
    DAY,
    DEMO_SAMPLE,
    FORTY,
    TEN,
    WAIT_S,
    _events,
    _keep_calibrations,
    _open,
    _press,
    _tap,
)

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
]


@pytest.fixture(autouse=True)
def _a_fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("smc.ui.controller._today", lambda: DAY)


@pytest.fixture(autouse=True)
def _the_stand_ins(monkeypatch: pytest.MonkeyPatch) -> None:
    """The objects and the fields after the map, by stand-ins under the algorithms' names (as ``test_tool_demo``)."""
    put_the_stand_ins(monkeypatch)


@pytest.fixture
def make_page(mm_available: bool, tmp_path: Path) -> Iterator[Callable[..., PlatePage]]:
    """A closed page over ``demo-sample`` whose Connect opens the stand, in ``tmp_path/run``; the kept calibrations are measured first (m3 §30.5). Every page and stand is closed after the test."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json")
    pages: list[PlatePage] = []
    stands: list[Microscope] = []

    def make(*, dry_run: bool = False) -> PlatePage:
        run_doc = tmp_path / "run" / "run.json"
        run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(dry_run=dry_run)
            stands.append(stand)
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
        for stand in stands:
            stand.close()


#: The longest path of a walk, measured at 63 on the demo, leaves 27 of the 90 the check
#: assumes: a plugin that writes a deeper path takes that room, and this keeps a margin.
SPARE_CHARS = 20


def _the_plates_question() -> AskText:
    """The plate's question with the turns the demo-sample recipe names (as ``test_tool_demo``), in parts."""
    return ASK_PLATE_ON.format(
        turns=f"turns to {TEN} and later to {FORTY}, turning between {TEN} and "
        f"{FORTY} to measure the shift between them"
    )


def _files(root: Path, *, outside: Path | None = None) -> dict[str, bytes]:
    """Every file under ``root`` by its path relative to it, with its bytes; the ones under ``outside`` left out."""
    found: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if outside is not None and outside in path.parents:
            continue
        found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


def _use(view: ToolView, folder: Path) -> None:
    """Type ``folder`` in the row and press *Use this folder* as the browser does (``value_input`` first, no Enter), then let the question be posted."""
    view.folder_input.value_input = str(folder)
    view.folder_button.clicks += 1
    assert view.page.join(WAIT_S), "the plate's question was not posted"
    view.tick()


def _held_stand_at_the_plates_question(
    make_page: Callable[..., PlatePage], *, dry_run: bool = False
) -> tuple[PlatePage, ToolView]:
    page = make_page(dry_run=dry_run)
    view = ToolView(page)
    view.tick()
    assert _press(view) == ["going", "plate"]
    assert page.plate_folder_open
    return page, view


def _to_the_lock(view: ToolView) -> None:
    """The wells tapped, the map's question answered and the autofocus locked by hand: the next press maps the plate."""
    _tap(view, "B2")
    _tap(view, "B3")
    assert _press(view) == ["going", "focus"]
    view.lock_button.clicks += 1
    assert view.page.join(WAIT_S), "the engage did not end"


def _to_b3s_plane(view: ToolView) -> None:
    """The press after the lock: the registration and B3's plane, to its confirmation (#926); a dry run measures no plane."""
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "well-plane B3"


def _to_the_list(view: ToolView) -> None:
    """The press that confirms B3's plane and maps the plate up to the focus at the scan objective, the press that answers it and scans up to the choice of the fields, and the press that saves the list (m5 §30.14, §34)."""
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "focus-scan"
    assert _press(view) == ["going", "choice"]
    assert _press(view) == ["going", "done"]


def test_every_file_of_the_plate_is_in_the_chosen_folder_and_none_in_the_folder_it_was_opened_on(
    make_page: Callable[..., PlatePage], tmp_path: Path
) -> None:
    page, view = _held_stand_at_the_plates_question(make_page)
    opened_on = page.run_doc.parent
    lab = tmp_path / "lab"
    lab.mkdir()
    chosen = lab / "plate-A"

    _use(view, chosen)

    # The document switched, the stand stayed held and the question is on the new document.
    assert page.run_doc == chosen / "run.json"
    assert page.connected
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("plate", "plate-on")
    question = _the_plates_question()
    assert view.state_panel.headline.object == question.headline
    assert view.state_panel.why.object == f"Why: {question.why}"
    assert view.folder_input.value == str(chosen)
    assert str(chosen) in view.folder_line.object
    # What the folder opened on holds is what the first press wrote there, and no more: the
    # tool deletes nothing, and writes nothing there from now on.
    left_behind = _files(tmp_path, outside=chosen)
    assert "run/run.json" in left_behind

    _to_the_lock(view)
    _to_b3s_plane(view)
    _to_the_list(view)

    # Every file the walk wrote is in the chosen folder: the rest of the tree is as it was.
    assert _files(tmp_path, outside=chosen) == left_behind
    assert opened_on != chosen
    written = {
        path.relative_to(chosen).as_posix()
        for path in chosen.rglob("*")
        if path.is_file()
    }
    assert "run.json" in written
    document = RunDocument.load(page.run_doc)
    assert document.stages["scan"].status is StageStatus.done
    # The frames, the focus map's copy, the mosaics and the list are all there.
    assert any(name.startswith("scan/") for name in written), sorted(written)
    assert page.focus_map_path.parent == chosen
    assert page.focus_map_path.is_file()
    assert document.mosaics, "the walk drew no mosaic"
    exported: Any = document.stages["nis-export"].result
    assert exported is not None
    the_list = chosen / str(exported["file"])
    assert the_list.is_file()
    assert the_list.relative_to(chosen).as_posix() in written

    # The done screen names the list's full path, which is the file the export wrote.
    assert view.list_row.visible
    assert view.list_path_input.value == str(the_list)
    assert Path(view.list_path_input.value).is_file()
    assert str(chosen) in view.written_line.object


def test_the_longest_path_the_walk_wrote_is_inside_what_the_windows_check_assumes(
    make_page: Callable[..., PlatePage], tmp_path: Path
) -> None:
    _page, view = _held_stand_at_the_plates_question(make_page)
    chosen = tmp_path / "plate-A"
    _use(view, chosen)
    _to_the_lock(view)
    _to_b3s_plane(view)
    _to_the_list(view)

    # The longest path a write makes is the temporary file ``write_atomically`` writes beside
    # each target, measured from the folder: it is what ``RECIPE_LONGEST_PATH_CHARS`` stands for.
    paths = [path for path in chosen.rglob("*") if path.is_file()]
    assert len(paths) > 100, "the walk wrote too few files to say anything"
    longest = max(
        len(temporary_path(path).relative_to(chosen).as_posix()) for path in paths
    )
    assert longest + SPARE_CHARS <= RECIPE_LONGEST_PATH_CHARS, (
        f"a write makes a path of {longest} characters below the folder; the Windows "
        f"check assumes {RECIPE_LONGEST_PATH_CHARS}: raise the constant (m5 §33 D6)"
    )


def test_the_bytes_the_walk_wrote_are_inside_the_estimate_the_row_quoted(
    make_page: Callable[..., PlatePage], tmp_path: Path
) -> None:
    page, view = _held_stand_at_the_plates_question(make_page)
    chosen = tmp_path / "plate-A"
    _tap(view, "B2")
    _tap(view, "B3")
    _use(view, chosen)
    # The wells tapped before the use are still chosen after it (D5), and the line says how
    # much room the folder has; the estimate is made for these two wells.
    assert page.selection == ("B2", "B3")
    basis = page.session.map_frame_basis()
    assert basis is not None
    assert basis.objective == TEN

    assert _press(view) == ["going", "focus"]
    view.lock_button.clicks += 1
    assert page.join(WAIT_S), "the engage did not end"
    _to_b3s_plane(view)
    _to_the_list(view)

    written = sum(path.stat().st_size for path in chosen.rglob("*") if path.is_file())
    # What the row's check counted (the plugin's defaults) and what the profile asks the scan
    # to cover, which is less: the walk is within the second, so within the first.
    quoted = estimate_bytes("96-well", ("B2", "B3"), basis).need_bytes
    suggested = dict(
        pair.split("=", 1)
        for pair in Profile.load(DEMO_SAMPLE).suggest["scan-plan"].params
    )
    covered = estimate_bytes(
        "96-well", ("B2", "B3"), basis, coverage=float(suggested["coverage"])
    ).need_bytes
    assert 0 < written <= covered < quoted, (
        f"the walk wrote {human_bytes(written)}; the estimate at the profile's coverage is "
        f"{human_bytes(covered)} and the quoted one {human_bytes(quoted)}"
    )


def test_a_stop_in_the_maps_scan_and_try_again_go_on_in_the_chosen_folder_from_the_checkpoint(
    make_page: Callable[..., PlatePage],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # The scan is stopped at the start of the second well it visits (as ``test_tool_demo``):
    # the tool shows ``ended`` with *Try again*; after *Resume* the same button continues the
    # scan from its checkpoint, in the folder the operator chose, and no frame is anywhere else.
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
    page, view = _held_stand_at_the_plates_question(make_page)
    chosen = tmp_path / "plate-A"
    _use(view, chosen)
    left_behind = _files(tmp_path, outside=chosen)
    _to_the_lock(view)
    _to_b3s_plane(view)
    pressed["page"] = page

    screens = _press(view)

    assert "page" not in pressed  # the STOP was pressed, once
    assert screens[-1] == "ended"
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "map")
    assert view.button.label == LABEL_TRY_AGAIN
    assert page.run_doc == chosen / "run.json"
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    assert stopped.status is StageStatus.stopped
    first = calls[0].removeprefix(" at well ")
    assert stopped.checkpoint is not None
    assert stopped.checkpoint["wells_done"] == [first]
    # The first attempt's frames are in the chosen folder, the ended screen says where, and the
    # folder the page was opened on has nothing new.
    frames_before = {
        path.relative_to(chosen).as_posix()
        for path in (chosen / "scan").rglob("*")
        if path.is_file()
    }
    assert frames_before, "the first attempt wrote no frame in the chosen folder"
    assert _files(tmp_path, outside=chosen) == left_behind
    assert str(chosen) in view.files_line.object

    view.resume_button.clicks += 1
    assert not page.status().halted
    # The continued map ends at the focus question of the scan objective, and the scan at the
    # choice of the fields; *Save* writes the list (m5 §30.14, §34).
    assert _press(view)[-1] == "focus"
    assert _press(view)[-1] == "choice"
    assert _press(view) == ["going", "done"]

    # The continued scan wrote in the same folder, kept what the first attempt wrote, and the
    # first well was not scanned again.
    frames_after = {
        path.relative_to(chosen).as_posix()
        for path in (chosen / "scan").rglob("*")
        if path.is_file()
    }
    assert frames_before < frames_after
    assert calls.count(f" at the end of well {first}") == 1, calls
    assert _files(tmp_path, outside=chosen) == left_behind
    scans = [
        e.how
        for e in _events(page)
        if e.step == "map" and e.action == "scan" and e.kind == "ended"
    ]
    assert scans == ["stopped", "done"]
    exported: Any = RunDocument.load(page.run_doc).stages["nis-export"].result
    assert exported is not None
    assert (chosen / str(exported["file"])).is_file()


def test_the_next_plate_is_made_beside_the_chosen_folder_and_its_row_says_so(
    make_page: Callable[..., PlatePage], tmp_path: Path
) -> None:
    # A dry run, so that the plate is quick (as ``test_tool_demo``'s plates in a row).
    page, view = _held_stand_at_the_plates_question(make_page, dry_run=True)
    lab = tmp_path / "lab"
    lab.mkdir()
    chosen = lab / "plate-A"
    _use(view, chosen)
    _to_the_lock(view)
    assert _press(view) == ["going", "done"]
    first_plate = _files(chosen)

    view.new_plate_button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not stop at the new plate's question"
    view.tick()

    # Beside the chosen folder, not inside it, and not in the folder the page opened on.
    next_plate = lab / f"plate-{DAY.isoformat()}-1"
    assert page.run_doc == next_plate / "run.json"
    assert not (chosen / next_plate.name).exists()
    assert _files(chosen) == first_plate
    assert page.connected
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("plate", "plate-on")
    assert view.folder_input.value == str(next_plate)
    assert view.folder_input.value_input == str(next_plate)
    # The folder is open again for the new plate's own choice: the question is not answered.
    assert page.plate_folder_open
